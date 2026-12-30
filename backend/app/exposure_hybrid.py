"""Bounded hybrid Qwen LLM fallback for radiation exposure & tube leakage reports."""

from __future__ import annotations

from difflib import SequenceMatcher
import os
import re
import unicodedata

from rapidfuzz import fuzz

from .protection import llm
from .protection.extraction import compact, norm

EQUIPMENT_FIELDS = (
    "merk_unit",
    "tipe_unit",
    "nomor_seri_unit",
    "merk_tabung",
    "tipe_tabung",
    "nomor_seri_tabung",
)

FIELD_LABELS = {
    "merk_unit": "Merek unit",
    "tipe_unit": "Tipe unit",
    "nomor_seri_unit": "No. seri unit",
    "merk_tabung": "Merek tabung",
    "tipe_tabung": "Tipe tabung",
    "nomor_seri_tabung": "No. seri insersi tabung",
}

_DETECTOR_CONTEXT_RE = re.compile(
    r"(?i)\b(?:detector(?:\s+(?:model|type|s\s*/\s*n|sn|serial))?|"
    r"surveymeter|survey\s+meter|alat\s+ukur|"
    r"dose\s+rate\s+(?:instrument|meter)|testing\s+equipment|"
    r"calibrator|dosimeter)\b"
)

_TARGET_CONTEXT_RE = re.compile(
    r"(?i)\b(?:instrument(?:\s+(?:model|type|s\s*/\s*n|sn|serial))?|"
    r"equipment(?:\s+(?:model|name|s\s*/\s*n|sn|serial))?|"
    r"tested\s+device(?:\s+(?:model|type|s\s*/\s*n|sn|serial))?|"
    r"pesawat|tabung|x-?ray\s*tube|generator|"
    r"identitas\s+peralatan|data\s+(?:alat|pesawat|unit|tabung)|"
    r"merek|merk|tipe(?:\s+(?:unit|tabung))?|nomor\s+seri(?:\s+(?:unit|alat|tabung|insersi))?|"
    r"manufacturer|portable\s+xrf|analyzer|spectrometer)\b"
)

_SIGNOFF_CUE_RE = re.compile(
    r"(?i)\b(?:verified\s+by|checked\s+by|approved\s+by|authorized(?:\s+by)?|"
    r"signed\s+by|signature|mengetahui|menyetujui|disahkan|pengesahan|"
    r"ditandatangani|tanda\s+tangan|ttd)\b"
)

_CONTRACTOR_HINT_RE = re.compile(
    r"(?i)\b(?:tewksbury|radcliff|ma\s+0\d{4}|usa|suzhou|china|"
    r"penguji|laboratorium|laboratory|calibrator|surveymeter|"
    r"nuklindolab|ruisen|radiation\s+technology|importir|entrusting|supplier)\b|www\.|@"
)

_PAGE_CUE_RE = re.compile(
    r"(?i)\b(?:model|serial|s\s*/\s*n|merek|merk|manufacturer|instrument|"
    r"equipment|pesawat|tabung|identitas|instansi|fasilitas|rumah\s+sakit|"
    r"conducted\s+by|approved\s+by|checked\s+by|mengetahui|pengesahan)\b"
)

_GENERIC_DEVICE_NOUN_RE = re.compile(
    r"(?i)\b(?:analyzer|analyzers|spectrometer|radiography|fluoroscopy|"
    r"x[\s\-]?ray\s+(?:system|unit|device|machine|tube)|xray\s*tube|"
    r"pesawat\s+sinar[\s\-]?x|tabung(?:\s+sinar[\s\-]?x)?)\b"
)


def _is_generic_device_noun(value: str) -> bool:
    """True when text describes an apparatus category with no model code/digits."""
    s = _space(value)
    return bool(s) and not any(ch.isdigit() for ch in s) and bool(_GENERIC_DEVICE_NOUN_RE.search(s))


_MODEL_ONLY_LABEL_RE = re.compile(
    r"(?i)\b(?:equipment|instrument|unit|device)?\s*(?:model|tipe|type)\s*:\s*$"
)


def _has_model_only_label(value: str, page_text: str) -> bool:
    """True when value occurs directly after an explicit Model/Type label (not Serial)."""
    toks = _tokens(value)
    if not toks:
        return False
    pat = re.compile(r"(?is)" + r"[^a-z0-9]{0,4}".join(map(re.escape, toks)))
    for m in pat.finditer(page_text):
        before = page_text[max(0, m.start() - 40) : m.start()]
        if _MODEL_ONLY_LABEL_RE.search(before):
            return True
    return False


_EXPLICIT_MODEL_ANY_LABEL_RE = re.compile(
    r"(?i)\b(?:model|tipe|type)\s+(?:wadah\s+)?(?:tabung|housing|insert|alat|unit)\s*[:=]\s*$"
)
_DISTRIBUTOR_SECTION_RE = re.compile(
    r"(?i)\b(?:data\s+pengalih|nama\s+pengalih|data\s+penguji|importir(?:\s+dan\s+instalatir)?|instalatir|supplier)\b"
)


def _is_invalid_brand_candidate(value: str, page_text: str) -> bool:
    """Reject model codes, model-labelled tokens, and distributor/pengalih company names for merk_*."""
    s = _space(value)
    if not s:
        return True
    if len(s.split()) == 1 and re.search(r"[A-Za-z]", s) and len(re.findall(r"\d", s)) >= 2:
        return True
    if _has_model_only_label(s, page_text):
        return True
    toks = _tokens(s)
    if not toks:
        return True
    pat = re.compile(r"(?is)" + r"[^a-z0-9]{0,4}".join(map(re.escape, toks)))
    matches = list(pat.finditer(page_text))
    if not matches:
        return False
    distributor_hits = 0
    for m in matches:
        before45 = page_text[max(0, m.start() - 45) : m.start()]
        if _EXPLICIT_MODEL_ANY_LABEL_RE.search(before45):
            return True
        before180 = page_text[max(0, m.start() - 180) : m.start()]
        dist_matches = list(_DISTRIBUTOR_SECTION_RE.finditer(before180))
        eq_matches = list(_EQUIPMENT_SECTION_RE.finditer(before180))
        if dist_matches and (not eq_matches or dist_matches[-1].end() > eq_matches[-1].end()):
            distributor_hits += 1
    return distributor_hits > 0 and distributor_hits == len(matches)


_EXPLICIT_MODEL_LINE_RE = re.compile(
    r"(?im)\b(?:equipment|instrument|unit|device|pesawat)\s+(?:model|tipe|type)\s*:\s*([A-Za-z0-9][A-Za-z0-9\-./ ]{1,35}?)(?=\s{2,}|\r|\n|$)"
)


def _extract_explicit_labeled_model(page_text: str) -> str:
    """Recover explicit non-detector 'Equipment/Instrument Model: <val>' if Qwen skipped it."""
    for m in _EXPLICIT_MODEL_LINE_RE.finditer(page_text):
        cand = _space(m.group(1)).strip(" :;|")
        if (
            cand
            and not _is_generic_device_noun(cand)
            and not _in_detector_only_context(cand, page_text)
        ):
            return cand
    return ""


def _space(value) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip()


def _absent(value) -> bool:
    s = _space(value)
    return not s or s.casefold() in {
        "—",
        "-",
        "–",
        "n/a",
        "na",
        "none",
        "null",
        "tidak ada",
        "tidak ditemukan",
    }


