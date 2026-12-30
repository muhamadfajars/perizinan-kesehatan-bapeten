"""Conservative comparisons: unknown and conflicting evidence must remain reviewable."""

import re
from datetime import datetime
from difflib import SequenceMatcher
from .extraction import norm
from .evidence import compact
from .identity import person_key, person_similarity
from ..address_equivalence import normalize_ocr_address_spacing

MONTHS = {
    m: i
    for i, m in enumerate(
        "januari februari maret april mei juni juli agustus september oktober november desember".split(),
        1,
    )
}


def date_key(value):
    value = compact(value).lower()
    for month, index in MONTHS.items():
        value = re.sub(rf"\b{month}\b", str(index), value)
    parts = re.findall(r"\d+", value)
    if len(parts) != 3:
        return None
    try:
        return datetime(int(parts[2]), int(parts[1]), int(parts[0])).date().isoformat()
    except ValueError:
        return None


def _expand_institution_abbr(value: str) -> str:
    t = re.sub(r"^(?:PT|CV)\.?\s+", "", str(value or ""), flags=re.I)
    for pat, full in (
        (r"\brsud\.?\b", "rumah sakit umum daerah"),
        (r"\brsia\.?\b", "rumah sakit ibu dan anak"),
        (r"\brsj\.?\b", "rumah sakit jiwa"),
        (r"\brsu\.?\b", "rumah sakit umum"),
        (r"\brs\.?\b|\brumkit\.?\b", "rumah sakit"),
        (r"\btk\.?\b", "tingkat"),
    ):
        t = re.sub(pat, full, t, flags=re.I)
    return t


THRESHOLD_POLICY = {
    # Tingkat I: 100% (identik setelah normalisasi)
    "serial": {"tier": 1, "match": 100, "mismatch_below": 100, "label": "100%"},
    "date": {"tier": 1, "match": 100, "mismatch_below": 100, "label": "100%"},
    "number": {"tier": 1, "match": 100, "mismatch_below": 100, "label": "100%"},
    "model": {"tier": 1, "match": 100, "mismatch_below": 100, "label": "100%"},
    # Tingkat II: >= 90%, MISMATCH < 65%
    "person_name": {"tier": 2, "match": 90, "mismatch_below": 65, "label": "≥ 90%"},
    "role": {"tier": 2, "match": 90, "mismatch_below": 65, "label": "≥ 90%"},
    "brand": {"tier": 2, "match": 90, "mismatch_below": 65, "label": "≥ 90%"},
    # Tingkat III: >= 85%, MISMATCH < 60%
    "institution": {"tier": 3, "match": 85, "mismatch_below": 60, "label": "≥ 85%"},
    "address": {"tier": 3, "match": 85, "mismatch_below": 60, "label": "≥ 85%"},
}


def threshold_label_for_kind(kind: str):
    """Return display threshold string ('100%', '≥ 90%', '≥ 85%') for a field kind."""
    policy = THRESHOLD_POLICY.get(kind)
    return policy["label"] if policy else None


