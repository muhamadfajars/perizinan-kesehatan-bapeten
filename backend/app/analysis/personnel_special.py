"""Extractors and matchers for STR (Surat Tanda Registrasi) and Sertifikat Pelatihan PPR."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

from ..protection.identity import _strip_name_titles, person_key
from ..protection.matching import threshold_label_for_kind
from .rows import _row, _text


def _clean(value: str | None) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).split()).strip()


def _compact(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _restore_spacing(value: str) -> str:
    s = _clean(value)
    if not s:
        return ""
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s)
    s = re.sub(r"(?<=[A-Z]{2})(?=[A-Z][a-z])", " ", s)
    s = re.sub(r"(?i)(?<=[a-z])(?=level\b)", " ", s)
    return _clean(s)


def _page_combined_text(page_data: dict) -> str:
    parts = []
    for key in ("native_text", "text"):
        v = _text(page_data.get(key))
        if v and v not in parts:
            parts.append(v)
    ocr_lines = [
        _text(line.get("text")) if isinstance(line, dict) else _text(line)
        for line in (page_data.get("ocr") or [])
    ]
    ocr_joined = "\n".join(line for line in ocr_lines if line)
    if ocr_joined and ocr_joined not in parts:
        parts.append(ocr_joined)
    return "\n".join(parts)


def _rapidocr_pdf_page(file_path: str, page_number: int) -> str:
    if not file_path.lower().endswith(".pdf") or page_number < 1:
        return ""
    try:
        import pymupdf
        from ..ocr_fallback import run_rapidocr_png

        with pymupdf.open(file_path) as pdf:
            if page_number > len(pdf):
                return ""
            png = pdf[page_number - 1].get_pixmap(dpi=200, alpha=False).tobytes("png")
            return (run_rapidocr_png(png) or "").strip()
    except Exception:
        return ""


def _match_form_person(
    observed_name: str,
    app: dict,
    *,
    prefer_ppr: bool = False,
) -> tuple[dict | None, str, float | None, str]:
    """Match an extracted personnel name against app['personnel'], handling spaceless OCR."""
    persons = [p for p in (app.get("personnel") or []) if isinstance(p, dict)]
    if not observed_name or not persons:
        return (None, "REVIEW", None, "Nama personel pada formulir atau dokumen belum lengkap.")

    obs_clean = _strip_name_titles(observed_name)
    obs_key = person_key(observed_name)
    obs_comp = _compact(obs_clean) or _compact(observed_name)

    best_entry: dict | None = None
    best_score = -1.0
    best_is_ppr = False

    for p in persons:
        p_name = _text(p.get("nama") or p.get("name"))
        if not p_name:
            continue
        p_clean = _strip_name_titles(p_name)
        p_key = person_key(p_name)
        p_comp = _compact(p_clean) or _compact(p_name)
        role_low = _text(
            p.get("keahlian_klasifikasi")
            or p.get("keahlian")
            or p.get("klasifikasi")
            or p.get("peran")
            or p.get("role")
        ).lower()
        is_ppr = "ppr" in role_low or "proteksi radiasi" in role_low

        if obs_key and p_key and obs_key == p_key:
            sc = 100.0
        elif obs_comp and p_comp and obs_comp == p_comp:
            sc = 100.0
        elif obs_comp and p_comp and len(min(obs_comp, p_comp, key=len)) >= 5 and (
            obs_comp in p_comp or p_comp in obs_comp
        ):
            sc = round(100.0 * SequenceMatcher(None, obs_comp, p_comp).ratio(), 1)
            sc = max(sc, 90.0) if len(obs_comp) >= 6 else sc
        else:
            sc_space = round(100.0 * SequenceMatcher(None, obs_clean.lower(), p_clean.lower()).ratio(), 1)
            sc_comp = round(100.0 * SequenceMatcher(None, obs_comp, p_comp).ratio(), 1)
            sc = max(sc_space, sc_comp)

        better = sc > best_score or (
            abs(sc - best_score) < 0.01 and prefer_ppr and is_ppr and not best_is_ppr
        )
        if better:
            best_score = sc
            best_entry = p
            best_is_ppr = is_ppr

    if best_entry is None:
        return (None, "REVIEW", None, "Nama belum dapat dipetakan ke daftar personel pada formulir.")
    if best_score >= 85.0:
        return (best_entry, "MATCH", best_score, "")
    if best_score >= 65.0:
        return (
            best_entry,
            "REVIEW",
            best_score,
            "Nama pada dokumen mirip dengan daftar personel formulir; periksa kesesuaiannya.",
        )
    return (None, "REVIEW", None, "Nama pada dokumen belum cocok dengan daftar personel pada formulir.")


def _compare_profession(expected_role: str, observed_role: str) -> tuple[str, float | None, str]:
    exp = _clean(expected_role)
    obs = _clean(observed_role)
    if not exp or not obs:
        return ("REVIEW", None, "Kualifikasi/profesi belum terbaca lengkap; periksa dokumen sumber.")
    e_low, o_low = exp.lower(), obs.lower()
    if _compact(e_low) == _compact(o_low):
        return ("MATCH", 100.0, "")

    # Standard healthcare radiation profession families.
    if "radiograf" in e_low and "radiograf" in o_low:
        return ("MATCH", 100.0, "")
    if (
        any(k in e_low for k in ("dokter spesialis radiologi", "sp.rad", "sp rad"))
        and any(k in o_low for k in ("dokter spesialis radiologi", "sp.rad", "sp rad", "radiologi"))
    ):
        return ("MATCH", 100.0, "")
    if "fisikawan medik" in e_low and "fisikawan medik" in o_low:
        return ("MATCH", 100.0, "")
    if (
        ("ppr" in e_low or "proteksi radiasi" in e_low)
        and ("ppr" in o_low or "proteksi radiasi" in o_low)
    ):
        if "diagnostik" in e_low and "diagnostik" in o_low:
            return ("MATCH", 100.0, "")
        if "diagnostik" not in e_low or "diagnostik" not in o_low:
            return ("MATCH", 95.0, "")

    sc = round(100.0 * SequenceMatcher(None, e_low, o_low).ratio(), 1)
    if sc >= 85.0:
        return ("MATCH", sc, "")
    if sc >= 65.0:
        return ("REVIEW", sc, "Kualifikasi/profesi pada dokumen mirip dengan formulir; periksa kesesuaiannya.")
    return ("MISMATCH", sc, "Kualifikasi/profesi pada dokumen berbeda dengan formulir.")


def _extract_str_fields(text: str) -> dict:
    """Extract Name, Qualification/Competence, Registration Number, and Validity from KKI/KTKI/Scan STR."""
    lines = [_clean(ln) for ln in (text or "").splitlines() if _clean(ln)]
    out = {
        "nama": "",
        "kompetensi": "",
        "nomor_registrasi": "",
        "masa_berlaku": "",
    }

    # 1. Nomor Registrasi (must contain at least 4 digits so English labels like 'REGISTRATION' are rejected)
    m_reg = re.search(
        r"(?i)(?:dengan\s*nomor\s*registrasi|nomor\s*registrasi(?:\s*/\s*registration\s*number)?)\s*[:\-]?\s*([A-Z0-9]{8,24})",
        text,
    )
    if m_reg and re.search(r"\d{4,}", m_reg.group(1)):
        out["nomor_registrasi"] = m_reg.group(1).strip()

    # 2. Masa Berlaku
    if re.search(r"(?i)\b(?:berlaku\s+seumur\s+hidup|seumur\s+hidup|lifetime)\b", text):
        out["masa_berlaku"] = "Berlaku Seumur Hidup"
    else:
        m_exp = re.search(
            r"(?i)berlaku\s+(?:hingga|sampai(?:\s+dengan)?)\s*[:\-]?\s*(\d{1,2}\s+[A-Za-z]+\s+\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})",
            text,
        )
        if m_exp:
            out["masa_berlaku"] = _clean(m_exp.group(1))

    # 3. Format KKI:
    #    "Dengan ini Kami menyatakan" -> <NAMA> -> "dengan nomor registrasi ..."
    #    "mempunyai kualifikasi sebagai" -> <KUALIFIKASI> -> "Lulus dari ..."
    for i, ln in enumerate(lines):
        if not out["nama"] and re.search(r"(?i)dengan\s*ini\s*kami\s*menyatakan", ln):
            for j in range(i + 1, min(len(lines), i + 4)):
                cand = lines[j]
                if re.search(r"(?i)dengan\s*nomor\s*registrasi|mempunyai\s*kualifikasi", cand):
                    break
                if re.search(
                    r"(?i)\b(?:jenis\s+kelamin|laki[\s\-]*laki|perempuan|golongan\s+darah|status\s+perkawinan|kewarganegaraan|tempat(?:/|\s*,?\s*)t(?:gl|anggal)\s+lahir|agama|nomor\s*str|belum\s+kawin|wni|wna)\b",
                    cand,
                ):
                    continue
                if len(re.sub(r"[^A-Za-z]", "", cand)) >= 3:
                    out["nama"] = _restore_spacing(cand)
                    break

        if not out["kompetensi"] and re.search(r"(?i)mempunyai\s*kualifikasi\s*sebagai", ln):
            for j in range(i + 1, min(len(lines), i + 4)):
                cand = lines[j]
                if re.search(r"(?i)^lulus\s*dari|jakarta,|berlaku\s*seumur", cand):
                    break
                if len(re.sub(r"[^A-Za-z]", "", cand)) >= 4:
                    out["kompetensi"] = _restore_spacing(cand)
                    break

    # 4. Format KTKI (labeled lines: NAMA :, KOMPETENSI :)
    def _next_labeled_val(idx: int, inline: str, skip_re: str) -> str:
        val = _clean(inline).strip(" :-").strip()
        if val and not re.match(skip_re, val, re.I):
            return val
        for j in range(idx + 1, min(len(lines), idx + 4)):
            cand = _clean(lines[j]).strip(" :-").strip()
            if not cand or cand == ":" or re.match(skip_re, cand, re.I):
                continue
            return cand
        return ""

    for i, ln in enumerate(lines):
        if not out["nama"]:
            m_n = re.match(r"^(?:nama(?:\s*/\s*name)?)\s*(?::\s*|\s+)(.*)$", ln, re.I)
            if m_n and not re.search(r"(?i)perguruan|instansi|fasilitas", ln):
                val = _next_labeled_val(i, m_n.group(1) or "", r"^(?:name|tempat|place|nomor|registration)\b")
                if val and not re.match(r"^(?:name|tempat|place|jenis|sex)\b", val, re.I) and not re.search(
                    r"(?i)\b(?:jenis\s+kelamin|laki[\s\-]*laki|perempuan|golongan\s+darah|status\s+perkawinan|kewarganegaraan)\b",
                    val,
                ):
                    out["nama"] = _restore_spacing(val)

        if not out["kompetensi"]:
            m_k = re.match(r"^(?:kompetensi(?:\s*/\s*competence)?)\s*(?::\s*|\s+)(.*)$", ln, re.I)
            if m_k:
                val = _next_labeled_val(
                    i, m_k.group(1) or "", r"^(?:competence|nomor|certificate|berlaku|valid)\b"
                )
                if val and not re.match(r"^(?:competence|nomor|certificate)\b", val, re.I):
                    out["kompetensi"] = _restore_spacing(val)

        if not out["nomor_registrasi"]:
            m_nr = re.match(r"^(?:nomor\s+registrasi)\s*(?::\s*|\s+)(.*)$", ln, re.I)
            if m_nr:
                val = _next_labeled_val(i, m_nr.group(1) or "", r"^(?:registration\s+number|nama|name)\b")
                if val and re.search(r"\d{4,}", val):
                    out["nomor_registrasi"] = val

    # 5. Fallback qualification from title "SURAT TANDA REGISTRASI <PROFESI>"
    if not out["kompetensi"]:
        m_title = re.search(
            r"(?i)surat\s+tanda\s+registrasi\s+(radiografer|dokter\s+spesialis\s+radiologi|dokter|fisikawan\s+medik|elektromedis)\b",
            text,
        )
        if m_title:
            out["kompetensi"] = _clean(m_title.group(1))

    return out


def analyze_str_document(doc: dict, app: dict, pages: list[dict], file_path: str) -> list[dict]:
    """Extract and validate an STR (Surat Tanda Registrasi) document."""
    label = "STR (Surat Tanda Registrasi)"
    page_num = 1
    best_text = ""
    best_fields = {"nama": "", "kompetensi": "", "nomor_registrasi": "", "masa_berlaku": ""}

    for idx, pg in enumerate(pages or [{"page": 1}]):
        pno = pg.get("page") if isinstance(pg.get("page"), int) and pg.get("page") > 0 else idx + 1
        txt = _page_combined_text(pg) if isinstance(pg, dict) else ""
        fields = _extract_str_fields(txt)
        # KKI PDFs render Name & Qualification graphically (invisible to native text and Tesseract),
        # and KTKI overlay PDFs leave NAMA/KOMPETENSI blank in native text -> rescue with RapidOCR.
        needs_rapid = not fields["nama"] or not fields["kompetensi"]
        if needs_rapid and file_path.lower().endswith(".pdf"):
            rapid_txt = _rapidocr_pdf_page(file_path, pno)
            if rapid_txt:
                rapid_fields = _extract_str_fields(rapid_txt)
                for k, v in rapid_fields.items():
                    if v and not fields[k]:
                        fields[k] = v
                txt = f"{txt}\n{rapid_txt}".strip() if txt else rapid_txt
        score = sum(1 for v in fields.values() if v)
        best_score = sum(1 for v in best_fields.values() if v)
        if score > best_score or not best_text:
            best_fields = fields
            best_text = txt
            page_num = pno
        if fields["nama"] and fields["kompetensi"]:
            break

    matched_person, st_name, sc_name, note_name = _match_form_person(best_fields["nama"], app)
    exp_name = _text((matched_person or {}).get("nama") or (matched_person or {}).get("name"))
    exp_role = _text(
        (matched_person or {}).get("keahlian_klasifikasi")
        or (matched_person or {}).get("keahlian")
        or (matched_person or {}).get("klasifikasi")
        or (matched_person or {}).get("peran")
        or (matched_person or {}).get("role")
    )
    pid = person_key(exp_name or best_fields["nama"])
    pname = exp_name or best_fields["nama"] or "Personel"

    base_detail = {
        "person_id": pid,
        "person_name": pname,
        "source_label": label,
        "source_filename": doc.get("filename") or "",
        "pages": [page_num],
    }

    rows: list[dict] = []
    # 1. Nama
    rows.append(
        _row(
            "Nama",
            exp_name,
            best_fields["nama"] or "Belum ditemukan dalam teks terbaca",
            st_name if best_fields["nama"] else "REVIEW",
            sc_name,
            page_num,
            note_name if best_fields["nama"] else "Nama pemilik STR belum terbaca; periksa dokumen sumber.",
            doc["id"],
            best_fields["nama"],
            {**base_detail, "threshold": threshold_label_for_kind("person_name")},
        )
    )

    # 2. Profesi / Keahlian (Kompetensi / Kualifikasi)
    if exp_role or best_fields["kompetensi"]:
        st_role, sc_role, note_role = (
            _compare_profession(exp_role, best_fields["kompetensi"])
            if (exp_role and best_fields["kompetensi"])
            else ("REVIEW", None, "Kompetensi/kualifikasi pada STR belum terbaca; periksa dokumen sumber.")
        )
        rows.append(
            _row(
                "Profesi / Keahlian",
                exp_role,
                best_fields["kompetensi"] or "Belum ditemukan dalam teks terbaca",
                st_role,
                sc_role,
                page_num,
                note_role,
                doc["id"],
                best_fields["kompetensi"],
                {**base_detail, "threshold": threshold_label_for_kind("person_name")},
            )
        )

    # 3. Nomor Registrasi (INFO)
    if best_fields["nomor_registrasi"]:
        rows.append(
            _row(
                "Nomor Registrasi",
                "—",
                best_fields["nomor_registrasi"],
                "INFO",
                None,
                page_num,
                "Nomor registrasi STR terbaca pada dokumen.",
                doc["id"],
                best_fields["nomor_registrasi"],
                dict(base_detail),
            )
        )

    # 4. Masa Berlaku (INFO)
    if best_fields["masa_berlaku"]:
        rows.append(
            _row(
                "Masa Berlaku",
                "—",
                best_fields["masa_berlaku"],
                "INFO",
                None,
                page_num,
                "Informasi masa berlaku STR pada dokumen.",
                doc["id"],
                best_fields["masa_berlaku"],
                dict(base_detail),
            )
        )

    return rows


def _extract_ppr_training_fields(text: str) -> dict:
    """Extract Name, Scope/Classification, Certificate Number, and LPK info from Sertifikat Pelatihan PPR."""
    lines = [_clean(ln) for ln in (text or "").splitlines() if _clean(ln)]
    out = {
        "nama": "",
        "klasifikasi": "",
        "nomor_sertifikat": "",
        "penyelenggara": "",
    }

    for i, ln in enumerate(lines):
        if not out["nomor_sertifikat"] and re.match(r"^sertifikat(?:\s+pelatihan)?$", ln, re.I):
            for j in range(i + 1, min(len(lines), i + 3)):
                if re.search(r"[0-9]{2,}[/\-.][A-Z0-9/\-. ]{3,}", lines[j], re.I):
                    out["nomor_sertifikat"] = lines[j]
                    break
        if not out["nomor_sertifikat"]:
            m_no = re.match(r"^(?:no(?:mor)?\.?\s*sertifikat)\s*[:\-]?\s*(.+)$", ln, re.I)
            if m_no:
                out["nomor_sertifikat"] = _clean(m_no.group(1))

        if not out["nama"] and re.search(r"(?i)diberikan\s+kepada|given\s+to", ln):
            inline = re.sub(r"(?i)^.*?(?:diberikan\s+kepada|given\s+to)\s*[:\-]?\s*", "", ln).strip()
            if inline and len(re.sub(r"[^A-Za-z]", "", inline)) >= 3:
                out["nama"] = _restore_spacing(inline)
            else:
                for j in range(i + 1, min(len(lines), i + 4)):
                    cand = lines[j]
                    if re.search(r"(?i)^telah\s+(?:mengikuti|menyelesaikan)|has\s+participated", cand):
                        break
                    if len(re.sub(r"[^A-Za-z]", "", cand)) >= 3:
                        out["nama"] = _restore_spacing(cand)
                        break

        if not out["klasifikasi"] and re.search(r"(?i)pelatihan\s+petugas\s+proteksi\s+radiasi", ln):
            scope_parts = ["PPR"]
            tail = re.sub(r"(?i)^.*?pelatihan\s+petugas\s+proteksi\s+radiasi\s*", "", ln).strip()
            if tail:
                scope_parts.append(tail)
            elif i + 1 < len(lines) and re.search(r"(?i)radiologi|industri|medik|tingkat|diagnostik", lines[i + 1]):
                scope_parts.append(lines[i + 1])
            out["klasifikasi"] = _clean(" ".join(scope_parts))

    m_lpk = re.search(r"(?i)diselenggarakan\s+oleh\s+([^\n]+?)(?:\s+pada\s+tanggal|\s*$)", text)
    m_ktun = re.search(r"(?i)no\.?\s*ktun\s+penunjukk?an\s+lpk\s*[:\-]?\s*([A-Z0-9.\-/]+)", text)
    info_parts = []
    if m_lpk:
        info_parts.append(f"LPK: {_clean(m_lpk.group(1))}")
    if m_ktun:
        info_parts.append(f"KTUN LPK: {_clean(m_ktun.group(1))}")
    out["penyelenggara"] = " · ".join(info_parts)
    return out


def analyze_ppr_training_document(doc: dict, app: dict, pages: list[dict], file_path: str) -> list[dict]:
    """Extract and validate a Sertifikat Pelatihan PPR document."""
    label = "Sertifikat Pelatihan PPR"
    page_num = 1
    first_pg = pages[0] if pages else {"page": 1}
    if isinstance(first_pg, dict) and isinstance(first_pg.get("page"), int) and first_pg["page"] > 0:
        page_num = first_pg["page"]
    txt = "\n".join(_page_combined_text(pg) for pg in (pages[:2] if pages else []) if isinstance(pg, dict))
    fields = _extract_ppr_training_fields(txt)
    if (not fields["nama"] or not fields["klasifikasi"]) and file_path.lower().endswith(".pdf"):
        rapid_txt = _rapidocr_pdf_page(file_path, page_num)
        if rapid_txt:
            r_fields = _extract_ppr_training_fields(rapid_txt)
            for k, v in r_fields.items():
                if v and not fields[k]:
                    fields[k] = v

    matched_person, st_name, sc_name, note_name = _match_form_person(
        fields["nama"], app, prefer_ppr=True
    )
    exp_name = _text((matched_person or {}).get("nama") or (matched_person or {}).get("name"))
    exp_role = _text(
        (matched_person or {}).get("keahlian_klasifikasi")
        or (matched_person or {}).get("keahlian")
        or (matched_person or {}).get("klasifikasi")
        or (matched_person or {}).get("peran")
        or (matched_person or {}).get("role")
    )
    pid = person_key(exp_name or fields["nama"])
    pname = exp_name or fields["nama"] or "Personel"

    base_detail = {
        "person_id": pid,
        "person_name": pname,
        "source_label": label,
        "source_filename": doc.get("filename") or "",
        "pages": [page_num],
    }

    rows: list[dict] = [
        _row(
            "Nama",
            exp_name,
            fields["nama"] or "Belum ditemukan dalam teks terbaca",
            st_name if fields["nama"] else "REVIEW",
            sc_name,
            page_num,
            note_name if fields["nama"] else "Nama peserta pelatihan PPR belum terbaca; periksa dokumen sumber.",
            doc["id"],
            fields["nama"],
            {**base_detail, "threshold": threshold_label_for_kind("person_name")},
        )
    ]

    if exp_role or fields["klasifikasi"]:
        st_role, sc_role, note_role = (
            _compare_profession(exp_role, fields["klasifikasi"])
            if (exp_role and fields["klasifikasi"])
            else ("REVIEW", None, "Lingkup pelatihan PPR belum terbaca; periksa dokumen sumber.")
        )
        rows.append(
            _row(
                "Profesi / Keahlian",
                exp_role,
                fields["klasifikasi"] or "Belum ditemukan dalam teks terbaca",
                st_role,
                sc_role,
                page_num,
                note_role,
                doc["id"],
                fields["klasifikasi"],
                {**base_detail, "threshold": threshold_label_for_kind("person_name")},
            )
        )

    if fields["nomor_sertifikat"]:
        rows.append(
            _row(
                "Nomor Sertifikat",
                "—",
                fields["nomor_sertifikat"],
                "INFO",
                None,
                page_num,
                "Nomor sertifikat pelatihan PPR terbaca pada dokumen.",
                doc["id"],
                fields["nomor_sertifikat"],
                dict(base_detail),
            )
        )

    if fields["penyelenggara"]:
        rows.append(
            _row(
                "Informasi Pelatihan",
                "—",
                fields["penyelenggara"],
                "INFO",
                None,
                page_num,
                "Informasi penyelenggara pelatihan PPR (LPK).",
                doc["id"],
                fields["penyelenggara"],
                dict(base_detail),
            )
        )

    return rows
