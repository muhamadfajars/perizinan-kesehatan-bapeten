"""Layout extraction first, local LLM for unstructured passages, source grounding always."""

from collections import Counter
from difflib import SequenceMatcher
import re
import unicodedata
import pymupdf
from .evidence import compact, toc
from . import llm
from .identity import (
    ADDRESS,
    INSTITUTION,
    PROJECT_LABEL,
    OFFICE_LABEL,
    office_address,
    person_similarity,
    ranked_identity_pages,
)
from .context import adjacent_window


def norm(text):
    return re.sub(
        r"[^a-z0-9]",
        "",
        unicodedata.normalize("NFKC", str(text or "")).lower(),
    )


def _serial_core(value: str) -> str:
    text = re.sub(
        r"^(?:serial\s*(?:number|no\.?)|no(?:mor)?\.?\s*seri|s/?n|no\.?)\s*[:.]?\s*",
        "",
        compact(value),
        flags=re.I,
    )
    cleaned = norm(text)
    cleaned = re.sub(r"^sn(?=\d{4,})", "", cleaned)
    return cleaned.lstrip("0") or cleaned


EQUIPMENT_ALIASES = {
    "merk": "merk_unit",
    "merek": "merk_unit",
    "pabrikan": "merk_unit",
    "merekpabrikan": "merk_unit",
    "merkpabrikan": "merk_unit",
    "pabrikanmerk": "merk_unit",
    "pabrikanmerek": "merk_unit",
    "manufacturer": "merk_unit",
    "merkunit": "merk_unit",
    "merekunit": "merk_unit",
    "merkpesawat": "merk_unit",
    "merekpesawat": "merk_unit",
    "merkpesawatsinarx": "merk_unit",
    "merekpesawatsinarx": "merk_unit",
    "merkalat": "merk_unit",
    "merekalat": "merk_unit",
    "tipe": "tipe_unit",
    "type": "tipe_unit",
    "model": "tipe_unit",
    "tipemodel": "tipe_unit",
    "modeltipe": "tipe_unit",
    "modeltype": "tipe_unit",
    "typemodel": "tipe_unit",
    "tipeunit": "tipe_unit",
    "modelunit": "tipe_unit",
    "tipepesawat": "tipe_unit",
    "modelpesawat": "tipe_unit",
    "tipemodelpesawatsinarx": "tipe_unit",
    "modeltipepesawatsinarx": "tipe_unit",
    "tipepesawatsinarx": "tipe_unit",
    "modelpesawatsinarx": "tipe_unit",
    "tipealat": "tipe_unit",
    "modelalat": "tipe_unit",
    "sn": "nomor_seri_unit",
    "noseri": "nomor_seri_unit",
    "nomorseri": "nomor_seri_unit",
    "serial": "nomor_seri_unit",
    "serialno": "nomor_seri_unit",
    "serialnumber": "nomor_seri_unit",
    "serialnumbergenerator": "nomor_seri_unit",
    "serialnogenerator": "nomor_seri_unit",
    "sngenerator": "nomor_seri_unit",
    "noserigenerator": "nomor_seri_unit",
    "nomorserigenerator": "nomor_seri_unit",
    "snunit": "nomor_seri_unit",
    "nomorseriunit": "nomor_seri_unit",
    "noseriunit": "nomor_seri_unit",
    "serialunit": "nomor_seri_unit",
    "serialnumberunit": "nomor_seri_unit",
    "snpesawat": "nomor_seri_unit",
    "noseripesawat": "nomor_seri_unit",
    "nomorseripesawat": "nomor_seri_unit",
    "noseripesawatsinarx": "nomor_seri_unit",
    "nomorseripesawatsinarx": "nomor_seri_unit",
    "snpesawatsinarx": "nomor_seri_unit",
    "snalat": "nomor_seri_unit",
    "noserialat": "nomor_seri_unit",
    "nomorserialat": "nomor_seri_unit",
    "merktabung": "merk_tabung",
    "merektabung": "merk_tabung",
    "pabrikantabung": "merk_tabung",
    "merkpabrikantabung": "merk_tabung",
    "merekpabrikantabung": "merk_tabung",
    "pabrikanmerktabung": "merk_tabung",
    "pabrikanmerektabung": "merk_tabung",
    "merktube": "merk_tabung",
    "merkxraytube": "merk_tabung",
    "merktabungsinarx": "merk_tabung",
    "merektabungsinarx": "merk_tabung",
    "tipetabung": "tipe_tabung",
    "modeltabung": "tipe_tabung",
    "tipemodeltabung": "tipe_tabung",
    "modeltipetabung": "tipe_tabung",
    "modeltypetabung": "tipe_tabung",
    "typemodeltabung": "tipe_tabung",
    "tipetube": "tipe_tabung",
    "modeltube": "tipe_tabung",
    "tipexraytube": "tipe_tabung",
    "modelxraytube": "tipe_tabung",
    "tipetabungsinarx": "tipe_tabung",
    "modeltabungsinarx": "tipe_tabung",
    "sntabung": "nomor_seri_tabung",
    "serialnumberinsersi": "nomor_seri_tabung",
    "serialnoinsersi": "nomor_seri_tabung",
    "sninsersi": "nomor_seri_tabung",
    "noseriinsersi": "nomor_seri_tabung",
    "nomorseriinsersi": "nomor_seri_tabung",
    "nomorseritabung": "nomor_seri_tabung",
    "noseritabung": "nomor_seri_tabung",
    "noseriinsersitabung": "nomor_seri_tabung",
    "nomorseriinsersitabung": "nomor_seri_tabung",
    "serialtabung": "nomor_seri_tabung",
    "serialnumbertabung": "nomor_seri_tabung",
    "sntube": "nomor_seri_tabung",
    "noseritube": "nomor_seri_tabung",
    "nomorseritube": "nomor_seri_tabung",
    "serialtube": "nomor_seri_tabung",
    "serialnumbertube": "nomor_seri_tabung",
    "snxraytube": "nomor_seri_tabung",
    "noserixraytube": "nomor_seri_tabung",
    "nomorserixraytube": "nomor_seri_tabung",
    "noseritabungsinarx": "nomor_seri_tabung",
    "nomorseritabungsinarx": "nomor_seri_tabung",
    "alamat": "location",
    "alamatproyek": "location",
    "lokasi": "location",
    "lokasikerja": "location",
    "lokasipemanfaatan": "location",
    "lokasipenempatan": "location",
    "tempatpemanfaatan": "location",
}

PERSONNEL_ALIASES = {
    "nama": "name",
    "namapetugas": "name",
    "namapekerja": "name",
    "namalengkap": "name",
    "jenispekerjaan": "role",
    "jabatan": "role",
    "profesi": "role",
    "keahlian": "role",
    "klasifikasi": "role",
    "profesikeahlian": "role",
    "outletcabang": "location",
    "outlet": "location",
    "cabang": "location",
    "lokasi": "location",
    "lokasikerja": "location",
    "lokasipemanfaatan": "location",
    "alamat": "location",
}


def _parse_combined_equipment_cell(value: str) -> dict:
    """Extract brand, type, and serial from combined SRP table cells."""
    text = compact(value)
    if not text:
        return {}
    # Pattern 1: <Merk>, <Tipe>/<Serial>
    m = re.match(
        r"^([^,/]+?),\s*([^/]+?)\s*/\s*([A-Za-z0-9][A-Za-z0-9._-]{2,})\b",
        text,
    )
    if m:
        return {
            "merk_unit": compact(m.group(1)),
            "tipe_unit": compact(m.group(2)),
            "nomor_seri_unit": compact(m.group(3)),
        }
    # Pattern 2: 3-part <Merk> / <Tipe> / <Serial>
    parts = [compact(p) for p in text.split("/") if compact(p)]
    if len(parts) == 3 and re.search(r"\d", parts[2]):
        return {
            "merk_unit": parts[0],
            "tipe_unit": parts[1],
            "nomor_seri_unit": parts[2],
        }
    # Pattern 3: <Tipe> Sn./SN/No. Seri <Serial>
    m_sn = re.match(
        r"^(.+?)\s+(?:Sn\.?|SN|No(?:mor)?\.?\s*Seri)\s*:?\s*([A-Za-z0-9][A-Za-z0-9._-]{2,})\b",
        text,
        re.I,
    )
    if m_sn:
        return {
            "tipe_unit": compact(m_sn.group(1)),
            "nomor_seri_unit": compact(m_sn.group(2)),
        }
    return {}


def _clean_table_location(value: str) -> str:
    """Remove usage notes and list numbering from table location cells."""
    text = compact(value)
    if not text:
        return ""
    text = re.sub(
        r"(?:\b\d+\.\s*)?\(?(?:X-?Ray|XRF)\s+digunakan\s+sesuai\s+kebutuhan[^)]*\)?",
        "",
        text,
        flags=re.I,
    )
    text = re.sub(r"\b\d+\.\s*", "", text)
    text = compact(text).strip(" ,.;")
    return text


_MEASURING_TOOL_RE = re.compile(
    r"\b(?:surveymeter|survey\s*meter|pendose|pen\s*dose|dosimeter(?:\s*saku)?|"
    r"personal\s+dosimeter|tld|film\s+badge|alat\s+ukur(?:\s+radiasi)?|kalibrasi)\b",
    re.I,
)
_XRAY_DEVICE_RE = re.compile(
    r"\b(?:pesawat|sinar[\s-]*x|x[\s-]*ray|xrf|xrd|radiografi|fluoroskopi|ct[\s-]*scan|ndt|tube|tabung|srp)\b",
    re.I,
)
_TIPE_SN_HEADERS = {
    "tipenoseri",
    "tipesn",
    "tipenomorseri",
    "tipeseri",
    "tipeserial",
    "modelnoseri",
    "modelsn",
    "modelnomorseri",
    "tipenoseriunit",
    "tipesnunit",
    "tipenomorseriunit",
    "tipeseriunit",
    "tipeserialunit",
    "modelnoseriunit",
    "modelsnunit",
    "modelnomorseriunit",
    "tipenoseripesawat",
    "tipenomorseripesawat",
}
_MERK_TIPE_HEADERS = {
    "merktipe",
    "merektipe",
    "merkmodel",
    "merekmodel",
    "merktipeunit",
    "merektipeunit",
    "merkmodelunit",
    "merekmodelunit",
}
_MERK_TIPE_SN_HEADERS = {
    "merktipenoseri",
    "merktipesn",
    "merktipenomorseri",
    "merktipenoseriunit",
    "merktipesnunit",
    "merktipenomorseriunit",
}


def _is_measuring_tool_text(text: str) -> bool:
    return bool(_MEASURING_TOOL_RE.search(text) and not _XRAY_DEVICE_RE.search(text))


def _split_type_serial_cell(value: str, *, include_brand: bool = False) -> dict:
    """Split combined type/serial or brand/type/serial cells cleanly."""
    text = compact(value)
    if not text:
        return {}
    if include_brand:
        parsed = _parse_combined_equipment_cell(text)
        if parsed.get("nomor_seri_unit") or (parsed.get("merk_unit") and parsed.get("tipe_unit")):
            return parsed
    sn_match = re.search(
        r"(?:S/?N|No(?:mor)?\.?\s*Seri|Serial(?:\s*(?:No|Number))?)\s*[:.]?\s*([A-Za-z0-9][A-Za-z0-9._/-]*)",
        text,
        re.I,
    )
    if sn_match:
        left = compact(text[: sn_match.start()]).strip(" ,/(-:")
        out = {"nomor_seri_unit": sn_match.group(1).strip(" )],.;:")}
        if left:
            out["tipe_unit"] = left
        return out
    parts = [compact(p) for p in re.split(r"\s*/\s*", text) if compact(p)]
    if len(parts) == 2 and re.search(r"\d", parts[1]):
        return {"tipe_unit": parts[0], "nomor_seri_unit": parts[1]}
    if len(parts) >= 3:
        parsed = _parse_combined_equipment_cell(text)
        if parsed.get("nomor_seri_unit"):
            return parsed
    tokens = text.split()
    if len(tokens) >= 2 and re.search(r"\d", tokens[-1]) and len(tokens[-1]) >= 4:
        return {"tipe_unit": text, "nomor_seri_unit": tokens[-1]}
    if re.search(r"\d", text):
        return {"tipe_unit": text, "nomor_seri_unit": text}
    return {"tipe_unit": text}


