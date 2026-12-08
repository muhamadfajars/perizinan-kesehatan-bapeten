"""Healthcare personnel results: mandatory identity, conditional supporting fields."""

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from .protection.evidence import compact
from .protection.identity import person_key
from .protection.service import make_row


EMPTY = {"", "—", "-", "Belum terbaca"}
EXPIRY_LABEL = re.compile(
    r"berlaku\s+(?:s\.?\s*d\.?|sampai|hingga)|masa\s+berlaku|"
    r"valid\s+(?:until|through)|expiry|expires?\s+on|berakhir",
    re.I,
)
PERMIT_TYPES = {"SIB", "SIP"}
USAGE_PERIOD_LABEL = re.compile(
    r"periode\s+(?:pemakaian|penggunaan|pemantauan|pengukuran|evaluasi)|"
    r"masa\s+(?:pemakaian|penggunaan|pemantauan)",
    re.I,
)
MONTH_RANGE = re.compile(
    r"\b(?:januari|februari|maret|april|mei|juni|juli|agustus|september|oktober|november|desember)\b"
    r".{0,35}(?:-|–|—|sampai|hingga|s\.d\.?)\s*"
    r"\b(?:januari|februari|maret|april|mei|juni|juli|agustus|september|oktober|november|desember)\b"
    r"(?:\s+\d{4})?",
    re.I,
)
_EXPIRY_RANGE_CONNECTOR_RE = re.compile(
    r"\b(?:s\s*/\s*d\.?|s\.?\s*d\.?|sampai(?:\s+dengan)?|hingga|to|until)\b|\s[-–—]\s",
    re.I,
)


def resolve_expiry_range_end(values, dates):
    """When a single validity string is an explicit start-to-end date range (e.g. '1 Agustus 2026 s/d 27 November 2028'), return max(dates)."""
    if len(dates) == 1:
        return next(iter(dates))
    if len(dates) == 2 and len(values) == 1:
        raw = str(values[0] or "")
        if (
            "\n" not in raw.strip()
            and _EXPIRY_RANGE_CONNECTOR_RE.search(raw)
            and len(re.findall(r"\b(?:berlaku|valid|expir\w*)\b", raw, re.I)) <= 1
        ):
            return max(dates)
    return None


def person_role(person):
    """Return the first non-empty role/expertise field for a form personnel entry."""
    if not isinstance(person, dict):
        return ""
    return next(
        (
            compact(person.get(k))
            for k in ("keahlian", "keahlian_klasifikasi", "profesi", "jabatan")
            if compact(person.get(k))
        ),
        "",
    )


def is_same_person_dual_role(candidates):
    """True when duplicate name entries in the form represent one person with distinct roles."""
    if len(candidates) <= 1:
        return False
    keys = {person_key(p.get("nama") or p.get("name")) for p in candidates}
    if len(keys) != 1 or "" in keys:
        return False
    roles = [person_role(p).casefold() for p in candidates]
    return all(roles) and len(set(roles)) == len(candidates)


def select_person_for_role(candidates, observed_role="", fallback_text=""):
    """Pick the form entry whose role best matches the document's observed/quoted role."""
    if not candidates:
        return {}
    if len(candidates) == 1:
        return candidates[0]
    if observed_role:
        from .protection.matching import compare, similarity

        best = None
        best_rank = (-1, -1.0)
        for cand in candidates:
            cand_role = person_role(cand)
            if not cand_role:
                continue
            status, score, _ = compare(cand_role, observed_role, "role")
            rank = (1 if status == "MATCH" else 0, float(score or 0) if score is not None else similarity(cand_role, observed_role))
            if rank > best_rank:
                best_rank = rank
                best = cand
        if best is not None:
            return best
    if fallback_text:
        from src.matching.personnel_comparison import personnel_role_quote

        for cand in candidates:
            cand_role = person_role(cand)
            if cand_role and personnel_role_quote(fallback_text, cand_role)[0]:
                return cand
    return candidates[0]


def source_evidence(pages, value):
    """Keep actual source pages; never default an unknown source to page one."""
    from src.extraction.personnel_document import get_page_text

    value = compact(value)
    if value in EMPTY:
        return []
    return [
        {"page": p["page"], "quote": value}
        for p in pages
        if value.casefold() in compact(get_page_text(p)).casefold()
    ]


