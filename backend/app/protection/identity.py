"""Identity vocabulary and conservative name keys shared by extraction and matching."""

import re
from difflib import SequenceMatcher

INSTITUTION = r"(?:PT|CV|RSUD|RSUP|RSU|RSJ|RSIA|RS|Rumkit|Rumah\s+Sakit|Klinik|Universitas|Institut|Politeknik|Balai|Koperasi|Yayasan|Badan|Dinas|Puskesmas)"
ADDRESS = r"\b(?:jl|jalan|jln|outlet|cabang|kawasan|desa|kelurahan|kel|dusun|kampung|kecamatan|kec|kabupaten|kab|kota|rt|rw|km|komplek[s]?|komp|gedung|ruko|blok)\b"


ADDRESS_LABEL = r"\b(?:alamat(?:\s+(?:proyek|lokasi(?:\s+pemanfaatan)?|perusahaan|fasilitas|tempat|site|operasi(?:onal)?|instansi|kegiatan))?|lokasi\s+(?:proyek|pemanfaatan|fasilitas|kegiatan|kerja|operasi(?:onal)?|instansi|perusahaan|site)|tempat\s+kegiatan)\s*:"
STRONG_STREET = r"\b(?:jl|jln|jalan|komplek[s]?|komp|kawasan)\b"
INSTITUTION_LABEL = r"\b(?:nama\s+)?(?:instansi|perusahaan|pemohon|fasilitas)\s*:"

OFFICE_LABEL = r"\b(?:alamat\s+kantor(?:\s+pusat)?|kantor\s+pusat|domisili\s+kantor)\b"
PROJECT_LABEL = r"\b(?:alamat\s+(?:proyek|lokasi\s+pemanfaatan|kegiatan)|lokasi\s+(?:proyek|pemanfaatan|kegiatan)|tempat\s+kegiatan)\b"


def office_address(value, text):
    """Reject address spans under an office label, including a separate label line.

    Inspect the source rather than the model's quote: a quote can omit its label.
    A later explicit project label starts a distinct address block.
    """
    normalize = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    target = normalize(value)
    roles = []
    current = []
    role = None
    for line in text.splitlines():
        is_project = bool(re.search(PROJECT_LABEL, line, re.I))
        is_office = bool(re.search(OFFICE_LABEL, line, re.I))
        boundary = (
            is_project
            or is_office
            or bool(
                re.match(
                    r"\s*(?:Alamat\b|Nama\b|Telepon\b|Telp\b|Email\b|Kota\b|Kode\s+Pos\b|BAB\b|[IVXLCDM]+\.\d+\.?\s|\d+\.\d+\s)",
                    line,
                    re.I,
                )
            )
        )
        if boundary:
            if role:
                roles.append((role, " ".join(current)))
            current = []
            role = "project" if is_project else "office" if is_office else None
        current.append(line)
    if role:
        roles.append((role, " ".join(current)))

    # A project label takes precedence when the same address is used for both roles.
    project_matches = any(target in normalize(block) for role, block in roles if role == "project")
    office_matches = any(target in normalize(block) for role, block in roles if role == "office")
    return bool(target) and office_matches and not project_matches


def identity_candidate(text):
    return bool(
        re.search(
            r"alamat|lokasi|identitas|instansi|perusahaan|"
            + ADDRESS
            + r"|\b"
            + INSTITUTION
            + r"\b",
            text,
            re.I,
        )
    )


def address_score(page):
    text = page["text"]
    parts = {re.sub(r"[^a-z]", "", m.lower()) for m in re.findall(ADDRESS, text, re.I)}
    has_label = bool(re.search(ADDRESS_LABEL, text, re.I))
    has_street = bool(re.search(STRONG_STREET, text, re.I))
    has_postal = bool(re.search(r"\b\d{5}\b", text))
    # Ignore body prose mentioning one generic location/building word without address structure.
    if (
        page["page"] > 3
        and not has_label
        and not has_street
        and not (has_postal and parts)
        and len(parts) < 2
    ):
        return 0
    score = 0
    if has_label:
        score += 100
    if has_street:
        score += 60
    if has_postal and parts:
        score += 40
    if len(parts) >= 3:
        score += 50
    elif len(parts) == 2:
        score += 30
    elif page["page"] <= 3 and (parts or re.search(r"\b(?:alamat|lokasi)\b", text, re.I)):
        score += 20
    return score


