"""Extractor and matcher for Sertifikat Kalibrasi Alat Ukur Radiasi."""

from __future__ import annotations

import base64
import io
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

from .. import storage
from ..exposure_hybrid import _absent, evaluate_exposure_field, norm
from ..identity_policy import facility_decision
from ..protection.matching import compare_address, threshold_label_for_kind
from .rows import _row, _text


_INST_SECTION_START_RE = re.compile(
    r"(?i)(?:alat\s+ukur\s+radiasi\s+yang\s+dikalibrasi|instrument\s+calibrated|identitas\s*alat)"
)
_INST_SECTION_END_RE = re.compile(
    r"(?i)(?:alat\s+ukur\s+radiasi\s+standar|standard\s+radiation\s+instrument|metode\s*kalibrasi|identitas\s*pemilik)"
)
_OWNER_SECTION_START_RE = re.compile(r"(?i)(?:identitas\s*pemilik|owner\s*identity|customer\s*identification)")
_OWNER_SECTION_END_RE = re.compile(
    r"(?i)(?:alat\s*ukur|instrument\s*calibrated|identitas\s*alat|sertifikat\s*ini|diterbitkan\s*tanggal|metode\s*kalibrasi)"
)
_SERIAL_SPLIT_RE = re.compile(
    r"\b(?:s/?n|sn\.?|no\.?\s*seri|serial(?:\s*(?:no\.?|number))?)\s*[:.]?\s*",
    re.I,
)
_ADDR_STOP_RE = re.compile(
    r"(?i)^(?:no\.?\s*permohonan|request\s*no|diterima|accepted|sertifikat\s+ini|diterbitkan|berlaku|no\.?\s*order|alat\s+ukur|identitas\s+alat)"
)


def _clean(value: str | None) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).split()).strip()


def _restore_ocr_spacing(value: str) -> str:
    """Restore missing word boundaries when OCR concatenates prose/address tokens."""
    s = _clean(value)
    if not s:
        return ""
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s)
    s = re.sub(r"(?<=[A-Z]{2})(?=[A-Z][a-z])", " ", s)
    s = re.sub(r"(?<=[,;:])(?=[A-Za-z0-9])", " ", s)
    s = re.sub(r"(?<=\.)(?=[A-Za-z]{2,})", " ", s)
    s = re.sub(r"(?<=[A-Za-z])(?=\d{2,})", " ", s)
    s = re.sub(r"(?<=\d)(?=(?:RT|RW)\b)", " ", s, flags=re.I)
    return _clean(s)


