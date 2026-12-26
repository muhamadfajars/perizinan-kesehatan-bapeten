from __future__ import annotations

import re


from .. import storage


from .rows import _row, _text


def _evidence_span(raw, target, kind="name"):
    """Return an observed text span, NEVER a form-derived value.

    Conservative longest contiguous word-window search handles OCR line breaks
    and punctuation without hiding disagreement in serial numbers or names.
    """
    from difflib import SequenceMatcher

    clean = lambda v: re.sub(r"\s+", " ", str(v or "")).strip()
    text = clean(raw)
    expected = clean(target)
    if not expected or not text:
        return ""
    literal = re.search(re.escape(expected), text, re.I)
    if literal:
        return text[literal.start() : literal.end()]
    words = re.findall(r"[a-z0-9]+", expected.casefold())
    stop = {
        "dr",
        "sp",
        "rad",
        "rumah",
        "sakit",
        "jl",
        "jalan",
        "rt",
        "rw",
        "kel",
        "kec",
        "kab",
        "provinsi",
        "dokter",
    }
    keys = [w for w in words if len(w) >= 3 and w not in stop]
    if not keys:
        return ""
    options = []
    for original in str(raw).splitlines():
        line = clean(original)
        if not line or len(line) > 240:
            continue
        tokens = re.findall(r"[a-z0-9]+", line.casefold())
        if not tokens:
            continue
        overlap = sum(
            any(SequenceMatcher(None, k, w).ratio() >= 0.87 for w in tokens) for k in keys
        ) / len(keys)
        if overlap >= (0.74 if kind == "name" else 0.65):
            options.append((overlap, -len(line), line))
    if not options:
        return ""
    return max(options)[2]


def _role_evidence(raw, expected):
    """Professional title evidence must be present in source, not only candidate metadata."""
    text = str(raw or "")
    expected = _text(expected).casefold()
    patterns = []
    if any(x in expected for x in ("sp.rad", "radiologi", "dokter spesialis")):
        patterns = [
            r"(?i)\bdokter\s+spesialis\s+radiologi\b",
            r"(?i)\bsp\s*\.?\s*rad\b",
        ]
    elif "radiograf" in expected:
        patterns = [r"(?i)\bradiografer(?:\s+level\s*\d+)?\b", r"(?i)\bradiografi\b"]
    elif "proteksi radiasi" in expected or "ppr" in expected:
        patterns = [
            r"(?i)\bpetugas\s+proteksi\s+radiasi\b",
            r"(?i)\bppr\s+medik(?:\s+tk\.?\s*\d+)?",
        ]
    else:
        return _evidence_span(text, expected, "role")
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            return m.group(0)
    return ""


def _expiry_expected(person, parsed_expiry):
    if isinstance(person, dict):
        for key in (
            "masa_berlaku_sip",
            "masa_berlaku_sib",
            "masa_berlaku",
            "tanggal_berlaku",
            "expiry_date",
        ):
            if person.get(key):
                return _text(person[key])
    return "Masa berlaku izin"


def _personnel_threshold_for_field(label: str, status: str) -> str | None:
    if str(status or "").upper() == "INFO":
        return None
    from ..protection.matching import threshold_label_for_kind

    low = _text(label).lower()
    if any(k in low for k in ("masa berlaku", "periode", "kelulusan", "jenis dokumen")):
        return None
    if any(k in low for k in ("alamat", "lokasi", "tempat praktik")):
        return threshold_label_for_kind("address")
    if any(k in low for k in ("nama instansi", "nama fasilitas", "instansi", "fasilitas")):
        return threshold_label_for_kind("institution")
    if any(k in low for k in ("nomor", "no.", "no ", "seri", "sertifikat", "sib", "str", "sip", "registrasi")):
        return threshold_label_for_kind("number")
    if any(k in low for k in ("tanggal", "tgl")):
        return threshold_label_for_kind("date")
    if any(k in low for k in ("nama", "petugas", "profesi", "kualifikasi", "keahlian", "jabatan", "peran")):
        return threshold_label_for_kind("person_name")
    return None