def institution_score(page):
    text = page["text"]
    has_label = bool(re.search(INSTITUTION_LABEL, text, re.I))
    has_entity = bool(re.search(r"\b" + INSTITUTION + r"\.?\s+[A-Z]", text))
    if page["page"] > 3 and not has_label and not has_entity:
        return 0
    score = 0
    if has_label:
        score += 80
    if has_entity:
        score += 60
    if page["page"] <= 3 and identity_candidate(text):
        score += 20
    return score


def ranked_identity_pages(pages, missing, *, toc_fn):
    scored = []
    for page in pages:
        if toc_fn(page["text"]):
            continue
        score = 0
        if "project_address" in missing:
            score += address_score(page)
        if "institution" in missing:
            score += institution_score(page)
        if score > 0:
            scored.append((score, page["page"], page))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [item[2] for item in scored]


_LEADING_TITLE_RE = re.compile(
    r"^(?:(?:sdr\s*/\s*i|sdri|sdr|saudara|saudari|bpk|bapak|ibu|tn|ny|nn|"
    r"prof|drg|drs|dra|dr|ir|hj|h|ns|apt|bd)(?:\.\s*|\s+))+",
    re.I,
)
_TRAILING_TITLE_RE = re.compile(
    r"(?:[.,]\s*|\s+)(?:"
    r"Sp\.?\s*[A-Za-z]{1,6}(?:\.[A-Za-z]{1,5})?"
    r"|\(\s*K\s*\)(?:\s+[A-Za-z.]{1,10}(?:\s+[A-Za-z.]{1,10})?)?"
    r"|A\.?\s*Md\.?(?:[\s.]*[A-Za-z]{2,6})?(?:\s*\.\s*\([A-Za-z]{2,8}\)|\s*\([A-Za-z]{2,8}\))?"
    r"|A\.?\s*M\.?\s*R\.?"
    r"|S\.?\s*Tr\.?(?:[\s.]*[A-Za-z]{2,6})?(?:\s*\.\s*\([A-Za-z]{2,8}\)|\s*\([A-Za-z]{2,8}\))?"
    r"|(?:S|M|D)\s*\.\s*(?:T|Si|Kom|Pd|Sc|Kes|Kep|Keb|Farm|Gz|Sos|Hum|H|E|M)(?:\s*\.\s*[A-Za-z]{2,6})?(?:\s*\.\s*\([A-Za-z]{2,8}\)|\s*\([A-Za-z]{2,8}\))?\.?"
    r"|(?:MARS|MKM|SKM|M\.?\s*Kes|Ph\.?\s*D|F\.?\s*Med|Apt|Ns)\.?"
    r")\.?\s*$",
    re.I,
)


def _strip_name_titles(value):
    value = str(value or "").strip()
    value = _LEADING_TITLE_RE.sub("", value).strip()
    while value:
        updated = _TRAILING_TITLE_RE.sub("", value).strip(" ,.")
        if updated == value or not updated:
            break
        value = updated
    return value


def person_key(value):
    # Remove only known titles at the edges; preserve initials and all name tokens.
    return re.sub(r"[^a-z0-9]", "", _strip_name_titles(value).lower())


def person_similarity(left, right):
    a, b = person_key(left), person_key(right)
    return SequenceMatcher(None, a, b).ratio() if a and b else 0


def is_initial_name_match(left, right):
    """Match names where one side abbreviates a token to a single-letter initial (e.g. 'Fani Priyo K.')."""
    t_left = re.findall(r"[a-z]+", _strip_name_titles(left).lower())
    t_right = re.findall(r"[a-z]+", _strip_name_titles(right).lower())
    if len(t_left) < 2 or len(t_left) != len(t_right):
        return False
    has_initial = False
    has_full_word = False
    for a, b in zip(t_left, t_right):
        if len(a) == 1 or len(b) == 1:
            if a[0] != b[0]:
                return False
            if len(a) != len(b):
                has_initial = True
        else:
            if SequenceMatcher(None, a, b).ratio() < 0.90:
                return False
            if len(a) >= 3 and len(b) >= 3:
                has_full_word = True
    return has_initial and has_full_word
