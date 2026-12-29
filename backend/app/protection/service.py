"""Program Proteksi evaluation. Form comparisons and display-only content stay separate."""

from functools import partial
import re
import uuid
from .identity import person_similarity, person_key
from .. import storage
from ..analysis.constants import FIELDS
from .reader import read_document, rescue_kop_address
from .extraction import extract_records, metadata, norm, _serial_core
from .evidence import information
from .matching import compare, threshold_label_for_kind, choose, date_key


_LEGAL_ENTITY_PREFIX_RE = re.compile(
    r"^\s*(?:pt|cv|ud|yayasan|perkumpulan|koperasi)\.?\s+\S",
    re.I,
)
_HEALTHCARE_FACILITY_RE = re.compile(
    r"\b(?:rsud|rsu|rsj|rsia|rumkit|rumah\s+sakit|rs\.?|klinik|puskesmas)\b",
    re.I,
)


def _has_institution_conflict(
    expected, best, found, expected_address="", expected_legal_entity=""
):
    """Ignore shortened aliases/abbreviations of the same institution when best already matches."""
    if not found or len({norm(x["institution"]) for x in found}) <= 1:
        return False
    if not expected or not best or compare(expected, best["institution"], "institution")[0] != "MATCH":
        return True
    from .matching import _INSTITUTION_GENERIC_TOKENS, _expand_institution_abbr

    def core_tokens(val):
        text = str(val or "")
        # Separate OCR-glued facility prefixes (e.g. 'RSUSyifa Medika' -> 'RSU Syifa Medika').
        text = re.sub(r"(?i)^((?:rsud|rsu|rsia|rsj|rumkit|klinik))(?=[a-z])", r"\1 ", text.strip())
        text = _expand_institution_abbr(text).lower()
        return [w for w in re.findall(r"[a-z0-9]+", text) if w and w not in _INSTITUTION_GENERIC_TOKENS]

    def _strip_ocr_header_tail(val):
        t = str(val or "")
        t = re.split(
            r"(?i)\s+(?:tangg?al|tgl\.?|revisi|rev\.?|halaman|hal\.?|nomor|no\.?\s*dok|jl\.?|jln\.?|ji\.?|jalan\b|jllingkar|jilingkar)",
            t,
            maxsplit=1,
        )[0]
        # Also split glued 'Jl'/'JI' + CamelCase street name (e.g. 'JlLingkarWalangsiKapar').
        t = re.split(r"\s+(?:Jl|JI)[A-Z][a-z]", t, maxsplit=1)[0]
        return t.strip()

    best_words = core_tokens(best["institution"])
    best_core = set(best_words)
    best_is_facility = bool(_HEALTHCARE_FACILITY_RE.search(best["institution"]))
    legal_words = core_tokens(expected_legal_entity) if expected_legal_entity else []
    legal_joined = "".join(legal_words)
    if legal_joined == "".join(best_words):
        legal_joined = ""
    for item in found:
        cand = item["institution"]
        cand_words = core_tokens(cand)
        cand_core = set(cand_words)
        if best_core and not cand_core:
            continue
        if best_core and cand_core and cand_core <= best_core:
            continue
        # Ignore OCR header/address spill-over attached to the matching institution name.
        if item.get("method") == "ocr" and best_core:
            stripped_core = set(core_tokens(_strip_ocr_header_tail(cand)))
            if stripped_core and stripped_core <= best_core:
                continue
        extra = cand_core - best_core
        address_words = set(re.findall(r"[a-z0-9]+", expected_address.lower()))
        explicit_branch = re.search(r"\b(?:cabang|unit|outlet|site)\b", cand, re.I)
        if best_core and best_core < cand_core and extra <= address_words and not explicit_branch:
            continue
        labeled = re.search(r"\b(?:nama\s+)?(?:instansi|fasilitas|perusahaan)\s*:", item.get("quote", ""), re.I)
        same_page_support = any(
            other is not item and other.get("page") == item.get("page")
            and core_tokens(other["institution"]) == best_words
            for other in found
        )
        # Ignore an unlabeled owning legal entity (e.g. 'PT ...' / 'Yayasan ...')
        # appearing alongside a matching healthcare facility on the same page.
        if (
            not labeled
            and not explicit_branch
            and same_page_support
            and best_is_facility
            and _LEGAL_ENTITY_PREFIX_RE.match(cand)
        ):
            cand_joined = "".join(cand_words)
            if legal_joined and (
                cand_joined == legal_joined
                or compare(expected_legal_entity, cand, "institution")[0] == "MATCH"
            ):
                continue
            if not legal_joined and best_core and (cand_core & best_core):
                continue
        prefixes = {"".join(best_words[:i]) for i in range(1, len(best_words) + 1)}
        if (
            item.get("method") == "ocr" and not labeled and same_page_support
            and len(cand_core) >= 2 and "".join(cand_words) in prefixes
        ):
            continue
        # Ignore unlabeled short OCR logo/stamp fragments (e.g. 'PT. REI') on a page that already carries the full institution name.
        if (
            item.get("method") == "ocr" and not labeled and same_page_support
            and len(cand_core) == 1 and len(next(iter(cand_core))) <= 3
            and not explicit_branch
        ):
            continue
        return True
    return False