def _merge_equipment_row(cells: list[list[str]]) -> tuple[list[str], list[list[str]]]:
    """Handle 2-row merged table headers such as Pesawat Sinar-X / Tabung Sinar-X subcolumns."""
    if len(cells) < 3:
        return [norm(s) for s in cells[0]], cells[1:]
    row0 = [compact(s) for s in cells[0]]
    row1 = [compact(s) for s in cells[1]]
    sub_cues = {
        "merk",
        "merek",
        "pabrikan",
        "tipe",
        "type",
        "model",
        "noseri",
        "nomorseri",
        "sn",
        "serial",
        "unit",
        "tabung",
        "nama",
        "jabatan",
        "profesi",
        "nosib",
        "sib",
    }
    if not any(norm(c) in sub_cues for c in row1):
        return [norm(s) for s in row0], cells[1:]
    filled_row0 = []
    carry = ""
    for val in row0:
        if val:
            carry = val
        filled_row0.append(carry)
    merged = []
    for top, sub in zip(filled_row0, row1):
        n_top, n_sub = norm(top), norm(sub)
        if not n_sub:
            merged.append(n_top)
        elif "tabung" in n_top or "tube" in n_top:
            merged.append(n_sub if ("tabung" in n_sub or "tube" in n_sub) else f"{n_sub}tabung")
        elif "unit" in n_top or "pesawat" in n_top or "srp" in n_top:
            merged.append(n_sub)
        else:
            merged.append(n_sub or n_top)
    return merged, cells[2:]


def _despace_equipment_value(value: str, field: str | None) -> str:
    """Collapse wide letter-spacing (e.g. 'u D R 5 6 6 i - A' -> 'uDR566i-A', '2 9 4 2 4 8' -> '294248')."""
    text = compact(value)
    if not text:
        return text
    tokens = text.split()
    single_count = sum(1 for t in tokens if len(re.sub(r"[^A-Za-z0-9]", "", t)) == 1)
    if len(tokens) < 3 or single_count / len(tokens) < 0.6:
        return text
    if field in ("tipe_unit", "tipe_tabung", "nomor_seri_unit", "nomor_seri_tabung"):
        collapsed = "".join(tokens)
        return re.sub(r"(Collimator|Type)", r" \1 ", collapsed, flags=re.I).strip()
    if field in ("merk_unit", "merk_tabung") and re.search(r"[a-z]\s+[A-Z]", text):
        # Preserve CamelCase/mixed-case word breaks like "S h a n g h a i U n i t e d  I m a g i n g"
        marked = re.sub(r"(?<=[a-z])\s+(?=[A-Z])", "\x00", text)
        marked = re.sub(r"\s+", "", marked)
        return marked.replace("\x00", " ")
    return text


def _equipment_field_for_header(h: str) -> str | None:
    field = EQUIPMENT_ALIASES.get(h)
    if field:
        return field
    if re.search(
        r"(?:tabung|tube|insert|insersi|housing|wadah|detektor|detector|surveymeter|alatukur|dosimeter|kalibrasi|generator|kolimator|collimator)",
        h,
    ):
        return None
    if re.match(r"^(?:merk|merek)(?:pesawat|alat)[a-z]{3,40}$", h):
        return "merk_unit"
    if re.match(r"^(?:tipe|type|model|tipemodel|modeltipe|modeltype|typemodel)(?:pesawat|alat)[a-z]{3,40}$", h):
        return "tipe_unit"
    if re.match(r"^(?:no|nomor)seri(?:pesawat|alat)[a-z]{3,40}$", h):
        return "nomor_seri_unit"
    return None


def _apply_equipment_cell(item: dict, h: str, value: str, *, allow_overwrite: bool = False) -> None:
    if not value:
        return
    if h in _TIPE_SN_HEADERS:
        for k, v in _split_type_serial_cell(value, include_brand=not item.get("merk_unit")).items():
            if allow_overwrite or not item.get(k):
                item[k] = _despace_equipment_value(v, k)
        return
    if h in _MERK_TIPE_HEADERS:
        parts = [compact(p) for p in re.split(r"\s*[,/]\s*", value, maxsplit=1) if compact(p)]
        if len(parts) == 2:
            if allow_overwrite or not item.get("merk_unit"):
                item["merk_unit"] = _despace_equipment_value(parts[0], "merk_unit")
            if allow_overwrite or not item.get("tipe_unit"):
                item["tipe_unit"] = _despace_equipment_value(parts[1], "tipe_unit")
        return
    if h in _MERK_TIPE_SN_HEADERS:
        for k, v in _parse_combined_equipment_cell(value).items():
            if allow_overwrite or not item.get(k):
                item[k] = _despace_equipment_value(v, k)
        return
    field = _equipment_field_for_header(h)
    if field == "tipe_tabung":
        m_ins = re.search(r"\b(?:model|tipe|type)\s*insert\s*[:=]\s*([A-Za-z0-9][A-Za-z0-9._/-]*)", value, re.I)
        if not m_ins:
            m_ins = re.search(r"\b(?:model|tipe|type)\s*tube\s*[:=]\s*([A-Za-z0-9][A-Za-z0-9._/-]*)", value, re.I)
        if m_ins:
            value = m_ins.group(1).strip(" .,:;")
    if field == "nomor_seri_tabung":
        m_ins = re.search(
            r"\b(?:no(?:mor)?\.?\s*seri|serial(?:\s*(?:no\.?|number))?|s/?n)\s*insert\s*[:=]\s*([A-Za-z0-9][A-Za-z0-9._/-]*)",
            value,
            re.I,
        )
        if m_ins:
            value = m_ins.group(1).strip(" .,:;")
            allow_overwrite = True
        elif " / " in value:
            parts = [compact(p) for p in value.split(" / ", 1) if compact(p)]
            if (
                len(parts) == 2
                and re.search(r"\d", parts[1])
                and not re.match(r"^(?:sn|s/n|no|nomor)$", parts[0], re.I)
            ):
                if allow_overwrite or not item.get("tipe_tabung"):
                    item["tipe_tabung"] = _despace_equipment_value(parts[0], "tipe_tabung")
                if allow_overwrite or not item.get("nomor_seri_tabung"):
                    item["nomor_seri_tabung"] = _despace_equipment_value(parts[1], "nomor_seri_tabung")
                return
    if field and (allow_overwrite or not item.get(field)):
        item[field] = _despace_equipment_value(value, field)


def _extract_kv_table_records(cells: list[list[str]], page_num: int) -> list[dict]:
    """Extract equipment records from vertical 2-3 column key-value tables."""
    if not cells or not all(2 <= len(r) <= 3 for r in cells):
        return []
    header0 = [norm(s) for s in cells[0]]
    start_idx = 0
    if any(
        h in ("parameter", "spesifikasi", "uraian", "komponen", "data", "atribut", "item", "field", "no")
        for h in header0
    ) or any("nilai" in h or "keterangan" in h for h in header0):
        start_idx = 1

    section = "unit"
    current: dict = {}
    current_quotes: list[str] = []
    results: list[dict] = []

    def flush():
        nonlocal current, current_quotes
        if current and (current.get("nomor_seri_unit") or current.get("nomor_seri_tabung")):
            quote = " | ".join(current_quotes)
            if not _is_measuring_tool_text(quote):
                current.update(page=page_num, quote=quote, method="table")
                results.append(current)
        current = {}
        current_quotes = []

    for row in cells[start_idx:]:
        clean_row = [compact(c) for c in row]
        if not any(clean_row):
            continue
        k_raw, v_raw = "", ""
        if len(clean_row) == 2:
            k_raw, v_raw = clean_row[0], clean_row[1]
        else:
            c0, c1, c2 = clean_row
            if c1 in (":", "-", "=") or not c1:
                k_raw, v_raw = c0, c2
            elif c0.rstrip(".").isdigit():
                k_raw, v_raw = c1, c2
            else:
                # e.g. ["Tabung Sinar-X", "Nomor Seri", "T-999"]
                k_raw, v_raw = f"{c0} {c1}".strip(), c2
        v_raw = re.sub(r"^[:=\s-]+", "", v_raw).strip()
        if not k_raw:
            continue
        nk = norm(k_raw)
        if not v_raw or nk in ("dataunit", "datatabung", "spesifikasiunit", "spesifikasitabung", "pesawatsinarx", "tabungsinarx", "xraytube"):
            if "tabung" in nk or "tube" in nk:
                section = "tabung"
            elif "unit" in nk or "pesawat" in nk or "alat" in nk:
                if current.get("nomor_seri_unit"):
                    flush()
                section = "unit"
            continue
        if v_raw in ("-", "—", "N/A", "n/a"):
            continue
        if _is_measuring_tool_text(f"{k_raw} {v_raw}"):
            flush()
            continue
        if section == "tabung" and nk in ("merk", "merek", "pabrikan", "tipe", "type", "model", "noseri", "nomorseri", "sn", "serial", "serialno", "serialnumber"):
            nk = f"{nk}tabung"
        field = EQUIPMENT_ALIASES.get(nk)
        if not field and nk not in _TIPE_SN_HEADERS and nk not in _MERK_TIPE_HEADERS and nk not in _MERK_TIPE_SN_HEADERS:
            continue
        if field in ("merk_unit", "nomor_seri_unit") and current.get(field) and norm(current[field]) != norm(v_raw):
            flush()
        _apply_equipment_cell(current, nk, v_raw, allow_overwrite=False)
        current_quotes.append(f"{k_raw}: {v_raw}")
    flush()
    return results