def _read_calibration_pages(path: str) -> list[dict]:
    """Read native text and run OCR fallback on sparse PDF pages or raster images."""
    p = Path(path)
    ext = p.suffix.lower()
    pages: list[dict] = []
    if ext in {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}:
        from ..ocr_fallback import run_rapidocr_png

        txt = ""
        try:
            import pytesseract
            from PIL import Image, ImageOps

            with Image.open(p) as img:
                with ImageOps.exif_transpose(img) as oriented:
                    gray = ImageOps.grayscale(oriented)
                    # Suppress light-gray watermarks so dark certificate ink remains crisp for Tesseract.
                    bw = gray.point(lambda x: 0 if x < 145 else 255)
                    txt = (pytesseract.image_to_string(bw, lang="ind+eng", config="--psm 6") or "").strip()
                    if len(re.sub(r"\s+", "", txt)) < 80 or not re.search(
                        r"(?i)(?:nomor\s*seri|serial\s*number|identitas\s*alat)", txt
                    ):
                        buf = io.BytesIO()
                        oriented.convert("RGB").save(buf, format="PNG")
                        rapid_txt = (run_rapidocr_png(buf.getvalue()) or "").strip()
                        if len(re.sub(r"\s+", "", rapid_txt)) > len(re.sub(r"\s+", "", txt)):
                            txt = f"{txt}\n{rapid_txt}".strip() if txt else rapid_txt
        except Exception:
            try:
                txt = (run_rapidocr_png(p.read_bytes()) or "").strip()
            except Exception:
                txt = ""
        pages.append({"page": 1, "text": txt, "source": "ocr", "is_image": True})
        return pages

    if ext == ".pdf":
        import pymupdf
        from ..ocr_fallback import run_rapidocr_png

        with pymupdf.open(path) as pdf:
            for idx in range(min(len(pdf), 3)):
                pg = pdf[idx]
                native = (pg.get_text("text", sort=True) or "").strip()
                if len(re.sub(r"\s+", "", native)) >= 80:
                    pages.append({"page": idx + 1, "text": native, "source": "text"})
                else:
                    ocr_txt = ""
                    try:
                        pix = pg.get_pixmap(dpi=250, alpha=False)
                        png_bytes = pix.tobytes("png")
                        try:
                            import pytesseract
                            from PIL import Image

                            with Image.open(io.BytesIO(png_bytes)) as img:
                                ocr_txt = (
                                    pytesseract.image_to_string(img, lang="ind+eng", config="--psm 6") or ""
                                ).strip()
                        except Exception:
                            ocr_txt = ""
                        if len(re.sub(r"\s+", "", ocr_txt)) < 80 or not re.search(
                            r"(?i)(?:nomor\s*seri|serial\s*number|identitas\s*alat)", ocr_txt
                        ):
                            rapid_txt = (run_rapidocr_png(png_bytes) or "").strip()
                            if len(re.sub(r"\s+", "", rapid_txt)) > len(re.sub(r"\s+", "", ocr_txt)):
                                ocr_txt = f"{ocr_txt}\n{rapid_txt}".strip() if ocr_txt else rapid_txt
                    except Exception:
                        ocr_txt = ""
                    merged = f"{native}\n{ocr_txt}".strip() if native and ocr_txt else (ocr_txt or native)
                    pages.append({"page": idx + 1, "text": merged, "source": "ocr"})
    return pages


def _strip_ocr_colon(val: str) -> str:
    s = _clean(val).strip(' :;"\'`“”‘’>').strip()
    return re.sub(r"^(?:[1Il|]\s+)", "", s).strip()


def _clean_addr_line(val: str) -> str:
    s = _strip_ocr_colon(val)
    # Strip stray OCR bullet/digit before street prefix or garbled label before locality token.
    s = re.sub(r"^(?:\d\s+)(?=(?:jl|jln|ji|jalan)\b)", "", s, flags=re.I)
    s = re.sub(
        r'^[a-z]{3,10}\s*[:;"\'`“”‘’]\s*(?=(?:kec(?:amatan)?|kel(?:urahan)?|kota|kab(?:upaten)?|desa|prov(?:insi)?)\b)',
        "",
        s,
        flags=re.I,
    )
    return s.strip()


def _next_value(lines: list[str], idx: int, inline: str) -> tuple[str, int]:
    val = _strip_ocr_colon(inline)
    if val and val != "-":
        return val, idx
    for j in range(idx + 1, min(len(lines), idx + 5)):
        cand = _clean(lines[j])
        if not cand or cand == ":":
            continue
        if re.match(r"^(?:instrument|manufacturer|model/type|serial\s*number|customer|address|name\s*/\s*type|nomor\s*registrasi)\b", cand, re.I):
            continue
        cand = _strip_ocr_colon(cand)
        return ("" if cand == "-" else cand), j
    return "", idx


