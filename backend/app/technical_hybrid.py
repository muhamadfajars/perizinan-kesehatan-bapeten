"""Hybrid deterministic + bounded Qwen evaluator for Dokumen Teknis (`teknis`).

Extracts and compares only the 6 standard X-ray equipment identity fields
(`merk_unit`, `tipe_unit`, `nomor_seri_unit`, `merk_tabung`, `tipe_tabung`,
`nomor_seri_tabung`) from Bab II (Deskripsi / Data Pesawat Sinar-X),
supporting multi-unit documents, tables, spaced-out lettering, and scanned PDFs.
"""

from __future__ import annotations

import re

from . import storage
from .analysis.constants import FIELDS as DISPLAY_FIELDS
from .analysis.rows import _row
from .ocr_fallback import run_rapidocr_png
from .exposure_hybrid import (
    EQUIPMENT_FIELDS,
    _absent,
    _in_detector_only_context,
    _ocr_embedded_images_pdf,
    _quote_grounded,
    _run_tesseract_png,
    _space,
    _value_grounded,
    evaluate_exposure_field,
)
from .protection import llm
from .protection.extraction import norm
from .equipment_hybrid_common import _clean_val

_BAB2_START_RE = re.compile(
    r"(?im)(?:^|\n)\s*(?:BAB\s*(?:II|2)\b|II\.1\.?\s*Data\s+Pesawat|2\.1\.?\s*Data\s+Pesawat|"
    r"DESKRIPSI\s+PESAWAT\s+SINAR[\s-]*X|Data\s+Pesawat\s+Sinar[\s-]*X)"
)
_BAB3_START_RE = re.compile(
    r"(?im)(?:^|\n)\s*(?:BAB\s*(?:III|IV|3|4)\b|III\.1\b|3\.1\b|"
    r"(?:2\.2|II\.2)\.?\s*Denah\b|"
    r"PERHITUNGAN\s+TEBAL\s+DINDING|ANALISIS\s+HASIL\s+PERHITUNGAN|"
    r"HASIL\s+PENGUKURAN\s+(?:PAPARAN|KEBOCORAN)|DATA\s+ALAT\s+UKUR)"
)
_TOC_PAGE_RE = re.compile(r"(?i)\bdaftar\s+isi\b")
_SURVEYMETER_ONLY_RE = re.compile(r"(?i)\b(?:surveymeter|data\s+alat\s+ukur|kebocoran\s+tabung)\b")

_UNIT_HEADER_RE = re.compile(
    r"(?i)^(?:[A-Z]\.\s*Pesawat\b|\d+[.)]\s*(?:Radiografi|Pesawat|Unit|Deskripsi\s+Pesawat)\b|"
    r"Tabel\s*\d+(?:\.\d+)?\s*(?:Deskripsi|Data)\s+Pesawat\b|Data\s+pesawat\b)"
)
_GEN_CONTEXT_RE = re.compile(r"(?i)^(?:data\s+generator|generator\s+sinar[\s-]*x)\b")
_TUBE_CONTEXT_RE = re.compile(r"(?i)^(?:data\s+tabung|tabung\s+sinar[\s-]*x)\b")
_ROOM_OR_END_RE = re.compile(
    r"(?i)^(?:(?:II\.2|2\.2|B|C)\.\s*Ruang(?:an)?\s+Penyinaran|Data\s+ruang(?:an)?\b|"
    r"Tegangan\s+Maksimum|Beda\s+tegangan|Kuat\s+Arus|Arus\s*\(?mA\)?|Arus\s+waktu)"
)

_SPACED_LETTERS_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z])(?:[ \t]+([A-Za-z])){2,}(?![A-Za-z0-9])")
_NO_SERI_SPACED_RE = re.compile(r"(?i)\bN\s+o\s*\.\s*S\s+e\s+r\s+i\b")


def _collapse_spaced_letters(text: str) -> str:
    """Collapse spaced-out lettering such as 'M e r k  t a b u n g' -> 'Merk tabung'."""
    if not text:
        return ""
    out = _NO_SERI_SPACED_RE.sub("No. Seri", text)

    def _join(m: re.Match) -> str:
        raw = m.group(0)
        # Preserve double-space word boundaries inside spaced headings: split on 2+ spaces first.
        words = re.split(r"[ \t]{2,}", raw)
        return " ".join(re.sub(r"[ \t]+", "", w) for w in words if w)

    return _SPACED_LETTERS_RE.sub(_join, out)


def _extract_table_lines(page) -> list[str]:
    """Extract clean 'Label : Value' lines from PyMuPDF tables when available."""
    lines: list[str] = []
    if not hasattr(page, "find_tables"):
        return lines
    try:
        finder = page.find_tables()
        tables = getattr(finder, "tables", None) or []
    except Exception:
        return lines
    for tbl in tables:
        try:
            rows = tbl.extract() or []
        except Exception:
            continue
        for row in rows:
            cells = [_space(str(c or "").replace("\n", " ")) for c in row]
            non_empty = [c for c in cells if c]
            if len(non_empty) == 2:
                k, v = non_empty[0].rstrip(":").strip(), non_empty[1].lstrip(":").strip()
                if k and v:
                    lines.append(f"{k} : {v}")
            elif len(non_empty) >= 3 and non_empty[1] == ":":
                k = non_empty[0].strip()
                v = " ".join(non_empty[2:]).strip()
                if k and v:
                    lines.append(f"{k} : {v}")
    return lines


