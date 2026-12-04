"""Hybrid deterministic + bounded Qwen evaluator for Uji Kesesuaian (`kesesuaian`).

Extracts and compares applicant identity (`Nama Instansi`, `Alamat`) and the
6 standard X-ray equipment fields (`merk_unit`, `tipe_unit`, `nomor_seri_unit`,
`merk_tabung`, `tipe_tabung`, `nomor_seri_tabung`) from Sertifikat Uji
Kesesuaian / LEHU or Form Permohonan Hasil Uji (LHU Kesesuaian).
"""

from __future__ import annotations

import re

from . import storage
from .analysis.constants import FIELDS as DISPLAY_FIELDS
from .analysis.rows import _row
from .exposure_hybrid import (
    EQUIPMENT_FIELDS,
    _absent,
    _quote_grounded,
    _space,
    _value_grounded,
    evaluate_exposure_field,
    read_exposure_pages,
)
from .protection import llm
from .protection.service import make_row
from .quality_hybrid import _clean_val

_CERT_RE = re.compile(r"(?i)\bsertifikat\s+uji\s+kesesuaian\b|\bberlaku\s+sampai\s+dengan\b")
_LHU_RE = re.compile(
    r"(?i)\b(?:form\s+permohonan\s+hasil\s+uji|data\s+permohonan\s+lhu|data\s+file\s+lhu)\b"
)

_STOP_EXTRACTION_RE = re.compile(
    r"(?i)^(?:lampiran\s+laporan\s+hasil\s+uji|syarat\s+parameter\s+uji|"
    r"telah\s+memenuhi\s+persyaratan|dinyatakan\s+andal\b|syarat\s+dan\s+ketentuan)"
)
_SECTION_APPLICANT_RE = re.compile(r"(?i)^data\s+pemohon\s+uji\b")
_SECTION_AIRCRAFT_RE = re.compile(r"(?i)^data\s+pesawat\b")
_SECTION_GENERATOR_RE = re.compile(
    r"(?i)^(?:[A-Z]\.\s*)?generator\s+dan\s+panel\s+kendali(?:\s+sinar[\s-]*x)?\b"
)
_SECTION_IGNORED_RE = re.compile(
    r"(?i)^(?:[A-Z]\.\s*)?(?:wadah\s+tabung|sistem\s+pencitraan|kolimator|data\s+dukung|"
    r"kalibrasi\s+alat\s+uji|data\s+pengujian|data\s+permohonan\s+lhu|data\s+persyaratan)\b"
)


def _is_lhu_submission(pages: list[dict]) -> bool:
    """Return True when the document is an LHU/application form rather than an issued certificate."""
    head = "\n".join((p.get("text") or "") for p in pages[:2])
    if _CERT_RE.search(head):
        return False
    return bool(_LHU_RE.search(head))


def _strip_num_prefix(label: str) -> str:
    return re.sub(r"^\d+\.\s*", "", label).strip()