_PRACTICE_ADDR_LABEL_RE = re.compile(
    r"^(?:alamat\s*(?:tempat\s*)?prak(?:tik|tek)|"
    r"tempat\s*prak(?:tik|tek)|lokasi\s*praktik|tempat\s*kerja)(?:\s*ke\s*[-:]?\s*\d+)?\b",
    re.I,
)
_PRACTICE_ADDR_STOP_RE = re.compile(
    r"^(?:nomor|no\.?\s*str|no\.?\s*rekomendasi|masa\s+berlaku|berlaku|sip\s*berlaku|"
    r"waktu\s+prak(?:tik|tek)|hari\s+prak(?:tik|tek)|jam\s+prak(?:tik|tek)|pukul|"
    r"untuk\b|surat\s+izin|demikian|tembusan|yang\s+bertandatangan|ditetapkan|dikeluarkan)\b",
    re.I,
)
_PRACTICE_PROSE_RE = re.compile(
    r"(?:menjalankan\s+pekerjaan(?:\s+sebagai\s+[^,.\n]+?)?|berpraktik|praktik)\s+di\s+"
    r"(.{5,220}?\b(?:jl\.?|jln\.?|ji\.?|jalan)\b.{5,200}?)(?=\n\s*(?:surat|masa|berlaku|nomor|tembusan)|$)",
    re.I | re.S,
)


_PRACTICE_ORDER_NOISE_RE = re.compile(
    r"^(?:ke\s*[-–—]?\s*\d+|pertama|kedua|ketiga|keempat)$",
    re.I,
)


def _extract_practice_address(pages, expected_addr=""):
    """Extract best-matching practice address from SIP / SIPR / SIKR pages without capturing home address."""
    from .protection.matching import compare_address
    from .personnel_semantic import _semantic_page_text

    candidates = []
    for page in pages:
        text = _semantic_page_text(page)
        lines = [compact(ln) for ln in text.splitlines() if compact(ln)]
        for i, line in enumerate(lines):
            if _PRACTICE_ADDR_LABEL_RE.match(line):
                parts = []
                tail = compact(_PRACTICE_ADDR_LABEL_RE.sub("", line, count=1).lstrip(":").strip())
                if tail:
                    parts.append(tail)
                for nxt in lines[i + 1 : i + 8]:
                    nxt_clean = compact(nxt.lstrip(":").strip())
                    if not nxt_clean:
                        continue
                    if _PRACTICE_ADDR_STOP_RE.match(nxt_clean) or _PRACTICE_ADDR_LABEL_RE.match(nxt_clean):
                        break
                    colon_prefix = re.match(r"^([A-Za-z][^:\n]{1,35})\s*:", nxt_clean)
                    if colon_prefix and not re.search(
                        r"\d|\b(?:rt|rw|no|jl|jalan|gg|gang|gp|gampong|desa|kel|kelurahan|kec|kecamatan|kab|kabupaten|kota|blok|komp|komplek|km)\b",
                        colon_prefix.group(1),
                        re.I,
                    ):
                        break
                    if _PRACTICE_ORDER_NOISE_RE.match(nxt_clean):
                        continue
                    if (
                        len(nxt_clean) <= 3
                        and not re.search(r"\d", nxt_clean)
                        and not re.match(r"^(?:jl|no|rt|rw|gp|kp|km)\b", nxt_clean, re.I)
                    ):
                        continue
                    parts.append(nxt_clean)
                addr = compact(" ".join(parts).lstrip(":").strip())
                if addr and len(addr) >= 5:
                    candidates.append((addr, [{"page": page["page"], "quote": addr}]))
        m = _PRACTICE_PROSE_RE.search(text)
        if m:
            addr = compact(m.group(1))
            if addr and len(addr) >= 8:
                candidates.append((addr, [{"page": page["page"], "quote": addr}]))
    if not candidates:
        return "", []
    if len(candidates) == 1 or not expected_addr:
        return candidates[0]

    def _rank(cand):
        st, sc, _ = compare_address(expected_addr, cand[0])
        prio = 2 if st == "MATCH" else 1 if st == "REVIEW" else 0
        return (prio, sc or 0.0)

    return max(candidates, key=_rank)


