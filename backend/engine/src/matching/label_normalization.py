import re
import unicodedata


OCR_AMBIGUITY_GROUPS = [
    {"0", "O"},
    {"1", "I", "L"},
    {"5", "S"},
    {"8", "B"},
    {"2", "Z"},
]


def normalize_text(value):
    if value is None:
        return ""

    value = unicodedata.normalize(
        "NFKC",
        str(value),
    )

    value = value.upper()

    value = re.sub(
        r"[^A-Z0-9]+",
        " ",
        value,
    )

    value = re.sub(
        r"\s+",
        " ",
        value,
    )

    return value.strip()


def compact_text(value):
    return re.sub(
        r"[^A-Z0-9]",
        "",
        normalize_text(value),
    )


def normalize_serial_candidate(
    value,
):
    if value is None:
        return ""

    value = str(value).strip()

    value = re.sub(
        r"^\s*\(\s*21\s*\)\s*",
        "",
        value,
        flags=re.IGNORECASE,
    )

    value = re.sub(
        r"^\s*"
        r"(?:"
        r"SER(?:IAL)?\.?\s*NO\.?"
        r"|SERIAL(?:\s+NUMBER)?"
        r"|S/N"
        r"|SN"
        r")"
        r"\s*[:#.\-]?\s*",
        "",
        value,
        flags=re.IGNORECASE,
    )

    return compact_text(value)


def is_serial_labeled_line(
    value,
):
    if not value:
        return False

    value = str(value).strip()

    return bool(
        re.search(
            r"^\s*"
            r"(?:"
            r"\(\s*21\s*\)"
            r"|SER(?:IAL)?\.?\s*NO\.?"
            r"|SERIAL(?:\s+NUMBER)?"
            r"|S/N"
            r"|SN"
            r")",
            value,
            flags=re.IGNORECASE,
        )
    )


def split_expected_type(value):
    if not value:
        return []

    parts = re.split(
        r"\s*/\s*",
        str(value),
    )

    return [part.strip() for part in parts if part.strip()]


def same_ocr_ambiguity_group(
    left,
    right,
):
    for group in OCR_AMBIGUITY_GROUPS:
        if left in group and right in group:
            return True

    return False


def serial_ocr_ambiguity(
    expected,
    candidate,
):
    expected = compact_text(expected)

    candidate = compact_text(candidate)

    if not expected or not candidate or len(expected) != len(candidate):
        return False

    ambiguity_groups = [
        {"0", "O"},
        {"1", "I", "L"},
        {"5", "S"},
        {"8", "B"},
        {"2", "Z"},
        {"6", "G"},
    ]

    differences = 0

    for left, right in zip(
        expected,
        candidate,
    ):
        if left == right:
            continue

        is_ambiguous = any(left in group and right in group for group in ambiguity_groups)

        if is_ambiguous:
            differences += 1
            continue

        return False

    return differences > 0


_INLINE_GS1_21_RE = re.compile(r"\(\s*21\s*\)\s*([A-Za-z0-9][A-Za-z0-9\-/]{3,29})")
_INLINE_SER_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?:SER(?:IAL)?\.?\s*NO\.?|SERIAL(?:\s+NUMBER)?|S\s*/\s*N|SN)"
    r"\s*[:#.\-]?\s*([A-Za-z0-9][A-Za-z0-9\-]{3,29})",
    re.IGNORECASE,
)
_CONCAT_SER_RE = re.compile(
    r"(?:SER\.?\s*NO\.?|SERIALNO)\s*([A-Za-z0-9]{5,24})",
    re.IGNORECASE,
)
_SERIAL_STOPWORDS = {
    "MODEL",
    "TYPE",
    "TIPE",
    "UNIT",
    "TUBE",
    "DATE",
    "NUMBER",
    "SERIAL",
    "MANUFACTURED",
}


def extract_inline_serial_tokens(value):
    """Extract serial tokens anchored by SN/SER.NO./(21) anywhere within an OCR line."""
    if not value:
        return []
    text = unicodedata.normalize("NFKC", str(value)).strip()
    tokens = []
    seen = set()
    for pat in (_INLINE_GS1_21_RE, _INLINE_SER_RE, _CONCAT_SER_RE):
        for m in pat.finditer(text):
            tok = m.group(1).strip(" -./:")
            comp = compact_text(tok)
            if len(comp) < 4 or comp in _SERIAL_STOPWORDS:
                continue
            # Concatenated SERNO... must look like an identifier (contains at least one digit).
            if pat is _CONCAT_SER_RE and not re.search(r"\d", comp):
                continue
            if comp not in seen:
                seen.add(comp)
                tokens.append(tok)
    return tokens


def type_ocr_ambiguity(expected, candidate):
    """OCR ambiguity check for alphanumeric model codes (extends 0/O to include 0/D)."""
    exp_comp = compact_text(expected)
    cand_comp = compact_text(candidate)
    if not exp_comp or not cand_comp or len(exp_comp) != len(cand_comp):
        return False
    if serial_ocr_ambiguity(exp_comp, cand_comp):
        return True
    ambiguity_groups = [
        {"0", "O", "D"},
        {"1", "I", "L"},
        {"5", "S"},
        {"8", "B"},
        {"2", "Z"},
        {"6", "G"},
    ]
    differences = 0
    for left, right in zip(exp_comp, cand_comp):
        if left == right:
            continue
        if any(left in g and right in g for g in ambiguity_groups):
            differences += 1
        else:
            return False
    return differences > 0


def normalize_type_candidate(
    value,
):
    if value is None:
        return ""

    value = str(value).strip()

    value = re.sub(
        r"^\s*"
        r"(?:"
        r"INSERT\s+MODEL"
        r"|UNIT\s+MODEL"
        r"|TUBE\s+MODEL"
        r"|TUBE\s+TYPE"
        r"|TUBE\s+TIPE"
        r"|MODEL"
        r"|TYPE"
        r"|TIPE"
        r")"
        r"\s*[:#\-]?\s*",
        "",
        value,
        flags=re.IGNORECASE,
    )

    return normalize_text(value)


def is_type_labeled_line(
    value,
):
    if not value:
        return False

    return bool(
        re.search(
            r"^\s*"
            r"(?:"
            r"INSERT\s+MODEL"
            r"|UNIT\s+MODEL"
            r"|TUBE\s+MODEL"
            r"|TUBE\s+TYPE"
            r"|TUBE\s+TIPE"
            r"|MODEL"
            r"|TYPE"
            r"|TIPE"
            r")"
            r"\s*[:#\-]?",
            str(value),
            flags=re.IGNORECASE,
        )
    )