def compare(expected, observed, kind="text"):
    if not expected:
        return "INFO", None, "Tidak ada acuan pada formulir; hanya ditampilkan."
    if not observed:
        return "REVIEW", None, "Belum ditemukan dalam hasil pembacaan; periksa sumber dokumen."
    a, b = norm(expected), norm(observed)
    if kind == "date":
        a, b = date_key(expected), date_key(observed)
        if not a or not b:
            return "REVIEW", None, "Tanggal belum dapat dinormalisasi."
    elif kind == "institution":
        a, b = [norm(_expand_institution_abbr(value)) for value in (expected, observed)]
    elif kind == "role":
        if any(
            re.search(
                r"\b(?:bukan|tidak|belum|non|nonaktif|mantan|eks|calon|pensiun|not|former)\b",
                value,
                re.I,
            )
            for value in (expected, observed)
        ):
            return (
                "REVIEW",
                similarity(expected, observed),
                "Ada negasi atau keterangan status profesi; periksa konteks pada sumber.",
            )

        def role(value):
            spaced = re.sub(r"\bPPR(?=[A-Za-z])", "PPR ", value)
            if re.search(r"\bPPR\b|petugas(?:\s+[^\s]{1,2})?\s*proteksi\s*radiasi", spaced, re.I):
                return "ppr"
            if re.search(
                r"\bradiografer\b(?:\s*(?:level\s*\d+|terampil|mahir|penyelia|ahli(?:\s+(?:pertama|muda|madya))?))?\b",
                value,
                re.I,
            ):
                return "radiografer"
            if re.search(r"\boperator\b", value, re.I):
                return "operator"
            return norm(value)

        a, b = role(expected), role(observed)
        if a == b == "radiografer" and norm(expected) != norm(observed):
            return (
                "MATCH",
                95,
                "Profesi Radiografer sesuai; dokumen mencantumkan jenjang kompetensi.",
            )
        if a == "ppr" and re.search(
            r"radiologi\s+diagnostik\s+dan\s+atau\s+intervensional", observed, re.I
        ):
            return (
                "MATCH",
                95,
                "Lingkup keahlian PPR sesuai dengan formulir.",
            )
        if a == b == "ppr" and norm(expected) != norm(observed):
            scopes = {"analisis", "radiografi", "medik", "industri"}
            left = set(re.findall(r"\w+", expected.lower())) & scopes
            right = set(re.findall(r"\w+", observed.lower())) & scopes
            if left and right and left != right:
                return (
                    "REVIEW",
                    similarity(expected, observed),
                    "Profesi PPR sama, tetapi rincian bidang berbeda.",
                )
            return (
                "MATCH",
                90,
                "Profesi PPR sesuai (skor aturan 90%); rincian keahlian/klasifikasi belum seluruhnya tercantum. Skor ini bukan verifikasi kompetensi.",
            )
    if kind == "person_name":
        pk_a, pk_b = person_key(expected), person_key(observed)
        if pk_a and pk_b and pk_a == pk_b:
            if norm(expected) == norm(observed):
                return "MATCH", 100, "Nilai sesuai setelah normalisasi format."
            return "MATCH", 98, "Nama petugas sesuai; variasi gelar akademik/profesi diabaikan."
        sim = round(person_similarity(expected, observed) * 100, 1)
        if sim < THRESHOLD_POLICY["person_name"]["mismatch_below"]:
            return (
                "MISMATCH",
                sim,
                "Nama inti petugas pada dokumen berbeda jauh dari formulir.",
            )
        return (
            "REVIEW",
            sim,
            "Ada perbedaan nilai nama inti petugas; periksa bukti sumber.",
        )
    if a == b:
        if kind == "role" and norm(expected) != norm(observed):
            return "MATCH", 95, "Profesi setara (skor aturan 95%); uraian jabatan/lokasi berbeda."
        if kind == "institution" and norm(expected) != norm(observed):
            return (
                "MATCH",
                min(99.9, similarity(expected, observed)),
                "Nama inti instansi sama; penulisan bentuk badan usaha berbeda.",
            )
        return "MATCH", 100, "Nilai sesuai setelah normalisasi format."
    if kind == "address":
        return compare_address(expected, observed)
    if kind in ("brand", "model", "tube_model"):
        from ..exposure_hybrid import evaluate_exposure_field

        field_key = (
            "merk_unit"
            if kind == "brand"
            else "tipe_tabung"
            if kind == "tube_model"
            else "tipe_unit"
        )
        status, eq_score, note = evaluate_exposure_field(field_key, expected, observed)
        return status, eq_score, note or "Ada perbedaan nilai; periksa bukti sumber."
    score = similarity(a, b)
    if kind == "role":
        if score >= THRESHOLD_POLICY["role"]["match"]:
            return "MATCH", score, "Keahlian/kualifikasi sesuai dengan formulir."
        if score < THRESHOLD_POLICY["role"]["mismatch_below"]:
            return "MISMATCH", score, "Keahlian/kualifikasi pada dokumen berbeda dari formulir."
        return "REVIEW", score, "Ada perbedaan rincian keahlian/kualifikasi; periksa bukti sumber."
    if kind == "institution" and score >= THRESHOLD_POLICY["institution"]["match"]:
        return (
            "MATCH",
            score,
            "Nama instansi sangat mirip; variasi ejaan tetap ditampilkan untuk ditinjau.",
        )
    if kind == "institution":
        return compare_institution(expected, observed, score)
    if kind == "number" and min(len(a), len(b)) >= 4:
        clean_exp = re.sub(r"[\s_/.-]+", " ", str(expected).strip().casefold()).strip()
        clean_obs = re.sub(r"[\s_/.-]+", " ", str(observed).strip().casefold()).strip()
        if clean_obs.startswith(clean_exp + " ") or clean_exp.startswith(clean_obs + " "):
            return (
                "REVIEW",
                score,
                "Kode dasar nomor dokumen sesuai, tetapi terdapat perbedaan rincian/akhiran; periksa bukti sumber.",
            )
    return (
        "MISMATCH" if kind in ("serial", "date", "number") else "REVIEW",
        0 if kind in ("serial", "date", "number") else score,
        "Ada perbedaan nilai; periksa bukti sumber.",
    )