def _format_personnel_rows(parsed, validation, app, doc):
    """Build personnel result rows from field comparisons."""
    from ..personnel_results import _unified_personnel_table

    dtype = _text(validation.get("document_type") or parsed.get("document_type")).upper()
    if dtype in ("SIB", "SPRINT"):
        original = _unified_personnel_table(validation, dtype, parsed.get("text") or "")
        rows = []
        for x in original:
            score = x.get("Skor")
            try:
                score = (
                    float(str(score).strip().rstrip("%")) if score not in ("-", "—", None) else None
                )
            except (ValueError, TypeError):
                score = None
            label = x["Field"]
            if label == "Pengesahan":
                continue
            status_val = x.get("Status")
            th = _personnel_threshold_for_field(label, status_val)
            row = _row(
                label,
                x.get("Formulir"),
                x.get("Dokumen"),
                status_val,
                score,
                document_id=doc["id"],
                detail={"threshold": th} if th else None,
            )
            rows.append(row)
        return rows
    if isinstance(validation.get("fields"), list):
        rows = []
        for x in validation["fields"]:
            label = x.get("field")
            status_val = x.get("status", "REVIEW")
            th = _personnel_threshold_for_field(label, status_val)
            rows.append(
                _row(
                    label,
                    x.get("expected"),
                    x.get("observed"),
                    status_val,
                    x.get("score"),
                    document_id=doc["id"],
                    detail={"threshold": th} if th else None,
                )
            )
        return rows
    return [
        _row(
            "Jenis Dokumen",
            dtype,
            "",
            "REVIEW",
            document_id=doc["id"],
            note=validation.get("reason") or "Jenis tidak dikenali",
        )
    ]


_SUBTYPE_CANONICAL = {
    "Sertifikat Kompetensi": "Sertifikat Kompetensi PPR",
    "Evaluasi Dosis": "Evaluasi Dosis / Zero Check",
    "Surat Perintah": "Surat Penugasan / Keterangan Kerja",
    "Surat Keterangan Kerja": "Surat Penugasan / Keterangan Kerja",
    "Surat Penunjukan Tugas": "Surat Penugasan / Keterangan Kerja",
}


def _page_text_for_classification(page_data: dict) -> str:
    parts = []
    native = _text(page_data.get("native_text"))
    if native:
        parts.append(native)
    ocr_lines = [
        _text(line.get("text")) if isinstance(line, dict) else _text(line)
        for line in (page_data.get("ocr") or [])
    ]
    ocr_joined = "\n".join(line for line in ocr_lines if line)
    if ocr_joined:
        parts.append(ocr_joined)
    return "\n".join(parts)


def _scope_personnel_pages(pages: list[dict], target_subtype: str) -> list[dict]:
    """Filter bundled multi-subtype personnel pages to pages matching `target_subtype`."""
    from ..classifier import classify_by_content

    target = _SUBTYPE_CANONICAL.get(target_subtype, target_subtype)
    tagged: list[tuple[str | None, dict]] = []
    observed_subtypes: set[str] = set()
    for page_data in pages:
        ptxt = _page_text_for_classification(page_data)
        cat, sub, _ = classify_by_content(ptxt)
        cur: str | None = None
        if cat == "personel" and sub:
            cur = _SUBTYPE_CANONICAL.get(sub, sub)
        elif re.search(
            r"(?i)\b(?:surat\s+tanda\s+registrasi|konsil\s+(?:tenaga\s+)?kesehatan\s+indonesia|registration\s+certificate)\b",
            ptxt,
        ):
            cur = "STR (Surat Tanda Registrasi)"
        elif re.search(
            r"(?i)\b(?:surat\s+izin\s+(?:praktik|kerja)|izin\s+praktik|tempat\s+praktik|\bsipr\b|\bsikr\b)\b",
            ptxt,
        ):
            cur = "SIP / SIPR / SIKR"
        if cur:
            observed_subtypes.add(cur)
        tagged.append((cur, page_data))
    if len(observed_subtypes) >= 2:
        # Propagate last known subtype for continuation pages of the same document.
        propagated: list[tuple[str | None, dict]] = []
        last_sub: str | None = None
        for sub, page_data in tagged:
            if sub:
                last_sub = sub
            propagated.append((last_sub, page_data))
        scoped = [page_data for sub, page_data in propagated if sub == target]
        return scoped or pages
    if len(observed_subtypes) == 1 and target not in observed_subtypes and len(pages) >= 2:
        other = next(iter(observed_subtypes))
        unclaimed = [page_data for sub, page_data in tagged if sub != other]
        if unclaimed:
            return unclaimed
    return pages