def table_records(path, pages):
    records = {"personnel": [], "equipment": []}
    last_table = None
    with pymupdf.open(path) as pdf:
        for page in pages:
            text = page["text"]
            if toc(text):
                last_table = None
                continue
            can_continue = last_table and page["page"] == last_table["page"] + 1
            if not can_continue and not re.search(
                r"SN\s*Unit|No(?:mor)?\.?\s*Seri(?:\s*(?:Unit|Tabung))?|Serial(?:\s*(?:No|Number))?|\bS/?N\b|"
                r"(?:Nama|Name)\s+(?:Jenis|Jabatan|Profesi|Keahlian)|Daftar\s+(?:Nama\s+)?Person|"
                r"Daftar\s+Person[ei]l|Daftar\s+Pengguna|SRP\s+X|Lokasi\s+Pemanfaatan|"
                r"(?:Data|Daftar|Spesifikasi|Identitas|Tabel)\s+(?:Pesawat|Peralatan|Alat|SRP|Sumber|X-?Ray)|"
                r"Tabung\s+Sinar\s*[- ]?X|\b(?:Merk|Merek)\b.*\b(?:Tipe|Type|Model)\b",
                text,
                re.I,
            ):
                last_table = None
                continue
            pg = pdf[page["page"] - 1]
            if len(pg.get_drawings()) < 4:
                last_table = None
                continue
            page_last = None
            for table in pg.find_tables(strategy="lines").tables:
                raw_cells = table.extract() or []
                cells = [
                    [compact(cell) if cell else "" for cell in row]
                    for row in raw_cells
                ]
                if not cells:
                    continue
                header, body_rows = _merge_equipment_row(cells)
                has_unit_sn = any(
                    h
                    in (
                        "snunit",
                        "nomorseriunit",
                        "noseriunit",
                        "serialunit",
                        "serialnumberunit",
                        "snpesawat",
                        "noseripesawat",
                        "nomorseripesawat",
                        "snalat",
                        "noserialat",
                        "nomorserialat",
                    )
                    for h in header
                )
                has_tube_sn = any(
                    h
                    in (
                        "sntabung",
                        "nomorseritabung",
                        "noseritabung",
                        "noseriinsersitabung",
                        "nomorseriinsersitabung",
                        "serialtabung",
                        "serialnumbertabung",
                        "sntube",
                        "noseritube",
                        "nomorseritube",
                        "serialtube",
                        "serialnumbertube",
                        "snxraytube",
                        "noserixraytube",
                        "nomorserixraytube",
                        "noseritabungsinarx",
                        "nomorseritabungsinarx",
                    )
                    for h in header
                )
                has_generic_sn = any(
                    h in ("sn", "noseri", "nomorseri", "serial", "serialno", "serialnumber")
                    or h in _TIPE_SN_HEADERS
                    for h in header
                )
                has_brand_or_type = any(
                    EQUIPMENT_ALIASES.get(h) in ("merk_unit", "tipe_unit") or h in _MERK_TIPE_HEADERS
                    for h in header
                )
                has_name = any(
                    h in ("nama", "namapetugas", "namapekerja", "namalengkap") for h in header
                )
                has_role = any(
                    h
                    in (
                        "jenispekerjaan",
                        "jabatan",
                        "profesi",
                        "keahlian",
                        "klasifikasi",
                        "profesikeahlian",
                    )
                    for h in header
                )
                has_sib = any(
                    h in ("nosib", "sib", "nomorsib", "noktun", "validuntil", "masaberlaku")
                    for h in header
                )
                combined_col_idx = next(
                    (
                        idx
                        for idx, h in enumerate(header)
                        if h in ("srp", "srpxrf", "srpxray", "pesawatsinarx", "pesawat", "alatkerja", "merktipenoseri")
                        or h.startswith("srpx")
                    ),
                    None,
                )
                has_measuring_col = any(
                    "alatukur" in h or "surveymeter" in h or "dosimeter" in h
                    for h in header
                )
                if has_unit_sn or has_tube_sn or (
                    has_generic_sn
                    and has_brand_or_type
                    and combined_col_idx is None
                    and not has_measuring_col
                ):
                    kind, aliases, data_rows = "equipment", EQUIPMENT_ALIASES, body_rows
                elif has_name and (has_role or has_sib):
                    kind, aliases, data_rows = "personnel", PERSONNEL_ALIASES, body_rows
                elif combined_col_idx is not None:
                    kind, aliases, data_rows = "combined", EQUIPMENT_ALIASES, body_rows
                elif (
                    last_table
                    and page["page"] == last_table["page"] + 1
                    and len(cells[0]) == len(last_table["header"])
                    and not any(
                        h in ("uraian", "kegiatan", "materi", "parameter")
                        for h in (norm(s) for s in cells[0])
                    )
                ):
                    kind = last_table["kind"]
                    aliases = last_table["aliases"]
                    header = last_table["header"]
                    combined_col_idx = last_table.get("combined_col_idx")
                    data_rows = cells
                else:
                    kv_recs = _extract_kv_table_records(cells, page["page"])
                    records["equipment"].extend(kv_recs)
                    continue
                page_last = {
                    "kind": kind,
                    "aliases": aliases,
                    "header": header,
                    "combined_col_idx": combined_col_idx,
                    "page": page["page"],
                }
                current_role = ""
                for row in data_rows:
                    if kind == "personnel":
                        non_empty = [v for v in row if v]
                        if (
                            non_empty
                            and len(set(non_empty)) == 1
                            and not (row[0] or "").strip().isdigit()
                            and re.search(
                                r"\b(?:ppr|petugas\s+proteksi|operator|radiografer|ahli\s+radiografi|pksr|pekerja\s+radiasi|teknisi)\b",
                                non_empty[0],
                                re.I,
                            )
                        ):
                            current_role = non_empty[0]
                            continue
                        item = {
                            aliases[h]: value
                            for h, value in zip(header, row)
                            if h in aliases and value
                        }
                        if not item.get("name"):
                            continue
                        if not item.get("role") and current_role:
                            item["role"] = current_role
                        item.update(
                            page=page["page"],
                            quote=" | ".join(s for s in row if s),
                            method="table",
                        )
                        records["personnel"].append(item)
                    elif kind == "combined":
                        quote_line = " | ".join(s for s in row if s)
                        if not quote_line:
                            continue
                        raw_equip = row[combined_col_idx] if combined_col_idx < len(row) else ""
                        equip_item = _parse_combined_equipment_cell(raw_equip)
                        for h, value in zip(header, row):
                            if h != header[combined_col_idx] and value and (
                                h in _TIPE_SN_HEADERS or h in _MERK_TIPE_HEADERS or h in _MERK_TIPE_SN_HEADERS or (
                                    aliases.get(h) in ("merk_unit", "tipe_unit", "nomor_seri_unit", "merk_tabung", "tipe_tabung", "nomor_seri_tabung")
                                )
                            ):
                                _apply_equipment_cell(equip_item, h, value, allow_overwrite=False)
                        # Extract location (guard against swapped Lokasi Pemanfaatan / Alat Ukur headers)
                        loc_raw = ""
                        for h, value in zip(header, row):
                            if aliases.get(h) == "location" and value:
                                if re.match(r"^\s*(?:surveymeter|pendose)\b", value, re.I):
                                    # Check alatukur column in case headers were swapped
                                    alat_val = next(
                                        (v for hh, v in zip(header, row) if hh == "alatukur" and v),
                                        "",
                                    )
                                    if alat_val and not re.match(r"^\s*(?:surveymeter|pendose)\b", alat_val, re.I):
                                        loc_raw = alat_val
                                else:
                                    loc_raw = value
                                break
                        loc_clean = _clean_table_location(loc_raw)
                        if equip_item.get("nomor_seri_unit") or equip_item.get("nomor_seri_tabung"):
                            if loc_clean:
                                equip_item["location"] = loc_clean
                            equip_item.update(page=page["page"], quote=quote_line, method="table")
                            records["equipment"].append(equip_item)
                        for h, value in zip(header, row):
                            if h in ("personel", "personil", "petugas") and value:
                                for pm in re.finditer(
                                    r"(?:^|\b\d+\.\s*)([A-Za-z][A-Za-z .'-]{2,60}?)\s*\(([^()]+)\)",
                                    value,
                                ):
                                    pname = compact(pm.group(1))
                                    prole = compact(pm.group(2))
                                    if pname and prole:
                                        records["personnel"].append(
                                            {
                                                "name": pname,
                                                "role": prole,
                                                "page": page["page"],
                                                "quote": quote_line,
                                                "method": "table",
                                            }
                                        )
                    else:
                        quote_line = " | ".join(s for s in row if s)
                        if not quote_line or _is_measuring_tool_text(quote_line):
                            continue
                        item = {}
                        for h, value in zip(header, row):
                            if value:
                                _apply_equipment_cell(item, h, value, allow_overwrite=False)
                        if not (item.get("nomor_seri_unit") or item.get("nomor_seri_tabung")):
                            continue
                        if item.get("location"):
                            item["location"] = _clean_table_location(item["location"])
                        item.update(
                            page=page["page"],
                            quote=quote_line,
                            method="table",
                        )
                        records["equipment"].append(item)
            last_table = page_last
    return records