def _extract_from_text(pages: list[dict]) -> dict:
    """Extract facility identity and instrument fields from calibration certificate text."""
    out = {
        "facility_name": "",
        "facility_address": "",
        "jenis": "",
        "merk": "",
        "tipe": "",
        "nomor_seri": "",
        "page": pages[0]["page"] if pages else 1,
    }
    for pg in pages:
        lines = [_clean(ln) for ln in (pg.get("text") or "").splitlines() if _clean(ln)]
        in_owner = False
        in_inst = False
        for i, ln in enumerate(lines):
            if _OWNER_SECTION_START_RE.search(ln):
                in_owner = True
                in_inst = False
                continue
            if _INST_SECTION_START_RE.search(ln):
                in_inst = True
                in_owner = False
                continue
            if in_owner and _OWNER_SECTION_END_RE.search(ln):
                in_owner = False
            if in_inst and _INST_SECTION_END_RE.search(ln):
                in_inst = False

            if in_owner or not in_inst:
                m_name = re.match(
                    r"^(?:nama\s*(?:pemilik|instansi)?(?:\s*/\s*name)?|pem[il1t]{2,3}k)\s*(?::\s*|\s+)(.*)$",
                    ln,
                    re.I,
                )
                if m_name and not out["facility_name"]:
                    val, _ = _next_value(lines, i, m_name.group(1) or "")
                    if val and not re.match(r"^(?:name|nama|alamat|customer)\b", val, re.I):
                        out["facility_name"] = _restore_ocr_spacing(val)
                        continue

                m_addr = re.match(r"^(?:alamat(?:\s*/\s*address)?)\s*(?:[:;\"'\s]+)(.*)$", ln, re.I)
                if m_addr and not out["facility_address"]:
                    inline_addr = (m_addr.group(1) or "").strip()
                    parts = []
                    # Multi-column / OCR layout can place the street line just above 'Alamat'.
                    if (
                        i > 0
                        and re.search(r"(?i)(?:^|\b)(?:jl|jln|ji|jalan)\b\.?\s*[a-z]", lines[i - 1])
                        and not re.match(r"^(?:nama|pem[il1t]{2,3}k|name)\b", lines[i - 1], re.I)
                    ):
                        parts.append(_clean_addr_line(lines[i - 1]))
                    val, end_j = _next_value(lines, i, inline_addr)
                    val = _clean_addr_line(val)
                    if val and val not in parts:
                        parts.append(val)
                    for k in range(end_j + 1, min(len(lines), end_j + 4)):
                        nxt = lines[k]
                        if (
                            not nxt
                            or _ADDR_STOP_RE.search(nxt)
                            or ":" in nxt[:22]
                            or re.match(r"^(?:address|request|diterima)\b", nxt, re.I)
                        ):
                            break
                        parts.append(_clean_addr_line(nxt))
                    if parts:
                        out["facility_address"] = _restore_ocr_spacing(" ".join(parts).strip(" ,."))
                        continue

                # Fallback when watermark garbles the 'Alamat' label itself inside IDENTITAS PEMILIK.
                next_is_alamat = i + 1 < len(lines) and bool(
                    re.match(r"^(?:alamat(?:\s*/\s*address)?)\b", lines[i + 1], re.I)
                )
                if (
                    in_owner
                    and out["facility_name"]
                    and not out["facility_address"]
                    and not next_is_alamat
                    and re.match(r"^(?:\d\s+)?(?:jl|jln|ji|jalan)\b\.?\s*[a-z]", ln, re.I)
                ):
                    parts = [_clean_addr_line(ln)]
                    for k in range(i + 1, min(len(lines), i + 4)):
                        nxt = lines[k]
                        if (
                            not nxt
                            or _ADDR_STOP_RE.search(nxt)
                            or ":" in nxt[:22]
                            or re.match(r"^(?:address|request|diterima)\b", nxt, re.I)
                        ):
                            break
                        cleaned_nxt = _clean_addr_line(re.sub(r"^(?:alamat(?:\s*/\s*address)?)\s*(?:[:;\"'\s]+)", "", nxt, flags=re.I))
                        if cleaned_nxt:
                            parts.append(cleaned_nxt)
                    if parts:
                        out["facility_address"] = _restore_ocr_spacing(" ".join(parts).strip(" ,."))
                        continue

            if in_inst:
                m_jenis = re.match(
                    r"^(?:nama\s*(?:/\s*jenis)?\s*alat(?:\s*/\s*type\s*of\s*instrument)?)\s*(?:[:\s]+(.*))?$",
                    ln,
                    re.I,
                )
                if m_jenis and not out["jenis"]:
                    val, _ = _next_value(lines, i, m_jenis.group(1) or "")
                    if val:
                        out["jenis"] = _restore_ocr_spacing(val)
                    continue

                m_merk = re.match(
                    r"^(?:merk|merek|fabrikan(?:\s*/\s*manufacturer)?)\s*(?:[:\s1Il]+(.*))?$",
                    ln,
                    re.I,
                )
                if m_merk and not out["merk"]:
                    val, _ = _next_value(lines, i, m_merk.group(1) or "")
                    if val:
                        out["merk"] = val
                    continue

                m_comb = re.match(
                    r"^(?:tipe\s*&\s*no\.?\s*seri(?:\s*elektrometer)?(?:\s*electrometer\s*type\s*&\s*serial\s*no\.?)?)\s*(?::\s*(.*))?$",
                    ln,
                    re.I,
                )
                if m_comb and (not out["tipe"] or not out["nomor_seri"]):
                    val, _ = _next_value(lines, i, m_comb.group(1) or "")
                    if val:
                        parts = _SERIAL_SPLIT_RE.split(val, maxsplit=1)
                        if len(parts) == 2:
                            out["tipe"] = out["tipe"] or parts[0].strip(" ,:-")
                            out["nomor_seri"] = out["nomor_seri"] or parts[1].strip(" ,:-")
                        elif not out["tipe"]:
                            out["tipe"] = val
                    continue

                m_tipe = re.match(
                    r"^(?:model\s*/\s*tipe|tipe(?:\s*/\s*model)?|model)\s*(?:[:\-]?\s*(.*))?$",
                    ln,
                    re.I,
                )
                if m_tipe and not out["tipe"] and not re.search(r"standar|elektrometer|detector", ln, re.I):
                    val, _ = _next_value(lines, i, m_tipe.group(1) or "")
                    if val and not re.match(r"^(?:elektrometer|detector|type)\b", val, re.I):
                        out["tipe"] = val
                    continue

                m_sn = re.match(
                    r"^(?:nomor\s*seri|no\.?\s*seri|serial\s*number)\s*(?:[:\-1Il\s]+(.*))?$",
                    ln,
                    re.I,
                )
                if m_sn and not out["nomor_seri"]:
                    val, _ = _next_value(lines, i, m_sn.group(1) or "")
                    if val:
                        out["nomor_seri"] = val
                    continue
        if out["nomor_seri"] or out["tipe"]:
            out["page"] = pg["page"]
            break
    return out


