"""Narrow, conservative Indonesian address orthography normalization.

This augments v065; it does not substitute a document's value with a guess.
No geographic database, OCR, or outside service is used.
"""

from __future__ import annotations
import re
import unicodedata

# House number explicitly tied to a No./Nomor label, not RT/RW, phone or ZIP.
_HOUSE = re.compile(
    r"(?i)(?<![\w])(?:no|nomor)\b\s*[.:/\-]?\s*"
    r"(\d+(?:\s+[a-z](?![a-z./]|-[a-z])|[a-z])?(?:(?:\s*[/\-]\s*\d+[a-z]?)|(?:\s*[/\-]\s*[a-z]))?)(?!\w)"
)
_STREET = re.compile(r"(?i)\b(?:jln?|jalan|ji|j1)(?:[.:-]\s*|\s+)(?=[a-z0-9])")
_DOTTED = re.compile(r"(?<!\w)(?:[a-zA-Z]\.){2,}")
_RT_RW = re.compile(r"(?i)\brt\b[\s.:/-]*(\d+)(?:\s*/\s*(?:rw[\s.:/-]*)?(\d+))?")
_RW = re.compile(r"(?i)\brw\b[\s.:/-]*(\d+)")


def normalize_ocr_address_spacing(value: str) -> str:
    """Repair common OCR spacing errors in Indonesian addresses without altering words."""
    s = unicodedata.normalize("NFKC", str(value or ""))
    # OCR frequently reads 'Jl.' (lowercase L) as 'JI.' (capital I), with or without a dot.
    s = re.sub(r"(?<![A-Za-z0-9])[Jj][Ii]\.\s*(?=[A-Za-z])", "Jl. ", s)
    s = re.sub(r"(?<![A-Za-z0-9])(?:[Jj][Ii]|[Jj][Ll])(?=[A-Z][a-z])", "Jl. ", s)
    # Split glued letter + No./Nomor before digits (e.g. 'BeureuehNo.183E' -> 'Beureueh No.183E').
    s = re.sub(r"(?<=[A-Za-z])(?=(?:no|nomor)\.\s*\d)", " ", s, flags=re.I)
    # Split building number + single-letter suffix before a CamelCase word (e.g. '183EGp.' -> '183E Gp.').
    s = re.sub(r"(\d[A-Za-z])(?=[A-Z][a-z])", r"\1 ", s)
    # Split building number + optional suffix before glued RT/RW or all-caps admin markers.
    s = re.sub(r"(?i)(\d[a-z]?)(?=(?:rt|rw)[.\s:/-]?\d)", r"\1 ", s)
    s = re.sub(
        r"(\d[A-Za-z]?)(?=(?:GP|KEL|DESA|KEC|KAB|KOTA|PROV|JL|JLN|GG|BLOK|KAV)(?:\.|\s|$))",
        r"\1 ",
        s,
    )
    # Split lowercase-to-uppercase camelCase joins (e.g. 'BandarBaruKec.KutaAlam').
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s)
    # Insert space after glued 'Nomor'/'No' before digits (e.g. 'Nomor183' -> 'Nomor 183').
    s = re.sub(r"(?i)(?<![A-Za-z])(nomor|no)(?=\d)", r"\1 ", s)
    # Insert space after abbreviated titles/admin markers followed immediately by a capitalized word.
    s = re.sub(r"(?<![A-Za-z])([A-Z][a-z]{1,3})\.(?=[A-Z])", r"\1. ", s)
    # Insert space after numeric address prefixes with dot followed immediately by digits (e.g. 'No.183E').
    s = re.sub(
        r"(?i)(?<![A-Za-z])(no|nomor|rt|rw|km|lt|kav|blok|gg|jl|jln|ji|j1)\.(?=\d)",
        r"\1. ",
        s,
    )
    # Insert space before a 5-digit Indonesian postal code glued to a word (e.g. 'Aceh24415').
    s = re.sub(r"(?<=[A-Za-z])(?=\d{5}(?:\b|$))", " ", s)
    return re.sub(r"[ \t]+", " ", s).strip()