def read_technical_pages(path: str) -> list[dict]:
    """Read Dokumen Teknis pages (PDF or image) with Bab-II-aware OCR budget."""
    lower = str(path).lower()
    if lower.endswith((".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff")):
        try:
            import io
            from PIL import Image, ImageOps

            with Image.open(path) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
                buf = io.BytesIO()
                im.save(buf, format="PNG")
                txt = _run_tesseract_png(buf.getvalue())
            return [{"page": 1, "text": txt, "table_lines": [], "source": "ocr"}] if txt else []
        except Exception:
            return []

    if not lower.endswith(".pdf"):
        return []

    import fitz
    from .protection.reader import _merge_native_and_ocr

    pages: list[dict] = []
    ocr_budget = 10
    with fitz.open(path) as doc:
        num = len(doc)
        # First pass: collect native text and table lines for all pages (fast).
        raw_pages: list[dict] = []
        for idx in range(num):
            page = doc[idx]
            native = (page.get_text("text", sort=True) or "").strip()
            table_lines = _extract_table_lines(page)
            native_chars = len(re.sub(r"\s+", "", native))
            page_area = page.rect.get_area() or 1.0
            images = [
                x
                for x in page.get_image_info()
                if (x["bbox"][2] - x["bbox"][0]) * (x["bbox"][3] - x["bbox"][1]) > page_area * 0.08
            ]
            large_scan = any(
                (x["bbox"][2] - x["bbox"][0]) * (x["bbox"][3] - x["bbox"][1]) >= page_area * 0.30
                for x in images
            )
            needs_ocr = native_chars < 100 or (large_scan and native_chars < 400)
            raw_pages.append(
                {
                    "idx": idx,
                    "page": idx + 1,
                    "native": native,
                    "table_lines": table_lines,
                    "needs_ocr": needs_ocr,
                }
            )

        # If scanned pages exist, prioritize pages 4..10 (typical Bab II) then 1..3 then rest.
        scan_order = (
            [p["idx"] for p in raw_pages if p["needs_ocr"] and 3 <= p["idx"] <= 9]
            + [p["idx"] for p in raw_pages if p["needs_ocr"] and p["idx"] < 3]
            + [p["idx"] for p in raw_pages if p["needs_ocr"] and p["idx"] > 9]
        )
        ocr_texts: dict[int, str] = {}
        for idx in scan_order:
            if ocr_budget <= 0:
                break
            ocr_budget -= 1
            page = doc[idx]
            try:
                png = page.get_pixmap(dpi=180, alpha=False).tobytes("png")
                ocr_txt = _run_tesseract_png(png)
                if len(re.sub(r"\s+", "", ocr_txt)) < 10 and page.get_images():
                    emb_txt = _ocr_embedded_images_pdf(doc, page)
                    if len(re.sub(r"\s+", "", emb_txt)) > len(re.sub(r"\s+", "", ocr_txt)):
                        ocr_txt = emb_txt
                ocr_texts[idx] = ocr_txt
            except Exception:
                continue

        for rp in raw_pages:
            idx = rp["idx"]
            native = rp["native"]
            ocr_txt = ocr_texts.get(idx, "")
            if ocr_txt:
                merged = _merge_native_and_ocr(native, ocr_txt)
                text = merged or ocr_txt or native
                source = "ocr" if len(re.sub(r"\s+", "", native)) < 100 else "hybrid"
            else:
                text = native
                source = "text"
            pages.append(
                {
                    "page": rp["page"],
                    "text": text,
                    "table_lines": rp["table_lines"],
                    "source": source,
                }
            )
    return pages


def _select_bab2_pages(pages: list[dict]) -> list[dict]:
    """Select Bab II / Data Pesawat Sinar-X pages dynamically, excluding TOC and trailing attachments."""
    if not pages:
        return []

    def _is_toc(p: dict) -> bool:
        txt = _collapse_spaced_letters(p.get("text") or "")
        if _TOC_PAGE_RE.search(txt) and not re.search(
            r"(?i)\b(?:merk|merek)\s+(?:unit|pesawat|tabung)\b", txt
        ):
            return True
        return False

    start_indices: list[int] = []
    for i, p in enumerate(pages):
        if _is_toc(p):
            continue
        txt = _collapse_spaced_letters(p.get("text") or "")
        if _BAB2_START_RE.search(txt):
            start_indices.append(i)

    if start_indices:
        selected_idx: list[int] = []
        seen: set[int] = set()
        for start in start_indices:
            for j in range(start, min(len(pages), start + 6)):
                if j in seen:
                    continue
                txt = _collapse_spaced_letters(pages[j].get("text") or "")
                if j > start and _BAB3_START_RE.search(txt) and not re.search(
                    r"(?i)\b(?:data\s+pesawat|merk\s+(?:unit|pesawat|tabung)|serial\s+number)\b",
                    txt,
                ):
                    break
                if _SURVEYMETER_ONLY_RE.search(txt) and not re.search(
                    r"(?i)\b(?:pesawat\s+sinar[\s-]*x|data\s+pesawat)\b", txt
                ):
                    continue
                seen.add(j)
                selected_idx.append(j)
        if selected_idx:
            return [pages[k] for k in sorted(selected_idx)]

    # Fallback: pages with X-ray equipment specification labels, excluding TOC & surveymeter-only.
    scored: list[tuple[int, int]] = []
    for i, p in enumerate(pages):
        if _is_toc(p):
            continue
        txt = _collapse_spaced_letters(p.get("text") or "")
        if _SURVEYMETER_ONLY_RE.search(txt) and not re.search(
            r"(?i)\b(?:pesawat\s+sinar[\s-]*x|merk\s+unit|merk\s+pesawat)\b", txt
        ):
            continue
        hits = len(
            re.findall(
                r"(?i)\b(?:merk|merek|tipe|type|model|serial\s*number|no\.?\s*seri|tabung|insersi|generator)\b",
                txt,
            )
        )
        if hits >= 2:
            scored.append((hits, i))
    if scored:
        scored.sort(key=lambda x: (-x[0], x[1]))
        top_idx = sorted(i for _, i in scored[:4])
        return [pages[i] for i in top_idx]
    return pages[: min(len(pages), 6)]