_INSTITUTION_GENERIC_TOKENS = {
    "pt",
    "cv",
    "ud",
    "fa",
    "tbk",
    "persero",
    "perseroda",
    "perum",
    "pd",
    "yayasan",
    "koperasi",
    "ltd",
    "co",
    "inc",
    "corp",
    "llc",
    "gmbh",
    "sdn",
    "bhd",
    "indonesia",
    "nusantara",
    "rumah",
    "sakit",
    "rs",
    "rsud",
    "rsj",
    "rsu",
    "rsia",
    "rumkit",
    "klinik",
    "puskesmas",
    "laboratorium",
    "lab",
    "balai",
    "dinas",
    "badan",
    "kementerian",
    "universitas",
    "institut",
    "politeknik",
    "umum",
    "daerah",
    "utama",
    "pratama",
    "cabang",
    "site",
    "plant",
    "factory",
    "office",
    "head",
    "kantor",
    "pusat",
    "unit",
    "divisi",
    "departemen",
    "bagian",
    "tk",
    "tingkat",
}
_CORPORATE_PREFIXES = {"pt", "cv", "ud", "fa", "tbk", "persero", "ltd", "co", "inc"}


def compare_institution(expected, observed, score):
    """Distinguish minor institution/acronym/typo variants (REVIEW) from different entities (MISMATCH)."""

    def _inst_words(value):
        t = _expand_institution_abbr(value).lower()
        return [w for w in re.findall(r"[a-z0-9]+", t) if w]

    raw_a = _inst_words(expected)
    raw_b = _inst_words(observed)
    core_list_a = [w for w in raw_a if w not in _INSTITUTION_GENERIC_TOKENS]
    core_list_b = [w for w in raw_b if w not in _INSTITUTION_GENERIC_TOKENS]
    words_a = set(core_list_a)
    words_b = set(core_list_b)

    # If every expanded token (and core token) of the form's institution appears in the document's name
    # (e.g. 'RS Tk. IV Pekanbaru' -> 'Rumah Sakit Tentara Tingkat IV Pekanbaru'), treat as MATCH.
    if words_a and set(raw_a) <= set(raw_b) and words_a <= words_b:
        return (
            "MATCH",
            max(score, 90.0),
            "Nama instansi sesuai; dokumen mencantumkan penulisan atau singkatan yang lebih lengkap.",
        )

    fuzzy_shared = any(
        SequenceMatcher(None, wa, wb).ratio() >= 0.80
        for wa in words_a
        for wb in words_b
    )
    non_corp_a = [w for w in raw_a if w not in _CORPORATE_PREFIXES]
    non_corp_b = [w for w in raw_b if w not in _CORPORATE_PREFIXES]
    initials_a = "".join(w[0] for w in non_corp_a)
    initials_b = "".join(w[0] for w in non_corp_b)
    acronym_match = (
        len(initials_a) >= 2 and (initials_a in words_b or initials_a == norm(observed))
    ) or (len(initials_b) >= 2 and (initials_b in words_a or initials_b == norm(expected)))
    core_sim = (
        round(100 * SequenceMatcher(None, "".join(core_list_a), "".join(core_list_b)).ratio(), 1)
        if (core_list_a and core_list_b)
        else 0.0
    )
    if (words_a and words_b and not fuzzy_shared and not acronym_match and core_sim < 55.0) or (
        score < THRESHOLD_POLICY["institution"]["mismatch_below"] and not acronym_match
    ):
        return ("MISMATCH", score, "Nama instansi pada dokumen berbeda dari formulir.")
    return ("REVIEW", score, "Ada perbedaan penulisan nama instansi; periksa bukti sumber.")