def _extract_with_llm_fallback(path: str, pages: list[dict], current: dict) -> tuple[dict, bool]:
    """Use bounded LLM / VLM fallback when deterministic extraction leaves key fields empty."""
    from ..protection import llm

    cfg = llm.configuration()
    if cfg.get("enabled") != "1":
        return current, False

    missing = [k for k in ("facility_name", "facility_address", "jenis", "merk", "tipe", "nomor_seri") if not current.get(k)]
    if not missing:
        return current, False

    warning = False
    is_img = bool(pages and pages[0].get("is_image"))
    text_blob = "\n".join(p.get("text") or "" for p in pages[:2]).strip()

    # For heavily watermarked images or sparse OCR, transcribe via VLM first if enabled.
    if (is_img or len(re.sub(r"\s+", "", text_blob)) < 120) and llm.vision_configuration().get("enabled") == "1":
        try:
            p = Path(path)
            raw_bytes = p.read_bytes()
            if p.suffix.lower() == ".pdf":
                import pymupdf

                with pymupdf.open(path) as pdf:
                    raw_bytes = pdf[0].get_pixmap(dpi=200, alpha=False).tobytes("png")
            elif p.suffix.lower() != ".png":
                from PIL import Image, ImageOps

                with Image.open(io.BytesIO(raw_bytes)) as img:
                    with ImageOps.exif_transpose(img) as oriented:
                        buf = io.BytesIO()
                        oriented.convert("RGB").save(buf, format="PNG")
                        raw_bytes = buf.getvalue()
            vlm_txt = llm.transcribe_image_text(raw_bytes, max_tokens=512, timeout=45)
            if vlm_txt:
                vlm_parsed = _extract_from_text([{"page": 1, "text": vlm_txt}])
                for k, v in vlm_parsed.items():
                    if k != "page" and v and not current.get(k):
                        current[k] = v
                text_blob = f"{vlm_txt}\n{text_blob}".strip()
        except Exception:
            warning = True

    still_missing = [k for k in ("facility_name", "facility_address", "jenis", "merk", "tipe", "nomor_seri") if not current.get(k)]
    if not still_missing or not text_blob:
        return current, warning

    schema = {
        "type": "object",
        "properties": {
            "facility_name": {"type": "string"},
            "facility_address": {"type": "string"},
            "jenis": {"type": "string"},
            "merk": {"type": "string"},
            "tipe": {"type": "string"},
            "nomor_seri": {"type": "string"},
        },
        "required": ["facility_name", "facility_address", "jenis", "merk", "tipe", "nomor_seri"],
    }
    prompt = (
        "Ekstrak data dari Sertifikat Kalibrasi Alat Ukur Radiasi berikut ke JSON. "
        "Ambil 'facility_name' dan 'facility_address' dari bagian IDENTITAS PEMILIK (bukan laboratorium kalibrasi seperti BRIN/BPAFK). "
        "Ambil 'jenis', 'merk', 'tipe', dan 'nomor_seri' dari bagian ALAT UKUR RADIASI YANG DIKALIBRASI / IDENTITAS ALAT "
        "(JANGAN menyalin Alat Ukur Radiasi Standar milik laboratorium). Kosongkan \"\" jika tidak ada.\n\n"
        + text_blob[:3500]
    )
    try:
        rec = llm.request_record(prompt, schema, task_name="Ekstraksi Sertifikat Kalibrasi Alat Ukur Radiasi")
        if isinstance(rec, dict):
            for k in ("facility_name", "facility_address", "jenis", "merk", "tipe", "nomor_seri"):
                val = _clean(rec.get(k))
                if val and val != "-" and not current.get(k):
                    current[k] = val
    except Exception:
        warning = True
    return current, warning