def _classify_label(raw_label: str, in_tube_ctx: bool) -> tuple[str | None, bool]:
    """Map a normalized label to one of the 6 equipment fields; returns (field_key, is_secondary)."""
    lbl = re.sub(r"\s+", " ", raw_label.strip().rstrip(":")).casefold()
    if not lbl:
        return None, False

    # Ignore electrical ratings, room fields, year, tube-head/housing SN when Insersi exists.
    if any(
        w in lbl
        for w in (
            "tegangan",
            "arus",
            "ruang",
            "tahun",
            "izin",
            "ijin",
            "dok",
            "tanggal",
            "revisi",
            "halaman",
            "telepon",
            "email",
            "website",
            "alamat",
        )
    ):
        return None, False

    if "wadah" in lbl or "tube head" in lbl or "housing" in lbl:
        if "model" in lbl or "tipe" in lbl or "type" in lbl:
            return "tipe_tabung", True
        if "seri" in lbl or "serial" in lbl or "s/n" in lbl:
            return "nomor_seri_tabung", True
        return None, False

    if "tabung" in lbl or "insersi" in lbl or "insert" in lbl:
        if "merk" in lbl or "merek" in lbl or "pabrikan" in lbl:
            return "merk_tabung", False
        if "tipe" in lbl or "type" in lbl or "model" in lbl:
            return "tipe_tabung", False
        if "seri" in lbl or "serial" in lbl or "s/n" in lbl:
            return "nomor_seri_tabung", False

    if "generator" in lbl or "pesawat" in lbl or "unit" in lbl:
        if "merk" in lbl or "merek" in lbl or "pabrikan" in lbl:
            return "merk_unit", False
        if "tipe" in lbl or "type" in lbl or "model" in lbl:
            return "tipe_unit", False
        if "seri" in lbl or "serial" in lbl or "s/n" in lbl:
            return "nomor_seri_unit", False

    # Generic labels whose meaning depends on whether we're inside the tube block.
    if lbl in {"merk", "merek", "merek/pabrikan", "merk/pabrikan", "pabrikan"}:
        return ("merk_tabung" if in_tube_ctx else "merk_unit"), False
    if lbl in {"tipe", "type", "model", "tipe/model", "model/type", "type/model"}:
        return ("tipe_tabung" if in_tube_ctx else "tipe_unit"), False
    if lbl in {"nomor seri", "no. seri", "no seri", "serial number", "s/n"}:
        return ("nomor_seri_tabung" if in_tube_ctx else "nomor_seri_unit"), False

    # Fallback for partially spaced-out labels (e.g. "T ip e t abung", "M e rk t abung").
    compact_lbl = re.sub(r"[^a-z0-9]", "", lbl)
    if compact_lbl in {"merktabung", "merektabung", "pabrikantabung"}:
        return "merk_tabung", False
    if compact_lbl in {"tipetabung", "typetabung", "modeltabung"}:
        return "tipe_tabung", False
    if compact_lbl in {"noseritabung", "nomorseritabung", "serialnumbertabung", "sntabung"}:
        return "nomor_seri_tabung", False
    if compact_lbl in {"merkunit", "merekunit", "merkpesawatsinarx", "merekpesawatsinarx"}:
        return "merk_unit", False
    if compact_lbl in {"tipeunit", "typeunit", "tipemodelunit", "tipemodelpesawatsinarx"}:
        return "tipe_unit", False
    if compact_lbl in {"noseriunit", "nomorseriunit", "noseripesawatsinarx", "nomorseripesawatsinarx"}:
        return "nomor_seri_unit", False

    return None, False


_KNOWN_INLINE_LABEL_RE = re.compile(
    r"(?i)^("
    r"Merek\s*/?\s*Pabrikan|Merk\s+pesawat\s+sinar[\s-]*X|Tipe\s*/?\s*model\s+pesawat\s+sinar[\s-]*X|"
    r"No\.?\s*Seri\s+pesawat\s+sinar[\s-]*X|Merk\s+Unit|Merek\s+Unit|Type\s+Unit|Tipe\s*/?\s*Model\s*Unit|"
    r"Tipe\s*/?\s*Model|Model\s*/?\s*type|Serial\s+Number\s+Generator|No\.?\s*Seri\s+Generator|"
    r"Serial\s+Number\s+Tube\s+Head(?:\s+Sinar[\s-]*X)?|Serial\s+Number\s+Insersi|"
    r"Model\s+Wadah\s+Tabung|S/N\s+Wadah\s+Tabung|"
    r"Merk\s+Tabung|Merek\s+Tabung|Model\s+Tabung|Tipe\s+Tabung|Nomor\s+Seri\s+Tabung|No\.?\s*Seri\s+Tabung|S/N\s+Tabung|"
    r"Nomor\s+Seri|No\.?\s*Seri|Merk|Merek"
    r")\s*(?:[:=]\s*|\s+(?!(?:pesawat|unit|tabung|generator|sinar|insersi|insert|wadah|tube|housing)\b))(.+)$"
)

_LABEL_NOISE_VALUES = {
    "pesawat",
    "unit",
    "generator",
    "tabung",
    "sinarx",
    "sinar",
    "xray",
    "insersi",
    "insert",
    "housing",
    "wadah",
}

_LABEL_CONT_RE = re.compile(r"(?i)^(?:sinar[\s–-]*x|x[\s–-]*ray|tube(?:\s*head)?|housing|insersi|unit)$")