def conditional_rows(parsed, original, application, doc, *, today=None):
    """Adapt extracted personnel fields without inferring missing expiry or profession."""
    from src.extraction.personnel_document import get_page_text, find_all_dates

    pages = parsed.get("pages") or []
    today = today or datetime.now(ZoneInfo("Asia/Jakarta")).date()
    people = application.get("personnel") or []
    names = [
        r
        for r in original
        if r["field"].startswith("Nama Petugas") or r["field"] == "Nama + Keahlian"
    ]
    if not names:
        names = [{"expected": "", "observed": "", "status": "REVIEW"}]
    rows = []
    kind = doc.get("subtype") or parsed.get("document_type") or "Belum teridentifikasi"

    def add(field, expected, observed, evidence, note="", **kwargs):
        result = make_row(doc["id"], field, expected, observed, evidence, note, **kwargs)
        result["detail"].update(
            type="personnel", source_label=kind, source_filename=doc["filename"]
        )
        rows.append(result)
        return result

    for name in names:
        expected = name.get("expected") or ""
        observed = name.get("observed") or ""
        evidence = source_evidence(pages, observed)
        result = add(
            "Nama",
            expected if expected not in EMPTY else "",
            observed if evidence else "",
            evidence,
            required=True,
            kind="person_name",
        )
        if not expected or expected in EMPTY or not evidence:
            result.update(
                status="REVIEW",
                score=None,
                note="Nama pemilik dokumen belum dapat dihubungkan ke petugas formulir; periksa sumber.",
            )
        elif result["status"] != "MATCH" and name.get("status") != "MATCH":
            result.update(
                status="REVIEW",
                score=name.get("score"),
                note="Kecocokan nama belum pasti; periksa nama pemilik dokumen pada sumber.",
            )
        candidates = [
            p for p in people if person_key(p.get("nama") or p.get("name")) == person_key(expected)
        ]
        person = (
            candidates[0]
            if len(candidates) == 1 or is_same_person_dual_role(candidates)
            else None
        )
        if len(candidates) > 1 and person is None:
            result.update(
                status="REVIEW",
                note="Lebih dari satu petugas memiliki nama yang sama; periksa pemilik dokumen.",
            )
        if result["status"] == "MATCH" and person:
            result["detail"].update(person_name=expected, person_id=person_key(expected))

    linked = [r for r in rows if r["status"] == "MATCH" and r["detail"].get("person_id")]
    # Supporting fields on multi-person reports cannot be assigned to one person implicitly.
    owner = linked[0] if len(names) == len(linked) == 1 else None
    owner_candidates = (
        [
            p
            for p in people
            if person_key(p.get("nama") or p.get("name")) == owner["detail"]["person_id"]
        ]
        if owner
        else []
    )
    role_rows = [r for r in original if r["field"] in ("Keahlian", "Profesi", "Profesi / Keahlian")]
    role = next(
        (r.get("observed") for r in role_rows if source_evidence(pages, r.get("observed"))), ""
    )
    if owner_candidates:
        from src.matching.personnel_comparison import personnel_role_quote

        ppr_candidate = next(
            (c for c in owner_candidates if re.search(r"\bppr\b|proteksi\s+radiasi", person_role(c), re.I)),
            None,
        )
        if not role:
            for cand in owner_candidates:
                cand_role = person_role(cand)
                if cand_role:
                    quoted, _ = personnel_role_quote(parsed.get("text") or "", cand_role)
                    if quoted:
                        role = quoted
                        break
        elif (
            parsed.get("document_type") == "ASSIGNMENT"
            and ppr_candidate
            and not re.search(r"\bppr\b|proteksi\s+radiasi", role, re.I)
        ):
            quoted, _ = personnel_role_quote(parsed.get("text") or "", person_role(ppr_candidate))
            if quoted and re.search(r"\bppr\b|proteksi\s+radiasi", quoted, re.I):
                role = quoted
    person = select_person_for_role(owner_candidates, role, parsed.get("text") or "")
    expected_role = person_role(person)
    evidence = source_evidence(pages, role)
    if parsed.get("document_type") != "DOSE" and (
        evidence or parsed.get("document_type") in PERMIT_TYPES
    ):
        result = add(
            "Profesi / Keahlian",
            expected_role,
            role,
            evidence,
            kind="role",
        )
        if not evidence:
            result.update(
                status="REVIEW",
                score=None,
                observed="Belum ditemukan dalam teks terbaca",
                note="Profesi/keahlian wajib diperiksa pada dokumen izin.",
            )
        elif not owner:
            result.update(
                status="INFO",
                score=None,
                note="Profesi terbaca; keterkaitannya dengan petugas perlu diperiksa.",
            )

    # Only a labelled validity statement is eligible. Issue dates and monitoring
    # periods must not become expiry dates through the legacy latest-date fallback.
    from .personnel_semantic import _semantic_page_text

    validity = []
    for page in pages:
        lines = _semantic_page_text(page).splitlines()
        for index, line in enumerate(lines):
            if not EXPIRY_LABEL.search(line):
                continue
            quote = compact(line)
            dates = find_all_dates(quote)
            if not dates and index + 1 < len(lines):
                quote = compact(line + " " + lines[index + 1])
                dates = find_all_dates(quote)
            validity.append({"page": page["page"], "quote": quote, "dates": dates})
    evidence = [{"page": v["page"], "quote": v["quote"]} for v in validity]
    # Multiple dates (including ranges) are retained for review, never pick latest.
    dates = {d["date"] for v in validity for d in v["dates"]}
    value = " / ".join(dict.fromkeys(v["quote"] for v in validity))
    dtype = parsed.get("document_type")
    if dtype == "DOSE":
        from .personnel_period import usage_periods

        period_evidence = usage_periods(pages)
        period = add(
            "Periode Pemakaian",
            "",
            "; ".join(dict.fromkeys(x["value"] for x in period_evidence))
            or "Belum ditemukan dalam teks terbaca",
            period_evidence,
        )
        period["score"] = None
        if not period_evidence:
            period.update(
                status="REVIEW",
                note="Periode pemakaian atau pemantauan belum ditemukan; periksa dokumen sumber.",
            )
        else:
            period.update(
                status="INFO", note="Periode pemakaian ditampilkan sebagai informasi dokumen."
            )
    elif evidence or dtype in PERMIT_TYPES:
        result = add("Masa Berlaku", "", value, evidence)
        end_date = resolve_expiry_range_end([value] if value else [], dates)
        if end_date is not None:
            result["observed"] = (
                end_date.strftime("%d/%m/%Y")
                if len(dates) == 1
                else f"{min(dates).strftime('%d/%m/%Y')} s/d {end_date.strftime('%d/%m/%Y')}"
            )
        if not evidence:
            result.update(
                status="REVIEW",
                observed="Belum ditemukan dalam teks terbaca",
                note="Masa berlaku wajib diperiksa pada dokumen izin.",
            )
        elif end_date is None:
            result.update(
                status="REVIEW",
                note="Masa berlaku terbaca tetapi tanggal akhirnya belum pasti; periksa sumber.",
            )
        elif end_date < today:
            result.update(
                status="REVIEW",
                note=f"Tanggal akhir masa berlaku ({end_date.strftime('%d/%m/%Y')}) telah lewat pada tanggal pemeriksaan {today.isoformat()}.",
            )
        else:
            result["note"] = (
                f"Tanggal akhir masa berlaku ({end_date.strftime('%d/%m/%Y')}) belum terlewati pada tanggal pemeriksaan {today.isoformat()}."
            )

    if parsed.get("document_type") == "SIP":
        general = application.get("general") or {}
        expected_addr = compact(
            general.get("alamat_proyek") or application.get("address") or ""
        )
        practice_addr, practice_ev = _extract_practice_address(pages, expected_addr)
        if practice_addr or expected_addr:
            addr_row = add(
                "Alamat Praktik",
                "",
                practice_addr,
                practice_ev,
            )
            if practice_addr:
                addr_row.update(
                    status="INFO",
                    score=None,
                    note="Pastikan alamat praktik sesuai dengan lokasi fasilitas pada permohonan.",
                )
            else:
                addr_row.update(
                    status="REVIEW",
                    score=None,
                    observed="Belum ditemukan dalam teks terbaca",
                    note="Alamat praktik belum terbaca; periksa dokumen SIP / SIPR / SIKR.",
                )

    if parsed.get("document_type") == "COMPETENCE":
        comp_evidence = []
        comp_lines = []
        for p in pages:
            ptext = _semantic_page_text(p)
            if re.search(r"lulus\s*/\s*has\s+passed|\blulus\b", ptext, re.I) and re.search(
                r"ujian\s+sertifikasi\s+kompetensi|competency\s+certification\s+exam",
                ptext,
                re.I,
            ):
                matched_lines = [
                    compact(ln)
                    for ln in ptext.splitlines()
                    if re.search(
                        r"lulus\s*/\s*has\s+passed|ujian\s+sertifikasi\s+kompetensi\s+petugas\s+proteksi\s+radiasi|radiation\s+protection\s+officer\s+competency\s+certification\s+exam",
                        ln,
                        re.I,
                    )
                ]
                quote = compact(" — ".join(dict.fromkeys(ln for ln in matched_lines if ln)))
                if quote:
                    comp_evidence.append({"page": p["page"], "quote": quote})
                    comp_lines.append(quote)
        if comp_evidence:
            comp_row = add(
                "Status Kelulusan",
                "",
                comp_lines[0],
                comp_evidence,
            )
            comp_row["status"] = "INFO"
            comp_row["score"] = None
            comp_row["note"] = ""

    if owner:
        for row in rows:
            row["detail"].update(
                person_id=owner["detail"]["person_id"], person_name=owner["detail"]["person_name"]
            )
    return rows