def _compare_instrument_jenis(expected: str, observed: str) -> tuple[str, float | None, str]:
    if _absent(expected) or _absent(observed):
        return ("REVIEW", None, "")
    e_norm, o_norm = norm(expected), norm(observed)
    if e_norm == o_norm:
        return ("MATCH", 100.0, "")
    score = round(100.0 * SequenceMatcher(None, e_norm, o_norm).ratio(), 1)
    # Recognize standard dosimeter family equivalence when both clearly denote pocket/personal dosimeters.
    e_low, o_low = expected.lower(), observed.lower()
    if "dosimeter" in e_low and "dosimeter" in o_low and (
        ("saku" in e_low or "personal" in e_low or "baca langsung" in e_low)
        and ("saku" in o_low or "personal" in o_low)
    ):
        return ("MATCH", max(score, 90.0), "Jenis alat ukur sama-sama merupakan dosimeter perorangan / dosimeter saku.")
    if score >= 90.0:
        return ("MATCH", score, "")
    if score >= 65.0:
        return ("REVIEW", score, "Jenis alat ukur mirip pada dokumen; periksa kesesuaiannya.")
    return ("MISMATCH", score, "Jenis alat ukur berbeda dengan formulir.")


def _compare_instrument_merk(expected: str, observed: str) -> tuple[str, float | None, str]:
    if _absent(expected) or _absent(observed):
        return ("REVIEW", None, "")
    e_toks = set(re.findall(r"[a-z0-9]+", expected.lower()))
    o_toks = set(re.findall(r"[a-z0-9]+", observed.lower()))
    # Form often writes "<Type Description> <Brand>" (e.g. "Dosimeter Saku Gamma Aloka") while cert writes "Aloka".
    if o_toks and len(o_toks) <= 2 and o_toks <= e_toks and any(len(t) >= 4 for t in o_toks):
        return ("MATCH", 95.0, "Merek pada sertifikat sesuai dengan merek yang tercantum pada formulir.")
    return evaluate_exposure_field("merk_unit", expected, observed)