def _extract_technical_units_deterministic(bab2_pages: list[dict]) -> list[dict]:
    """Extract 1 or more X-ray equipment records from Bab II pages."""
    records: list[dict] = []
    current: dict | None = None
    in_tube_ctx = False
    in_gen_ctx = False
    pending_label: str | None = None
    secondary_fields: set[str] = set()

    def _flush() -> None:
        nonlocal current, in_tube_ctx, in_gen_ctx, pending_label, secondary_fields
        if current and any(current.get(k) for k in EQUIPMENT_FIELDS):
            records.append(current)
        current = None
        in_tube_ctx = False
        in_gen_ctx = False
        pending_label = None
        secondary_fields = set()

    def _ensure_current(page_no: int) -> dict:
        nonlocal current
        if current is None:
            current = {"page": page_no, "quote": "", "meta": {}}
        return current

    def _assign(field_key: str, val: str, page_no: int, quote: str, is_secondary: bool) -> None:
        nonlocal in_tube_ctx
        cleaned = _clean_val(val)
        if _absent(cleaned):
            return
        if re.sub(r"[^a-z0-9]", "", cleaned.casefold()) in _LABEL_NOISE_VALUES:
            return
        # Avoid capturing another label as a value
        if _classify_label(cleaned, in_tube_ctx)[0] is not None:
            return
        rec = _ensure_current(page_no)
        # If we already have a primary value for merk_unit and hit merk_unit again, start a new unit block
        # unless we are inside the Data Generator sub-section of the same equipment table with the same brand.
        if field_key == "merk_unit" and rec.get("merk_unit") and (
            rec.get("tipe_unit") or rec.get("nomor_seri_unit") or rec.get("merk_tabung")
        ):
            same_brand = norm(cleaned) == norm(rec.get("merk_unit") or "")
            if not (in_gen_ctx and same_brand):
                _flush()
                rec = _ensure_current(page_no)
        existing = rec.get(field_key)
        if in_gen_ctx and field_key in ("tipe_unit", "nomor_seri_unit") and existing and norm(existing) != norm(cleaned):
            alt_key = f"alt_{field_key}"
            rec.setdefault(alt_key, cleaned)
            rec["meta"].setdefault(alt_key, {"page": page_no, "quote": _space(quote) or cleaned})
        if not existing or (field_key in secondary_fields and not is_secondary):
            rec[field_key] = cleaned
            rec["meta"][field_key] = {"page": page_no, "quote": _space(quote) or cleaned}
            if is_secondary:
                secondary_fields.add(field_key)
            else:
                secondary_fields.discard(field_key)
        if field_key.endswith("_tabung") or "tabung" in quote.casefold() or "insersi" in quote.casefold():
            in_tube_ctx = True

    for page in bab2_pages:
        page_no = page["page"]
        tlines = list(page.get("table_lines") or [])
        text_lines = (page.get("text") or "").splitlines()
        # If PyMuPDF extracted a structured table with multiple equipment labels on this page,
        # parse unit headers from text_lines + table_lines to avoid duplicating table rows.
        table_label_hits = sum(
            1
            for tl in tlines
            if ":" in tl and _classify_label(tl.split(":", 1)[0], False)[0] is not None
        )
        if table_label_hits >= 3:
            header_lines = [
                ln for ln in text_lines if _UNIT_HEADER_RE.match(_space(_collapse_spaced_letters(ln)))
            ]
            raw_lines = header_lines + tlines
        else:
            raw_lines = text_lines + tlines
        for raw_line in raw_lines:
            line = _space(_collapse_spaced_letters(raw_line))
            if not line:
                continue
            if _UNIT_HEADER_RE.match(line):
                is_sub_data_hdr = bool(re.match(r"(?i)^data\s+pesawat\b", line))
                if current and any(current.get(k) for k in EQUIPMENT_FIELDS):
                    if not (is_sub_data_hdr and not (current.get("merk_unit") or current.get("nomor_seri_unit"))):
                        _flush()
                in_tube_ctx = False
                in_gen_ctx = False
                pending_label = None
                continue
            if _GEN_CONTEXT_RE.match(line):
                in_tube_ctx = False
                in_gen_ctx = True
                pending_label = None
                continue
            if _TUBE_CONTEXT_RE.match(line):
                in_tube_ctx = True
                in_gen_ctx = False
                pending_label = None
                continue
            if _ROOM_OR_END_RE.match(line):
                pending_label = None
                continue

            if line.startswith(":") and pending_label is not None:
                val_after_colon = line.lstrip(":").strip()
                fkey_p, is_sec_p = _classify_label(pending_label, in_tube_ctx)
                if fkey_p is not None and val_after_colon:
                    _assign(fkey_p, val_after_colon, page_no, f"{pending_label} : {val_after_colon}", is_sec_p)
                pending_label = None
                continue

            if pending_label is not None and _LABEL_CONT_RE.match(line):
                pending_label = f"{pending_label} {line}"
                continue

            if ":" in line:
                left, right = line.split(":", 1)
                left_s = left.strip()
                right_s = right.strip()
                fkey, is_sec = _classify_label(left_s, in_tube_ctx)
                if fkey is not None:
                    pending_label = None
                    if right_s:
                        _assign(fkey, right_s, page_no, line, is_sec)
                    else:
                        pending_label = left_s
                    continue

            # Handle label without colon followed by value on same line (e.g., OCR 'Merk Unit Caresrtream')
            m_inline = _KNOWN_INLINE_LABEL_RE.match(line)
            if m_inline:
                lbl_part, val_part = m_inline.group(1), m_inline.group(2)
                fkey, is_sec = _classify_label(lbl_part, in_tube_ctx)
                if fkey is not None:
                    pending_label = None
                    _assign(fkey, val_part, page_no, line, is_sec)
                    continue

            # Handle 2-line table cell (label on line i, value on line i+1)
            fkey_only, _ = _classify_label(line, in_tube_ctx)
            if fkey_only is not None:
                pending_label = line
                continue

            if pending_label is not None:
                fkey_p, is_sec_p = _classify_label(pending_label, in_tube_ctx)
                if fkey_p is not None:
                    _assign(fkey_p, line, page_no, f"{pending_label}: {line}", is_sec_p)
                pending_label = None

    _flush()
    return records