def _is_ocr_page(p: dict) -> bool:
    if not isinstance(p, dict):
        return False
    if isinstance(p.get("pages"), list):
        return any(_is_ocr_page(sub) for sub in p["pages"])
    if p.get("method") == "OCR" or p.get("source") == "ocr":
        return True
    if p.get("ocr") and not str(p.get("native_text") or "").strip():
        return True
    return len((p.get("text") or p.get("native_text") or "").strip()) < 80


def _rapidocr_rescue_personnel_pages(path: str, pages: list[dict]) -> list[dict]:
    """Re-read OCR/low-text PDF pages with local CPU RapidOCR when initial parse is incomplete."""
    if not path.lower().endswith(".pdf"):
        return []
    import copy
    import fitz
    from ..ocr_fallback import run_rapidocr_png

    updated = copy.deepcopy(pages)
    target_pages: list[dict] = []
    for entry in updated:
        if isinstance(entry, dict) and isinstance(entry.get("pages"), list):
            for sub in entry["pages"]:
                if _is_ocr_page(sub):
                    target_pages.append(sub)
        elif _is_ocr_page(entry):
            target_pages.append(entry)
    if not target_pages:
        return []

    changed = False
    try:
        with fitz.open(path) as doc:
            for item in target_pages[:6]:
                pno = int(item.get("page") or 0)
                if pno < 1 or pno > len(doc):
                    continue
                png = doc[pno - 1].get_pixmap(dpi=200, alpha=False).tobytes("png")
                txt = (run_rapidocr_png(png) or "").strip()
                if txt:
                    item["text"] = txt
                    item["native_text"] = txt
                    item["lines"] = txt.splitlines()
                    item["ocr"] = []
                    item["method"] = "RAPIDOCR"
                    changed = True
    except Exception:
        return []
    return updated if changed else []


def _needs_personnel_ocr_rescue(
    rows: list[dict], pages: list[dict], app: dict | None = None, doc_kind: str = ""
) -> bool:
    if not any(_is_ocr_page(p) for p in pages):
        return False
    for r in rows:
        if r.get("field") == "Nama" and r.get("status") != "MATCH":
            return True
        if r.get("field") == "Profesi / Keahlian" and r.get("status") in ("REVIEW", "MISMATCH"):
            return True
        if r.get("field") in ("Masa Berlaku", "Alamat Praktik") and r.get("status") == "REVIEW":
            return True
    if doc_kind in ("ASSIGNMENT", "DOSE") and isinstance(app, dict):
        from ..protection.identity import person_key

        form_keys = {
            person_key(p.get("nama") or p.get("name"))
            for p in (app.get("personnel") or [])
            if isinstance(p, dict) and person_key(p.get("nama") or p.get("name"))
        }
        matched_keys = {
            (r.get("detail") or {}).get("person_id")
            for r in rows
            if r.get("field") == "Nama"
            and r.get("status") == "MATCH"
            and (r.get("detail") or {}).get("person_id")
        }
        if len(matched_keys) >= 2 and len(matched_keys) < len(form_keys):
            return True
    return False


def _prefer_rapidocr_first(pages: list[dict], doc_kind: str) -> bool:
    if not any(_is_ocr_page(p) for p in pages):
        return False
    return doc_kind == "DOSE" or (doc_kind == "ASSIGNMENT" and len(pages) >= 2)


def _score_res(res_list: list[dict]) -> tuple[int, int, int]:
    matches_n = sum(1 for r in res_list if r.get("status") == "MATCH")
    missing_n = sum(
        1 for r in res_list if str(r.get("observed") or "").startswith("Belum ditemukan")
    )
    reviews_n = sum(1 for r in res_list if r.get("status") == "REVIEW")
    return (matches_n, -missing_n, -reviews_n)