def group_sections(sections):
    """Merge all personnel documents into one section; tag collective multi-person files."""
    # 1. Normalize document metadata and detect multi-person collective documents
    doc_people = {}
    personnel_sections = []
    for section in sections:
        if section.get("category") != "personel":
            continue
        personnel_sections.append(section)
        sec_doc_id = section.get("document_id") or section.get("id")
        sec_docs = section.get("source_documents") or []
        filename_by_id = {
            d.get("id"): d.get("filename")
            for d in sec_docs
            if isinstance(d, dict) and d.get("id") and d.get("filename")
        }
        sec_label = section.get("name") or ""
        if sec_label.startswith("Dokumen Personel - "):
            sec_label = sec_label[len("Dokumen Personel - ") :]
        for r in section.get("rows", []):
            doc_id = r.setdefault("document_id", sec_doc_id)
            detail = r.get("detail")
            if isinstance(detail, dict):
                if sec_label and sec_label != "Dokumen Personel":
                    detail.setdefault("source_label", sec_label)
                if doc_id in filename_by_id:
                    detail.setdefault("source_filename", filename_by_id[doc_id])
                p_id = detail.get("person_id")
                p_name = detail.get("person_name")
                if p_id and p_name and doc_id:
                    owner_key = (doc_id, detail.get("source_label") or sec_label or "")
                    doc_people.setdefault(owner_key, set()).add((p_id, p_name))

    if not personnel_sections:
        return list(sections)

    merged_rows = []
    merged_docs_map = {}
    for section in personnel_sections:
        sec_doc_id = section.get("document_id") or section.get("id")
        cur_sec_label = section.get("name") or ""
        if cur_sec_label.startswith("Dokumen Personel - "):
            cur_sec_label = cur_sec_label[len("Dokumen Personel - ") :]
        sec_docs = section.get("source_documents") or ([{"id": sec_doc_id}] if sec_doc_id else [])
        for sdoc in sec_docs:
            if not isinstance(sdoc, dict) or not sdoc.get("id"):
                continue
            sid = sdoc["id"]
            if sid not in merged_docs_map:
                merged_docs_map[sid] = dict(sdoc)
            elif sdoc.get("filename") and not merged_docs_map[sid].get("filename"):
                merged_docs_map[sid]["filename"] = sdoc["filename"]

        for r in section.get("rows", []):
            doc_id = r.get("document_id")
            if doc_id and doc_id not in merged_docs_map:
                detail = r.get("detail") or {}
                entry = {"id": doc_id}
                if detail.get("source_filename"):
                    entry["filename"] = detail["source_filename"]
                merged_docs_map[doc_id] = entry
            detail = r.get("detail")
            owner_key = (
                (doc_id, detail.get("source_label") or cur_sec_label or "")
                if isinstance(detail, dict) and doc_id
                else None
            )
            if isinstance(detail, dict) and owner_key and len(doc_people.get(owner_key, set())) > 1:
                cur_pid = detail.get("person_id")
                co = sorted({name for pid, name in doc_people[owner_key] if pid != cur_pid})
                if co:
                    detail["shared_document"] = True
                    detail["co_owners"] = co
            merged_rows.append(r)

    first = personnel_sections[0]
    merged_source_docs = list(merged_docs_map.values())
    doc_count = len(personnel_sections)
    merged_section = {
        "id": first.get("id"),
        "category": "personel",
        "name": f"Dokumen Personel · {doc_count} Dokumen",
        "document_id": first.get("document_id") or first.get("id"),
        "source_documents": merged_source_docs,
        "rows": merged_rows,
        "info": "Hasil evaluasi seluruh dokumen personel per berkas",
    }

    result = []
    inserted = False
    for section in sections:
        if section.get("category") != "personel":
            result.append(section)
        elif not inserted:
            result.append(merged_section)
            inserted = True
    return result