def _extract_technical_llm(
    bab2_pages: list[dict],
    expected_refs: list[dict],
) -> tuple[list[dict], bool]:
    """Run bounded Qwen LLM fallback on Bab II pages when deterministic extraction is incomplete."""
    if not bab2_pages:
        return [], False

    record_schema = {
        "type": "object",
        "properties": {
            "page": {"type": "integer"},
            "quote": {"type": "string"},
            "merk_unit": {"type": "string"},
            "tipe_unit": {"type": "string"},
            "nomor_seri_unit": {"type": "string"},
            "merk_tabung": {"type": "string"},
            "tipe_tabung": {"type": "string"},
            "nomor_seri_tabung": {"type": "string"},
        },
        "required": [
            "page",
            "quote",
            "merk_unit",
            "tipe_unit",
            "nomor_seri_unit",
            "merk_tabung",
            "tipe_tabung",
            "nomor_seri_tabung",
        ],
        "additionalProperties": False,
    }
    schema = {
        "type": "object",
        "properties": {"records": {"type": "array", "items": record_schema}},
        "required": ["records"],
        "additionalProperties": False,
    }
    instructions = (
        "Teks berasal dari BAB II (Deskripsi / Data Pesawat Sinar-X) pada Dokumen Teknis Fasilitas. "
        "Ekstrak semua unit Pesawat Sinar-X yang tercantum (bisa lebih dari 1 unit jika ada). "
        "Salin nilai PERSIS seperti tertulis pada dokumen; isi string kosong \"\" jika tidak tercantum. "
        "Untuk nomor_seri_tabung: prioritaskan 'Serial Number Insersi' atau 'No. Seri Tabung' / 'S/N Tabung', "
        "JANGAN menyalin 'Serial Number Tube Head' / 'S/N Wadah Tabung' bila nomor seri insersi/tabung tercantum. "
        "JANGAN menyalin data surveymeter/alat ukur, kV, mA, atau ukuran ruangan. "
        "quote wajib merupakan kutipan persis dari halaman tersebut."
    )

    grounded: list[dict] = []
    warning = False
    calls = 0
    for page in bab2_pages:
        if calls >= 3:
            break
        raw_text = _collapse_spaced_letters(page.get("text") or "").strip()
        if not raw_text:
            continue
        if len(raw_text) > 12000:
            raw_text = raw_text[:12000]
        calls += 1
        try:
            proposed = llm.request_records(
                "equipment",
                [{"page": page["page"], "text": raw_text}],
                schema=schema,
                instructions=instructions,
            )
        except Exception:
            warning = True
            break

        for rec in proposed:
            if not isinstance(rec, dict):
                continue
            quote = str(rec.get("quote") or "").strip()
            if not _quote_grounded(quote, raw_text):
                warning = True
                continue
            clean_rec: dict = {"page": page["page"], "quote": quote, "meta": {}}
            kept = False
            for k in EQUIPMENT_FIELDS:
                val = _clean_val(rec.get(k))
                if _absent(val):
                    continue
                if not _value_grounded(val, raw_text):
                    continue
                if _in_detector_only_context(val, raw_text):
                    continue
                clean_rec[k] = val
                clean_rec["meta"][k] = {"page": page["page"], "quote": quote}
                kept = True
            if kept:
                grounded.append(clean_rec)
    return grounded, warning


def _pair_records_to_forms(records: list[dict], equipments: list[dict]) -> list[dict | None]:
    """Pair extracted Bab II equipment records to form equipment items without hardcoding."""
    if not equipments:
        return []
    if not records:
        return [None] * len(equipments)
    if len(records) == 1 and len(equipments) == 1:
        return [records[0]]

    paired: list[dict | None] = [None] * len(equipments)
    used_recs: set[int] = set()

    def _score_pair(eq: dict, rec: dict) -> int:
        score = 0
        for sk in ("nomor_seri_unit", "nomor_seri_tabung"):
            ev = _space(eq.get(sk))
            cands = [_space(rec.get(sk))]
            if rec.get(f"alt_{sk}"):
                cands.append(_space(rec.get(f"alt_{sk}")))
            best_sc = 0
            for ov in cands:
                if not _absent(ev) and not _absent(ov):
                    st, _, _ = evaluate_exposure_field(sk, ev, ov)
                    if st == "MATCH":
                        best_sc = max(best_sc, 100)
                    elif st == "REVIEW":
                        best_sc = max(best_sc, 40)
            score += best_sc
        for mk in ("tipe_unit", "tipe_tabung"):
            ev = _space(eq.get(mk))
            cands = [_space(rec.get(mk))]
            if rec.get(f"alt_{mk}"):
                cands.append(_space(rec.get(f"alt_{mk}")))
            best_sc = 0
            for ov in cands:
                if not _absent(ev) and not _absent(ov):
                    st, _, _ = evaluate_exposure_field(mk, ev, ov)
                    if st == "MATCH":
                        best_sc = max(best_sc, 30)
                    elif st == "REVIEW":
                        best_sc = max(best_sc, 10)
            score += best_sc
        for bk in ("merk_unit", "merk_tabung"):
            ev, ov = _space(eq.get(bk)), _space(rec.get(bk))
            if not _absent(ev) and not _absent(ov):
                st, _, _ = evaluate_exposure_field(bk, ev, ov)
                if st == "MATCH":
                    score += 15
        return score

    # Greedy best match by serial/model/brand score.
    candidates: list[tuple[int, int, int]] = []
    for ei, eq in enumerate(equipments):
        for ri, rec in enumerate(records):
            sc = _score_pair(eq, rec)
            if sc > 0:
                candidates.append((sc, ei, ri))
    candidates.sort(key=lambda x: (-x[0], x[1], x[2]))
    for _, ei, ri in candidates:
        if paired[ei] is None and ri not in used_recs:
            paired[ei] = records[ri]
            used_recs.add(ri)

    # Positional fallback for remaining unpaired items if counts match or 1-to-1 remains.
    remaining_eq = [i for i, p in enumerate(paired) if p is None]
    remaining_rec = [r for i, r in enumerate(records) if i not in used_recs]
    if len(remaining_eq) == len(remaining_rec):
        for ei, rec in zip(remaining_eq, remaining_rec):
            paired[ei] = rec
    elif len(remaining_eq) == 1 and len(remaining_rec) >= 1:
        paired[remaining_eq[0]] = remaining_rec[0]

    return paired