def _tokens(value: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKC", str(value or "")).casefold())


def is_token_subset_model(expected: str, observed: str) -> bool:
    """True when one model is a strict whole-word token subset of the other.

    Examples:
        - 'DXL 800' vs 'DXL 800 Niton' -> True (missing sub-brand word, REVIEW)
        - 'TrueX' vs 'TrueX G5' -> True (missing family suffix token, REVIEW)
        - 'E7894' vs 'E7894X' -> False (altered alphanumeric code, MISMATCH)
        - 'DXL 800' vs 'DXL 900 Niton' -> False (different token '800' != '900', MISMATCH)
    """
    exp_toks = _tokens(expected)
    obs_toks = _tokens(observed)
    if not exp_toks or not obs_toks:
        return False
    exp_set, obs_set = set(exp_toks), set(obs_toks)
    if exp_set == obs_set:
        return False
    # Require the larger phrase to actually have >=2 distinct tokens so single-token
    # alphanumeric alterations like E7894 vs E7894X never pass as subset.
    if max(len(exp_set), len(obs_set)) < 2:
        return False
    return obs_set < exp_set or exp_set < obs_set


def _ocr_serial_key(value: str) -> str:
    trans = str.maketrans({"o": "0", "i": "1", "l": "1", "s": "5", "z": "2", "b": "8"})
    return re.sub(r"[^a-z0-9]", "", _space(value).casefold()).translate(trans)


_MODEL_LABEL_RE = re.compile(r"\b(?:model|tipe|type)\s*[:=]\s*", re.I)


_CORP_SUFFIX_RE = re.compile(
    r"(?:,\s*|\s+)(?:co\.?\s*,?\s*ltd\.?|ltd\.?|inc\.?|corp(?:oration)?\.?|gmbh|s\.?a\.?|llc|tbk\.?)\s*$",
    re.I,
)
_TEXT_DASH_DESCRIPTOR_RE = re.compile(r"\s+[–—-]\s+([^0-9]+)$")
_TEXT_PAREN_DESCRIPTOR_RE = re.compile(r"\s*[\(\[]\s*([^0-9()\[\]]+)\s*[\)\]]\s*$")


def _strip_corp_suffix(value: str) -> str:
    s = re.sub(r"^(?:PT|CV)\.?\s+", "", _space(value), flags=re.I).strip(" ,.")
    for _ in range(3):
        nxt = _CORP_SUFFIX_RE.sub("", s).strip(" ,.")
        if nxt == s or not nxt:
            break
        s = nxt
    return s


def _strip_textual_model_descriptors(value: str) -> str:
    s = _space(value)
    for _ in range(3):
        nxt = _TEXT_PAREN_DESCRIPTOR_RE.sub("", s).strip()
        nxt = _TEXT_DASH_DESCRIPTOR_RE.sub("", nxt).strip()
        if nxt == s or not nxt:
            break
        s = nxt
    return s


_MODEL_CATEGORY_PREFIX_RE = re.compile(
    r"^(?:(?:(?:digital|general|mobile|portable|fixed|diagnostic|medical|fluoroscopy|radiography)\s+){0,4}"
    r"(?:x[\s-]*ray|sinar[\s-]*x|pesawat\s+sinar[\s-]*x|radiography|fluoroscopy)"
    r"(?:\s+(?:system|unit|machine|apparatus|equipment|device|diagnostic))*"
    r"\s*[:\-–—]?\s*)+",
    re.I,
)


def strip_model_category_prefix(value: str, brand: str = "") -> str:
    """Strip leading generic imaging-system wording (and optional brand) before a model code."""
    s = _MODEL_LABEL_RE.sub("", _space(value)).strip()
    if brand:
        brand_tokens = _tokens(brand)
        if brand_tokens:
            brand_pat = re.compile(
                r"^(?:" + r"[\s\-]*".join(re.escape(t) for t in brand_tokens) + r")\s+",
                re.I,
            )
            s = brand_pat.sub("", s).strip()
    # Strip a single leading brand-like manufacturer word if followed by a generic X-ray system phrase.
    s = re.sub(
        r"^[A-Za-z][A-Za-z0-9\-]{1,18}\s+(?=(?:diagnostic|general|digital|mobile|portable|x[\s-]*ray)\b)",
        "",
        s,
        flags=re.I,
    ).strip()
    stripped = _MODEL_CATEGORY_PREFIX_RE.sub("", s).strip()
    if stripped and any(ch.isdigit() for ch in stripped):
        return stripped
    return s


def has_housing_vs_insert_match(pages: list[dict], expected: str, observed: str) -> bool:
    """True when the same document lists a Housing model matching expected alongside an Insert model."""
    exp_n = norm(expected)
    obs_n = norm(observed)
    if not exp_n or not obs_n or exp_n == obs_n or not pages:
        return False
    if not (exp_n.startswith(obs_n) or obs_n.startswith(exp_n)):
        return False
    housing_re = re.compile(
        r"(?i)\b(?:wadah\s+tabung|tube\s+housing|housing)\b[^\n]{0,180}?\b(?:model|tipe|type)?\s*[:=]?\s*([A-Z0-9][A-Z0-9\-/\s]{2,24})"
    )
    found_housing = False
    for page in pages[:4]:
        text = page.get("text") or ""
        if exp_n not in norm(text):
            continue
        lines = [l for l in text.splitlines() if l.strip()]
        for idx, line in enumerate(lines):
            if re.search(r"(?i)\b(?:wadah\s+tabung|tube\s+housing|housing)\b", line):
                window = " ".join(lines[idx : idx + 5])
                if exp_n in norm(window):
                    found_housing = True
                    break
            hm = housing_re.search(line)
            if hm and exp_n in norm(hm.group(1)):
                found_housing = True
                break
        if found_housing:
            return True
    return False


def has_housing_serial_match(pages: list[dict], expected: str, observed: str) -> bool:
    """True when the same document lists expected as a Tube Housing serial alongside observed."""
    exp_n = norm(expected)
    obs_n = norm(observed)
    if not exp_n or not obs_n or exp_n == obs_n or not pages:
        return False
    housing_re = re.compile(r"(?i)\b(?:wadah\s+tabung|tube\s+housing|housing)\b")
    section_stop_re = re.compile(r"^\s*(?:[C-Z]|[IVX]+)\.\s+[A-Za-z]")
    serial_re = re.compile(
        r"(?i)\b(?:nomor\s+seri|no\.?\s*seri|serial\s*(?:no\.?|number)?|s/n)\b"
    )
    for page in pages[:4]:
        text = page.get("text") or ""
        if not re.search(rf"(?<![a-z0-9]){re.escape(exp_n)}(?![a-z0-9])", text.lower().replace("-", "")):
            continue
        if obs_n not in norm(text):
            continue
        lines = [l for l in text.splitlines() if l.strip()]
        for idx, line in enumerate(lines):
            if housing_re.search(line):
                window_lines = [line]
                for nxt in lines[idx + 1 : idx + 10]:
                    if section_stop_re.match(nxt):
                        break
                    window_lines.append(nxt)
                window_text = " ".join(window_lines)
                if serial_re.search(window_text) and re.search(
                    rf"(?<![a-z0-9]){re.escape(exp_n)}(?![a-z0-9])",
                    window_text.lower().replace("-", ""),
                ):
                    return True
    return False


def annotate_housing_serial_crossrefs(sections: list[dict]) -> list[dict]:
    """Unify status and score to REVIEW for tube serial and tube model rows when another doc confirms Housing vs Insert."""

    def _tube_kind(field_name: str) -> str | None:
        low = str(field_name or "").lower()
        if "tabung" not in low:
            return None
        if "seri" in low:
            return "serial"
        if "tipe" in low:
            return "model"
        return None

    confirmed: dict[tuple[str, str, str], dict] = {}
    for sec in sections or []:
        sec_name = (
            str(sec.get("name") or sec.get("category") or "").split("·", 1)[0].strip()
            or "dokumen lain"
        )
        for r in sec.get("rows") or []:
            if r.get("status") != "REVIEW":
                continue
            kind = _tube_kind(r.get("field") or "")
            if not kind:
                continue
            det = r.get("detail") or {}
            note_low = str(r.get("note") or "").lower()
            is_housing_conflict = bool(det.get("housing_conflict")) or (
                "housing" in note_low and ("wadah tabung" in note_low or "insersi" in note_low or "insert tabung" in note_low)
            )
            if not is_housing_conflict:
                continue
            exp_raw = str(r.get("expected") or "").strip()
            obs_raw = str(r.get("observed") or "").strip()
            exp_n, obs_n = norm(exp_raw), norm(obs_raw)
            if not exp_n or not obs_n or exp_n == obs_n:
                continue
            entry = confirmed.setdefault(
                (kind, exp_n, obs_n),
                {
                    "sources": [],
                    "exp": exp_raw,
                    "obs": obs_raw,
                    "score": r.get("score"),
                },
            )
            if entry["score"] is None and r.get("score") is not None:
                entry["score"] = r.get("score")
            if sec_name not in entry["sources"]:
                entry["sources"].append(sec_name)
    if not confirmed:
        return sections
    for sec in sections or []:
        for r in sec.get("rows") or []:
            if r.get("status") != "MISMATCH":
                continue
            kind = _tube_kind(r.get("field") or "")
            if not kind:
                continue
            key = (kind, norm(r.get("expected") or ""), norm(r.get("observed") or ""))
            info = confirmed.get(key)
            if not info:
                continue
            src_list = " / ".join(info["sources"])
            r["status"] = "REVIEW"
            r["score"] = info["score"] if info["score"] is not None else round(
                100.0 * SequenceMatcher(None, key[1], key[2]).ratio(), 1
            )
            if kind == "serial":
                r["note"] = (
                    f"No. seri formulir ({info['exp']}) terkonfirmasi sebagai No. Seri Wadah Tabung (Housing) "
                    f"pada {src_list}, sedangkan No. Seri Insersi terbaca {info['obs']} — perlu verifikasi evaluator."
                )
            else:
                r["note"] = (
                    f"Kode formulir ({info['exp']}) terkonfirmasi sebagai kode Wadah Tabung (Housing) "
                    f"pada {src_list}, sedangkan kode Insert Tabung terbaca {info['obs']} — perlu verifikasi evaluator."
                )
            det = r.get("detail")
            if isinstance(det, dict):
                det["housing_conflict"] = True
    return sections


def has_alphabetic_variant_suffix(expected: str, observed: str) -> str | None:
    """Return short trailing alphabetic variant suffix when one multi-word model extends the other.

    Examples:
        - ('Radspeed Pro', 'RADspeedProMC') -> 'MC'
        - ('PHOT-X II S 505 WK', 'PHOT X IIS 505') -> 'WK'
    """
    exp_norm = norm(expected)
    obs_norm = norm(observed)
    if not exp_norm or not obs_norm or exp_norm == obs_norm:
        return None
    for base_raw, base_norm, full_norm in (
        (expected, exp_norm, obs_norm),
        (observed, obs_norm, exp_norm),
    ):
        if len(_tokens(base_raw)) >= 2 and len(base_norm) >= 8 and full_norm.startswith(base_norm):
            suffix = full_norm[len(base_norm) :]
            if 1 <= len(suffix) <= 4 and suffix.isalpha():
                return suffix.upper()
    return None


def evaluate_exposure_field(field_key: str, expected: str, observed: str, *, brand: str = ""):
    """Compare expected vs observed equipment field conservatively without hardcoding."""
    if _absent(expected) or _absent(observed):
        return ("REVIEW", None, "")

    exp = _space(expected)
    obs = _space(observed)
    from src.extraction.program_evidence import _same_brand

    exp_norm = norm(exp)
    obs_norm = norm(obs)
    seq_score = round(100.0 * SequenceMatcher(None, exp_norm, obs_norm).ratio(), 1)

    if field_key.startswith("merk"):
        if exp_norm == obs_norm or _same_brand(exp, obs):
            return ("MATCH", 100.0, "")
        exp_corp = norm(_strip_corp_suffix(exp))
        obs_corp = norm(_strip_corp_suffix(obs))
        if exp_corp and exp_corp == obs_corp:
            return ("MATCH", 98.0, "Merek sesuai setelah normalisasi badan hukum pabrikan.")
        if (
            len(exp_corp) >= 6
            and len(obs_corp) >= 6
            and (exp_corp in obs_corp or obs_corp in exp_corp)
            and len(_tokens(_strip_corp_suffix(exp))) >= 2
            and len(_tokens(_strip_corp_suffix(obs))) >= 2
        ):
            return ("MATCH", 95.0, "Merek inti sama; dokumen mencantumkan nama lengkap pabrikan.")
        if seq_score >= 90.0:
            return ("MATCH", seq_score, "Merek sesuai setelah toleransi ejaan.")
        exp_set, obs_set = set(_tokens(exp)), set(_tokens(obs))
        common = exp_set & obs_set
        token_set_score = fuzz.token_set_ratio(exp.casefold(), obs.casefold())
        if (
            common
            and (obs_set <= exp_set or exp_set <= obs_set or token_set_score >= 80 or seq_score >= 65)
        ):
            return (
                "REVIEW",
                seq_score,
                "Merek mirip / parsial pada dokumen; perlu verifikasi visual",
            )
        return ("MISMATCH", seq_score, "Merek berbeda.")

    if field_key.startswith("tipe"):
        if exp_norm == obs_norm:
            return ("MATCH", 100.0, "")
        exp_unlabeled = norm(_MODEL_LABEL_RE.sub("", exp))
        obs_unlabeled = norm(_MODEL_LABEL_RE.sub("", obs))
        if exp_unlabeled and exp_unlabeled == obs_unlabeled:
            return (
                "MATCH",
                100.0,
                "Tipe alat sesuai setelah mengabaikan label penanda 'Model/Tipe'.",
            )
        exp_desc = norm(_strip_textual_model_descriptors(_MODEL_LABEL_RE.sub("", exp)))
        obs_desc = norm(_strip_textual_model_descriptors(_MODEL_LABEL_RE.sub("", obs)))
        if exp_desc and exp_desc == obs_desc:
            return (
                "MATCH",
                100.0,
                "Model alat identik setelah mengabaikan keterangan deskriptif.",
            )
        exp_clean = norm(strip_model_category_prefix(exp, brand))
        obs_clean = norm(strip_model_category_prefix(obs, brand))
        if exp_clean and exp_clean == obs_clean:
            return (
                "MATCH",
                100.0,
                "Kode model sesuai setelah mengabaikan keterangan jenis sistem/merek di depan.",
            )
        brand_norm = norm(brand) if brand else ""
        if len(brand_norm) >= 2 and obs_norm == brand_norm + exp_norm:
            return ("MATCH", 100.0, "Tipe alat mencantumkan nama merek di depan kode tipe.")
        # Trim trailing electrical ratings such as '30kW' when base model is exact.
        from .analysis.equipment import _trim_model_spec

        trimmed = _trim_model_spec(exp, obs)
        if trimmed:
            return ("MATCH", 100.0, f"Spesifikasi kelistrikan {trimmed[1]} dipisahkan dari kode tipe.")
        # Equal-length 0/O, 1/I/l, S/5, Z/2, B/8 ambiguity -> REVIEW.
        trans = str.maketrans({"o": "0", "i": "1", "l": "1", "s": "5", "z": "2", "b": "8"})
        if len(exp_norm) == len(obs_norm) and exp_norm.translate(trans) == obs_norm.translate(trans):
            return ("REVIEW", seq_score, "Potensi perbedaan karakter OCR; periksa model.")
        if is_token_subset_model(exp, obs):
            return (
                "REVIEW",
                seq_score,
                "Tipe alat parsial pada dokumen; perlu verifikasi visual",
            )
        # Multi-word unit model name with a short trailing alphabetic variant suffix
        # (e.g. 'Radspeed Pro' vs 'RADspeedProMC', or 'PHOT-X II S 505 WK' vs 'PHOT X IIS 505').
        variant_suffix = has_alphabetic_variant_suffix(exp, obs)
        if variant_suffix:
            if len(obs_norm) > len(exp_norm):
                note = f"Tipe alat sesuai pada nama dasar dengan tambahan varian '{variant_suffix}'; periksa kesesuaian model."
            else:
                note = f"Tipe alat sesuai pada nama dasar, tetapi dokumen tidak mencantumkan akhiran varian '{variant_suffix}'; periksa kesesuaian model."
            return ("REVIEW", seq_score, note)
        # For tube models (tipe_tabung only), a single trailing 'X' commonly distinguishes
        # the tube housing/assembly code from the insert code (e.g. E7894 vs E7894X).
        if field_key == "tipe_tabung" and exp_norm and obs_norm:
            short, long = (exp_norm, obs_norm) if len(exp_norm) < len(obs_norm) else (obs_norm, exp_norm)
            if len(short) >= 4 and re.search(r"\d", short) and long == short + "x":
                return (
                    "REVIEW",
                    seq_score,
                    "Kode dasar tipe tabung sama; akhiran 'X' umumnya menandakan wadah tabung (housing/assembly), bukan insersi tabung. Periksa kesesuaian pada dokumen sumber.",
                )
        return ("MISMATCH", seq_score, "Kode model berbeda.")

    if field_key.startswith("nomor_seri"):
        if exp_norm == obs_norm:
            return ("MATCH", 100.0, "")
        if _ocr_serial_key(exp) and _ocr_serial_key(exp) == _ocr_serial_key(obs):
            return ("REVIEW", seq_score, "Kemungkinan ambiguitas karakter OCR pada nomor seri; periksa visual.")
        return ("MISMATCH", 0.0, "Nomor seri berbeda.")

    return ("REVIEW", seq_score, "")


def _quote_grounded(quote: str, page_text: str) -> bool:
    q_comp = compact(quote).casefold()
    p_comp = compact(page_text).casefold()
    if len(q_comp) < 4:
        return False
    if q_comp in p_comp:
        return True
    segments = [
        compact(seg).casefold()
        for seg in re.split(r"\s*(?:\.\.\.+|\||[\r\n]+)\s*", str(quote or ""))
        if len(compact(seg)) >= 4
    ]
    return bool(segments) and all(seg in p_comp for seg in segments)


def _value_grounded(value: str, page_text: str) -> bool:
    v = _space(value)
    if _absent(v):
        return False
    vn = norm(v)
    pn = norm(page_text)
    if len(vn) >= 2 and vn in pn:
        return True
    toks = [t for t in _tokens(v) if len(t) >= 2]
    if not toks:
        return False
    p_low = _space(page_text).casefold()
    return all(t in p_low for t in toks)


_DETECTOR_SECTION_RE = re.compile(
    r"(?i)\b(?:data\s+alat\s+ukur|identitas\s+alat\s+ukur|alat\s+ukur(?:\s+radiasi)?|"
    r"surveymeter|survey\s+meter|dosimeter|calibrator|measuring\s+instrument)\b"
)

_EQUIPMENT_SECTION_RE = re.compile(
    r"(?i)\b(?:data\s+(?:alat(?!\s+ukur)|pesawat|unit|tabung|generator|sumber\s+radiasi)|"
    r"identitas\s+(?:peralatan|pesawat)|pesawat\s+sinar[- ]?x|tested\s+device(?:\s+model)?)\b"
)


def _in_detector_only_context(value: str, page_text: str) -> bool:
    """Reject values that appear ONLY next to detector/surveymeter labels or sections."""
    toks = _tokens(value)
    if not toks:
        return True
    pat = re.compile(r"(?is)" + r"[^a-z0-9]{0,4}".join(map(re.escape, toks)))
    matches = list(pat.finditer(page_text))
    if not matches:
        # Fallback on compact text when spacing/punctuation differs.
        return False
    detector_hits = 0
    target_hits = 0
    for m in matches:
        sec_before = page_text[max(0, m.start() - 280) : m.start()]
        sec_det = list(_DETECTOR_SECTION_RE.finditer(sec_before))
        sec_eq = list(_EQUIPMENT_SECTION_RE.finditer(sec_before))
        in_detector_section = bool(sec_det) and (
            not sec_eq or sec_det[-1].end() > sec_eq[-1].end()
        )
        # Look only backward on a bounded window before the match.
        before = page_text[max(0, m.start() - 80) : m.start()]
        det_matches = list(_DETECTOR_CONTEXT_RE.finditer(before))
        tgt_matches = list(_TARGET_CONTEXT_RE.finditer(before))
        det_pos = det_matches[-1].end() if det_matches else -1
        tgt_pos = tgt_matches[-1].end() if tgt_matches else -1
        if in_detector_section or det_pos > tgt_pos:
            detector_hits += 1
        elif tgt_pos >= 0:
            target_hits += 1
    return detector_hits > 0 and target_hits == 0 and detector_hits == len(matches)


def _is_contractor_or_oem(value: str, page_text: str) -> bool:
    val = _space(value)
    if not val:
        return True
    if _CONTRACTOR_HINT_RE.search(val):
        return True
    val_norm = norm(val)
    for line in page_text.splitlines():
        if val_norm and val_norm in norm(line):
            if _CONTRACTOR_HINT_RE.search(line) and not re.search(
                r"(?i)\b(?:pelanggan|pemohon|pemilik|tested\s+unit|hospital|klinik|rumah\s+sakit)\b",
                line,
            ):
                return True
            if re.search(r"(?i)\b(?:nama\s+perusahaan\s*/\s*importir|identitas\s+penguji|entrusting)\b", line):
                return True
    return False


def _run_tesseract_png(png_bytes: bytes) -> str:
    import subprocess

    for psm in ("3", "6"):
        res = subprocess.run(
            [
                os.getenv("BAPETEN_TESSERACT_CMD") or "tesseract",
                "stdin",
                "stdout",
                "-l",
                os.getenv("BAPETEN_TESS_LANG") or "ind+eng",
                "--psm",
                psm,
            ],
            input=png_bytes,
            capture_output=True,
            timeout=30,
            env={**os.environ, "OMP_THREAD_LIMIT": "2"},
        )
        if res.returncode == 0:
            txt = res.stdout.decode("utf-8", errors="replace").strip()
            if len(re.sub(r"\s+", "", txt)) >= 20 or psm == "6":
                return txt
    return ""


def _ocr_embedded_images_pdf(doc, page) -> str:
    """Fallback OCR directly on embedded images when framed page rendering yields empty text."""
    import io
    from PIL import Image, ImageOps

    candidates = []
    seen_xrefs: set[int] = set()
    for info in page.get_images():
        xref = info[0]
        if xref in seen_xrefs:
            continue
        seen_xrefs.add(xref)
        try:
            raw = doc.extract_image(xref)
        except Exception:
            continue
        if not raw or not raw.get("image"):
            continue
        width = int(raw.get("width") or 0)
        height = int(raw.get("height") or 0)
        if min(width, height) < 200:
            continue
        candidates.append((width * height, raw["image"]))
    candidates.sort(key=lambda item: item[0], reverse=True)
    chunks: list[str] = []
    for _, img_bytes in candidates[:2]:
        try:
            with Image.open(io.BytesIO(img_bytes)) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
                im.thumbnail((2400, 2400))
                buf = io.BytesIO()
                im.save(buf, format="PNG")
                txt = _run_tesseract_png(buf.getvalue())
        except Exception:
            continue
        if txt:
            chunks.append(txt)
    return "\n".join(chunks)


def _extract_paired_equipment_tables(path: str, page_idx: int) -> str:
    """Linearize structured 2-column equipment tables (e.g. Data Tabung | Data Generator) separately."""
    try:
        import pdfplumber

        with pdfplumber.open(path) as pdoc:
            if not (0 <= page_idx < len(pdoc.pages)):
                return ""
            tables = pdoc.pages[page_idx].extract_tables() or []
    except Exception:
        return ""
    blocks = []
    for tbl in tables:
        if not tbl or not tbl[0]:
            continue
        header_cells = [_space(c or "") for c in tbl[0]]
        joined_head = " ".join(header_cells)
        if not re.search(r"(?i)\bdata\s+(?:tabung|generator|wadah\s+tabung|pesawat)\b", joined_head):
            continue
        if len(header_cells) >= 4:
            left_title = header_cells[0] or "Kolom Kiri"
            right_title = next((c for c in header_cells[2:] if c), "Kolom Kanan")
            left_lines = [f"[{left_title}]"]
            right_lines = [f"[{right_title}]"]
            for row in tbl[1:]:
                cells = [_space(c or "") for c in row]
                if len(cells) >= 2 and (cells[0] or cells[1]):
                    left_lines.append(f"{cells[0]}: {cells[1]}".strip(": "))
                if len(cells) >= 4 and (cells[2] or cells[3]):
                    right_lines.append(f"{cells[2]}: {cells[3]}".strip(": "))
            blocks.extend(left_lines)
            blocks.extend(right_lines)
    return "\n".join(blocks)


def read_exposure_pages(path: str) -> list[dict]:
    """Read exposure/leakage/functional document pages (PDF or image) with OCR fallback."""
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
            return [{"page": 1, "text": txt, "source": "ocr"}] if txt else []
        except Exception:
            return []

    if not lower.endswith(".pdf"):
        return []
    import fitz

    from .protection.reader import _merge_native_and_ocr

    pages: list[dict] = []
    ocr_budget = 6
    with fitz.open(path) as doc:
        num = len(doc)
        priority_indices = sorted(set(range(min(num, 4))) | ({num - 1} if num > 0 else set()))
        for idx in range(num):
            page = doc[idx]
            native = (page.get_text("text", sort=True) or "").strip()
            text = native
            source = "text"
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
            native_chars = len(re.sub(r"\s+", "", native))
            needs_ocr = native_chars < 100 or large_scan or (images and native_chars < 600)
            if needs_ocr and (idx in priority_indices or ocr_budget > 0) and ocr_budget > 0:
                ocr_budget -= 1
                try:
                    png = page.get_pixmap(dpi=180, alpha=False).tobytes("png")
                    ocr_txt = _run_tesseract_png(png)
                    if len(re.sub(r"\s+", "", ocr_txt)) < 10 and page.get_images():
                        emb_txt = _ocr_embedded_images_pdf(doc, page)
                        if len(re.sub(r"\s+", "", emb_txt)) > len(re.sub(r"\s+", "", ocr_txt)):
                            ocr_txt = emb_txt
                    if ocr_txt:
                        text = _merge_native_and_ocr(native, ocr_txt)
                        source = "ocr"
                except Exception:
                    pass
            if source == "text" and native_chars >= 100:
                tbl_block = _extract_paired_equipment_tables(path, idx)
                if tbl_block:
                    text = f"{text}\n{tbl_block}"
            pages.append({"page": idx + 1, "text": text, "source": source})
    return pages


def _prioritize_pages(pages: list[dict], expected_refs: list[dict]) -> list[dict]:
    tokens = []
    for ref in expected_refs or []:
        for k in ("nomor_seri_unit", "tipe_unit", "nomor_seri_tabung"):
            v = norm(ref.get(k))
            if len(v) >= 4:
                tokens.append(v)

    def rank(pg):
        txt = pg.get("text") or ""
        n_txt = norm(txt)
        score = len(_PAGE_CUE_RE.findall(txt)) * 2
        if any(tok in n_txt for tok in tokens):
            score += 20
        if pg.get("page") == 1:
            score += 5
        return (-score, int(pg.get("page") or 0))

    return [p for p in sorted(pages, key=rank) if _space(p.get("text"))]


def extract_exposure_llm(
    pages: list[dict],
    needed_targets: set[str],
    expected_refs: list[dict] | None = None,
) -> tuple[list[dict], bool]:
    """Run bounded local Qwen fallback to extract grounded exposure report fields."""
    if not pages or not needed_targets:
        return [], False

    record_schema = {
        "type": "object",
        "properties": {
            "page": {"type": "integer"},
            "quote": {"type": "string"},
            "facility_name": {"type": "string"},
            "facility_address": {"type": "string"},
            "merk_unit": {"type": "string"},
            "tipe_unit": {"type": "string"},
            "nomor_seri_unit": {"type": "string"},
            "merk_tabung": {"type": "string"},
            "tipe_tabung": {"type": "string"},
            "nomor_seri_tabung": {"type": "string"},
            "approval_quote": {"type": "string"},
        },
        "required": [
            "page",
            "quote",
            "facility_name",
            "facility_address",
            "merk_unit",
            "tipe_unit",
            "nomor_seri_unit",
            "merk_tabung",
            "tipe_tabung",
            "nomor_seri_tabung",
            "approval_quote",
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
        "Teks berasal dari dokumen uji paparan radiasi atau uji kebocoran tabung "
        "(dapat berbahasa Indonesia atau Inggris, baik laporan uji lokal maupun sertifikat survei pabrik). "
        f"Field yang masih perlu dicek: {', '.join(sorted(needed_targets))}. "
        "Salin nilai PERSIS seperti tertulis pada dokumen; jangan mengarang atau mengubah karakter. "
        "Isi string kosong \"\" jika field tidak tercantum pada halaman. "
        "Untuk tipe_unit: ambil kode model/tipe spesifik yang tertulis di kolom atau label 'Instrument Model', 'Equipment Model', 'Tipe/Model', 'Model', atau 'Tipe' "
        "(contoh: 'DXL 800', 'TrueX', 'TrueX G5'), JANGAN mengambil Equipment Name atau kategori umum jenis alat seperti 'Portable XRF Analyzers', 'X-ray fluorescence spectrometer', atau 'Pesawat Sinar-X'. "
        "PENTING - Bedakan PESAWAT/UNIT X-RAY yang diuji vs ALAT UKUR (Detector / Surveymeter / Dose Rate Instrument / Calibrator): "
        "JANGAN PERNAH menyalin model atau nomor seri detector/surveymeter/alat ukur (mis. Detector Model, Detector S/N, Alat Ukur, Testing equipment) ke kolom unit maupun tabung. "
        "PENTING - Bedakan blok PESAWAT/GENERATOR vs TABUNG/INSERT vs WADAH TABUNG/HOUSING: "
        "'Data Generator / Data Pesawat / Data Alat' mengisi merk_unit, tipe_unit, nomor_seri_unit; "
        "'Data Tabung / Model Insert / No. Seri Insert' mengisi merk_tabung, tipe_tabung, nomor_seri_tabung; "
        "JANGAN menyalin Model/SN Wadah Tabung (Housing) atau Kolimator ke tipe_tabung/tipe_unit bila Model Tabung/Insert atau Data Generator tersedia. "
        "PENTING - Bedakan PEMOHON/FASILITAS LOKAL vs PABRIKAN/PENGUJI/VENDOR: untuk Service Report / Acceptance Test, ambil facility_name dari label 'Customer Name' / 'Customers' / 'Client' / 'Pelanggan' (bukan kop PT vendor di kanan atas!). Jangan menyalin nama atau alamat footer/kop pabrikan, vendor servis, maupun laboratorium penguji ke facility_name atau facility_address; bila dokumen adalah sertifikat pabrik tanpa fasilitas pemohon, biarkan facility_name dan facility_address kosong \"\". "
        "PENTING - Baris aksesori non-tabung pada tabel NOTE/checklist (seperti 'AP' / 'Access Point', 'Console', 'FPD', 'GPU', 'Collimator', 'Monitor', 'Battery', 'UPS') BUKAN tabung sinar-X; jangan salin merek atau tipe aksesori tersebut ke merk_tabung / tipe_tabung. "
        "Untuk approval_quote: kutip HANYA blok persetujuan atau tanda tangan resmi (mis. 'Approved by: ...', 'Authorized by: ...', 'Signed by: ...', 'Checked by: ...', 'Verified by: ...', 'Mengetahui ...', 'Disahkan ...', 'Tanda Tangan ...'); JANGAN mengutip label pelaksana biasa seperti 'Conducted by:' tanpa blok tanda tangan/pengesahan. "
        "quote wajib merupakan kutipan persis (maksimal 260 karakter) dari halaman tersebut yang mendukung nilai record."
    )

    ordered = _prioritize_pages(pages, expected_refs or [])
    grounded_records: list[dict] = []
    warning = False
    calls = 0

    for page in ordered:
        if calls >= 3:
            break
        text = (page.get("text") or "").strip()
        if not text:
            continue
        if len(text) > 12000:
            text = text[:12000]
        window = [{"page": page["page"], "text": text}]
        calls += 1
        try:
            proposed = llm.request_records(
                schema,
                "Ekstraksi identitas alat, fasilitas pemohon, dan pengesahan dokumen uji paparan/kebocoran",
                window,
                instructions,
                output_limit=900,
            )
        except Exception:
            warning = True
            break

        for item in proposed:
            if not isinstance(item, dict):
                continue
            pg_num = item.get("page")
            if pg_num != page["page"]:
                continue
            quote = _space(item.get("quote"))
            if quote and not _quote_grounded(quote, text):
                continue

            cleaned: dict[str, object] = {"page": pg_num, "quote": quote}
            has_any = False

            for eq_key in EQUIPMENT_FIELDS:
                val = _space(item.get(eq_key))
                if not _value_grounded(val, text):
                    continue
                if _in_detector_only_context(val, text):
                    continue
                if eq_key in ("merk_unit", "merk_tabung") and _is_invalid_brand_candidate(val, text):
                    continue
                if eq_key in ("merk_tabung", "tipe_tabung") and _in_non_tube_accessory_context(val, text):
                    continue
                if (
                    eq_key == "merk_tabung"
                    and norm(val)
                    and norm(val) == norm(item.get("merk_unit") or "")
                    and not _appears_on_explicit_tube_line(val, text)
                ):
                    continue
                if eq_key in ("tipe_unit", "tipe_tabung") and _is_generic_device_noun(val):
                    continue
                # Never allow an explicit 'Model: <val>' (e.g. 'Equipment Model: TrueX') into nomor_seri_*.
                if eq_key in ("nomor_seri_unit", "nomor_seri_tabung") and _has_model_only_label(val, text):
                    target_type = "tipe_unit" if eq_key == "nomor_seri_unit" else "tipe_tabung"
                    if not cleaned.get(target_type) and not _is_generic_device_noun(val):
                        cleaned[target_type] = val
                        cleaned[f"{target_type}_quote"] = _ground_field_quote(val, text, quote)
                        has_any = True
                    continue
                cleaned[eq_key] = val
                cleaned[f"{eq_key}_quote"] = _ground_field_quote(val, text, quote)
                has_any = True

            for fac_key in ("facility_name", "facility_address"):
                val = _space(item.get(fac_key))
                if not _value_grounded(val, text):
                    continue
                if _is_contractor_or_oem(val, text):
                    continue
                if fac_key == "facility_address" and _VENDOR_FOOTER_RE.search(val):
                    continue
                if fac_key == "facility_name" and _is_vendor_letterhead_facility(
                    val, text, str(cleaned.get("merk_unit") or item.get("merk_unit") or "")
                ):
                    continue
                cleaned[fac_key] = val
                cleaned[f"{fac_key}_quote"] = _ground_field_quote(val, text, quote)
                has_any = True

            app_val = _space(item.get("approval_quote"))
            if _value_grounded(app_val, text) and _SIGNOFF_CUE_RE.search(app_val):
                cleaned["approval_quote"] = app_val
                has_any = True

            if "tipe_unit" in needed_targets and not cleaned.get("tipe_unit"):
                explicit_model = _extract_explicit_labeled_model(text)
                if explicit_model:
                    cleaned["tipe_unit"] = explicit_model
                    has_any = True

            if has_any:
                grounded_records.append(cleaned)

        # Early exit when unit identity or all needed targets are found.
        if grounded_records:
            found_keys = {k for r in grounded_records for k in r if k not in ("page", "quote")}
            if needed_targets <= found_keys:
                break

    return grounded_records, warning


def _match_field_key(field_name: str) -> str | None:
    low = _space(field_name).casefold()
    if "merek unit" in low or "merk unit" in low:
        return "merk_unit"
    if "tipe unit" in low:
        return "tipe_unit"
    if "seri unit" in low:
        return "nomor_seri_unit"
    if "merek tabung" in low or "merk tabung" in low:
        return "merk_tabung"
    if "tipe tabung" in low:
        return "tipe_tabung"
    if "seri insersi" in low or "seri tabung" in low:
        return "nomor_seri_tabung"
    return None


_GENERIC_FACILITIES = {
    "rumah sakit",
    "rumah sakit umum",
    "rumah sakit umum daerah",
    "rs",
    "rsu",
    "rsud",
    "rsia",
    "rsj",
    "klinik",
    "puskesmas",
    "balai",
}
_FACILITY_ADDR_CUE_RE = re.compile(
    r"(?i)(?:\b(?:jl|jln|jalan)\b\.?\s+[A-Za-z]|\b(?:kabupaten|kota|kecamatan|kec\.?)\b)"
)
_FACILITY_ADDR_CONT_RE = re.compile(
    r"(?i)\b(?:kabupaten|kab\.?|kota|kecamatan|kec\.?|provinsi|prov\.?|jawa|sumatera|kalimantan|sulawesi|bali|aceh|banten|riau)\b|\b\d{5}\b"
)
_VENDOR_FOOTER_RE = re.compile(
    r"(?i)(?:\b(?:philips|siemens|canon|shimadzu|ge\s+healthcare|cibis|simatupang|www\.|telp?:|fax:|made\s+in|laboratorium\s+penguji)\b|"
    r"\b[tf]\.\s*\+?\d|\be\.\s*\S+@|@)"
)


_NON_TUBE_ACCESSORY_RE = re.compile(
    r"(?i)(?:\b(?:access\s*point|ap\s*e?\b|gpu(?:\s*kit)?|console|fpd|"
    r"detector|monitor|battery|ups|printer|collimator|workstation|cassette|software|"
    r"wireless|wired|ip\s*address|pt\.?\s+|cv\.?\s+|e?mail\s*:|www\.)|@)"
)
_EXPLICIT_TUBE_LINE_RE = re.compile(
    r"(?i)\b(?:x[\s\-]?ray\s*tube|xray\s*tube|tabung(?:\s+sinar[\s\-]?x)?|tube\s+(?:model|type|brand|merk|insert|housing|s/?n|serial))\b"
)
_TUBE_SECTION_HEADER_RE = re.compile(
    r"(?i)\b(?:tube\s+assembly|x[\s\-]?ray\s*tube|xray\s*tube|tabung(?:\s+sinar[\s\-]?x)?|wadah\s+tabung|insert\s+tabung|tube\s+housing|tube\s+insert)\b"
)
_NON_TUBE_SECTION_BARRIER_RE = re.compile(
    r"(?i)^\s*(?:collimator|kolimator|generator|tube\s*stand|patient\s*table|bucky|x[\s\-]?ray\s*control|"
    r"(?:fdr\s+)?console|detector|fpd|workstation|printer|monitor|battery|ups|optional|access\s*point|gpu|"
    r"customer|pelanggan|alamat|address|signature|approved|ttd)\b"
)
_CUSTOMER_LABEL_RE = re.compile(
    r"(?im)^\s*(?:customer(?:\s*name)?|customers|client(?:\s*name)?|pelanggan|"
    r"nama\s+(?:fasilitas|instansi|pelanggan|rumah\s+sakit|rs|klinik))\s*[:|]\s*([^\n]{3,90})|"
    r"^\s*tempat\s*[:|]\s*((?:rsud|rsup|rsu|rsj|rsia|rs|rumah\s+sakit|klinik|puskesmas)\b[^\n]{2,80})"
)
_CORPORATE_VENDOR_PREFIX_RE = re.compile(
    r"(?i)^\s*(?:pt|cv|ud|inc|corp|ltd|llc|gmbh)\.?\s+\S"
)
_VENDOR_OFFICE_CUE_RE = re.compile(
    r"(?i)\b(?:building|tower|floor|kav\.?|mail|email|phone|telp|fax|www\.|office)\b|@"
)


def _in_non_tube_accessory_context(value: str, page_text: str) -> bool:
    """True when value never sits on an explicit tube line and only appears on accessory/vendor lines."""
    vn = norm(value)
    if len(vn) < 2:
        return False
    lines = [ln for ln in (page_text or "").splitlines() if vn in norm(ln)]
    if not lines:
        return False
    if any(_EXPLICIT_TUBE_LINE_RE.search(ln) for ln in lines):
        return False
    return all(_NON_TUBE_ACCESSORY_RE.search(ln) for ln in lines)


def _appears_on_explicit_tube_line(value: str, page_text: str) -> bool:
    vn = norm(value)
    if len(vn) < 2:
        return False
    tube_window = 0
    for raw_ln in (page_text or "").splitlines():
        ln = _space(raw_ln)
        if not ln:
            continue
        if vn in norm(ln) and _EXPLICIT_TUBE_LINE_RE.search(ln):
            return True
        if _NON_TUBE_SECTION_BARRIER_RE.match(ln):
            tube_window = 0
            continue
        if _TUBE_SECTION_HEADER_RE.search(ln):
            tube_window = 10
            continue
        if tube_window > 0:
            if _NON_TUBE_ACCESSORY_RE.search(ln):
                tube_window = 0
                continue
            if vn in norm(ln):
                return True
            tube_window -= 1
    return False


def _is_vendor_letterhead_facility(value: str, page_text: str, unit_brand: str = "") -> bool:
    """Reject corporate vendor letterheads mistakenly extracted as facility_name."""
    s = _space(value)
    if not s or not _CORPORATE_VENDOR_PREFIX_RE.match(s):
        return False
    lines = [_space(ln) for ln in (page_text or "").splitlines() if _space(ln)]
    vn = norm(s)
    # Never reject when explicitly labeled as Customer/Client/Facility.
    for ln in lines:
        cm = _CUSTOMER_LABEL_RE.match(ln)
        if cm and vn in norm(cm.group(1)):
            return False
    # Reject if the page explicitly names a different Customer/Client/Facility.
    for ln in lines:
        cm = _CUSTOMER_LABEL_RE.match(ln)
        if cm:
            cand = _space(re.split(r"(?i)\b(?:report\s*no|date|equipment|serial|address)\b", cm.group(1))[0])
            cn = norm(cand)
            if len(cn) >= 4 and cn != vn and not _CORPORATE_VENDOR_PREFIX_RE.match(cand):
                return True
    # Reject if candidate shares the unit brand or sits above vendor office/contact lines.
    bn = norm(unit_brand)
    if len(bn) >= 3 and bn in vn:
        return True
    for i, ln in enumerate(lines):
        if vn in norm(ln):
            near = " ".join(lines[i : i + 5])
            if _VENDOR_OFFICE_CUE_RE.search(near):
                return True
    return False


def _ground_field_quote(value: str, page_text: str, fallback_quote: str) -> str:
    """Return the actual line containing value when fallback_quote doesn't include it."""
    vn = norm(value)
    if vn and fallback_quote and vn in norm(fallback_quote):
        return fallback_quote
    if vn:
        for ln in (page_text or "").splitlines():
            s = _space(ln)
            if s and vn in norm(s):
                return s[:220]
    return fallback_quote


def _extract_customer_facility_name_from_pages(pages: list[dict]) -> tuple[str, int, str] | None:
    """Deterministically extract Customer/Client/Facility name on early pages of Service Reports."""
    for p in pages or []:
        if int(p.get("page") or 0) > 3:
            continue
        for ln in (p.get("text") or "").splitlines():
            s = _space(ln)
            cm = _CUSTOMER_LABEL_RE.match(s)
            if not cm:
                continue
            val = _space(
                re.split(
                    r"(?i)\s+(?:report\s*no|date|time|equipment\s*name|serial\s*no|address|telp|phone)\b",
                    cm.group(1) or cm.group(2) or "",
                )[0]
            ).strip(" :|,;-")
            if (
                len(val) >= 4
                and not _is_generic_facility(val)
                and not _CORPORATE_VENDOR_PREFIX_RE.match(val)
                and re.search(r"[A-Za-z]{3,}", val)
            ):
                return (val, int(p.get("page") or 1), s[:220])
    return None


def _is_generic_facility(value: str) -> bool:
    return " ".join(re.findall(r"[a-z0-9]+", str(value or "").casefold())) in _GENERIC_FACILITIES


def _extract_facility_address_from_pages(pages: list[dict]) -> tuple[str, int, str] | None:
    """Recover colon-prefixed or stacked-table facility addresses on early pages."""
    for p in pages or []:
        if int(p.get("page") or 0) > 3:
            continue
        lines = [_space(ln) for ln in (p.get("text") or "").splitlines()]
        for i, ln in enumerate(lines):
            if not ln:
                continue
            m = re.match(
                r"^(?:(?P<colon>:\s*)|(?P<labeled>alamat(?:\s+(?:fasilitas|pelanggan|rumah\s*sakit|instansi))?\s*[:\-]\s*))(.+)$",
                ln,
                re.I,
            )
            if not m:
                continue
            cand = m.group(3).strip(" :-")
            has_admin_cue = bool(
                m.group("labeled")
                and re.search(
                    r"(?i)(?:\b(?:kab(?:upaten)?|kota|kec(?:amatan)?|kel(?:urahan)?|desa)\b|\b[1-9]\d{4}\b)",
                    cand + " " + " ".join(lines[i + 1 : min(len(lines), i + 3)]),
                )
            )
            if not cand or len(cand) < 8 or (not _FACILITY_ADDR_CUE_RE.search(cand) and not has_admin_cue):
                continue
            if _VENDOR_FOOTER_RE.search(cand):
                continue
            parts = [cand]
            for j in range(i + 1, min(len(lines), i + 3)):
                nxt = lines[j]
                if not nxt or nxt.startswith(":") or _VENDOR_FOOTER_RE.search(nxt):
                    break
                if re.match(r"^(?:lokasi|device|nama|product|nomor|serial|2\.)", nxt, re.I):
                    break
                if _FACILITY_ADDR_CONT_RE.search(nxt):
                    parts.append(nxt)
                else:
                    break
            full = " ".join(parts).strip(" ,.")
            return full, int(p.get("page") or 1), full
    return None


def _apply_det_facility_address(
    rows: list[dict], det_addr: tuple[str, int, str] | None
) -> None:
    if not det_addr:
        return
    obs, pg, q = det_addr
    obs_norm = norm(obs)
    det_has_postal = bool(re.search(r"\b\d{5}\b", obs))
    for row in rows:
        if "alamat fasilitas" not in _space(row.get("field")).casefold():
            continue
        cur_obs = _space(row.get("observed") or "")
        is_truncated_extension = bool(
            cur_obs
            and not _absent(cur_obs)
            and det_has_postal
            and not re.search(r"\b\d{5}\b", cur_obs)
            and obs_norm.startswith(norm(cur_obs))
            and len(obs) > len(cur_obs)
        )
        if _absent(cur_obs) or is_truncated_extension:
            exp = row.get("expected") or ""
            if not _absent(exp):
                from .protection.matching import compare_address

                addr_status, addr_score, addr_note = compare_address(exp, obs)
                reason = f"Terbaca otomatis dari teks dokumen; {addr_note}"
            else:
                addr_status, addr_score = "REVIEW", None
                reason = "Terbaca otomatis dari teks dokumen"
            row.update(
                {
                    "observed": obs,
                    "status": addr_status,
                    "score": addr_score,
                    "page": pg,
                    "quote": q,
                    "note": reason,
                    "reason": reason,
                    "evidence": [{"page": pg, "quote": q}],
                }
            )


def _choose_record_and_form_idx(
    records: list[dict], equipments: list[dict]
) -> tuple[int, dict | None]:
    if not equipments or not records:
        return 0, records[0] if records else None
    if len(equipments) == 1:
        # Merge fields across grounded pages if spread out.
        merged: dict = {"page": records[0]["page"], "quote": records[0].get("quote", "")}
        for rec in records:
            for k, v in rec.items():
                if k in ("page", "quote") or k.endswith("_quote") or k.endswith("_page"):
                    continue
                if v and not merged.get(k):
                    merged[k] = v
                    merged.setdefault(f"{k}_page", rec.get(f"{k}_page") or rec["page"])
                    merged.setdefault(f"{k}_quote", rec.get(f"{k}_quote") or rec.get("quote") or v)
        return 0, merged

    # Multiple reference equipments: select ONLY by unique exact unit/tube serial.
    for idx, eq in enumerate(equipments):
        u_sn = norm(eq.get("nomor_seri_unit"))
        t_sn = norm(eq.get("nomor_seri_tabung"))
        hits = [
            rec
            for rec in records
            if (u_sn and norm(rec.get("nomor_seri_unit")) == u_sn)
            or (t_sn and norm(rec.get("nomor_seri_tabung")) == t_sn)
        ]
        if len(hits) == 1:
            return idx, hits[0]
    return 0, None


def _clear_vendor_footer_address_rows(rows: list[dict]) -> None:
    """Drop vendor/contact footers mistakenly extracted as Alamat Fasilitas."""
    msg = "Alamat fasilitas belum terbaca otomatis pada dokumen; teks yang terdeteksi merupakan kontak/footer vendor."
    for row_idx, row in enumerate(rows):
        fname = _space(row.get("field")).casefold()
        if "alamat fasilitas" in fname and _VENDOR_FOOTER_RE.search(str(row.get("observed") or "")):
            updated = {
                **row,
                "observed": "—",
                "status": "REVIEW",
                "score": None,
                "page": None,
                "quote": "",
                "note": msg,
            }
            if "reason" in row:
                updated["reason"] = msg
            if "evidence" in row:
                updated["evidence"] = []
            rows[row_idx] = updated


def enrich_exposure_rows(doc: dict, app: dict, path: str, raw: dict) -> tuple[dict, bool]:
    """Run bounded Qwen fallback if deterministic exposure matching left gaps."""
    raw_rows = list(raw.get("rows") or [])
    _clear_vendor_footer_address_rows(raw_rows)
    equipments = list(app.get("equipment") or [])
    needed: set[str] = set()

    # Track status of facility & approval rows.
    for row in raw_rows:
        fname = _space(row.get("field")).casefold()
        obs = row.get("observed")
        stat = row.get("status")
        if "nama fasilitas" in fname and (_absent(obs) or stat != "MATCH"):
            needed.add("facility_name")
        elif "alamat fasilitas" in fname and (_absent(obs) or stat != "MATCH"):
            needed.add("facility_address")
        elif "pengesahan" in fname and stat != "MATCH" and doc.get("category") not in ("paparan", "kebocoran"):
            needed.add("approval_quote")
        elif fname.startswith("pemilihan peralatan") and _absent(obs):
            needed.update({"merk_unit", "tipe_unit", "nomor_seri_unit"})

    # Track equipment rows from reference form.
    eq_rows_by_key = {}
    for row in raw_rows:
        ekey = _match_field_key(row.get("field") or "")
        if ekey:
            eq_rows_by_key[ekey] = row
    if equipments:
        ref_eq = equipments[0]
        for ekey in EQUIPMENT_FIELDS:
            if not _absent(ref_eq.get(ekey)):
                existing = eq_rows_by_key.get(ekey)
                if existing is None or _absent(existing.get("observed")) or existing.get("status") != "MATCH":
                    needed.add(ekey)

    if not needed:
        return raw, False

    pages = read_exposure_pages(path)
    if not doc.get("_virtual_extra") and "_observed_pages" not in doc:
        doc["_observed_pages"] = [(p["page"], p.get("text") or "") for p in pages]
    det_addr = _extract_facility_address_from_pages(pages)
    _apply_det_facility_address(raw_rows, det_addr)
    if all(
        r.get("status") == "MATCH"
        for r in raw_rows
        if "alamat fasilitas" in _space(r.get("field")).casefold()
    ):
        needed.discard("facility_address")
    if not needed:
        return raw, False
    records, warning = extract_exposure_llm(pages, needed, equipments)
    det_fac = _extract_customer_facility_name_from_pages(pages) if "facility_name" in needed else None
    if not records:
        _apply_det_facility_address(raw_rows, det_addr)
        if det_fac:
            from src.matching.suitability_matcher import compare_institution

            for row in raw_rows:
                if "nama fasilitas" in _space(row.get("field")).casefold() and (
                    _absent(row.get("observed")) or _is_generic_facility(row.get("observed") or "")
                ):
                    exp = row.get("expected") or ""
                    comp = compare_institution(exp, det_fac[0]) if exp else {"status": "REVIEW", "score": None}
                    row.update(
                        {
                            "observed": det_fac[0],
                            "status": comp.get("status", "REVIEW"),
                            "score": comp.get("score"),
                            "page": det_fac[1],
                            "quote": det_fac[2],
                            "reason": "Terbaca otomatis dari label Customer/Client pada dokumen",
                            "evidence": [{"page": det_fac[1], "quote": det_fac[2]}],
                        }
                    )
        from .equipment_ocr_retry import retry_handwritten_equipment_rows

        raw_rows = retry_handwritten_equipment_rows(doc, path, equipments, raw_rows)
        return {**raw, "rows": raw_rows}, warning

    eq_idx, chosen = _choose_record_and_form_idx(records, equipments)

    # Update approval row if still unresolved.
    approval_hit = next((r for r in records if r.get("approval_quote")), None)
    if approval_hit:
        for row in raw_rows:
            if "pengesahan" in _space(row.get("field")).casefold() and row.get("status") != "MATCH":
                pg = approval_hit["page"]
                q = approval_hit.get("approval_quote") or approval_hit.get("quote") or ""
                row.update(
                    {
                        "observed": f"Halaman {pg}",
                        "status": "MATCH",
                        "score": 100,
                        "page": pg,
                        "quote": q,
                        "reason": "Blok pengesahan ditemukan pada dokumen; tanda tangan tetap diperiksa secara visual",
                        "evidence": [{"page": pg, "quote": q}],
                    }
                )

    # Update facility / address rows only when previously absent.
    if chosen:
        from src.matching.suitability_matcher import compare_institution

        for row in raw_rows:
            fname = _space(row.get("field")).casefold()
            if (
                "nama fasilitas" in fname
                and (
                    _absent(row.get("observed"))
                    or (row.get("status") != "MATCH" and _is_generic_facility(row.get("observed") or ""))
                )
                and (chosen.get("facility_name") or det_fac)
            ):
                obs = (
                    chosen["facility_name"]
                    if chosen.get("facility_name") and not _is_generic_facility(chosen["facility_name"])
                    else (det_fac[0] if det_fac else "")
                )
                if not obs:
                    continue
                exp = row.get("expected") or ""
                comp = compare_institution(exp, obs) if exp else {"status": "REVIEW", "score": None}
                use_chosen = chosen.get("facility_name") and obs == chosen["facility_name"]
                pg = (chosen.get("facility_name_page") or chosen["page"]) if use_chosen else det_fac[1]
                q = (chosen.get("facility_name_quote") or chosen.get("quote") or obs) if use_chosen else det_fac[2]
                row.update(
                    {
                        "observed": obs,
                        "status": comp.get("status", "REVIEW"),
                        "score": comp.get("score"),
                        "page": pg,
                        "quote": q,
                        "reason": "Terbaca otomatis dari teks dokumen" if use_chosen else "Terbaca otomatis dari label Customer/Client pada dokumen",
                        "evidence": [{"page": pg, "quote": q}],
                    }
                )
            elif "alamat fasilitas" in fname and _absent(row.get("observed")) and (
                chosen.get("facility_address") or det_addr
            ):
                obs = chosen.get("facility_address") or det_addr[0]
                exp = row.get("expected") or ""
                pg = (
                    chosen.get("facility_address_page") or chosen["page"]
                    if chosen.get("facility_address")
                    else det_addr[1]
                )
                q = (
                    chosen.get("facility_address_quote") or chosen.get("quote") or obs
                    if chosen.get("facility_address")
                    else det_addr[2]
                )
                if not _absent(exp):
                    from .protection.matching import compare_address

                    addr_status, addr_score, addr_note = compare_address(exp, obs)
                    reason = f"Terbaca otomatis dari teks dokumen; {addr_note}"
                else:
                    addr_status, addr_score = "REVIEW", None
                    reason = "Terbaca otomatis dari teks dokumen"
                row.update(
                    {
                        "observed": obs,
                        "status": addr_status,
                        "score": addr_score,
                        "page": pg,
                        "quote": q,
                        "reason": reason,
                        "evidence": [{"page": pg, "quote": q}],
                    }
                )

    # Re-check deterministic address fallback even if chosen was None or lacked facility_address.
    _apply_det_facility_address(raw_rows, det_addr)

    # Enrich equipment rows if a single device matched cleanly.
    if chosen and equipments:
        target_eq = equipments[eq_idx]
        # Drop ambiguous selection prompt when Qwen resolved unique device by serial.
        raw_rows = [
            r for r in raw_rows if not _space(r.get("field")).casefold().startswith("pemilihan peralatan")
        ]
        # Re-index existing equipment rows for chosen device.
        existing_map = {
            _match_field_key(r.get("field") or ""): r
            for r in raw_rows
            if _match_field_key(r.get("field") or "")
        }
        for ekey in EQUIPMENT_FIELDS:
            expected_val = _space(target_eq.get(ekey))
            if not expected_val:
                continue
            llm_val = _space(chosen.get(ekey))
            if _absent(llm_val):
                continue
            pg = chosen.get(f"{ekey}_page") or chosen["page"]
            q = chosen.get(f"{ekey}_quote") or chosen.get("quote") or llm_val
            existing = existing_map.get(ekey)
            if existing is not None and existing.get("status") == "MATCH":
                continue
            if existing is not None and not _absent(existing.get("observed")):
                if not (
                    ekey in ("tipe_unit", "tipe_tabung")
                    and _is_generic_device_noun(existing.get("observed"))
                ):
                    continue
            status, score, note = evaluate_exposure_field(ekey, expected_val, llm_val)
            reason = note or "Terbaca otomatis dari teks dokumen"
            if existing is not None:
                existing.update(
                    {
                        "observed": llm_val,
                        "status": status,
                        "score": score,
                        "page": pg,
                        "quote": q,
                        "reason": reason,
                        "evidence": [{"page": pg, "quote": q}],
                    }
                )
            else:
                new_row = {
                    "field": f"Alat {eq_idx + 1}: {FIELD_LABELS[ekey]}",
                    "expected": expected_val,
                    "observed": llm_val,
                    "status": status,
                    "score": score,
                    "page": pg,
                    "quote": q,
                    "reason": reason,
                    "evidence": [{"page": pg, "quote": q}],
                }
                # Insert before Pengesahan row so field ordering stays natural.
                signoff_idx = next(
                    (
                        i
                        for i, r in enumerate(raw_rows)
                        if "pengesahan" in _space(r.get("field")).casefold()
                    ),
                    len(raw_rows),
                )
                raw_rows.insert(signoff_idx, new_row)

    from .equipment_ocr_retry import retry_handwritten_equipment_rows

    raw_rows = retry_handwritten_equipment_rows(
        doc, path, equipments, raw_rows, eq_idx=eq_idx if chosen else 0
    )
    return {**raw, "rows": raw_rows}, warning


def enrich_functional_rows(doc: dict, app: dict, path: str, rows: list[dict]) -> tuple[list[dict], bool]:
    """Run bounded Qwen fallback for functional / acceptance / calibration reports."""
    equipments = list(app.get("equipment") or [])
    needed: set[str] = set()
    rows = list(rows or [])
    _clear_vendor_footer_address_rows(rows)

    for row in rows:
        fname = _space(row.get("field")).casefold()
        obs = row.get("observed")
        stat = row.get("status")
        if "nama fasilitas" in fname and (_absent(obs) or stat != "MATCH"):
            needed.add("facility_name")
        elif "alamat fasilitas" in fname and (_absent(obs) or stat != "MATCH"):
            needed.add("facility_address")

    eq_rows_by_key = {}
    for row in rows:
        ekey = _match_field_key(row.get("field") or "")
        if ekey:
            eq_rows_by_key[ekey] = row

    if equipments:
        ref_eq = equipments[0]
        for ekey in EQUIPMENT_FIELDS:
            if not _absent(ref_eq.get(ekey)):
                existing = eq_rows_by_key.get(ekey)
                if existing is None or _absent(existing.get("observed")) or existing.get("status") != "MATCH":
                    needed.add(ekey)

    if not needed:
        return rows, False

    pages = read_exposure_pages(path)
    if not doc.get("_virtual_extra") and "_observed_pages" not in doc:
        doc["_observed_pages"] = [(p["page"], p.get("text") or "") for p in pages]
    det_addr = _extract_facility_address_from_pages(pages)
    has_fac_row = any("nama fasilitas" in _space(r.get("field")).casefold() for r in rows)
    det_fac = (
        _extract_customer_facility_name_from_pages(pages)
        if ("facility_name" in needed or not has_fac_row)
        else None
    )
    if det_fac:
        from .analysis.rows import _row as _build_fac_row
        from src.matching.suitability_matcher import compare_institution

        general = app.get("general") or {}
        fallback_exp = _space(
            general.get("nama_fasilitas")
            or general.get("nama_rs")
            or general.get("instansi")
            or ""
        )
        if not has_fac_row:
            comp = compare_institution(fallback_exp, det_fac[0]) if fallback_exp else {"status": "REVIEW", "score": None}
            rows.append(
                _build_fac_row(
                    "Nama Fasilitas",
                    fallback_exp,
                    det_fac[0],
                    comp.get("status", "REVIEW"),
                    comp.get("score"),
                    det_fac[1],
                    "Terbaca otomatis dari label fasilitas/tempat pada dokumen",
                    doc["id"],
                    det_fac[2],
                )
            )
            has_fac_row = True
        else:
            for row_idx, row in enumerate(rows):
                if "nama fasilitas" in _space(row.get("field")).casefold() and (
                    _absent(row.get("observed"))
                    or (row.get("status") != "MATCH" and _is_generic_facility(row.get("observed") or ""))
                ):
                    exp = "" if _absent(row.get("expected")) else row["expected"]
                    comp = compare_institution(exp, det_fac[0]) if exp else {"status": "REVIEW", "score": None}
                    rows[row_idx] = _build_fac_row(
                        row["field"],
                        exp,
                        det_fac[0],
                        comp.get("status", "REVIEW"),
                        comp.get("score"),
                        det_fac[1],
                        "Terbaca otomatis dari label fasilitas/tempat pada dokumen",
                        doc["id"],
                        det_fac[2],
                    )
        if all(r.get("status") == "MATCH" for r in rows if "nama fasilitas" in _space(r.get("field")).casefold()):
            needed.discard("facility_name")
    _apply_det_facility_address(rows, det_addr)
    if all(
        r.get("status") == "MATCH"
        for r in rows
        if "alamat fasilitas" in _space(r.get("field")).casefold()
    ):
        needed.discard("facility_address")
    if not needed:
        return rows, False
    records, warning = extract_exposure_llm(pages, needed, equipments)
    if not records:
        from .analysis.constants import FIELDS as DISPLAY_FIELDS
        from .equipment_ocr_retry import retry_handwritten_equipment_rows

        rows = retry_handwritten_equipment_rows(
            doc, path, equipments, rows, display_labels=DISPLAY_FIELDS
        )
        return rows, warning

    eq_idx, chosen = _choose_record_and_form_idx(records, equipments)
    if not chosen:
        from .analysis.constants import FIELDS as DISPLAY_FIELDS
        from .equipment_ocr_retry import retry_handwritten_equipment_rows

        rows = retry_handwritten_equipment_rows(
            doc, path, equipments, rows, display_labels=DISPLAY_FIELDS
        )
        return rows, warning

    from .analysis.rows import _row as build_row
    from .analysis.constants import FIELDS as DISPLAY_FIELDS
    from src.matching.suitability_matcher import compare_institution

    full_text = "\n".join(p.get("text") or "" for p in pages)

    # Enrich facility name / address only when empty/MISSING or currently pointing to contractor/surveymeter.
    for row_idx, row in enumerate(rows):
        fname = _space(row.get("field")).casefold()
        obs_empty = _absent(row.get("observed")) or row.get("status") == "MISSING"
        if "nama fasilitas" in fname and (
            obs_empty
            or (row.get("status") != "MATCH" and _is_generic_facility(row.get("observed") or ""))
        ) and chosen.get("facility_name") and not _is_generic_facility(chosen["facility_name"]):
            obs = chosen["facility_name"]
            exp = "" if _absent(row.get("expected")) else row["expected"]
            comp = compare_institution(exp, obs) if exp else {"status": "REVIEW", "score": None}
            pg = chosen.get("facility_name_page") or chosen["page"]
            q = chosen.get("facility_name_quote") or chosen.get("quote") or obs
            rows[row_idx] = build_row(
                row["field"],
                exp,
                obs,
                comp.get("status", "REVIEW"),
                comp.get("score"),
                pg,
                "Terbaca otomatis dari teks dokumen",
                doc["id"],
                q,
            )
        elif "alamat fasilitas" in fname and obs_empty and chosen.get("facility_address"):
            obs = chosen["facility_address"]
            exp = "" if _absent(row.get("expected")) else row["expected"]
            pg = chosen.get("facility_address_page") or chosen["page"]
            q = chosen.get("facility_address_quote") or chosen.get("quote") or obs
            if exp:
                from .protection.matching import compare_address

                addr_status, addr_score, addr_note = compare_address(exp, obs)
                reason = f"Terbaca otomatis dari teks dokumen; {addr_note}"
            else:
                addr_status, addr_score = "REVIEW", None
                reason = "Terbaca otomatis dari teks dokumen"
            rows[row_idx] = build_row(
                row["field"],
                exp,
                obs,
                addr_status,
                addr_score,
                pg,
                reason,
                doc["id"],
                q,
            )

    if equipments:
        target_eq = equipments[eq_idx]
        # Replace placeholder fallback row when actual equipment identity is recovered.
        rows = [r for r in rows if _space(r.get("field")).casefold() != "identitas alat"]
        existing_idx_map = {
            _match_field_key(r.get("field") or ""): i
            for i, r in enumerate(rows)
            if _match_field_key(r.get("field") or "")
        }
        for ekey in EQUIPMENT_FIELDS:
            expected_val = _space(target_eq.get(ekey))
            if not expected_val:
                continue
            llm_val = _space(chosen.get(ekey))
            if _absent(llm_val):
                continue
            pg = chosen.get(f"{ekey}_page") or chosen["page"]
            q = chosen.get(f"{ekey}_quote") or chosen.get("quote") or llm_val
            r_idx = existing_idx_map.get(ekey)
            if r_idx is not None:
                cur = rows[r_idx]
                cur_obs = _space(cur.get("observed"))
                is_empty = _absent(cur_obs) or cur.get("status") == "MISSING"
                is_detector_false_hit = (
                    cur.get("status") != "MATCH"
                    and not is_empty
                    and (
                        _in_detector_only_context(cur_obs, full_text)
                        or (ekey in ("tipe_unit", "tipe_tabung") and _is_generic_device_noun(cur_obs))
                    )
                )
                if cur.get("status") == "MATCH" or (not is_empty and not is_detector_false_hit):
                    continue
                status, score, note = evaluate_exposure_field(ekey, expected_val, llm_val)
                rows[r_idx] = build_row(
                    f"Alat {eq_idx + 1}: {DISPLAY_FIELDS[ekey]}",
                    expected_val,
                    llm_val,
                    status,
                    score,
                    pg,
                    note or "Terbaca otomatis dari teks dokumen",
                    doc["id"],
                    q,
                )
            else:
                status, score, note = evaluate_exposure_field(ekey, expected_val, llm_val)
                rows.append(
                    build_row(
                        f"Alat {eq_idx + 1}: {DISPLAY_FIELDS[ekey]}",
                        expected_val,
                        llm_val,
                        status,
                        score,
                        pg,
                        note or "Terbaca otomatis dari teks dokumen",
                        doc["id"],
                        q,
                    )
                )

    from .analysis.constants import FIELDS as DISPLAY_FIELDS
    from .equipment_ocr_retry import retry_handwritten_equipment_rows

    rows = retry_handwritten_equipment_rows(
        doc, path, equipments, rows, display_labels=DISPLAY_FIELDS, eq_idx=eq_idx
    )
    return rows, warning