def _personnel(doc, app, ref):
    """Extract and validate personnel documents by subtype."""
    from src.extraction.personnel_document import (
        ocr_personnel_documents,
        parse_personnel_documents,
    )
    from src.matching.personnel_document_matcher import validate_personnel_documents

    file_path = str(storage.file_path(doc))
    pages = ocr_personnel_documents(
        [
            {
                "path": file_path,
                "name": doc["filename"],
                "source_id": doc["id"],
            }
        ]
    )
    if not doc.get("_virtual_extra") and "_observed_pages" not in doc:
        doc["_observed_pages"] = [
            (
                p.get("page") if isinstance(p.get("page"), int) and p.get("page") > 0 else idx + 1,
                _page_text_for_classification(p),
            )
            for idx, p in enumerate(pages)
            if isinstance(p, dict)
        ]
    subtype = _text(doc.get("subtype"))
    if not subtype:
        from ..classifier import classify_document

        inferred = classify_document(doc.get("filename") or "")
        if inferred.get("category") == "personel" and inferred.get("subtype"):
            subtype = _text(inferred.get("subtype"))
            doc["subtype"] = subtype
    is_multi_personnel = bool(doc.get("_virtual_extra")) or any(
        isinstance(e, dict) and e.get("category") == "personel"
        for e in (doc.get("extra_categories") or [])
    )
    if is_multi_personnel and subtype and len(pages) > 1:
        pages = _scope_personnel_pages(pages, subtype)

    if subtype == "STR (Surat Tanda Registrasi)":
        from .personnel_special import analyze_str_document

        return analyze_str_document(doc, app, pages, file_path)
    if subtype == "Sertifikat Pelatihan PPR":
        from .personnel_special import analyze_ppr_training_document

        return analyze_ppr_training_document(doc, app, pages, file_path)

    kinds = {
        "Surat Izin Bekerja (SIB)": "SIB",
        "SIP / SIPR / SIKR": "SIP",
        "Surat Penugasan / Keterangan Kerja": "ASSIGNMENT",
        "Surat Perintah": "ASSIGNMENT",
        "Sertifikat Kompetensi": "COMPETENCE",
        "Sertifikat Kompetensi PPR": "COMPETENCE",
        "Surat Keterangan Kerja": "ASSIGNMENT",
        "Surat Penunjukan Tugas": "ASSIGNMENT",
        "Evaluasi Dosis": "DOSE",
        "Evaluasi Dosis / Zero Check": "DOSE",
    }

    def _run_pipeline(cur_pages: list[dict]) -> list[dict]:
        parsed = parse_personnel_documents(cur_pages)
        for source in parsed:
            if subtype in kinds:
                source["document_type"] = kinds[subtype]
        matches = validate_personnel_documents(parsed, app)
        out = []
        from ..personnel_policy import conditional_rows
        from ..personnel_semantic import enrich

        for source, match in zip(parsed, matches):
            original = _format_personnel_rows(source, match.get("validation") or {}, app, doc)
            rows = conditional_rows(source, original, app, doc)
            out.extend(enrich(source, rows, app, doc))
        return out

    doc_kind = kinds.get(subtype, "")
    rapid_pages = (
        _rapidocr_rescue_personnel_pages(file_path, pages)
        if _prefer_rapidocr_first(pages, doc_kind)
        else []
    )
    if rapid_pages:
        results = _run_pipeline(rapid_pages)
        if _needs_personnel_ocr_rescue(results, pages, app, doc_kind):
            fallback_results = _run_pipeline(pages)
            if fallback_results and _score_res(fallback_results) > _score_res(results):
                results = fallback_results
    else:
        results = _run_pipeline(pages)
        if _needs_personnel_ocr_rescue(results, pages, app, doc_kind):
            rapid_pages = _rapidocr_rescue_personnel_pages(file_path, pages)
            if rapid_pages:
                rapid_results = _run_pipeline(rapid_pages)
                if rapid_results and _score_res(rapid_results) > _score_res(results):
                    results = rapid_results
    return results or [
        _row(
            "Nama",
            "Nama petugas pada formulir",
            "",
            "REVIEW",
            note="Tidak ada bukti terbaca",
            document_id=doc["id"],
        )
    ]