def _extract_conformity_deterministic(pages: list[dict]) -> dict:
    """Extract applicant identity and unit/tube fields from pages 1-2 of Uji Kesesuaian."""
    result: dict = {"meta": {}}
    section = ""  # "applicant" | "tube" | "unit" | "ignored"
    pending_key: str | None = None
    collecting_address = False
    address_parts: list[str] = []
    address_page: int | None = None

    def _flush_address() -> None:
        nonlocal collecting_address, address_parts, address_page
        if collecting_address and address_parts and not result.get("project_address"):
            joined = _space(" ".join(address_parts))
            if not _absent(joined):
                result["project_address"] = joined
                result["meta"]["project_address"] = {"page": address_page, "quote": joined}
        collecting_address = False
        address_parts = []
        address_page = None

    def _set(key: str, val: str, page_no: int, quote: str) -> None:
        cleaned = _clean_val(val)
        if _absent(cleaned):
            return
        if not result.get(key):
            result[key] = cleaned
            result["meta"][key] = {"page": page_no, "quote": _space(quote) or cleaned}

    def _map_label(lbl_raw: str) -> str | None:
        lbl = _strip_num_prefix(lbl_raw).rstrip(":").strip().casefold()
        if section == "ignored":
            return None
        if lbl in {"nama instansi", "instansi", "nama pemohon", "pemohon"}:
            return "institution"
        if lbl in {"alamat", "alamat instansi", "alamat pemohon"}:
            return "project_address"
        if lbl in {"merk tabung", "merek tabung"}:
            return "merk_tabung"
        if lbl in {"model/tipe tabung", "model tabung", "tipe tabung", "type tabung"}:
            return "tipe_tabung"
        if lbl in {"nomor seri tabung", "no. seri tabung", "no seri tabung"}:
            return "nomor_seri_tabung"
        if section == "unit":
            if lbl in {"pabrikan/merk", "pabrikan/merek", "merk", "merek", "pabrikan"}:
                return "merk_unit"
            if lbl in {"model/tipe", "tipe/model", "model", "tipe", "type"}:
                return "tipe_unit"
            if lbl in {"nomor seri", "no. seri", "no seri"}:
                return "nomor_seri_unit"
        return None

    for page in pages[:3]:
        page_no = page["page"]
        lines = (page.get("text") or "").splitlines()
        for raw_line in lines:
            line = _space(raw_line)
            if not line:
                continue
            if _STOP_EXTRACTION_RE.match(line):
                _flush_address()
                pending_key = None
                break

            if _SECTION_APPLICANT_RE.match(line):
                _flush_address()
                section = "applicant"
                pending_key = None
                continue
            if _SECTION_AIRCRAFT_RE.match(line):
                _flush_address()
                section = "tube"
                pending_key = None
                continue
            if _SECTION_GENERATOR_RE.match(line):
                _flush_address()
                section = "unit"
                pending_key = None
                continue
            if _SECTION_IGNORED_RE.match(line):
                _flush_address()
                section = "ignored"
                pending_key = None
                continue

            if ":" in line and not line.lower().startswith("kode pos"):
                left, right = line.split(":", 1)
                mapped = _map_label(left)
                if mapped is not None:
                    _flush_address()
                    pending_key = None
                    right_s = right.strip()
                    if mapped == "project_address":
                        collecting_address = True
                        address_page = page_no
                        if right_s:
                            address_parts.append(right_s)
                    elif right_s:
                        _set(mapped, right_s, page_no, line)
                    else:
                        pending_key = mapped
                    continue
                elif collecting_address:
                    _flush_address()

            # Handle 2-column table rows separated by 2+ spaces (e.g. '1. Pabrikan/Merk   GE')
            if ":" not in line and re.search(r"\S[ \t]{2,}\S", raw_line.strip()):
                parts = re.split(r"[ \t]{2,}", raw_line.strip(), maxsplit=1)
                if len(parts) == 2:
                    mapped_col = _map_label(parts[0])
                    if mapped_col is not None:
                        _flush_address()
                        pending_key = None
                        _set(mapped_col, parts[1], page_no, line)
                        continue

            if collecting_address:
                # Address continuation (e.g. "Aceh, Kode Pos :23000") until next section/label
                if _map_label(line) is not None:
                    _flush_address()
                else:
                    address_parts.append(line)
                    if "kode pos" in line.casefold():
                        _flush_address()
                    continue

            mapped_only = _map_label(line)
            if mapped_only is not None:
                pending_key = mapped_only
                continue

            if pending_key is not None and section != "ignored":
                if pending_key == "project_address":
                    collecting_address = True
                    address_page = page_no
                    address_parts.append(line)
                else:
                    _set(pending_key, line, page_no, line)
                pending_key = None

        _flush_address()
        # Stop after page 2 if we already extracted unit & tube fields
        if result.get("nomor_seri_unit") and result.get("nomor_seri_tabung"):
            break

    return result