def _kv_equipment_records(pages: list[dict], existing: list[dict] | None = None) -> list[dict]:
    """Deterministic key-value text block extractor for equipment specs without table borders."""
    existing_keys = {
        (r.get("page"), _serial_core(r.get("nomor_seri_unit") or ""), _serial_core(r.get("nomor_seri_tabung") or ""))
        for r in (existing or [])
        if r.get("nomor_seri_unit") or r.get("nomor_seri_tabung")
    }
    inline_split_re = re.compile(
        r"\s+(?=(?:Merk(?:\s+(?:Unit|Tabung|Pesawat(?:\s+Sinar[\s-]*X)?|Alat))?|Merek(?:\s+(?:Unit|Tabung|Pesawat(?:\s+Sinar[\s-]*X)?|Alat))?|"
        r"Pabrikan(?:/Merk)?|Jenis\s+Pesawat|Tipe(?:/Model)?(?:\s+(?:Unit|Tabung|Pesawat(?:\s+Sinar[\s-]*X)?|Alat))?|Model(?:/Tipe)?(?:\s+(?:Unit|Tabung|Pesawat(?:\s+Sinar[\s-]*X)?|Alat))?|"
        r"No(?:mor)?\.?\s*Seri(?:\s+(?:Unit|Tabung|Pesawat(?:\s+Sinar[\s-]*X)?|Alat|Insersi(?:\s+Tabung)?))?|"
        r"S/?N(?:\s+(?:Unit|Tabung))?|Serial(?:\s*(?:No|Number))?(?:\s+(?:Unit|Tabung|Insersi))?|"
        r"Lokasi(?:\s+(?:Pemanfaatan|Kerja|Penempatan))?)\s*[:=])",
        re.I,
    )
    kv_line_re = re.compile(
        r"^\s*(?:[-•*]|\d+[.)])?\s*([A-Za-z][A-Za-z0-9 /&().\u2013\u2014-]{1,48}?)\s*(?::|=|\|)\s*(.+?)\s*$"
    )
    kv_space_re = re.compile(
        r"^\s*(?:[-•*]|\d+[.)])?\s*([A-Za-z][A-Za-z0-9 /&().-]{1,40}?)(?:\t|\s{2,})(.+?)\s*$"
    )
    results = []
    for page in pages:
        raw_text = page["text"]
        if toc(raw_text):
            continue
        is_attachment_page = page["page"] > 3 and bool(
            _EXT_ATTACHMENT_RE.search(compact(raw_text)[:1500])
            or _EXT_ATTACHMENT_RE.search(compact(page.get("native_text") or "")[:1500])
        )
        section = "unit"
        ignore_section = False
        current: dict = {}
        quote_lines: list[str] = []
        non_kv_streak = 0

        def flush():
            nonlocal current, quote_lines
            if current and (current.get("nomor_seri_unit") or current.get("nomor_seri_tabung")):
                quote = compact(" ".join(quote_lines))
                key_sig = (
                    page["page"],
                    _serial_core(current.get("nomor_seri_unit") or ""),
                    _serial_core(current.get("nomor_seri_tabung") or ""),
                )
                if quote and not _is_measuring_tool_text(quote) and key_sig not in existing_keys:
                    existing_keys.add(key_sig)
                    current.update(
                        page=page["page"],
                        quote=quote[:900],
                        method="kv",
                        attachment_page=is_attachment_page,
                    )
                    results.append(current)
                    # If the same table had a distinct Data Generator model/SN, emit a paired record so
                    # forms referencing the generator serial (e.g. CT Scan) match the unit and its tube.
                    if current.get("_gen_sn") and norm(current["_gen_sn"]) != norm(current.get("nomor_seri_unit") or ""):
                        gen_rec = {
                            k: v
                            for k, v in current.items()
                            if not k.startswith("_") and k not in ("tipe_unit", "nomor_seri_unit")
                        }
                        gen_rec["nomor_seri_unit"] = current["_gen_sn"]
                        gen_rec["tipe_unit"] = current.get("_gen_tipe") or current.get("tipe_unit") or ""
                        if current.get("_gen_merk"):
                            gen_rec["merk_unit"] = current["_gen_merk"]
                        gen_sig = (
                            page["page"],
                            _serial_core(gen_rec.get("nomor_seri_unit") or ""),
                            _serial_core(gen_rec.get("nomor_seri_tabung") or ""),
                        )
                        if gen_sig not in existing_keys:
                            existing_keys.add(gen_sig)
                            results.append(gen_rec)
                for tmp_k in list(current.keys()):
                    if tmp_k.startswith("_"):
                        del current[tmp_k]
            current = {}
            quote_lines = []

        def consume_kv(k_raw: str, v_raw: str, raw_line: str) -> bool:
            nonlocal section
            v_clean = compact(v_raw).strip(" -–—:")
            if not v_clean or len(v_clean) > 120 or v_clean in ("-", "—", "N/A", "n/a"):
                return False
            if ignore_section or _is_measuring_tool_text(f"{k_raw} {v_clean}"):
                return False
            nk = norm(k_raw)
            if section == "tabung" and nk in (
                "merk",
                "merek",
                "pabrikan",
                "merkpabrikan",
                "merekpabrikan",
                "pabrikanmerk",
                "pabrikanmerek",
                "tipe",
                "type",
                "model",
                "tipemodel",
                "modeltipe",
                "modeltype",
                "typemodel",
                "noseri",
                "nomorseri",
                "sn",
                "serial",
                "serialno",
                "serialnumber",
            ):
                nk = f"{nk}tabung"
            if section == "generator":
                if nk in ("merkgenerator", "merekgenerator", "merk", "merek", "pabrikangenerator"):
                    current["_gen_merk"] = v_clean
                elif nk in ("tipegenerator", "typegenerator", "modelgenerator", "tipe", "type", "model"):
                    current["_gen_tipe"] = v_clean
                elif nk in ("noserigenerator", "nomorserigenerator", "sngenerator", "serialnumbergenerator", "noseri", "nomorseri", "sn"):
                    current["_gen_sn"] = v_clean
                else:
                    return False
                if raw_line.strip() and compact(raw_line) not in quote_lines:
                    quote_lines.append(compact(raw_line))
                return True
            field = _equipment_field_for_header(nk)
            if not field and nk not in _TIPE_SN_HEADERS and nk not in _MERK_TIPE_HEADERS and nk not in _MERK_TIPE_SN_HEADERS:
                return False
            if field == "nomor_seri_tabung":
                section = "tabung"
            if field in ("merk_unit", "nomor_seri_unit") and current.get(field) and norm(current[field]) != norm(v_clean):
                flush()
            allow_ov = "insersi" in nk or "insert" in nk
            _apply_equipment_cell(current, nk, v_clean, allow_overwrite=allow_ov)
            if raw_line.strip() and compact(raw_line) not in quote_lines:
                quote_lines.append(compact(raw_line))
            return True

        # Pre-join lines where a KV label wraps onto 2 lines (e.g. 'Merk Pesawat' / 'Sinar - X' / ': Hitachi'
        # or 'Tipe/model pesawat Gigi' / 'Intraoral' / ': Spectro 70X')
        # or ends with ':' before a single-token value on the next line.
        src_lines = raw_text.splitlines()
        joined_lines: list[str] = []
        li = 0
        while li < len(src_lines):
            cur = src_lines[li]
            cur_s = cur.strip()
            if (
                li + 2 < len(src_lines)
                and cur_s
                and ":" not in cur_s
                and re.match(r"^(?:merk|merek|tipe|type|model|tipe/model|model/tipe|no\.?\s*seri|nomor\s+seri)\s+pesawat(?:\s+[A-Za-z]{2,20})?\s*$", cur_s, re.I)
                and re.match(r"^(?:sinar[\s–-]*x|[A-Za-z][A-Za-z\-]{2,20})\s*$", src_lines[li + 1].strip(), re.I)
                and src_lines[li + 2].lstrip().startswith(":")
            ):
                val_s = src_lines[li + 2].lstrip()[1:].strip()
                joined_lines.append(f"{cur_s} {src_lines[li + 1].strip()} : {val_s}")
                li += 3
                continue
            if (
                li + 1 < len(src_lines)
                and cur_s
                and ":" not in cur_s
                and len(cur_s) <= 48
                and re.match(
                    r"^(?:merk|merek|tipe|type|model|tipe/model|model/tipe|no\.?\s*seri|nomor\s+seri)\s+(?:pesawat(?:\s+[A-Za-z][A-Za-z\-]{1,20}){0,3}|tabung|generator|unit)\s*$",
                    cur_s,
                    re.I,
                )
                and src_lines[li + 1].lstrip().startswith(":")
            ):
                val_s = src_lines[li + 1].lstrip()[1:].strip()
                consumed = 2
                if (
                    re.match(r"^(?:merk|merek)\b", cur_s, re.I)
                    and li + 2 < len(src_lines)
                    and src_lines[li + 2].strip()
                    and ":" not in src_lines[li + 2]
                    and not re.match(
                        r"^(?:merk|merek|tipe|type|model|tipe/model|model/tipe|no\.?\s*seri|nomor\s+seri|tahun|data|beda|arus|lokasi|kapasitas|tegangan)\b",
                        src_lines[li + 2].strip(),
                        re.I,
                    )
                    and len(src_lines[li + 2].strip()) <= 50
                ):
                    val_s = f"{val_s} {src_lines[li + 2].strip()}".strip()
                    consumed = 3
                joined_lines.append(f"{cur_s} : {val_s}")
                li += consumed
                continue
            if (
                ":" in cur
                and cur.rstrip().endswith(":")
                and li + 1 < len(src_lines)
                and re.match(r"^\s*[A-Za-z0-9][A-Za-z0-9._/-]{2,28}\s*$", src_lines[li + 1])
            ):
                joined_lines.append(f"{cur.rstrip()} {src_lines[li + 1].strip()}")
                li += 2
            else:
                joined_lines.append(cur)
                li += 1

        for raw_line in joined_lines:
            raw_stripped = raw_line.strip()
            line = compact(raw_line)
            if not line:
                continue
            if re.search(
                r"^\s*(?:\d+(?:\.\d+)*[.)]?\s+|[-•*]\s+)?(?:(?:Daftar|Tabel|Data|Spesifikasi)\s+(?:Alat\s+Ukur|Kolimator|Collimator)|Kolimator\b)",
                line,
                re.I,
            ):
                flush()
                ignore_section = True
                continue
            if re.search(
                r"^\s*(?:[-•*]|\d+(?:\.\d+)*[.)]?)?\s*(?:Data|Spesifikasi|Identitas)\s+(?:Unit\s+Pesawat|Pesawat(?:\s+Sinar[\s-]*X)?|Unit\s+\d+|Pesawat\s+\d+)\b",
                line,
                re.I,
            ):
                if current.get("nomor_seri_unit"):
                    flush()
                section = "unit"
                ignore_section = False
                continue
            elif re.search(
                r"^\s*(?:[-•*]|\d+(?:\.\d+)*[.)]?|[A-Za-z][.)]\s+)?(?:Data|Spesifikasi)\s+Generator\b",
                line,
                re.I,
            ):
                section = "generator"
                ignore_section = False
                continue
            elif re.search(
                r"^\s*(?:[-•*]|\d+(?:\.\d+)*[.)]?|[A-Za-z][.)]\s+)?(?:Data|Spesifikasi)\s+(?:Tabung(?:\s+Sinar[\s-]*X)?|X[\s-]*Ray\s+Tube|Insersi\s+Tabung)\b",
                line,
                re.I,
            ):
                section = "tabung"
                ignore_section = False
                continue

            segments = inline_split_re.split(line)
            matched_any = False
            for seg in segments:
                m = kv_line_re.match(seg)
                if m and consume_kv(compact(m.group(1)), m.group(2), raw_line):
                    matched_any = True
            if not matched_any:
                sm = kv_space_re.match(raw_stripped)
                if sm and consume_kv(compact(sm.group(1)), sm.group(2), raw_line):
                    matched_any = True
                else:
                    im = re.match(
                        r"^\s*(Nomor\s+seri\s+insersi(?:\s+tabung(?:\s+sinar[\s-]*x)?)?)\s+([A-Za-z0-9][A-Za-z0-9._/-]{2,})\s*$",
                        line,
                        re.I,
                    )
                    if im and consume_kv(im.group(1), im.group(2), raw_line):
                        matched_any = True
            if matched_any:
                non_kv_streak = 0
            else:
                non_kv_streak += 1
                if non_kv_streak >= 8:
                    flush()
        flush()

    # Link standalone tube-only record on page p+1 to immediately preceding unit-only record on page p (e.g. split table).
    for idx in range(1, len(results)):
        prev, cur = results[idx - 1], results[idx]
        if (
            cur.get("page") == (prev.get("page") or -9) + 1
            and prev.get("nomor_seri_unit")
            and not prev.get("nomor_seri_tabung")
            and cur.get("nomor_seri_tabung")
            and not cur.get("nomor_seri_unit")
            and prev.get("attachment_page") == cur.get("attachment_page")
        ):
            cur["nomor_seri_unit"] = prev["nomor_seri_unit"]
    return results


def grounded(records, pages, kind):
    sources = {p["page"]: p for p in pages}
    valid = []
    for record in records:
        if not isinstance(record, dict) or type(record.get("page")) is not int:
            continue
        source = sources.get(record["page"])
        if not source:
            continue
        quote = compact(record.get("quote"))
        if len(norm(quote)) < 8 or norm(quote) not in norm(source["text"]):
            continue
        fields = {
            key: compact(record[key])
            for key in llm.FIELDS[kind]
            if isinstance(record.get(key), str)
            and norm(record[key])
            and norm(record[key]) in norm(quote)
        }
        for key in ("institution_address", "project_address", "location"):
            if key in fields and not re.search(
                ADDRESS,
                fields[key],
                re.I,
            ):
                fields.pop(key)
        for key in ("project_address", "location"):
            if key in fields and (
                re.search(OFFICE_LABEL, record.get("quote", ""), re.I)
                or office_address(fields[key], source["text"])
            ):
                fields.pop(key)
        anchor = kind == "identity" or bool(
            fields.get("name")
            if kind == "personnel"
            else fields.get("nomor_seri_unit") or fields.get("nomor_seri_tabung")
        )
        if fields and anchor:
            valid.append({**fields, "page": record["page"], "quote": quote, "method": "llm"})
    return valid


_PROSE_LOC_RE = re.compile(
    r"\b(?:alamat|lokasi\s+(?:pemanfaatan|proyek|penyimpanan|fasilitas|kegiatan))\b"
    r"(?:[^:\n.]|(?<=\b(?:PT|CV))\.)"
    r"{0,80}?\b(?:berada|berlokasi|terletak)\s+di\s+(?=(?:jl|jln|jalan)\b)"
    r"((?:[^.\n]|(?<=\b(?:Jl|No|PT|CV|Gd|Gg|Lt))\.|(?<=\b(?:Jln|Kec|Kab|Kel|Gdg|Kav))\.|(?<=\bKomp)\.|\.(?=[a-z0-9]))+)",
    re.I,
)
_ORG_PROSE_LOC_RE = re.compile(
    r"\b("
    + INSTITUTION
    + r"\.?\s+[A-Z0-9][^.\n]{2,80}?)\s+"
    r"(?:merupakan\s+(?:perusahaan|instansi|badan\s+usaha)\s+yang\s+)?"
    r"(?:berada|berlokasi|terletak|berkedudukan|beralamat)\s+di\s+"
    r"((?:jl|jln|jalan)\b\.?\s+(?:[^.\n]|\.(?=\s|[a-z0-9])){5,200}?)"
    r"(?=\s+(?:dengan\s+bidang|yang\s+meliputi|yang\s+bergerak|untuk\s+)|\s*\.|$)",
    re.I,
)