_REVISION_MARKER_RE = re.compile(
    r"\b(?:no\.?\s*)?revisi(?:\s*/\s*edisi)?\s*[:=]?\s*(?:(?:rev\.?|ke[\s\-]*)\s*)?0*([1-9]\d*)\b"
    r"|\brev\.?\s*[:=]?\s*0*([1-9]\d*)\b",
    re.I,
)


def _extract_revision_label(pages) -> str:
    """Return a clean human-readable revision label (e.g. 'Revisi Ke-1') from document headers."""
    for page in (pages or [])[:10]:
        text = page.get("text") or ""
        head = "\n".join(text.splitlines()[:18])
        m = _REVISION_MARKER_RE.search(head)
        if m:
            num = m.group(1) or m.group(2)
            matched = m.group(0)
            if re.search(r"\bke[\s\-]*0*" + re.escape(num) + r"\b", matched, re.I):
                return f"Revisi Ke-{num}"
            if re.match(r"rev\b", matched.strip(), re.I):
                return f"Rev. {num}"
            return f"Revisi {num}"
    return ""


def _has_revision_marker(pages):
    """Return True when the document header carries a non-zero revision number."""
    return bool(_extract_revision_label(pages))


def _number_matches_form(meta, expected_number):
    """Return True when at least one extracted document number matches the form."""
    if not expected_number:
        return False
    return any(
        compare(expected_number, item.get("value", ""), "number")[0] == "MATCH"
        for item in (meta or {}).get("number") or []
    )


def _prune_truncated_doc_numbers(values, expected_number=""):
    """Drop OCR-truncated prefix fragments when the full matching document number is present."""
    if not values or len(values) <= 1:
        return values
    full_items = [
        v for v in values
        if expected_number and compare(expected_number, v.get("value", ""), "number")[0] == "MATCH"
    ]
    if not full_items:
        return values
    full_norms = [str(v.get("value") or "").strip().casefold() for v in full_items]
    kept = []
    for item in values:
        raw = str(item.get("value") or "").strip().casefold()
        is_prefix = any(
            full != raw
            and len(full) > len(raw)
            and full.startswith(raw)
            and full[len(raw)] in "/-. "
            for full in full_norms
        )
        if not is_prefix:
            kept.append(item)
    return kept or values


def make_row(
    document_id,
    field,
    expected,
    observed,
    evidence,
    note="",
    *,
    group="Data acuan",
    required=False,
    images=False,
    kind="text",
    conflict=False,
    reference_date_kind="",
    number_matched=False,
    has_revision=False,
    revision_label="",
):
    compare_kind = "tube_model" if (kind == "model" and "tabung" in str(field or "").lower()) else kind
    status, score, reason = compare(expected, observed, compare_kind)
    if expected and conflict:
        status, reason = (
            "REVIEW",
            "Beberapa nilai berbeda ditemukan untuk data yang sama; perlu pemeriksaan.",
        )
    threshold_label = threshold_label_for_kind(kind) if status != "INFO" else None
    detail = {
        "type": "protection",
        "group": group,
        "required": required,
        "images": images,
        "heading": field,
        "evidence": evidence,
        "pages": list(dict.fromkeys(e["page"] for e in evidence)),
    }
    if threshold_label:
        detail["threshold"] = threshold_label
    if kind == "date" and expected:
        detail["reference_date_kind"] = reference_date_kind or "document"
        if revision_label:
            detail["revision_label"] = revision_label
        uncertain_kind = reference_date_kind and (
            not evidence or any(e.get("date_kind") != reference_date_kind for e in evidence)
        )
        foreign_source = evidence and all(e.get("attachment_page") for e in evidence)
        header_doc_match = (
            not foreign_source
            and not conflict
            and status == "MATCH"
            and number_matched
            and evidence
            and all(
                e.get("date_kind") == "document" and not e.get("embedded_attachment")
                for e in evidence
            )
        )
        if foreign_source:
            status = "REVIEW"
            reason = "Tanggal berasal dari lampiran; tanggal dokumen utama belum terverifikasi."
        elif header_doc_match:
            reason = "Terbaca dari kop header dokumen yang nomor dokumennya sesuai."
        elif status == "MISMATCH" and (has_revision or revision_label) and not foreign_source:
            status = "REVIEW"
            if revision_label:
                reason = (
                    f"Kop header menunjukkan {revision_label} ({observed}), sedangkan formulir "
                    f"mencantumkan {expected}. Pastikan apakah formulir mengacu pada tanggal awal "
                    "atau tanggal revisi."
                )
            else:
                reason = (
                    "Dokumen merupakan revisi; tanggal di kop header berbeda dengan tanggal pada formulir. "
                    "Periksa apakah formulir mengacu pada tanggal awal atau tanggal revisi."
                )
        elif uncertain_kind:
            status = "REVIEW"
            reason = "Jenis tanggal pada bukti belum sesuai acuan formulir; periksa label dan halaman sumber."
    return {
        "id": uuid.uuid4().hex,
        "field": field,
        "expected": str(expected or "—"),
        "observed": str(observed or "Belum terbaca"),
        "status": status,
        "score": score,
        "document_id": document_id,
        "page": evidence[0]["page"] if evidence else None,
        "quote": evidence[0].get("quote", "") if evidence else "",
        "note": " ".join(filter(None, [note, reason])),
        "detail": detail,
    }