def _compare_instrument_tipe(expected: str, observed: str) -> tuple[str, float | None, str]:
    parts = [p.strip() for p in observed.split("/") if p.strip()] if "/" in observed else [observed]
    best = ("REVIEW", None, "")
    best_rank = (-1, -1.0)
    for part in parts:
        st, sc, note = evaluate_exposure_field("tipe_unit", expected, part)
        if st == "REVIEW" and expected and part:
            e_toks = re.findall(r"[a-z0-9]+", expected.lower())
            o_toks = re.findall(r"[a-z0-9]+", part.lower())
            # Calibration certificates often append a 1-letter radiation-type symbol (e.g. 'x', 'y' for gamma).
            if len(e_toks) >= 2 and len(o_toks) == len(e_toks) + 1 and o_toks[:-1] == e_toks and o_toks[-1] in {"x", "y"}:
                st, sc, note = ("MATCH", 95.0, "Tipe alat ukur sesuai (dengan penanda jenis radiasi pada sertifikat).")
        rank = ({"MATCH": 2, "REVIEW": 1, "MISMATCH": 0}.get(st, 0), sc or 0.0)
        if rank > best_rank:
            best_rank = rank
            best = (st, sc, note)
    return best


def _match_cert_to_instrument(certs: list[dict], instruments: list[dict]) -> dict[int, dict]:
    """Map each calibration certificate to a unique form instrument by serial number, then type."""
    assigned: dict[int, dict] = {}
    used_certs: set[int] = set()

    # Pass 1: match by normalized serial number.
    for ci, cert in enumerate(certs):
        c_sn = norm(cert.get("nomor_seri"))
        if not c_sn:
            continue
        for ii, inst in enumerate(instruments):
            if ii in assigned:
                continue
            i_sn = norm(inst.get("nomor_seri"))
            if i_sn and (c_sn == i_sn or (len(c_sn) >= 4 and len(i_sn) >= 4 and (c_sn.endswith(i_sn) or i_sn.endswith(c_sn)))):
                assigned[ii] = cert
                used_certs.add(ci)
                break

    # Pass 2: match remaining certificates by normalized tipe if unambiguous.
    for ci, cert in enumerate(certs):
        if ci in used_certs:
            continue
        c_tp = norm(cert.get("tipe"))
        if not c_tp:
            continue
        candidates = [
            ii
            for ii, inst in enumerate(instruments)
            if ii not in assigned and norm(inst.get("tipe")) == c_tp
        ]
        if len(candidates) == 1:
            assigned[candidates[0]] = cert
            used_certs.add(ci)

    return assigned


def _compare_kalibrasi_facility(
    ref_facility: str, ref_parent_inst: str, obs_fac: str
) -> tuple[str, str, float | None, str]:
    """Match calibration owner against Alamat Proyek first, falling back to parent Instansi if it yields MATCH."""
    from src.matching.suitability_matcher import compare_institution

    comp = compare_institution(ref_facility, obs_fac) if (ref_facility and obs_fac) else {"status": "REVIEW", "score": None}
    st, sc, note = facility_decision(ref_facility, obs_fac, comp.get("status", "REVIEW"), comp.get("score"))
    if (
        st != "MATCH"
        and obs_fac
        and ref_parent_inst
        and norm(ref_parent_inst) != norm(ref_facility)
    ):
        comp_p = compare_institution(ref_parent_inst, obs_fac)
        st_p, sc_p, note_p = facility_decision(
            ref_parent_inst, obs_fac, comp_p.get("status", "REVIEW"), comp_p.get("score")
        )
        if st_p == "MATCH":
            extra = (
                f"Sesuai dengan nama Instansi pemohon pada formulir ({ref_parent_inst}); "
                f"Alamat Proyek mencantumkan {ref_facility}."
                if ref_facility
                else note_p
            )
            return (ref_parent_inst, "MATCH", sc_p, extra)
    return (ref_facility, st, sc, note)