_HEADER_RIGHT_COL_RE = re.compile(
    r"\s+(?:Revisi\b(?:\s+Ke[-\s]*\d+)?\s*:|"
    r"Hal(?:aman)?\s*:|"
    r"No(?:mor)?\.?\s*Dok(?:umen)?\s*:|"
    r"(?:Tanggal|Date)\s*:|"
    r"Halaman\s+\d+(?:\s+dari\s+\d+)?\b|"
    r"Halaman\s+(?:Cover|Sampul)\b|"
    r"Page\s+\d+\b).*$",
    re.I,
)
_ADDR_TRAILING_NOISE_RE = re.compile(
    r"(?:\s+|(?<=[.,]))(?:Telp\.?|Telepon|HP\.?|Fax|Email|E-mail|Website|Web|"
    r"TAHUN\s+\d{4}|LEMBAR\s+PENGESAHAN|HALAMAN\s+(?:PENGESAHAN|PERNYATAAN)|"
    r"PEMERINTAH\b|PEMEGANG\s+IZIN\b|"
    r"Merk\b|Merek\b|Model(?:/Tipe)?\b|Tipe(?:/Model)?\b|Pabrikan\b|"
    r"No(?:mor)?\.?\s*Seri\b|Serial\b)\s*(?::|\(|\b\d|[A-Za-z]).*$|"
    r"\s+(?:\d+\s+)?[A-Za-z0-9.-]+\.(?:com|co\.id|go\.id|ac\.id|or\.id|net|org)\b.*$",
    re.I,
)
_VENDOR_INST_CONTEXT_RE = re.compile(
    r"\b(?:laporan\s+hasil\s+uji|sertifikat\s+kalibrasi|kalibrator|lembaga\s+uji|"
    r"penguji|importir|pabrikan|manufacturer|supplier|vendor|distributor)\b",
    re.I,
)


def _strip_identity_line_noise(line: str, *, for_institution: bool = False) -> str:
    cleaned = _HEADER_RIGHT_COL_RE.sub("", compact(line))
    if not for_institution:
        cleaned = _ADDR_TRAILING_NOISE_RE.sub("", cleaned)
    else:
        cleaned = re.sub(
            r"\s+(?:Telp\.?|Telepon|HP\.?|Fax|Email|E-mail|Website|Revisi(?:\s*:|\s+Ke))\b.*$",
            "",
            cleaned,
            flags=re.I,
        )
    return compact(cleaned).strip(" ,;:-")


def native_identity(pages):
    records = []
    for page in pages:
        if toc(page["text"]):
            continue
        source = (
            page["text"]
            if page.get("method") == "ocr"
            else (page.get("native_text") or page["text"])
        )
        lines = [compact(s) for s in source.splitlines() if s.strip()]
        is_vendor_page = page["page"] > 3 and bool(_VENDOR_INST_CONTEXT_RE.search(source[:1200]))
        found_page_addr = False
        for i, line in enumerate(lines):
            institution_raw = re.sub(
                r"^(?:Nama\s+)?(?:Instansi|Perusahaan)\s*:\s*", "", line, flags=re.I
            )
            institution = _strip_identity_line_noise(institution_raw, for_institution=True)
            identity_context = page["page"] <= 3 or bool(
                re.search(
                    r"identitas|profil|nama\s+(?:instansi|perusahaan)|alamat\s*:", source, re.I
                )
            )
            prose = re.search(
                r"\b(?:merupakan|adalah|saat|telah|akan|memiliki|mempunyai|berkomitmen|"
                r"berupaya|memastikan|berprinsip|menyusun|menyelenggarakan|melindungi|"
                r"melakukan|menggunakan|menetapkan|bertanggung|menerapkan|terbagi|mengatur|"
                r"wajib|harus|pelaksanaan)\b",
                institution,
                re.I,
            )
            is_vendor_line = is_vendor_page or bool(
                i > 0 and _VENDOR_INST_CONTEXT_RE.search(lines[i - 1] + " " + line)
            )
            if (
                identity_context
                and not is_vendor_line
                and not prose
                and re.match(r"^" + INSTITUTION + r"\.?\s+\S", institution, re.I)
                and len(institution) < 150
            ):
                records.append(
                    {
                        "institution": institution.rstrip(".")
                        if not re.search(r"\b(?:tbk|ltd|inc|corp)\.$", institution, re.I)
                        else institution,
                        "page": page["page"],
                        "quote": line,
                        "method": page.get("method", "text"),
                    }
                )
            project = re.search(PROJECT_LABEL + r"\s*:?\s*(.+)$", line, re.I)
            prose_loc = None
            if project:
                address = project.group(1)
                has_addr_label = True
            else:
                stripped = re.sub(
                    r"^(?:Alamat(?:\s+(?:Proyek|Lokasi\s+Pemanfaatan))?|Lokasi\s+(?:Proyek|Pemanfaatan))\s*:\s*",
                    "",
                    line,
                    flags=re.I,
                )
                has_addr_label = stripped != line
                address = stripped
                if not has_addr_label:
                    prose_loc = _PROSE_LOC_RE.search(line)
                    if prose_loc and re.search(ADDRESS, prose_loc.group(1), re.I):
                        address = compact(prose_loc.group(1)).strip(" .")
                        has_addr_label = True
            if re.search(r"\bradiografer\s+tingkat\b", address, re.I):
                continue
            unlabeled_match = None
            if not has_addr_label and identity_context:
                unlabeled_match = re.match(
                    r"^(?:jl|jalan|jln|komplek[s]?|komp|kawasan|gedung|ruko|outlet|cabang)\b\.?\s+[A-Za-z0-9]",
                    address,
                    re.I,
                )
                if (
                    not unlabeled_match
                    and page.get("method") == "ocr"
                    and page["page"] <= 3
                ):
                    # On scanned cover/header pages, short left-column logo text can precede `Jl`/`Jalan` on the same line.
                    embedded = re.search(
                        r"^([^\n]{1,24}?)\s+((?:jl|jalan|jln)\b\.?\s+[A-Za-z0-9].+)$",
                        address,
                        re.I,
                    )
                    if embedded:
                        prefix = embedded.group(1).strip()
                        if (
                            len(prefix.split()) <= 3
                            and not re.search(
                                r"\b(?:di|ke|dari|pada|untuk|tentang|kawasan|area|lokasi|berlokasi|berada|terletak|kantor)\b",
                                prefix,
                                re.I,
                            )
                        ):
                            address = embedded.group(2)
                            unlabeled_match = embedded
            unlabeled_admin_postal = False
            if not has_addr_label and not unlabeled_match and identity_context and page["page"] <= 3:
                lookahead_addr = address + (" " + lines[i + 1] if i + 1 < len(lines) else "")
                if (
                    address.count(",") >= 2
                    and re.search(r"\b[1-9]\d{4}\b", lookahead_addr)
                    and not re.match(r"^(?:no\.?|nomor|tanggal|date|revisi|hal(?:aman)?|telp|telepon|fax|e-?mail|website|bab|" + INSTITUTION + r")\b", address, re.I)
                    and not re.search(r"(?:@|\b(?:telp\.?|telepon|fax|www\.|http|revisi|halaman|tanggal)\b)", address, re.I)
                    and re.search(r"^[A-Za-z][A-Za-z0-9\s.,'\-/]+$", address)
                    and len(address.split()) <= 16
                ):
                    unlabeled_admin_postal = True
            unlabeled_ok = (
                identity_context
                and (bool(unlabeled_match) or unlabeled_admin_postal)
                and not re.search(
                    r"\b(?:merupakan|adalah|saat|telah|akan|memiliki|mempunyai|melakukan|menggunakan|menetapkan|bertanggung|menerapkan|harus|wajib|evakuasi|personel|personil|pekerja|radiografer|apabila)\b|[•●]",
                    address,
                    re.I,
                )
            )
            if (re.match(ADDRESS, address, re.I) or unlabeled_admin_postal) and (has_addr_label or unlabeled_ok):
                # Explicit office addresses must not become project addresses.
                previous = lines[i - 1] if i else ""
                if re.search(OFFICE_LABEL, line + "\n" + previous, re.I) and not project:
                    continue
                address = _strip_identity_line_noise(address)
                if not prose_loc:
                    for following in lines[i + 1 : i + 5]:
                        cleaned_follow = _strip_identity_line_noise(following)
                        if (
                            re.search(PROJECT_LABEL + "|" + OFFICE_LABEL, following, re.I)
                            or re.search(r"\b\d{5}\b", address)
                            or re.match(
                                r"No\b|Page\b|Hal(?:aman)?\b|Revisi\b|Tanggal\b|Date\b|BAB\b|Tahun\s+\d{4}|"
                                r"(?:Nama|Nomor|Telp|Telepon|Fax|HP|Email|Website|Alamat|Jabatan|Merk|Merek|Model|Tipe|Pabrikan|Serial)\b|"
                                r"(?:Lembar|Halaman)\s+(?:Pengesahan|Pernyataan)|Pernyataan\s+Kebijakan|Pemerintah\b|\d+\.\d+\s",
                                following,
                                re.I,
                            )
                            or re.search(
                                r"\b(?:merupakan|adalah|harus|wajib|evakuasi|personel|radiografer|prosedur|dokumen\s+sistem|program\s+proteksi|ndt\s+inspection)\b|[•●]",
                                following,
                                re.I,
                            )
                            or re.match(r"^" + INSTITUTION + r"\b", following, re.I)
                        ):
                            break
                        if cleaned_follow:
                            address += " " + cleaned_follow
                address = _strip_identity_line_noise(address)
                if not address or office_address(address, source):
                    continue
                found_page_addr = True
                records.append(
                    {
                        "project_address": address,
                        "page": page["page"],
                        "quote": address,
                        "method": page.get("method", "text"),
                    }
                )
        if not found_page_addr:
            compact_source = compact(source)
            wrapped_loc = _PROSE_LOC_RE.search(compact_source)
            if wrapped_loc:
                addr = compact(wrapped_loc.group(1)).strip(" .")
                if (
                    re.search(ADDRESS, addr, re.I)
                    and not re.search(r"\bradiografer\s+tingkat\b", addr, re.I)
                    and not office_address(addr, source)
                ):
                    records.append(
                        {
                            "project_address": addr,
                            "page": page["page"],
                            "quote": addr,
                            "method": page.get("method", "text"),
                        }
                    )
                    found_page_addr = True
            if not found_page_addr:
                org_loc = _ORG_PROSE_LOC_RE.search(compact_source)
                if org_loc:
                    org_name = re.sub(r",?\s*\byang$", "", compact(org_loc.group(1)).strip(" ,."), flags=re.I)
                    addr = compact(org_loc.group(2)).strip(" ,.")
                    if (
                        re.search(ADDRESS, addr, re.I)
                        and not re.search(r"\bradiografer\s+tingkat\b", addr, re.I)
                        and not office_address(addr, source)
                    ):
                        records.append(
                            {
                                "institution": org_name,
                                "project_address": addr,
                                "page": page["page"],
                                "quote": compact(org_loc.group(0)),
                                "method": page.get("method", "text"),
                            }
                        )
    return records


def _candidate_page_score(kind: str, text: str) -> int:
    score = 0
    if re.search(
        r"lampiran\b|daftar\s+(?:nama\s+)?(?:person[ei]l|pengguna|alat|pesawat)",
        text,
        re.I,
    ):
        score += 100
    if re.search(
        r"no\.?\s*sib\b|srp\s+x\b|tabel\s+x.ray\s+tube|sn\s*(?:unit|tabung)\b|no(?:mor)?\.?\s*seri\b|"
        r"(?:spesifikasi|data)\s+pesawat|pesawat\s+sinar\s*[- ]?x\b",
        text,
        re.I,
    ):
        score += 60
    if kind == "equipment" and re.search(
        r"\b(?:merk|merek)\b.{0,80}\b(?:tipe|type|model)\b",
        text,
        re.I,
    ):
        score += 40
    if kind == "equipment" and re.search(
        r"daftar\s+alat\s+ukur|sertifikat\s+kalibrasi",
        text,
        re.I,
    ):
        score -= 150
    return score