def _extract_conformity_llm(pages: list[dict], needed: set[str]) -> tuple[dict, bool]:
    """Run bounded Qwen LLM fallback on pages 1-2 for missing conformity fields."""
    if not pages or not needed:
        return {}, False

    record_schema = {
        "type": "object",
        "properties": {
            "page": {"type": "integer"},
            "quote": {"type": "string"},
            "institution": {"type": "string"},
            "project_address": {"type": "string"},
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
            "institution",
            "project_address",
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
        "Teks berasal dari Sertifikat Uji Kesesuaian atau Form Permohonan Hasil Uji (LHU). "
        f"Field yang dibutuhkan: {', '.join(sorted(needed))}. "
        "Ambil 'institution' dan 'project_address' dari bagian 'Data Pemohon uji'. "
        "Ambil 'merk_unit', 'tipe_unit', 'nomor_seri_unit' dari bagian 'Generator dan panel Kendali Sinar-X'. "
        "Ambil 'merk_tabung', 'tipe_tabung', 'nomor_seri_tabung' dari bagian 'Data Pesawat'. "
        "JANGAN menyalin data dari 'Wadah Tabung Sinar-X (Tube Housing)' maupun 'Kolimator'. "
        "Salin nilai PERSIS seperti tertulis; isi \"\" jika tidak ada. quote wajib persis dari halaman."
    )

    merged: dict = {"meta": {}}
    warning = False
    for page in pages[:2]:
        txt = (page.get("text") or "").strip()
        if not txt:
            continue
        if len(txt) > 12000:
            txt = txt[:12000]
        try:
            proposed = llm.request_records(
                "equipment",
                [{"page": page["page"], "text": txt}],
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
            if not _quote_grounded(quote, txt):
                warning = True
                continue
            for k in ("institution", "project_address", *EQUIPMENT_FIELDS):
                if k in merged and not _absent(merged[k]):
                    continue
                val = _clean_val(rec.get(k))
                if _absent(val):
                    continue
                if _value_grounded(val, txt):
                    merged[k] = val
                    merged["meta"][k] = {"page": page["page"], "quote": quote}
    return merged, warning


def _select_matching_equipment(extracted: dict, equipments: list[dict]) -> tuple[int, dict] | tuple[None, None]:
    if not equipments:
        return None, None
    if len(equipments) == 1:
        return 1, equipments[0]
    best_idx = 0
    best_score = -1
    for i, eq in enumerate(equipments):
        sc = 0
        for sk in ("nomor_seri_unit", "nomor_seri_tabung"):
            ev, ov = _space(eq.get(sk)), _space(extracted.get(sk))
            if not _absent(ev) and not _absent(ov):
                st, _, _ = evaluate_exposure_field(sk, ev, ov)
                if st == "MATCH":
                    sc += 100
                elif st == "REVIEW":
                    sc += 40
        for mk in ("tipe_unit", "tipe_tabung"):
            ev, ov = _space(eq.get(mk)), _space(extracted.get(mk))
            if not _absent(ev) and not _absent(ov):
                st, _, _ = evaluate_exposure_field(mk, ev, ov)
                if st == "MATCH":
                    sc += 30
        if sc > best_score:
            best_score = sc
            best_idx = i
    return best_idx + 1, equipments[best_idx]


def evaluate(doc: dict, app: dict, ref: dict) -> list[dict]:
    """Evaluate Uji Kesesuaian (`kesesuaian`) on applicant identity + 6 equipment fields."""
    path = str(storage.file_path(doc))
    pages = read_exposure_pages(path)

    if not pages or not any(_space(p.get("text")) for p in pages):
        doc["_uncacheable"] = True
        return [
            _row(
                "Uji Kesesuaian",
                "Dokumen uji kesesuaian terbaca",
                "",
                "REVIEW",
                note="Teks pada dokumen Uji Kesesuaian belum terbaca oleh OCR; periksa visual.",
                document_id=doc["id"],
                detail={"type": "conformity"},
            )
        ]

    extracted = _extract_conformity_deterministic(pages)
    general = app.get("general") or {}
    expected_inst = _space(
        general.get("nama_fasilitas")
        or general.get("instansi")
        or general.get("instansi_asli")
        or app.get("facility")
        or app.get("institution")
    )
    expected_addr = _space(general.get("alamat_proyek") or app.get("address"))
    equipments = list(app.get("equipment") or [])
    eq_idx, target_eq = _select_matching_equipment(extracted, equipments)

    needed: set[str] = set()
    if expected_inst and _absent(extracted.get("institution")):
        needed.add("institution")
    if expected_addr and _absent(extracted.get("project_address")):
        needed.add("project_address")
    if target_eq:
        for ek in EQUIPMENT_FIELDS:
            if not _absent(target_eq.get(ek)) and _absent(extracted.get(ek)):
                needed.add(ek)

    if needed:
        llm_res, llm_warn = _extract_conformity_llm(pages, needed)
        if llm_warn:
            doc["_uncacheable"] = True
        for k in ("institution", "project_address", *EQUIPMENT_FIELDS):
            if _absent(extracted.get(k)) and not _absent(llm_res.get(k)):
                extracted[k] = llm_res[k]
                if k in (llm_res.get("meta") or {}):
                    extracted["meta"][k] = llm_res["meta"][k]
        if equipments and len(equipments) > 1:
            eq_idx, target_eq = _select_matching_equipment(extracted, equipments)

    rows: list[dict] = []
    meta = extracted.get("meta") or {}

    # 1. Applicant identity (Nama Instansi & Alamat)
    for title, key, expected_val, kind in (
        ("Nama Instansi", "institution", expected_inst, "institution"),
        ("Alamat", "project_address", expected_addr, "address"),
    ):
        obs_val = _space(extracted.get(key))
        info = meta.get(key) or {}
        ev = [{key: obs_val, "page": info.get("page"), "quote": info.get("quote") or obs_val}] if obs_val else []
        r = make_row(doc["id"], title, expected_val, obs_val, ev, kind=kind, group="Data acuan")
        r["detail"]["type"] = "conformity"
        rows.append(r)

    # 2. 6 standard equipment fields
    if target_eq and eq_idx is not None:
        for ek in EQUIPMENT_FIELDS:
            exp_val = _space(target_eq.get(ek))
            obs_val = _space(extracted.get(ek))
            if _absent(exp_val) and _absent(obs_val):
                continue
            status, score, note = evaluate_exposure_field(ek, exp_val, obs_val)
            info = meta.get(ek) or {}
            if not note:
                if status == "MATCH":
                    note = "Sesuai dengan data pada dokumen Uji Kesesuaian."
                elif _absent(obs_val):
                    note = "Field tidak tercantum pada dokumen Uji Kesesuaian; periksa visual."
            rows.append(
                _row(
                    f"Alat {eq_idx}: {DISPLAY_FIELDS[ek]}",
                    exp_val,
                    obs_val,
                    status,
                    score,
                    info.get("page") or 1,
                    note,
                    doc["id"],
                    info.get("quote") or obs_val or None,
                    {"type": "conformity", "group": "Pesawat Sinar-X"},
                )
            )
    elif not equipments:
        rows.append(
            _row(
                "Data peralatan",
                "Ada peralatan pada formulir",
                "",
                "REVIEW",
                note="Tidak ada peralatan acuan pada formulir permohonan.",
                document_id=doc["id"],
                detail={"type": "conformity", "group": "Pesawat Sinar-X"},
            )
        )

    # 3. INFO row when document is LHU / Form Permohonan Hasil Uji (does not affect score)
    if _is_lhu_submission(pages):
        rows.append(
            _row(
                "Status Dokumen Uji Kesesuaian",
                "—",
                "LHU / Form Permohonan Hasil Uji Kesesuaian (belum Sertifikat)",
                "INFO",
                page=1,
                note="Dokumen yang diunggah merupakan LHU / Form Permohonan Hasil Uji Kesesuaian, bukan Sertifikat Uji Kesesuaian terbit.",
                document_id=doc["id"],
                detail={"type": "conformity", "group": "Keterangan"},
            )
        )

    return rows