def _needs_llm_fallback(paired: list[dict | None], equipments: list[dict]) -> bool:
    """Return True when any expected equipment field is missing or deterministically mismatched."""
    for eq, rec in zip(equipments, paired):
        if rec is None:
            return True
        for k in EQUIPMENT_FIELDS:
            exp = _space(eq.get(k))
            if _absent(exp):
                continue
            obs = _space(rec.get(k))
            if _absent(obs):
                return True
            st, _, _ = evaluate_exposure_field(k, exp, obs)
            if st != "MATCH":
                return True
    return False


def _merge_llm_into_paired(
    paired: list[dict | None],
    llm_records: list[dict],
    equipments: list[dict],
) -> list[dict | None]:
    if not llm_records:
        return paired
    llm_paired = _pair_records_to_forms(llm_records, equipments)
    merged: list[dict | None] = []
    for eq, det_rec, llm_rec in zip(equipments, paired, llm_paired):
        if det_rec is None:
            merged.append(llm_rec)
            continue
        if llm_rec is None:
            merged.append(det_rec)
            continue
        combined = {
            "page": det_rec.get("page") or llm_rec.get("page"),
            "quote": det_rec.get("quote") or llm_rec.get("quote"),
            "meta": dict(det_rec.get("meta") or {}),
        }
        for k in EQUIPMENT_FIELDS:
            dv = _space(det_rec.get(k))
            lv = _space(llm_rec.get(k))
            exp = _space(eq.get(k))
            if _absent(dv) and not _absent(lv):
                combined[k] = lv
                if k in (llm_rec.get("meta") or {}):
                    combined["meta"][k] = llm_rec["meta"][k]
            elif not _absent(dv):
                if not _absent(lv) and not _absent(exp):
                    st_d, _, _ = evaluate_exposure_field(k, exp, dv)
                    st_l, _, _ = evaluate_exposure_field(k, exp, lv)
                    if st_d != "MATCH" and st_l == "MATCH":
                        combined[k] = lv
                        if k in (llm_rec.get("meta") or {}):
                            combined["meta"][k] = llm_rec["meta"][k]
                        continue
                combined[k] = dv
        merged.append(combined)
    return merged


def _rapidocr_rescue_bab2_pages(path: str, bab2_pages: list[dict]) -> list[dict]:
    """Layer 2: re-read scanned Bab II pages using local CPU RapidOCR (ONNX PaddleOCR)."""
    if not path.lower().endswith(".pdf"):
        return []
    scan_pages = [p for p in bab2_pages if p.get("source") in ("ocr", "hybrid")]
    if not scan_pages:
        return []

    import fitz

    rescued: list[dict] = []
    try:
        with fitz.open(path) as doc:
            for p in scan_pages[:2]:
                pno = int(p["page"])
                if pno < 1 or pno > len(doc):
                    continue
                png = doc[pno - 1].get_pixmap(dpi=200, alpha=False).tobytes("png")
                txt = (run_rapidocr_png(png) or "").strip()
                if txt:
                    rescued.append(
                        {
                            "page": pno,
                            "text": txt,
                            "table_lines": [],
                            "source": "rapidocr",
                        }
                    )
    except Exception:
        return []
    return rescued


def _vision_rescue_bab2_pages(path: str, bab2_pages: list[dict]) -> list[dict]:
    """Re-transcribe scanned Bab II pages with Vision LLM (or higher-DPI OCR) when needed."""
    if not path.lower().endswith(".pdf"):
        return []
    scan_pages = [p for p in bab2_pages if p.get("source") in ("ocr", "hybrid")]
    if not scan_pages:
        return []

    import fitz

    prompt = (
        "Transkripsikan secara PERSIS bagian Data Pesawat Sinar-X / spesifikasi unit dan tabung "
        "pada gambar ini dalam format 'Label : Nilai' per baris. "
        "Perhatikan dengan teliti huruf dan angka pada merek, tipe/model, dan nomor seri (mis. J vs 5, O vs 0, I vs 1). "
        "Jangan mengarang atau mengubah karakter yang tidak terlihat."
    )
    rescued: list[dict] = []
    try:
        with fitz.open(path) as doc:
            for p in scan_pages[:2]:
                pno = int(p["page"])
                if pno < 1 or pno > len(doc):
                    continue
                page = doc[pno - 1]
                txt = ""
                try:
                    png = page.get_pixmap(dpi=220, alpha=False).tobytes("png")
                    txt = (llm.transcribe_image_text(png, prompt=prompt, timeout=25, max_tokens=900) or "").strip()
                except Exception:
                    txt = ""
                if len(re.sub(r"\s+", "", txt)) < 20:
                    try:
                        png_hi = page.get_pixmap(dpi=280, alpha=False).tobytes("png")
                        txt = (_run_tesseract_png(png_hi) or "").strip()
                    except Exception:
                        txt = ""
                if txt:
                    rescued.append(
                        {
                            "page": pno,
                            "text": txt,
                            "table_lines": [],
                            "source": "vision",
                        }
                    )
    except Exception:
        return []
    return rescued