def _has_real_tube_cue(text: str) -> bool:
    """Detect real tube equipment specifications while ignoring generic prose and glossary entries."""
    filtered_lines = []
    for line in str(text or "").splitlines():
        if re.search(r"s-tube|guide\s+tube", line, re.I):
            continue
        if re.match(r"^\s*X-?Ray\s+Tube\s*(?:\([^)]*\))?\s*:", line, re.I):
            continue
        filtered_lines.append(line)
    return bool(
        re.search(
            r"\b(?:merk|merek|tipe|type|model|no(?:mor)?\.?\s*seri|s/?n|serial)\s+(?:insersi\s+)?(?:tabung|tube)\b|"
            r"\btabel\s+x[- ]?ray\s+tube\b|\binsersi\s+tabung\b|\bx-?tube\b|"
            r"\b(?:tabung|tube)\s*(?:sinar[- ]?x\s*)?(?::|\|)\s*[A-Za-z0-9]",
            "\n".join(filtered_lines),
            re.I,
        )
    )


def _equipment_linked(expected, record):
    for k in ("nomor_seri_unit", "nomor_seri_tabung"):
        if expected.get(k) and norm(expected[k]) == norm(record.get(k)):
            return True
    for k in ("nomor_seri_unit", "nomor_seri_tabung"):
        exp_core = _serial_core(expected.get(k))
        rec_core = _serial_core(record.get(k))
        if len(exp_core) >= 4 and exp_core == rec_core:
            return True
    return False


_PERSONNEL_ROLE_CUE_RE = re.compile(
    r"\b(?:ppr|petugas\s+proteksi(?:\s+radiasi)?|operator|radiografer|ahli\s+radiografi|pksr|"
    r"dokter\s+spesialis\s+radiologi|dokter\s+umum|fisikawan\s+medik|sp\.?\s*rad|"
    r"pekerja\s+radiasi|teknisi|supervisor|analis)\b",
    re.I,
)
_PERSONNEL_SECTION_CUE_RE = re.compile(
    r"^\s*(?:[-•*]|\d+(?:\.\d+)*[.)]?)?\s*(?:daftar\s+(?:nama\s+)?person[ei]l|data\s+person[ei]l|"
    r"daftar\s+pekerja\s+radiasi|daftar\s+petugas|person[ei]l\s+(?:yang\s+terlibat|radiasi)|"
    r"petugas\s+proteksi\s+radiasi|pekerja\s+radiasi)\s*:?\s*$",
    re.I,
)
_NON_PERSON_NAME_RE = re.compile(
    r"\b(?:pt|cv|rs|rsud|klinik|universitas|institut|perusahaan|instansi|fasilitas|"
    r"adalah|merupakan|harus|wajib|untuk|dengan|pada|yang|sebagai)\b",
    re.I,
)


def _kv_personnel_records(pages: list[dict], existing: list[dict] | None = None) -> list[dict]:
    """Deterministic key-value and bullet-list extractor for personnel without table borders."""
    from .identity import person_key

    existing_keys = {
        (r.get("page"), person_key(r.get("name")), norm(r.get("role") or ""))
        for r in (existing or [])
        if r.get("name")
    }
    kv_line_re = re.compile(
        r"^\s*(?:[-•*]|\d+[.)]|[a-z][.)]\s)?\s*([A-Za-z][A-Za-z0-9 /&().-]{1,40}?)\s*(?::|=|\|)\s*(.+?)\s*$"
    )
    list_item_re = re.compile(
        r"^\s*(?:[-•*]|\d+[.)])\s*([A-Za-z][A-Za-z .'-]{2,64}?)\s*(?:\(([^()]+)\)|[-–—:]\s*([A-Za-z][^;\n]{1,60}))\s*$"
    )
    results = []
    for page in pages:
        raw_text = page["text"]
        if toc(raw_text):
            continue
        current: dict = {}
        quote_lines: list[str] = []
        group_role = ""
        in_personnel_list = False
        non_match_streak = 0

        def flush():
            nonlocal current, quote_lines
            name = compact(current.get("name"))
            if name and (current.get("role") or current.get("location")):
                key_sig = (page["page"], person_key(name), norm(current.get("role") or ""))
                quote = compact(" ".join(quote_lines))
                if key_sig not in existing_keys and quote:
                    existing_keys.add(key_sig)
                    current.update(page=page["page"], quote=quote[:900], method="kv")
                    results.append(current)
            current = {}
            quote_lines = []

        for raw_line in raw_text.splitlines():
            line = compact(raw_line)
            if not line:
                non_match_streak += 1
                if non_match_streak >= 3:
                    flush()
                    in_personnel_list = False
                continue
            role_hdr = re.match(
                r"^\s*(?:\d+(?:[.)]\s*|\s+))?((?:dokter\s+spesialis\s+radiologi|dokter\s+umum|fisikawan\s+medik|"
                r"petugas\s+proteksi(?:\s+radiasi)?|radiografer)[^:\n\-–—()]{0,55}?)\s*:?\s*$",
                line,
                re.I,
            )
            if role_hdr:
                flush()
                in_personnel_list = True
                group_role = compact(role_hdr.group(1).split("/")[0])
                current["role"] = group_role
                quote_lines.append(line)
                non_match_streak = 0
                continue
            if _PERSONNEL_SECTION_CUE_RE.search(line):
                in_personnel_list = True
                non_match_streak = 0
                continue

            m = kv_line_re.match(line)
            if m:
                k_raw, v_raw = compact(m.group(1)), compact(m.group(2)).strip(" -–—:")
                nk = norm(k_raw)
                field = PERSONNEL_ALIASES.get(nk)
                if field and v_raw and len(v_raw) <= 120 and v_raw not in ("-", "—", "N/A", "n/a"):
                    if field == "name" and (
                        re.search(r"\d", v_raw) or _NON_PERSON_NAME_RE.search(v_raw)
                    ):
                        continue
                    if field == "name" and current.get("name") and norm(current["name"]) != norm(v_raw):
                        flush()
                    if field == "name" and group_role and not current.get("role"):
                        current["role"] = group_role
                        quote_lines.append(group_role)
                    if not current.get(field):
                        current[field] = v_raw
                    if line not in quote_lines:
                        quote_lines.append(line)
                    non_match_streak = 0
                    continue

            if in_personnel_list and re.match(
                r"^(?:pendidikan(?:\s+terakhir)?|nomor\s+(?:STR|SIB|SIP|NPR)|"
                r"masa\s+berlaku(?:\s+\w+)?|STR|SIB|SIP|NPR)\s*[:|=]", line, re.I,
            ):
                non_match_streak = 0
                continue

            if in_personnel_list:
                lm = list_item_re.match(line)
                if lm:
                    name = compact(lm.group(1))
                    role = compact(lm.group(2) or lm.group(3))
                    if (
                        name
                        and role
                        and not re.search(r"\d", name)
                        and not _NON_PERSON_NAME_RE.search(name)
                        and 1 <= len(name.split()) <= 6
                        and _PERSONNEL_ROLE_CUE_RE.search(role)
                    ):
                        key_sig = (page["page"], person_key(name), norm(role))
                        if key_sig not in existing_keys:
                            existing_keys.add(key_sig)
                            results.append(
                                {
                                    "name": name,
                                    "role": role,
                                    "page": page["page"],
                                    "quote": line,
                                    "method": "kv",
                                }
                            )
                        non_match_streak = 0
                        continue

            if re.match(
                r"^(?:BAB\s+[IVX\d]+\b|\d+(?:\.\d+)+\.?\s+|\d+[.)]\s+[A-Za-z]|"
                r"(?:disahkan|disetujui|ditetapkan|mengetahui)\b)", line, re.I,
            ):
                flush()
                group_role = ""
                in_personnel_list = False
            non_match_streak += 1
            if non_match_streak >= (5 if current.get("role") else 3):
                flush()
                group_role = ""
                in_personnel_list = False
        flush()
    return results


def extract_records(path, pages, application=None):
    warnings = []
    records = table_records(path, pages)
    records["personnel"].extend(_kv_personnel_records(pages, records["personnel"]))
    records["equipment"].extend(_kv_equipment_records(pages, records["equipment"]))
    records["identity"] = native_identity(pages)
    records["identity"].extend(
        {
            "project_address": r["location"],
            "page": r["page"],
            "quote": r["quote"],
            "method": r["method"],
        }
        for r in records["equipment"]
        if r.get("location")
    )
    selectors = {
        "personnel": lambda p: (
            bool(
                re.search(
                    r"daftar\s+nama\s+person|data\s+person|nama\s+jenis\s+pekerjaan|petugas|operator|personel|personil",
                    p["text"],
                    re.I,
                )
            )
            and not (
                not re.search(
                    r"daftar|data\s+person|no\.?\s*sib|jabatan|keahlian|klasifikasi|ppr|pekerja\s+radiasi|:|\b(?:petugas|operator)\s+[A-Z][a-z]+",
                    p["text"],
                    re.I,
                )
                and re.search(
                    r"\b(?:petugas|operator|person[ei]l)\s+(?:wajib|harus|yang|dapat|akan|telah|melakukan|bertanggung)\b",
                    p["text"],
                    re.I,
                )
            )
        ),
        "equipment": lambda p: bool(
            re.search(
                r"tabel\s+x.ray\s+tube|SN\s*(?:Unit|Tabung)|no(?:mor)?\.?\s*seri|serial(?:\s*(?:number|no))?|"
                r"\bS/?N\b|(?:data|daftar|spesifikasi|identitas|tabel|inventaris|lampiran)\s+(?:pesawat|peralatan|alat\s+kerja|x-?ray|srp|sumber)|"
                r"pesawat\s+sinar\s*[- ]?x|\b(?:merk|merek)\b.{0,80}\b(?:tipe|type|model)\b.{0,120}\b(?:seri|s/?n|serial)\b",
                p["text"],
                re.I,
            )
        ),
    }
    for kind in ("identity", "personnel", "equipment"):
        required = [key for key in llm.FIELDS[kind] if key != "location"]

        def complete():
            if kind == "identity":
                return all(any(r.get(key) for r in records[kind]) for key in required)
            # Form values only trigger retrieval; they are never sent as document facts to Qwen.
            for expected in (application or {}).get(kind, []):
                if kind == "personnel":
                    linked = [
                        r
                        for r in records[kind]
                        if r.get("name")
                        and person_similarity(expected.get("nama"), r["name"]) >= 0.72
                    ]
                else:
                    linked = [r for r in records[kind] if _equipment_linked(expected, r)]
                if not linked or any(not any(r.get(key) for r in linked) for key in required):
                    return False
            # If the form names records, only those records determine whether another
            # costly LLM pass is needed. Unrelated branch rows may be incomplete.
            if (application or {}).get(kind):
                return True
            return bool(records[kind]) and all(
                all(r.get(key) for key in required) for r in records[kind]
            )

        if complete():
            continue
        if kind == "identity":
            missing_fields = [key for key in required if not any(r.get(key) for r in records[kind])]
            selected = ranked_identity_pages(pages, missing_fields, toc_fn=toc)
            if not selected:
                selected = [p for p in pages if not toc(p["text"]) and p["text"].strip()][:1]
            max_calls = 2
            window_chars = 4500
        else:
            select = selectors[kind]
            selected = [p for p in pages if not toc(p["text"]) and select(p)]
            max_calls = 3
            if kind == "personnel" and (application or {}).get("personnel"):
                missing_tokens: list[str] = []
                for expected in application["personnel"]:
                    linked = [
                        r
                        for r in records["personnel"]
                        if r.get("name")
                        and person_similarity(expected.get("nama"), r["name"]) >= 0.72
                    ]
                    if not linked or any(not any(r.get(k) for r in linked) for k in required):
                        raw_tokens = [
                            norm(t)
                            for t in re.findall(r"[A-Za-z]+", expected.get("nama") or "")
                            if norm(t) not in {"prof", "drs", "drg", "apt", "ssi", "msc", "phd"}
                        ]
                        long_tokens = [t for t in raw_tokens if len(t) >= 4]
                        missing_tokens.extend(long_tokens or [t for t in raw_tokens if len(t) >= 3])
                if missing_tokens:
                    non_toc_norm = [norm(p["text"]) for p in pages if not toc(p["text"])]
                    if not any(tok in txt for txt in non_toc_norm for tok in missing_tokens):
                        selected = [
                            p
                            for p in selected
                            if re.search(
                                r"(?i:daftar\s+nama\s+person|data\s+person|tabel\s+.*?(?:petugas|person[ei]l)|"
                                r"lampiran\s+.*?(?:petugas|person[ei]l))|"
                                r"\b(?i:petugas)\s+(?!proteksi\s+radiasi\b|yang\b|wajib\b|harus\b|dapat\b|akan\b|telah\b|adalah\b|tersebut\b|radiasi\b|perawatan\b|lain\b)[A-Z][a-z]+",
                                p["text"],
                            )
                        ]
                        max_calls = 1
                    else:
                        selected = [
                            p
                            for p in selected
                            if any(tok in norm(p["text"]) for tok in missing_tokens)
                            or re.search(
                                r"daftar\s+nama\s+person|data\s+person|tabel\s+.*?(?:petugas|person[ei]l)|"
                                r"lampiran\s+.*?(?:petugas|person[ei]l)",
                                p["text"],
                                re.I,
                            )
                        ]
            expected_serials = []
            unit_complete = False
            if kind == "equipment" and (application or {}).get("equipment"):
                expected_serials = [
                    sc
                    for e in application["equipment"]
                    for k in ("nomor_seri_unit", "nomor_seri_tabung")
                    for sc in (_serial_core(e.get(k)),)
                    if len(sc) >= 4
                ]
                # If all unit fields are already complete for every expected device and only tube
                # fields are missing, skip candidate pages without real tube cues.
                unit_complete = True
                for expected in application["equipment"]:
                    linked = [r for r in records["equipment"] if _equipment_linked(expected, r)]
                    if not linked or any(
                        not any(r.get(uk) for r in linked)
                        for uk in ("merk_unit", "tipe_unit", "nomor_seri_unit")
                    ):
                        unit_complete = False
                        break
                if unit_complete:
                    selected = [p for p in selected if _has_real_tube_cue(p["text"])]
            incomplete_pages = {
                r["page"] for r in records[kind] if any(not r.get(k) for k in required)
            }
            if (
                kind == "equipment"
                and unit_complete
                and incomplete_pages
                and not any(
                    p["page"] not in incomplete_pages
                    and (
                        (expected_serials and any(sc in norm(p["text"]) for sc in expected_serials))
                        or re.search(r"\b(?:merk|merek|pabrikan)\s+tabung\b", p["text"], re.I)
                    )
                    for p in selected
                )
            ):
                max_calls = 1
            selected.sort(
                key=lambda p: (
                    p["page"] not in incomplete_pages,
                    not (
                        kind == "equipment"
                        and expected_serials
                        and any(sc in norm(p["text"]) for sc in expected_serials)
                    ),
                    -_candidate_page_score(kind, p["text"]),
                    p["page"],
                )
            )
            window_chars = 12000
        covered = set()
        calls = 0
        for page in selected:
            if page["page"] in covered:
                continue
            if calls >= max_calls:
                break
            # Bounded source window with independent page evidence; no silent truncation.
            text = page["text"]
            if len(text) > 12000:
                warnings.append(
                    f"Halaman {page['page']}: teks terlalu panjang untuk ekstraksi Qwen; perlu tinjauan."
                )
                continue
            try:
                window = adjacent_window(page, pages, max_chars=window_chars)
                calls += 1
                proposed = llm.extract(kind, window)
                covered.update(p["page"] for p in window)
                accepted = grounded(proposed, window, kind)
                records[kind].extend(accepted)
                if len(accepted) != len(proposed):
                    warnings.append(
                        f"Halaman {page['page']}: sebagian keluaran Qwen tidak didukung kutipan dan diabaikan."
                    )
                if complete():
                    break
            except Exception as exc:
                warnings.append(
                    f"Ekstraksi Qwen {kind} belum selesai ({type(exc).__name__}); data yang belum terbaca perlu diperiksa."
                )
                break
        if any(p["page"] not in covered for p in selected) and not complete():
            warnings.append(
                f"Ekstraksi Qwen {kind} dibatasi {max_calls} halaman kandidat; bagian lain perlu ditinjau."
            )
    return records, warnings