def house_number(value):
    m = _HOUSE.search(normalize_ocr_address_spacing(value))
    if not m:
        return None
    pieces = re.split(r"\s*([/-])\s*", m.group(1).casefold())
    normalized = []
    for index, item in enumerate(pieces):
        if item in ("/", "-"):
            # 'No. 2-A' == 'No. 2A'. But 'No. 2/4' != 'No. 24'.
            if index + 1 < len(pieces) and re.fullmatch("[a-z]", pieces[index + 1]):
                continue
            normalized.append(item)
            continue
        if re.fullmatch("[a-z]", item) and index and pieces[index - 1] in ("/", "-"):
            normalized.append(item)
            continue
        num = re.fullmatch(r"(\d+)\s*([a-z]?)", item)
        if num is None:
            return None
        normalized.append(str(int(num.group(1))) + num.group(2))
    return "".join(normalized)


def _acronym(m):
    return m.group(0).replace(".", "")


def street_words(value):
    """Street-name tokens, ignoring typographic punctuation, not identities."""
    value = normalize_ocr_address_spacing(value).casefold()
    value = _DOTTED.sub(_acronym, value)
    m = _STREET.search(value)
    if not m:
        return None
    tail = value[m.end() :]
    tail = re.split(
        r"(?i)(?<!\w)(?:[il]{1,3}\s*/\s*)?(?:no|nomor)\b[\s.:/-]*\d|\s*/\s*\d|\b(?:rt|rw|kelurahan|kel|kecamatan|kec|kota|kabupaten|kab|provinsi|gampong|kode\s+pos)\b|\bgp\.(?=\s|$)|[,;]",
        tail,
        maxsplit=1,
    )[0]
    return {
        w for w in re.findall(r"[a-z0-9]+", tail) if w not in {"dr", "tni", "ad", "mayor", "jalan"}
    }


def canonical_text(value):
    """Canonicalize punctuation and explicitly labeled numerical components.

    Crucially, do *not* strip all digits or concatenate all numbers: No 2/4 is
    NOT equivalent to No 24; house suffix 2A is NOT equivalent to 2.
    """
    s = normalize_ocr_address_spacing(value).casefold()
    s = _DOTTED.sub(_acronym, s)
    s = _STREET.sub(" jalan ", s)

    def house_repl(m):
        return " nomor " + (house_number(m.group(0)) or m.group(1)) + " "

    s = _HOUSE.sub(house_repl, s)
    s = _RT_RW.sub(
        lambda m: (
            " rt " + str(int(m.group(1))) + (" rw " + str(int(m.group(2))) if m.group(2) else "")
        ),
        s,
    )
    s = _RW.sub(lambda m: " rw " + str(int(m.group(1))), s)
    # Slash and hyphen WITHIN a house value are preserved through an alphanumeric
    # sentinel: the pattern was replaced with 'nomor 2/4' above. Keep tokens.
    return " ".join(re.findall(r"[a-z0-9]+|[/\-]", s))


def shared_locality(left, right):
    """At least one corroborating, non-generic regional token in both texts."""
    generic = {
        "jalan",
        "jl",
        "nomor",
        "no",
        "kota",
        "kabupaten",
        "provinsi",
        "kecamatan",
        "kelurahan",
        "desa",
        "gampong",
        "rt",
        "rw",
        "kode",
        "pos",
        "barat",
        "timur",
        "utara",
        "selatan",
        "tengah",
        "raya",
        "indonesia",
        "pusat",
    }
    a = {w for w in re.findall(r"[a-z]+", canonical_text(left)) if len(w) >= 4 and w not in generic}
    b = {
        w for w in re.findall(r"[a-z]+", canonical_text(right)) if len(w) >= 4 and w not in generic
    }
    # Do not count street name alone as locality confirmation. Caller only uses
    # this as corroboration for an identical street AND identical house number.
    road = (street_words(left) or set()) | (street_words(right) or set())
    return bool((a & b) - road)


def rt_rw_conflict(left, right):
    """Different explicit RT/RW are not typographic variations."""

    def parts(value):
        value = unicodedata.normalize("NFKC", str(value or "")).casefold()
        result = {}
        m = _RT_RW.search(value)
        if m:
            result["rt"] = int(m.group(1))
            if m.group(2):
                result["rw"] = int(m.group(2))
        m = _RW.search(value)
        if m:
            result["rw"] = int(m.group(1))
        return result

    a, b = parts(left), parts(right)
    return any(a[k] != b[k] for k in a.keys() & b.keys())