def similarity(a, b):
    return round(100 * SequenceMatcher(None, norm(a), norm(b)).ratio(), 1)


_ADMIN_STOPWORDS = {
    "kabupaten",
    "kota",
    "provinsi",
    "propinsi",
    "daerah",
    "wilayah",
    "desa",
    "gampong",
    "kelurahan",
    "kecamatan",
    "negara",
    "indonesia",
    "republic",
    "republik",
    "dki",
    "diy",
    "ibukota",
    "istimewa",
    "khusus",
}

_ADDRESS_GENERIC_TOKENS = _ADMIN_STOPWORDS | {
    "jalan",
    "nomor",
    "blok",
    "rt",
    "rw",
    "gang",
    "kavling",
    "lantai",
    "gedung",
    "komplek",
    "ruko",
    "kawasan",
    "utara",
    "selatan",
    "barat",
    "timur",
    "tengah",
    "pusat",
    "raya",
}


_ROMAN_LOT = {
    "i": "1",
    "ii": "2",
    "iii": "3",
    "iv": "4",
    "v": "5",
    "vi": "6",
    "vii": "7",
    "viii": "8",
    "ix": "9",
    "x": "10",
}


def _normalize_roman_lot(m: re.Match) -> str:
    prefix = m.group(1)
    first = _ROMAN_LOT.get(m.group(2).lower(), m.group(2))
    if m.group(3):
        second = _ROMAN_LOT.get(m.group(3).lower(), m.group(3))
        return f"{prefix} {first}-{second}"
    return f"{prefix} {first}"


def address_tokens(value):
    text = normalize_ocr_address_spacing(value).lower()
    # Normalize decimal quantities (e.g. "KM 5,2" vs "KM. 5.2") and hyphenated house numbers ("183-E" vs "183E").
    text = re.sub(r"(\d+)[,.](\d+)", r"\1.\2", text)
    text = re.sub(r"\b(\d+)\s*-\s*([a-z])\b", r"\1\2", text)
    # Normalize Roman lot/unit numbers after Kav./No./Blok/Lt. (e.g. "Kav. II-IV" -> "kav 2-4").
    text = re.sub(
        r"\b(kav(?:ling)?|no(?:mor)?|blok|lt|lantai)\.?\s+(i{1,3}|iv|vi{0,3}|ix|x)(?:\s*[-–/]\s*(i{1,3}|iv|vi{0,3}|ix|x))?\b",
        _normalize_roman_lot,
        text,
    )
    for short, full in (
        (r"jl[n]?|ji(?=\.)", "jalan"),
        ("kab", "kabupaten"),
        ("kec", "kecamatan"),
        ("kel", "kelurahan"),
        ("prov", "provinsi"),
        ("no", "nomor"),
        (r"komp(?:leks)?", "komplek"),
        ("gg", "gang"),
        ("kav", "kavling"),
        ("lt", "lantai"),
        (r"gdg|gd", "gedung"),
        (r"ds", "desa"),
        (r"gp(?=\.)", "gampong"),
    ):
        text = re.sub(rf"\b{short}\b\.?", full + " ", text)
    # Merge single-letter building suffix separated by space (e.g. "nomor 183 e" -> "nomor 183e"),
    # while leaving dotted initials ("no 10 h. agus") and "d/a" intact.
    text = re.sub(
        r"\b((?:nomor|kavling|blok|lantai)\s+\d{1,4})\s+([a-z])(?![a-z./]|-[a-z])",
        r"\1\2",
        text,
    )
    text = re.sub(
        r"(?<!\d)(\d{1,4})\s+([a-z])(?=(?:\s*[,;]|\s*$|\s+(?:rt|rw|kelurahan|kel|desa|gp|gampong|kecamatan|kec|kabupaten|kab|kota|provinsi|prov)\b))",
        r"\1\2",
        text,
    )
    raw_tokens = re.findall(r"[a-z]+|\d+(?:\.\d+)?[a-z]?", text)
    normalized_tokens = set()
    for tok in raw_tokens:
        if tok[0].isdigit() and not (tok.isdigit() and len(tok) == 5):
            tok = re.sub(r"^0+(?=\d)", "", tok)
        normalized_tokens.add(tok)
    return normalized_tokens