def _rapidocr_kop_pages(path: str, pages: list[dict], max_pages: int = 2) -> list[dict]:
    """Run fast CPU RapidOCR on first 1-2 scanned pages when kop address was missed by Tesseract."""
    if not path or not path.lower().endswith(".pdf"):
        return []
    try:
        import os
        import pymupdf

        if not os.path.isfile(path):
            return []
        out: list[dict] = []
        with pymupdf.open(path) as pdf:
            for pg in pages[:max_pages]:
                pno = int(pg.get("page") or 0)
                if pno < 1 or pno > len(pdf):
                    continue
                if pg.get("source") not in ("ocr", "hybrid"):
                    continue
                pix = pdf[pno - 1].get_pixmap(dpi=200, alpha=False)
                txt = (run_rapidocr_png(pix.tobytes("png")) or "").strip()
                if txt:
                    out.append({"page": pno, "text": txt, "method": "ocr", "native_text": txt})
        return out
    except Exception:
        return []


def _extract_technical_identity_and_approval_rows(
    path: str, doc: dict, app: dict, pages: list[dict]
) -> list[dict]:
    """Extract Nama Instansi, Alamat, and Lembar Pengesahan for Dokumen Teknis."""
    from .management.extraction import identities
    from .protection.evidence import approval_evidence
    from .protection.matching import choose
    from .protection.reader import rescue_kop_address
    from .protection.service import _has_institution_conflict, make_row

    prot_pages = [
        {
            **pg,
            "method": "ocr" if pg.get("source") in ("ocr", "hybrid") else "text",
            "native_text": pg.get("text") or "",
        }
        for pg in pages
    ]
    records, _ = identities(prot_pages)
    general = app.get("general") or {}
    expected_inst = (
        general.get("nama_fasilitas")
        or general.get("instansi")
        or general.get("instansi_asli")
        or app.get("facility")
        or ""
    )
    expected_addr = general.get("alamat_proyek") or general.get("alamat") or ""

    addr_candidates = [r for r in records if r.get("project_address")]
    if not choose(addr_candidates, "project_address", expected_addr):
        rapid_kop = _rapidocr_kop_pages(path, pages)
        if rapid_kop:
            rapid_recs, _ = identities(rapid_kop)
            records.extend(rapid_recs)
        if not choose([r for r in records if r.get("project_address")], "project_address", expected_addr):
            records.extend(rescue_kop_address(path, prot_pages, records, expected_addr))

    rows: list[dict] = []
    for title, key, expected, kind in (
        ("Nama Instansi", "institution", expected_inst, "institution"),
        ("Alamat", "project_address", expected_addr, "address"),
    ):
        candidates = [r for r in records if r.get(key)]
        best = choose(candidates, key, expected)
        evidence = [best] + [r for r in candidates if r is not best] if best else []
        r = make_row(
            doc["id"],
            title,
            expected,
            best.get(key) if best else "",
            evidence,
            "Acuan identitas lokasi adalah Alamat Proyek pada formulir." if kind == "address" else "",
            kind=kind,
            conflict=kind == "institution" and _has_institution_conflict(
                expected,
                best,
                candidates,
                expected_addr,
                general.get("instansi_asli") or "",
            ),
        )
        r["detail"]["type"] = "technical"
        if best:
            r["page"], r["quote"] = best["page"], best["quote"]
        rows.append(r)

    approval = approval_evidence(prot_pages)
    appr_row = make_row(
        doc["id"],
        "Lembar Pengesahan",
        "",
        "Halaman pengesahan ditemukan" if approval else "Belum ditemukan",
        approval,
        "Periksa tanda tangan pimpinan/penanggung jawab pada dokumen sumber.",
        group="Pengesahan",
        images=True,
    )
    appr_row["detail"]["type"] = "technical"
    rows.append(appr_row)
    return rows