def _kalibrasi_group(documents: list[dict], app: dict, ref: dict) -> list[dict]:
    """Evaluate all calibration certificate documents together against Data Alat Ukur Radiasi + project identity."""
    instruments = app.get("radiation_instruments") or []
    ref_facility = _text(ref.get("nama_fasilitas") or ref.get("instansi"))
    ref_parent_inst = _text((app.get("general") or {}).get("instansi_asli") or (ref.get("general") or {}).get("instansi_asli"))
    ref_address = _text(ref.get("alamat_proyek"))

    if not documents:
        return []

    certs: list[dict] = []
    for doc in documents:
        path = str(storage.file_path(doc))
        pages = _read_calibration_pages(path)
        extracted = _extract_from_text(pages)
        extracted, warn = _extract_with_llm_fallback(path, pages, extracted)
        if warn:
            doc["_uncacheable"] = True
        extracted["doc_id"] = doc["id"]
        extracted["filename"] = doc.get("filename") or ""
        certs.append(extracted)

    if not instruments:
        rows = []
        for idx, cert in enumerate(certs, 1):
            pg = cert.get("page") or 1
            did = cert["doc_id"]
            if ref_facility or cert.get("facility_name"):
                st, sc, note = facility_decision(ref_facility, cert.get("facility_name") or "", "REVIEW", None)
                rows.append(_row(f"Sertifikat {idx}: Nama Instansi", ref_facility, cert.get("facility_name") or "", st, sc, pg, note, did, cert.get("facility_name")))
            if ref_address or cert.get("facility_address"):
                st, sc, note = compare_address(ref_address, cert.get("facility_address") or "") if (ref_address and cert.get("facility_address")) else ("REVIEW", None, "")
                rows.append(_row(f"Sertifikat {idx}: Alamat", ref_address, cert.get("facility_address") or "", st, sc, pg, note, did, cert.get("facility_address")))
            for lbl, key in (("Jenis Alat", "jenis"), ("Merk", "merk"), ("Tipe", "tipe"), ("Nomor Seri", "nomor_seri")):
                rows.append(_row(f"Sertifikat {idx}: {lbl}", "", cert.get(key) or "", "REVIEW", None, pg, "Data alat ukur pada formulir belum tersedia.", did, cert.get(key)))
        return rows

    mapping = _match_cert_to_instrument(certs, instruments)
    used_doc_ids = {c["doc_id"] for c in mapping.values()}
    rows: list[dict] = []

    for ii, inst in enumerate(instruments):
        idx_num = ii + 1
        cert = mapping.get(ii)
        prefix = f"Alat Ukur {idx_num}"
        if cert is None:
            for lbl, key in (("Jenis Alat", "jenis"), ("Merk", "merk"), ("Tipe", "tipe"), ("Nomor Seri", "nomor_seri")):
                rows.append(
                    _row(
                        f"{prefix}: {lbl}",
                        inst.get(key) or "",
                        "",
                        "REVIEW",
                        None,
                        None,
                        "Sertifikat kalibrasi untuk alat ukur ini belum ditemukan atau nomor seri belum terbaca; periksa dokumen sumber.",
                        documents[0]["id"],
                    )
                )
            continue

        did = cert["doc_id"]
        pg = cert.get("page") or 1

        # Facility Name & Address (matching against Alamat Proyek / Nama Fasilitas, fallback to parent Instansi)
        obs_fac = cert.get("facility_name") or ""
        if ref_facility or ref_parent_inst or obs_fac:
            exp_fac, st, sc, note = _compare_kalibrasi_facility(ref_facility, ref_parent_inst, obs_fac)
            rows.append(
                _row(
                    f"{prefix}: Nama Instansi",
                    exp_fac,
                    obs_fac,
                    st,
                    sc,
                    pg,
                    note,
                    did,
                    obs_fac,
                    {"type": "kalibrasi", "group": "Identitas Pemilik", "threshold": threshold_label_for_kind("institution")},
                )
            )

        obs_addr = cert.get("facility_address") or ""
        if ref_address or obs_addr:
            if ref_address and obs_addr:
                st, sc, note = compare_address(ref_address, obs_addr)
            else:
                st, sc, note = ("REVIEW", None, "Alamat pemilik pada sertifikat kalibrasi belum terbaca.")
            rows.append(
                _row(
                    f"{prefix}: Alamat",
                    ref_address,
                    obs_addr,
                    st,
                    sc,
                    pg,
                    note,
                    did,
                    obs_addr,
                    {"type": "kalibrasi", "group": "Identitas Pemilik", "threshold": threshold_label_for_kind("address")},
                )
            )

        # 4 Instrument Fields: Jenis Alat, Merk, Tipe, Nomor Seri
        exp_jenis, obs_jenis = inst.get("jenis") or "", cert.get("jenis") or ""
        st_j, sc_j, note_j = _compare_instrument_jenis(exp_jenis, obs_jenis)
        rows.append(
            _row(
                f"{prefix}: Jenis Alat",
                exp_jenis,
                obs_jenis,
                st_j,
                sc_j,
                pg,
                note_j,
                did,
                obs_jenis,
                {"type": "kalibrasi", "group": "Data Alat Ukur Radiasi", "threshold": threshold_label_for_kind("model")},
            )
        )

        exp_merk, obs_merk = inst.get("merk") or "", cert.get("merk") or ""
        st_m, sc_m, note_m = _compare_instrument_merk(exp_merk, obs_merk)
        rows.append(
            _row(
                f"{prefix}: Merk",
                exp_merk,
                obs_merk,
                st_m,
                sc_m,
                pg,
                note_m,
                did,
                obs_merk,
                {"type": "kalibrasi", "group": "Data Alat Ukur Radiasi", "threshold": threshold_label_for_kind("brand")},
            )
        )

        exp_tipe, obs_tipe = inst.get("tipe") or "", cert.get("tipe") or ""
        st_t, sc_t, note_t = _compare_instrument_tipe(exp_tipe, obs_tipe)
        rows.append(
            _row(
                f"{prefix}: Tipe",
                exp_tipe,
                obs_tipe,
                st_t,
                sc_t,
                pg,
                note_t,
                did,
                obs_tipe,
                {"type": "kalibrasi", "group": "Data Alat Ukur Radiasi", "threshold": threshold_label_for_kind("model")},
            )
        )

        exp_sn, obs_sn = inst.get("nomor_seri") or "", cert.get("nomor_seri") or ""
        st_s, sc_s, note_s = evaluate_exposure_field("nomor_seri_unit", exp_sn, obs_sn)
        rows.append(
            _row(
                f"{prefix}: Nomor Seri",
                exp_sn,
                obs_sn,
                st_s,
                sc_s,
                pg,
                note_s,
                did,
                obs_sn,
                {"type": "kalibrasi", "group": "Data Alat Ukur Radiasi", "threshold": threshold_label_for_kind("serial")},
            )
        )

    # Surface any unmapped certificate so evaluator never misses an extra/mismatched file.
    for extra_idx, cert in enumerate([c for c in certs if c["doc_id"] not in used_doc_ids], 1):
        did = cert["doc_id"]
        pg = cert.get("page") or 1
        rows.append(
            _row(
                f"Sertifikat Tambahan {extra_idx}: Nomor Seri",
                "",
                cert.get("nomor_seri") or cert.get("tipe") or "Belum terbaca",
                "REVIEW",
                None,
                pg,
                "Sertifikat kalibrasi belum terpetakan ke daftar Data Alat Ukur Radiasi pada formulir; periksa sumber.",
                did,
                cert.get("nomor_seri") or cert.get("tipe"),
            )
        )

    return rows


def _kalibrasi(doc: dict, app: dict, ref: dict) -> list[dict]:
    return _kalibrasi_group([doc], app, ref)