def _is_postal_token(tok: str) -> bool:
    return tok.isdigit() and len(tok) == 5 and tok[0] != "0"


def _same_street_with_initials(raw_a: str, raw_b: str) -> bool:
    """Allow middle initial / honorific variations in multi-word named streets (e.g. 'Tgk Moh. Daud Beureueh' vs 'Tgk. H. M. Daud Beureueh') without relaxing abbreviations like 'Jend.' vs 'Jenderal'."""
    ta = re.findall(r"[a-z0-9]+", re.sub(r"\([^)]*\)", " ", str(raw_a or "")).lower())
    tb = re.findall(r"[a-z0-9]+", re.sub(r"\([^)]*\)", " ", str(raw_b or "")).lower())
    if len(ta) < 4 or len(tb) < 4 or ta[0] != tb[0] or ta[-2:] != tb[-2:]:
        return False
    mid_a, mid_b = ta[1:-2], tb[1:-2]
    if not mid_a or not mid_b:
        return False
    honorifics = {"h", "hj", "dr", "prof", "ir", "drs"}
    filt_a = [t for t in mid_a if t not in honorifics]
    filt_b = [t for t in mid_b if t not in honorifics]
    if not filt_a or not filt_b:
        return False
    if filt_a == filt_b:
        return True
    if len(filt_a) != len(filt_b):
        return False
    return all(
        wa == wb or (min(len(wa), len(wb)) == 1 and wa[0] == wb[0])
        for wa, wb in zip(filt_a, filt_b)
    )


def _extract_admin_city(value: str) -> str:
    m = re.search(
        r"\b(?:kota|kabupaten|kab)\b\.?\s*([a-z][a-z ]{1,30}?)"
        r"(?=,|\.|;|\b(?:prov|provinsi|dki|diy|daerah|kalimantan|jawa|sumatera|sulawesi|papua|bali|nusa|maluku|riau|aceh|banten)\b|\d|$)",
        str(value or ""),
        re.I,
    )
    return norm(m.group(1)) if m else ""