def evaluate(doc: dict, app: dict, ref: dict) -> list[dict]:
    """Evaluate Dokumen Teknis (`teknis`) for facility, address, approval, and Bab II equipment."""
    path = str(storage.file_path(doc))
    pages = read_technical_pages(path)
    equipments = list(app.get("equipment") or [])

    if not pages or not any(_space(p.get("text")) for p in pages):
        doc["_uncacheable"] = True
        return [
            _row(
                "Data Pesawat Sinar-X",
                "Dokumen teknis terbaca",
                "",
                "REVIEW",
                note="Teks/gambar pada Dokumen Teknis belum terbaca oleh OCR; periksa visual.",
                document_id=doc["id"],
                detail={"type": "technical", "group": "Pesawat Sinar-X"},
            )
        ]

    header_rows = _extract_technical_identity_and_approval_rows(path, doc, app, pages)
    if not equipments:
        return header_rows + [
            _row(
                "Data peralatan",
                "Ada peralatan pada formulir",
                "",
                "REVIEW",
                note="Tidak ada peralatan acuan pada formulir permohonan.",
                document_id=doc["id"],
                detail={"type": "technical", "group": "Pesawat Sinar-X"},
            )
        ]

    bab2_pages = _select_bab2_pages(pages)
    det_records = _extract_technical_units_deterministic(bab2_pages)
    paired = _pair_records_to_forms(det_records, equipments)

    # Layer 2: local CPU RapidOCR fallback for scanned Bab II pages.
    if _needs_llm_fallback(paired, equipments):
        rapid_pages = _rapidocr_rescue_bab2_pages(path, bab2_pages)
        if rapid_pages:
            rapid_records = _extract_technical_units_deterministic(rapid_pages)
            paired = _merge_llm_into_paired(paired, rapid_records, equipments)
            rapid_by_page = {rp["page"]: rp for rp in rapid_pages}
            bab2_pages = [
                {**p, "text": (p.get("text") or "") + "\n" + rapid_by_page[p["page"]]["text"]}
                if p["page"] in rapid_by_page
                else p
                for p in bab2_pages
            ]

    # Layer 3: Vision LLM / higher-DPI fallback if scanned fields are still incomplete.
    if _needs_llm_fallback(paired, equipments):
        rescued_pages = _vision_rescue_bab2_pages(path, bab2_pages)
        if rescued_pages:
            vision_records = _extract_technical_units_deterministic(rescued_pages)
            paired = _merge_llm_into_paired(paired, vision_records, equipments)
            # Update bab2_pages with rescued text so text LLM fallback sees cleaner text if still needed.
            rescued_by_page = {rp["page"]: rp for rp in rescued_pages}
            bab2_pages = [
                {**p, "text": (p.get("text") or "") + "\n" + rescued_by_page[p["page"]]["text"]}
                if p["page"] in rescued_by_page
                else p
                for p in bab2_pages
            ]

    if _needs_llm_fallback(paired, equipments):
        llm_records, llm_warn = _extract_technical_llm(bab2_pages, equipments)
        if llm_warn:
            doc["_uncacheable"] = True
        paired = _merge_llm_into_paired(paired, llm_records, equipments)

    from .protection.matching import threshold_label_for_kind

    rows: list[dict] = list(header_rows)
    source_by_page = {p["page"]: p.get("source") for p in bab2_pages}
    for idx, (eq, rec) in enumerate(zip(equipments, paired), 1):
        meta = (rec or {}).get("meta") or {}
        fallback_page = (rec or {}).get("page") or (bab2_pages[0]["page"] if bab2_pages else None)
        for ekey in EQUIPMENT_FIELDS:
            expected_val = _space(eq.get(ekey))
            observed_val = _space((rec or {}).get(ekey))
            if _absent(expected_val) and _absent(observed_val):
                continue
            brand_ctx = (
                _space(eq.get("merk_unit"))
                if ekey == "tipe_unit"
                else _space(eq.get("merk_tabung"))
                if ekey == "tipe_tabung"
                else ""
            )
            status, score, note = evaluate_exposure_field(ekey, expected_val, observed_val, brand=brand_ctx)
            info = meta.get(ekey) or {}
            alt_key = f"alt_{ekey}"
            alt_val = _space((rec or {}).get(alt_key))
            if status != "MATCH" and alt_val and not _absent(expected_val):
                alt_st, alt_sc, alt_note = evaluate_exposure_field(ekey, expected_val, alt_val, brand=brand_ctx)
                rank_cur = ({"MATCH": 2, "REVIEW": 1, "MISMATCH": 0}.get(status, 0), score or 0.0)
                rank_alt = ({"MATCH": 2, "REVIEW": 1, "MISMATCH": 0}.get(alt_st, 0), alt_sc or 0.0)
                if rank_alt > rank_cur:
                    observed_val, status, score, note = alt_val, alt_st, alt_sc, alt_note
                    info = meta.get(alt_key) or info
            page_no = info.get("page") or fallback_page
            page_source = source_by_page.get(page_no)
            if ekey.startswith("merk") and status == "MISMATCH" and score is not None and score >= 88.0:
                status = "REVIEW"
                note = "Kemungkinan perbedaan karakter OCR pada merek; periksa visual."
            elif (
                ekey.startswith("nomor_seri")
                and status == "MISMATCH"
                and page_source in ("ocr", "hybrid")
            ):
                en, on = norm(expected_val), norm(observed_val)
                if len(en) >= 5 and len(en) == len(on) and sum(a != b for a, b in zip(en, on)) == 1:
                    status = "REVIEW"
                    note = "Kemungkinan perbedaan 1 karakter OCR pada nomor seri (halaman hasil scan); periksa visual."
            if not note:
                if status == "MATCH":
                    note = "Sesuai dengan data Pesawat Sinar-X pada Dokumen Teknis."
                elif _absent(observed_val):
                    note = "Field tidak tercantum atau belum terbaca pada Bab II Dokumen Teknis; periksa visual."
            th_kind = (
                "brand"
                if ekey.startswith("merk")
                else "model"
                if ekey.startswith("tipe")
                else "serial"
            )
            th_label = threshold_label_for_kind(th_kind)
            detail = {"type": "technical", "group": "Pesawat Sinar-X"}
            if th_label:
                detail["threshold"] = th_label
            rows.append(
                _row(
                    f"Alat {idx}: {DISPLAY_FIELDS[ekey]}",
                    expected_val,
                    observed_val,
                    status,
                    score,
                    info.get("page") or fallback_page,
                    note,
                    doc["id"],
                    info.get("quote") or observed_val or None,
                    detail,
                )
            )

    if len(rows) == len(header_rows):
        first_page = bab2_pages[0]["page"] if bab2_pages else None
        rows.append(
            _row(
                "Data Pesawat Sinar-X",
                "Identitas pesawat pada Bab II",
                "",
                "REVIEW",
                page=first_page,
                note="Data pesawat Sinar-X pada Bab II Dokumen Teknis belum dapat diekstrak; periksa visual.",
                document_id=doc["id"],
                detail={"type": "technical", "group": "Pesawat Sinar-X"},
            )
        )
    return rows