def _metadata_date_key(value):
    months = {
        month: str(index)
        for index, month in enumerate(
            "januari februari maret april mei juni juli agustus september oktober november desember".split(),
            1,
        )
    }
    value = compact(value).lower()
    for month, index in months.items():
        value = re.sub(rf"\b{month}\b", index, value)
    parts = re.findall(r"\d+", value)
    return "-".join(str(int(p)) for p in parts[::-1]) if len(parts) == 3 else norm(value)


_OCR_DIGIT_TRANS = str.maketrans("OoIl|", "00111")


def _ocr_digit_tokens_normalize(value: str) -> str:
    def repl(match):
        token = match.group(0)
        return token.translate(_OCR_DIGIT_TRANS) if re.search(r"\d", token) else token

    return re.sub(r"(?<![A-Za-z0-9])[0-9OoIl|]+(?![A-Za-z0-9])", repl, str(value or ""))


def _ocr_number_digits(value: str) -> tuple[str, ...]:
    return tuple(re.findall(r"\d+", _ocr_digit_tokens_normalize(value)))


def _ocr_glitch_count(value: str) -> int:
    count = 0
    for match in re.finditer(r"(?<![A-Za-z0-9])[0-9OoIl|]+(?![A-Za-z0-9])", str(value or "")):
        token = match.group(0)
        if re.search(r"\d", token):
            count += sum(1 for ch in token if ch in "OoIl|")
    return count


def _same_number_cluster(a: str, b: str) -> bool:
    da, db = _ocr_number_digits(a), _ocr_number_digits(b)
    if not da or da != db:
        return False
    na, nb = norm(_ocr_digit_tokens_normalize(a)), norm(_ocr_digit_tokens_normalize(b))
    if not na or not nb:
        return False
    return na == nb or SequenceMatcher(None, na, nb).ratio() >= 0.82


def _select_metadata(candidates, expected, key):
    if not candidates:
        return []
    # Prefer header/early pages (1-3) when available, while still retaining genuine header conflicts across doc pages.
    has_early_header = any(c["page"] <= 3 and c["label_score"] >= 70 for c in candidates)
    if has_early_header:
        filtered = [c for c in candidates if c["page"] <= 3 or not c.get("attachment_page")]
        if filtered:
            candidates = filtered
    if key != "number":
        scoped = [c for c in candidates if not c.get("attachment_page")]
        if scoped:
            candidates = scoped
        for candidate in candidates:
            candidate["identity"] = _metadata_date_key(candidate["value"])
            candidate["score"] = candidate["label_score"]
        best = max(candidate["score"] for candidate in candidates)
        selected = [candidate for candidate in candidates if candidate["score"] == best]
        # Prefer early header pages if there's an unlabelled tie, while keeping genuine different header dates.
        unique = {}
        for item in sorted(selected, key=lambda c: c["page"]):
            unique.setdefault(item["identity"], item)
        return list(unique.values())

    per_page = {}
    for candidate in candidates:
        identity = norm(candidate["value"])
        if not identity:
            continue
        pk = (candidate["page"], identity)
        prev = per_page.get(pk)
        cand_rank = (candidate["label_score"], bool(candidate.get("from_native")))
        if not prev or cand_rank > (prev["label_score"], bool(prev.get("from_native"))):
            per_page[pk] = {**candidate, "identity": identity, "score": candidate["label_score"]}
    deduped = list(per_page.values())
    if not deduped:
        return []
    # Drop OCR-only candidates on a page when a native candidate on the same page
    # with equal label_score matches after OCR homoglyph normalization (e.g. XI vs X1).
    _hmap = str.maketrans({"l": "i", "1": "i", "0": "o"})
    native_by_page_score = {
        (c["page"], c["label_score"], c["identity"].translate(_hmap))
        for c in deduped
        if c.get("from_native")
    }
    if native_by_page_score:
        deduped = [
            c
            for c in deduped
            if c.get("from_native")
            or (c["page"], c["label_score"], c["identity"].translate(_hmap)) not in native_by_page_score
        ]

    best = max(c["score"] for c in deduped)
    top = [c for c in deduped if c["score"] == best]
    clusters = []
    for item in top:
        matched = next(
            (cl for cl in clusters if any(_same_number_cluster(item["value"], m["value"]) for m in cl)),
            None,
        )
        if matched is not None:
            matched.append(item)
        else:
            clusters.append([item])

    # Pull in lower-scored native cluster mates only if the top cluster itself has no native variant.
    for cluster in clusters:
        if any(m.get("from_native") for m in cluster):
            continue
        for item in deduped:
            if item["score"] < best and item.get("from_native") and any(
                _same_number_cluster(item["value"], m["value"]) for m in cluster
            ):
                cluster.append(item)

    exp_norm = norm(expected) if expected else ""
    selected = []
    for cluster in clusters:
        freq = Counter(m["identity"] for m in cluster)
        rep = max(
            cluster,
            key=lambda c: (
                bool(c.get("from_native")),
                bool(exp_norm) and c["identity"] == exp_norm,
                freq[c["identity"]],
                len(re.findall(r"[/.-]", c["value"])) - _ocr_glitch_count(c["value"]),
                -c["page"],
            ),
        )
        selected.append(rep)
    # If an OCR-only outlier on 1 page conflicts with a repeating kop consensus (freq >= 5)
    # of a similar document code in the same document, drop the OCR outlier.
    if len(selected) > 1:
        cluster_freqs = [sum(1 for c in deduped if _same_number_cluster(c["value"], s["value"])) for s in selected]
        kept = []
        for idx, item in enumerate(selected):
            if not item.get("from_native") and cluster_freqs[idx] == 1:
                sub = item["identity"]
                superseded = any(
                    j != idx
                    and cluster_freqs[j] >= 3
                    and (
                        sub in selected[j]["identity"]
                        or (len(sub) >= 6 and sub[1:] in selected[j]["identity"])
                        or (
                            cluster_freqs[j] >= 5
                            and SequenceMatcher(None, sub, selected[j]["identity"]).ratio() >= 0.50
                        )
                    )
                    for j in range(len(selected))
                )
                if superseded:
                    continue
            kept.append(item)
        if kept:
            selected = kept
    unique = set()
    return [
        item
        for item in selected
        if not (item["identity"] in unique or unique.add(item["identity"]))
    ]


_EXT_ATTACHMENT_RE = re.compile(
    r"\b(?:laporan\s+hasil\s+uji|hasil\s+uji\s+kesesuaian|sertifikat\s+kalibrasi|"
    r"(?:hasil|formulir|laporan)\s+pengukuran\s+(?:paparan|kebocoran|radiasi)|"
    r"surat\s+keterangan\s+kalibrasi|form\.?\s*ru\s+no)\b",
    re.I,
)


def _stitch_wrapped_doc_numbers(raw: str) -> str:
    """Rejoin header document numbers wrapped across two kop lines (e.g. `...RSUSM-\\nPROGRAM ... BRB/VI/2026`)."""
    lines = raw.splitlines()
    for idx in range(len(lines) - 1):
        cur = compact(lines[idx])
        m = re.search(
            r"(?i)\b(?:Nomor|No\.?|Kode)(?:\s+Dok(?:umen)?)?\b[^A-Za-z0-9\n]{0,6}(?:[\[(]\s*)?"
            r"([A-Za-z0-9][A-Za-z0-9./-]{3,}[/-])\s*$",
            cur,
        )
        if not m:
            continue
        nxt_idx = idx + 1
        while nxt_idx < len(lines) and not compact(lines[nxt_idx]):
            nxt_idx += 1
        if nxt_idx >= len(lines):
            continue
        nxt = compact(lines[nxt_idx])
        tail = re.search(
            r"(?:^|\s)([A-Za-z0-9]{2,}(?:[/-][A-Za-z0-9]{1,})+)[_.,]*\s*$",
            nxt,
        )
        if not tail:
            continue
        cont = tail.group(1)
        if re.match(r"^(?:\d+\s*/\s*\d+)$", cont):
            continue
        lines[idx] = re.sub(r"([A-Za-z0-9./-]{3,}[/-])\s*$", m.group(1) + cont, cur)
        lines[nxt_idx] = nxt[: tail.start(1)].strip()
    return "\n".join(lines)