def compare_address(expected, observed):
    left, right = address_tokens(expected), address_tokens(observed)
    score = round(200 * len(left & right) / max(1, len(left) + len(right)), 1)

    # Street/landmark and numeric components must agree: high overlap alone can hide another outlet.
    def street(value, *, strip_parens: bool = False):
        cleaned = normalize_ocr_address_spacing(value)
        cleaned = re.sub(r"\([^)]*\)", " ", cleaned) if strip_parens else cleaned
        # Preserve decimal commas inside KM markers (e.g. "KM 5,2") before comma-splitting street names.
        cleaned = re.sub(r"(\d),(\d)", r"\1.\2", cleaned)
        cleaned = re.sub(r"([a-z])no[,.:]?(\d)", r"\1 No. \2", cleaned, flags=re.I)
        normalized = re.sub(r"\bkomp(?:lek[s]?)?\b\.?", "komplek", cleaned, flags=re.I)
        normalized = re.sub(r"\b(?:gdg|gd)\b\.?", "gedung", normalized, flags=re.I)
        stop_tail = r"(?=,|(?:\b[il]{1,3}\s*)?/\s*no(?:mor)?\.?\s*(?::\s*)?\d|\bno(?:mor)?\.?\s*(?::\s*)?\d|\b(?:rt|rw|kel(?:urahan)?|kec(?:amatan)?|kab(?:upaten)?|kota|prov(?:insi)?|gampong)\b|\bgp\.(?=\s|$)|$)"
        hit = re.search(
            r"\b(?:jln?(?:\.\s*|\s+)|ji\.\s*|jalan\s+)(.+?)" + stop_tail, normalized, re.I
        )
        if hit:
            return ("street", norm(hit.group(1)), hit.group(1))
        landmark = re.search(
            r"\b(?:komplek|kawasan|gedung|ruko|blok)\s+(.+?)" + stop_tail,
            normalized,
            re.I,
        )
        return ("landmark", norm(landmark.group(1)), landmark.group(1)) if landmark else ("", "", "")

    a_kind, a, a_raw = street(expected)
    b_kind, b, b_raw = street(observed)
    if a and b and a_kind == b_kind and a != b:
        _, a_np, _ = street(expected, strip_parens=True)
        _, b_np, b_raw_np = street(observed, strip_parens=True)
        if a_np == b_np:
            a, b, b_raw = a_np, b_np, b_raw_np
    street_exact = bool(a and b and a_kind == b_kind and (a == b or _same_street_with_initials(a_raw, b_raw)))
    if not street_exact and a_kind == "street" and b_kind == "street" and a and b:
        wa = [w for w in re.findall(r"[a-z0-9]+", a_raw.lower()) if w]
        wb = [w for w in re.findall(r"[a-z0-9]+", b_raw.lower()) if w]
        short_w, long_w, other_toks = (wa, wb, right) if len(wa) <= len(wb) else (wb, wa, left)

        def _street_tok_match(x: str, y: str) -> bool:
            if x == y:
                return True
            return (
                len(x) >= 5
                and len(y) >= 5
                and x.isalpha()
                and y.isalpha()
                and SequenceMatcher(None, x, y).ratio() >= 0.85
            )

        if len(short_w) >= 2 and all(_street_tok_match(x, y) for x, y in zip(short_w, long_w[: len(short_w)])):
            tail = [w for w in long_w[len(short_w) :] if w not in _ADDRESS_GENERIC_TOKENS and w not in _ROMAN_LOT]
            if not tail or all(w in other_toks for w in tail):
                street_exact = True

    def _non_rtrw_numbers(value: str) -> set[str]:
        cleaned = re.sub(
            r"(?i)\brt\b[\s.:/-]*\d+(?:\s*/\s*(?:rw[\s.:/-]*)?\d+)?|\brw\b[\s.:/-]*\d+",
            " ",
            str(value or ""),
        )
        toks = address_tokens(cleaned)
        return {s for s in toks if s[0].isdigit() and not _is_postal_token(s)}

    numbers_a = {s for s in left if s[0].isdigit()}
    numbers_b = {s for s in right if s[0].isdigit()}
    postal_a = {s for s in numbers_a if _is_postal_token(s)}
    postal_b = {s for s in numbers_b if _is_postal_token(s)}
    addr_nums_a = _non_rtrw_numbers(expected)
    addr_nums_b = _non_rtrw_numbers(observed)
    postal_conflict = bool(postal_a and postal_b and postal_a != postal_b)
    addr_num_conflict = bool(addr_nums_a and addr_nums_b and addr_nums_a != addr_nums_b)
    conflict = postal_conflict or addr_num_conflict

    content_a = left - _ADMIN_STOPWORDS - (postal_a if not postal_b else set())
    content_b = right - _ADMIN_STOPWORDS - (postal_b if not postal_a else set())
    min_content = min(len(content_a), len(content_b))
    matched_a = set(content_a & content_b)
    # Count 1-char OCR/spelling typos on longer non-numeric tokens (e.g. "bussines" vs "buseness").
    rem_a = [t for t in (content_a - matched_a) if len(t) >= 5 and t.isalpha()]
    rem_b = [t for t in (content_b - matched_a) if len(t) >= 5 and t.isalpha()]
    fuzzy_hits = 0
    used_b: set[str] = set()
    for ta in rem_a:
        for tb in rem_b:
            if tb not in used_b and SequenceMatcher(None, ta, tb).ratio() >= 0.85:
                fuzzy_hits += 1
                used_b.add(tb)
                break
    content_overlap = (len(matched_a) + fuzzy_hits) / max(1, min_content) if min_content else 0

    admin_a, admin_b = _extract_admin_city(expected), _extract_admin_city(observed)
    admin_conflict = bool(admin_a and admin_b and admin_a != admin_b)
    same_admin_city = bool(admin_a and admin_b and admin_a == admin_b)

    if street_exact and not conflict and not admin_conflict:
        if score >= 85:
            # Retain a less-than-perfect score for variations beyond punctuation alone.
            return (
                "MATCH",
                min(score, 99),
                "Komponen alamat proyek sesuai; singkatan/pengulangan atau cakupan penulisan berbeda.",
            )
        if (content_overlap >= 0.85 and min_content >= 3) or (
            same_admin_city and content_overlap >= 0.70 and min_content >= 3
        ):
            if same_admin_city and content_overlap >= 0.70:
                city_anchored = round(85.0 + 10.0 * min(1.0, (content_overlap - 0.70) / 0.30), 1)
                effective_score = max(score, min(95.0, city_anchored))
            else:
                effective_score = max(
                    score, min(95.0, round(0.25 * score + 0.75 * (content_overlap * 100), 1))
                )
            return (
                "MATCH",
                effective_score,
                "Komponen utama alamat sesuai; dokumen mencantumkan rincian wilayah (desa/kecamatan) yang lebih lengkap.",
            )
        # Practice addresses on SIP often state "<Clinic Name> Jl. <Street>" without repeating city/province.
        street_toks_a = address_tokens(a_raw) - _ADDRESS_GENERIC_TOKENS if a_raw else set()
        if (
            len(street_toks_a) >= 2
            and not admin_b
            and not addr_nums_a
            and street_toks_a <= right
        ):
            return (
                "MATCH",
                max(score, 85.0),
                "Nama jalan sesuai dengan Alamat Proyek pada formulir; kota/provinsi tidak tercantum lengkap pada dokumen.",
            )

    if (
        not a
        and not b
        and not conflict
        and not admin_conflict
        and min_content >= 3
        and content_overlap >= 0.90
        and ((postal_a and postal_a == postal_b) or (same_admin_city and score >= 85.0))
    ):
        return (
            "MATCH",
            min(score, 99.0) if score >= 85.0 else max(score, round(min(95.0, content_overlap * 100), 1)),
            "Komponen wilayah dan kode pos alamat sesuai; tanpa nama jalan pada kedua sumber.",
        )

    loc_a = left - _ADDRESS_GENERIC_TOKENS
    loc_b = right - _ADDRESS_GENERIC_TOKENS
    min_loc = min(len(loc_a), len(loc_b))
    loc_overlap = len(loc_a & loc_b) / max(1, min_loc) if min_loc else 0.0
    street_tokens_a = address_tokens(a_raw) - _ADDRESS_GENERIC_TOKENS if a_raw else set()
    street_tokens_b = address_tokens(b_raw) - _ADDRESS_GENERIC_TOKENS if b_raw else set()
    street_shared = bool(street_tokens_a & street_tokens_b)
    street_sim = SequenceMatcher(None, a, b).ratio() if (a and b) else 0.0

    clearly_different_street = (
        bool(a and b)
        and min_loc >= 3
        and not street_shared
        and street_sim < 0.55
        and loc_overlap < 0.35
    )
    zero_location_overlap = min_loc >= 3 and loc_overlap == 0.0 and score < 35.0
    if clearly_different_street or zero_location_overlap:
        return (
            "MISMATCH",
            score,
            "Alamat pada dokumen menunjukkan lokasi yang berbeda dari Alamat Proyek pada formulir.",
        )

    return (
        "REVIEW",
        score,
        "Komponen alamat belum cukup sesuai atau nomor lokasi berbeda; periksa bukti sumber.",
    )


def choose(records, key, expected):
    choices = [r for r in records if r.get(key)]
    if key == "project_address" and expected:
        def _addr_rank(r):
            status, sc, _ = compare_address(expected, r[key])
            status_prio = 2 if status == "MATCH" else 1 if status == "REVIEW" else 0
            early_page = 1 if (r.get("page") or 999) <= 3 else 0
            raw_seq = SequenceMatcher(None, norm(expected), norm(r[key])).ratio()
            return (status_prio, early_page if status == "MATCH" else 0, sc or 0.0, raw_seq, -(r.get("page") or 999))

        return max(choices, key=_addr_rank, default=None)
    return max(
        choices,
        key=lambda r: (
            (person_similarity(expected, r[key]), -(r.get("page") or 999))
            if key == "name"
            else (SequenceMatcher(None, norm(expected), norm(r[key])).ratio(), -(r.get("page") or 999))
        ),
        default=None,
    )