def evaluate(doc, application, reference):
    path = storage.file_path(doc)
    pages, warnings = read_document(path)
    reading_incomplete = bool(warnings)
    records, extraction_warnings = extract_records(path, pages, application)
    warnings.extend(extraction_warnings)
    expected_addr = (application.get("general") or {}).get("alamat_proyek")
    records.setdefault("identity", []).extend(
        rescue_kop_address(path, pages, records.get("identity", []), expected_addr)
    )
    from .semantic import protection_fallback

    semantic, semantic_warnings = protection_fallback(pages)
    warnings.extend(semantic_warnings)
    rows = build_rows(doc["id"], application, pages, records, semantic=semantic)
    if reading_incomplete:
        mark_unread_information(rows)
    if warnings:
        doc["_uncacheable"] = True
    return rows


def mark_unread_information(rows):
    """Unreadable pages cannot establish that supporting information is absent."""
    for item in rows:
        if item["status"] == "INFO" and not item["detail"]["pages"]:
            item["detail"].update(
                review_required=True,
                review_reason="Sebagian halaman belum terbaca; periksa informasi ini pada dokumen sumber.",
            )


def build_rows(document_id, application, pages, records, *, semantic=None):
    row = partial(make_row, document_id)
    rows = []
    general = application.get("general") or {}
    administration = (application.get("administration") or {}).get("proteksi") or {}
    meta = metadata(
        pages,
        expected_number=administration.get("number") or "",
        expected_date=administration.get("date") or "",
        expected_date_kind=administration.get("date_kind") or "",
    )
    num_matched = _number_matches_form(meta, administration.get("number") or "")
    rev_label = _extract_revision_label(pages)
    has_rev = bool(rev_label)
    for key, title in (("number", "Nomor Dokumen"), ("date", "Tanggal Dokumen")):
        values = (
            _prune_truncated_doc_numbers(meta[key], administration.get("number") or "")
            if key == "number"
            else meta[key]
        )
        unique = {}
        for value in values:
            identity = date_key(value["value"]) if key == "date" else norm(value["value"])
            unique.setdefault(identity or value["value"], value["value"])
        observed = " / ".join(unique.values())
        rows.append(
            row(
                title,
                administration.get(key),
                observed,
                values,
                kind=key,
                conflict=len(unique) > 1,
                reference_date_kind=administration.get("date_kind") or "",
                number_matched=num_matched if key == "date" else False,
                has_revision=has_rev if key == "date" else False,
                revision_label=rev_label if key == "date" else "",
            )
        )
        if (
            key == "date"
            and values
            and all("dibuat" in x["quote"].lower() for x in values)
            and administration.get(key)
        ):
            rows[-1]["note"] += (
                " Label sumber: tanggal dibuat; kecocokan nilai tanggal tidak memverifikasi pengesahan."
            )
    identity = list(records.get("identity", []))
    identity.extend(
        {"project_address": r["location"], "page": r["page"], "quote": r["quote"]}
        for r in records.get("equipment", [])
        if r.get("location")
    )
    for field, key, expected, kind in (
        (
            "Nama Instansi",
            "institution",
            general.get("nama_fasilitas") or general.get("instansi") or general.get("instansi_asli"),
            "institution",
        ),
        (
            "Alamat",
            "project_address",
            general.get("alamat_proyek"),
            "address",
        ),
    ):
        found = [x for x in identity if x.get(key)]
        best = choose(found, key, expected)
        if best:
            found = [best] + [x for x in found if x is not best]
        rows.append(
            row(
                field,
                expected,
                best.get(key) if best else "",
                found,
                "Acuan identitas lokasi adalah Alamat Proyek pada formulir."
                if kind == "address"
                else "",
                kind=kind,
                conflict=kind == "institution" and _has_institution_conflict(
                    expected,
                    best,
                    found,
                    general.get("alamat_proyek") or "",
                    general.get("instansi_asli") or "",
                ),
            )
        )
        # The displayed value and primary source must refer to the same candidate.
        if best:
            rows[-1]["page"], rows[-1]["quote"] = best["page"], best["quote"]
    people = records.get("personnel", [])
    for person_index, person in enumerate(application.get("personnel") or [], 1):
        name = person.get("nama") or ""
        best = choose(people, "name", name)
        if best and person_similarity(name, best["name"]) < 0.72:
            best = None
        found = [
            p for p in people if best and person_key(p.get("name")) == person_key(best["name"])
        ]
        if best and found:
            found = [best] + [p for p in found if p is not best]
        for field, key, expected, kind in (
            ("Nama", "name", name, "person_name"),
            ("Profesi / Keahlian", "role", person.get("keahlian_klasifikasi"), "role"),
        ):
            field_sources = [p for p in found if p.get(key)]
            if key == "role" and expected and len(field_sources) > 1:
                field_sources.sort(
                    key=lambda p: (
                        compare(expected, p["role"], "role")[0] != "MATCH",
                        -(compare(expected, p["role"], "role")[1] or 0),
                    )
                )
            observed = field_sources[0][key] if field_sources else ""
            if key == "role" and expected and observed and compare(expected, observed, "role")[0] == "MATCH":
                conflict = False
            elif key == "name" and expected and observed and compare(expected, observed, "person_name")[0] == "MATCH":
                conflict = False
            else:
                conflict = len({norm(p.get(key)) for p in found if p.get(key)}) > 1
            rows.append(
                row(
                    f"Petugas {name}: {field}",
                    expected,
                    observed,
                    field_sources,
                    group="Petugas",
                    kind=kind,
                    conflict=conflict,
                )
            )
            rows[-1]["detail"].update(
                person_id=str(person_index), person_name=name, field_label=field
            )
            if key == "role" and expected and best and person_key(name) != person_key(best["name"]):
                rows[-1]["note"] += (
                    " Nama pada sumber berbeda; kecocokan profesi tidak mengonfirmasi identitas orang."
                )
    equipment = records.get("equipment", [])
    for i, tool in enumerate(application.get("equipment") or [], 1):
        serial = norm(tool.get("nomor_seri_unit"))
        found = [x for x in equipment if serial and norm(x.get("nomor_seri_unit")) == serial]
        if not found:
            found = [
                x
                for x in equipment
                if tool.get("nomor_seri_tabung")
                and norm(x.get("nomor_seri_tabung")) == norm(tool["nomor_seri_tabung"])
            ]
        if not found:
            unit_core = _serial_core(tool.get("nomor_seri_unit"))
            tube_core = _serial_core(tool.get("nomor_seri_tabung"))
            if len(unit_core) >= 4:
                found = [x for x in equipment if _serial_core(x.get("nomor_seri_unit")) == unit_core]
            if not found and len(tube_core) >= 4:
                found = [x for x in equipment if _serial_core(x.get("nomor_seri_tabung")) == tube_core]
        # With multiple unidentified rows, never combine arbitrary field matches.
        if not found and len(equipment) == 1 and len(application.get("equipment", [])) == 1:
            found = equipment[:1]
        # Prefer main program-body records (e.g. BAB III) over external attachment pages (LHU/kalibrasi).
        found.sort(key=lambda item: (bool(item.get("attachment_page")), item.get("page") or 999))
        for key, label in FIELDS.items():
            field_sources = [item for item in found if item.get(key)]
            primary_sources = [item for item in field_sources if not item.get("attachment_page")]
            active_sources = primary_sources or field_sources
            rows.append(
                row(
                    f"Alat {i}: {label}",
                    tool.get(key),
                    active_sources[0][key] if active_sources else "",
                    active_sources,
                    group="Pesawat Sinar-X",
                    kind=(
                        "serial"
                        if "seri" in key
                        else "brand"
                        if "merk" in key
                        else "model"
                        if "tipe" in key
                        else "text"
                    ),
                    conflict=len({norm(x.get(key)) for x in active_sources if x.get(key)}) > 1,
                )
            )
    rows.extend(information(pages, row, semantic=semantic))
    priority = {"Nama Instansi": 0, "Alamat": 1, "Nomor Dokumen": 2, "Tanggal Dokumen": 3}
    return sorted(rows, key=lambda item: priority.get(item["field"], 4))