def _date_kind(label):
    for pattern, kind in (
        (r"pengesahan|disahkan|disetujui|ditetapkan", "approval"),
        (r"terbit", "issue"),
        (r"efektif|berlaku", "effective"),
        (r"dibuat|disusun", "created"),
    ):
        if re.search(pattern, label, re.I):
            return kind
    return "document"


def _metadata_owner(numbers, position):
    preceding = [entry for entry in numbers if entry[0] <= position]
    if preceding:
        return max(preceding)[1]
    return min(numbers)[1] if numbers else ""


_SOP_HEADING_RE = re.compile(
    r"standar\s+(?:prosedur\s+operasional|operasional\s+prosedur)|prosedur\s+pengoperasian",
    re.I,
)


def _embedded_date(text, numbers, position):
    start = max((offset for offset, _ in numbers if offset <= position), default=0)
    return bool(_SOP_HEADING_RE.search(text[start:position]))


def metadata(pages, *, expected_number="", expected_date="", expected_date_kind=""):
    number, date = [], []
    scan_pages = []
    seen_pages = set()
    for page in pages:
        if page["page"] not in seen_pages:
            seen_pages.add(page["page"])
            scan_pages.append(page)
    header_context_re = re.compile(
        r"PROGRAM\s+PROTEKSI|PROGRAM\s+PERAWATAN|DOKUMEN\s+SISTEM\s+MANAJEMEN|SISTEM\s+MANAJEMEN",
        re.I,
    )
    for page in scan_pages:
        sources = []
        if page.get("method") == "ocr":
            native_part = compact(page.get("native_text"))
            ocr_part = compact(_stitch_wrapped_doc_numbers(page["text"]))
            if native_part:
                sources.append((native_part, True))
            if ocr_part and ocr_part != native_part:
                sources.append((ocr_part, False))
        else:
            text_part = compact(_stitch_wrapped_doc_numbers(page.get("native_text") or page["text"]))
            if text_part:
                sources.append((text_part, True))
        is_attachment_page = page["page"] > 3 and bool(
            _EXT_ATTACHMENT_RE.search(compact(page["text"])[:1500])
            or _EXT_ATTACHMENT_RE.search(compact(page.get("native_text") or "")[:1500])
            or _SOP_HEADING_RE.search(compact(page["text"])[:1500])
        )
        for text, from_native in sources:
            source_numbers = []
            if toc(text):
                # Even on Daftar Isi pages, the top running kop block can carry a clean doc number/date.
                head_only = "\n".join(text.splitlines()[:8]) if "\n" in text else text[:220]
                text = head_only
            for match in re.finditer(
                r"\b(?:(?P<label_doc>(?:Nomor|No\.?|Kode)\s+Dok(?:umen)?|Doc(?:ument)?\s+(?:Number|No\.?))\b(?P<sep_doc>\s*(?::|\||–|-|\[))?|"
                r"(?P<label_short>Nomor|No)\b\.?(?P<sep_short>\s*(?::|\||–|-|\[|\s+)))\s*"
                r"(?P<value>[A-Za-z0-9]+(?:\s*[/–—-]\s*[A-Za-z0-9]+|\.[A-Za-z0-9]+|_[A-Za-z0-9]+(?:\s+(?!Versi\b|Version\b|Tanggal\b|Date\b|Status\b|Pemilik\b|Owner\b|Page\b|Halaman\b|Uncontrolled\b)[A-Za-z0-9]+)*)+"
                r"(?:[\s./–—-]*\bRev(?:isi)?\.?\s*\d+[A-Za-z]?)?)",
                text,
                re.I,
            ):
                raw_value = match.group("value")
                split_pat = (
                    r"\b(?:(?:Revision|Revisi)(?!\s*\.?\s*\d)|Tanggal|Date|Page|Halaman|Versi|Version|Status|Pemilik|Owner|Uncontrolled)\b"
                    if "_" in raw_value
                    else r"\b(?:(?:Revision|Revisi)(?!\s*\.?\s*\d)|Tanggal|Date|Page|Halaman|PROGRAM|DOKUMEN|SISTEM|PESAWAT|SINAR[\s-]*X|Departemen)\b"
                )
                value = re.split(
                    split_pat,
                    raw_value,
                    flags=re.I,
                )[0].strip(" -–—/:._")
                # Clean line-wrapped hyphen joins like "RSUSM- BRB" -> "RSUSM-BRB" while keeping spaced dashes like " – "
                value = re.sub(r"([A-Za-z0-9])- ([A-Za-z0-9])", r"\1-\2", value)
                # Accept structured numeric doc codes (e.g. "441.3.2/61") alongside alphanumeric ones, rejecting bare dates/fractions.
                has_alnum_pair = bool(re.search(r"[A-Za-z]", value) and re.search(r"\d", value))
                has_struct_num = bool(
                    len(value) >= 6
                    and "/" in value
                    and len(re.findall(r"\d+", value)) >= 2
                    and not re.fullmatch(r"\d{1,2}(?:[./-]\d{1,2}){1,2}(?:[./-]\d{2,4})?", value)
                )
                if not (has_alnum_pair or has_struct_num):
                    continue
                if match.group("label_short") and not re.search(r"[:|\-–]", match.group("sep_short") or ""):
                    if "/" not in value and "-" not in value:
                        continue
                base_score = 100 if match.group("label_doc") else 70
                early_bonus = 10 if (page["page"] <= 3 and not is_attachment_page) else 0
                number.append(
                    {
                        "value": value,
                        "page": page["page"],
                        "quote": match.group(0),
                        "label_score": base_score + early_bonus,
                        "from_native": from_native,
                        "attachment_page": is_attachment_page,
                    }
                )
                source_numbers.append((match.start(), value))
            if page["page"] <= 3:
                for match in re.finditer(
                    r"\b(?P<value>(?:\d{1,5}|[A-Z]{2,})(?:\s*[-/]\s*(?:(?!Rev(?:isi)?\b)[A-Za-z]+|\d+[A-Za-z]*)){2,}"
                    r"(?:\s*[-/]\s*Rev(?:isi)?\.?\s*\d+[A-Za-z]?)?)\b(?![-/][A-Za-z0-9])",
                    text,
                ):
                    if re.search(r"[\dA-Za-z]\s*/\s*$", text[max(0, match.start() - 12) : match.start()]):
                        continue
                    value = compact(match.group("value")).strip(" -–—/:.")
                    if not (re.search(r"[A-Za-z]", value) and re.search(r"\d", value)):
                        continue
                    nearby = text[max(0, match.start() - 320) : min(len(text), match.end() + 320)]
                    if not header_context_re.search(nearby):
                        continue
                    number.append(
                        {
                            "value": value,
                            "page": page["page"],
                            "quote": match.group(0),
                            "label_score": 75 if (from_native and not is_attachment_page) else 60,
                            "from_native": from_native,
                            "attachment_page": is_attachment_page,
                        }
                    )
                    source_numbers.append((match.start(), value))
            pattern = (
                r"(?<!Tempat,\s)(?<!Tempat\s)"
                r"(?P<label>Date|Tanggal\s+(?:Pengesahan|Dibuat|Dokumen|Terbit|Efektif|Berlaku)|"
                r"Tanggal(?=\s*(?::|\||–|-|\d)))\s*"
                r"(?P<sep>:|\||–|-)?\s*(?P<value>\d{1,2}(?:[/.-]\d{1,2}[/.-]|\s+(?:Januari|Februari|Maret|April|Mei|Juni|Juli|Agustus|September|Oktober|November|Desember|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|[A-Za-z]{3,})\s+)\d{4})"
            )
            for match in re.finditer(pattern, text, re.I):
                label = match.group("label")
                sep = match.group("sep")
                if not sep and label.lower() == "tanggal":
                    # Without explicit separator, require header/first-pages context or month name to avoid prose hits.
                    if page["page"] > 3 and not header_context_re.search(text[:600]):
                        continue
                score = (
                    100
                    if re.search(r"dokumen|terbit|efektif|berlaku", label, re.I)
                    else 80
                    if label.lower() in ("tanggal", "date")
                    else 70
                )
                date.append(
                    {
                        "value": match.group("value"),
                        "page": page["page"],
                        "quote": match.group(0),
                        "label_score": score,
                        "attachment_page": is_attachment_page,
                        "date_kind": _date_kind(label),
                        "document_number": _metadata_owner(source_numbers, match.start()),
                        "embedded_attachment": _embedded_date(text, source_numbers, match.start()),
                    }
                )
            if (
                page["page"] <= 5
                and re.search(r"(?:lembar\s+)?pengesahan", text, re.I)
                and re.search(r"\btanggal\b", text, re.I)
            ):
                raw_lines = [compact(l) for l in (page.get("native_text") or page["text"]).splitlines()]
                for idx, line in enumerate(raw_lines):
                    if not line:
                        continue
                    date_m = re.search(
                        r"\b(\d{1,2}(?:[/.-]\d{1,2}[/.-]|\s+[A-Za-z]+\s+)\d{4})\b",
                        line,
                    )
                    if not date_m:
                        continue
                    window_txt = " ".join(raw_lines[max(0, idx - 2) : min(len(raw_lines), idx + 3)])
                    action_m = re.search(
                        r"\b(disetujui|disahkan|ditetapkan|diperiksa|disusun)\b",
                        window_txt,
                        re.I,
                    )
                    if not action_m:
                        continue
                    action_word = action_m.group(1).lower()
                    date.append(
                        {
                            "value": date_m.group(1),
                            "page": page["page"],
                            "quote": line[:180],
                            "label_score": 65
                            if action_word in ("disetujui", "disahkan", "ditetapkan")
                            else 55,
                            "attachment_page": is_attachment_page,
                            "date_kind": "approval" if action_word in ("disetujui", "disahkan", "ditetapkan") else "created",
                            "document_number": source_numbers[0][1] if source_numbers else "",
                        }
                    )
    main_numbers = _select_metadata(number, "", "number")
    for candidate in date:
        owner = candidate.get("document_number")
        if owner and main_numbers:
            candidate["attachment_page"] = not any(
                _same_number_cluster(owner, main["value"]) for main in main_numbers
            )
        if candidate.get("embedded_attachment"):
            candidate["attachment_page"] = True
    in_scope = [c for c in date if not c.get("attachment_page")]
    if in_scope:
        date = in_scope
    date_candidates = None
    if expected_date_kind:
        same_kind = [c for c in date if c.get("date_kind") == expected_date_kind]
        has_explicit_same_kind = any(c.get("label_score", 0) >= 80 for c in same_kind)
        number_matched = bool(
            expected_number
            and any(norm(n.get("value", "")) == norm(expected_number) for n in number)
        )
        header_doc_matches = [
            c
            for c in date
            if c.get("date_kind") == "document"
            and c.get("label_score", 0) >= 80
            and not c.get("attachment_page")
            and not c.get("embedded_attachment")
            and expected_date
            and _metadata_date_key(c["value"]) == _metadata_date_key(expected_date)
        ]
        if expected_date_kind == "approval" and number_matched and header_doc_matches and not has_explicit_same_kind:
            date = header_doc_matches
        elif same_kind:
            date = same_kind
        else:
            distinct = {}
            for candidate in sorted(date, key=lambda c: c["page"]):
                key = (_metadata_date_key(candidate["value"]), candidate.get("date_kind"))
                distinct.setdefault(key, candidate)
            date_candidates = list(distinct.values())
    return {
        "number": _select_metadata(number, expected_number, "number"),
        "date": date_candidates if date_candidates is not None else _select_metadata(date, expected_date, "date"),
    }
