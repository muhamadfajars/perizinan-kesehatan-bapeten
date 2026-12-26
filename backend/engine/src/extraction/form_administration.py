"""Administrative references read only from the application form."""

import re


def _compact(value):
    return re.sub(r"\s+", " ", str(value or "").replace("\\n", "\n")).strip()


def _parse_number_and_date(body):
    body = _compact(body)
    number = re.search(
        r"No\.?\s*Dokumen\s*:\s*(.*?)(?:\s*-\s*Tanggal|\s+Tanggal\b|$)",
        body,
        re.I,
    )
    date = re.search(r"Tanggal(?P<label>[^:]*):\s*(\d{1,2}[/.-]\d{1,2}[/.-]\d{4})", body, re.I)
    result = {
        "number": number.group(1).strip(" -") if number else "",
        "date": date.group(2) if date else "",
    }
    if date:
        label = date.group("label")
        if not label.strip():
            wrapped_label = re.match(
                r"\s*(Pengesahan|Terbit|Efektif|Berlaku|Dibuat)(?:\s+Dokumen)?(?=\s*-|$)",
                body[date.end():], re.I,
            )
            if wrapped_label:
                label = wrapped_label.group(1)
        for pattern, kind in (
            (r"pengesahan|disahkan|persetujuan|ditetapkan", "approval"),
            (r"terbit|penerbitan", "issue"),
            (r"efektif|berlaku", "effective"),
            (r"dibuat|pembuatan|penyusunan", "created"),
        ):
            if re.search(pattern, label, re.I):
                result["date_kind"] = kind
                break
    return result


def extract_administration(text):
    flat = _compact(text)
    match = re.search(
        r"Dokumen Program Proteksi(?: dan Keselamatan)?(?: Radiasi)?(.*?)"
        r"(?=\s*Dokumen Sistem Manajemen|Dokumen Program Perawatan|B\.\s*Kelengkapan|$)",
        flat,
        re.I,
    )
    body = match.group(1) if match else ""
    proteksi = _parse_number_and_date(body)
    management = re.search(
        r"Dokumen\s+Sistem\s+Manajemen(.*?)(?=B\.\s*Kelengkapan|Dokumen\s+Program|$)", flat, re.I
    )
    manajemen = _parse_number_and_date(management.group(1) if management else "")
    maintenance = re.search(
        r"Dokumen\s+Program\s+Perawatan(.*?)(?=B\.\s*Kelengkapan|Dokumen\s+Teknis|Dokumen\s+Program|$)",
        flat,
        re.I,
    )
    perawatan = _parse_number_and_date(maintenance.group(1) if maintenance else "")
    documents = []
    if match:
        documents.append(
            {"document": "Dokumen Program Proteksi dan Keselamatan Radiasi", **proteksi}
        )
    if management:
        documents.append({"document": "Dokumen Sistem Manajemen", **manajemen})
    if maintenance:
        documents.append({"document": "Dokumen Program Perawatan", **perawatan})
    return {
        "manajemen": manajemen,
        "proteksi": proteksi,
        "perawatan": perawatan,
        "documents": documents,
    }


def administration_from_table(table, category="proteksi"):
    patterns = {
        "manajemen": r"Sistem\s+Manajemen",
        "perawatan": r"Program\s+Perawatan",
        "proteksi": r"Program\s+Proteksi",
    }
    pattern = patterns.get(category, r"Program\s+Proteksi")
    for row in table:
        if len(row) < 3:
            continue
        label = _compact(str(row[1] or "").replace("\\n", " "))
        if not re.search(pattern, label, re.I):
            continue
        return _parse_number_and_date(row[2] or "")
    return None


def administration_documents_from_table(table):
    if not table or len(table) < 2 or len(table[0]) < 3:
        return []
    header = " ".join(_compact(cell).lower() for cell in table[0])
    if "persyaratan" not in header or "keterangan" not in header:
        return []
    documents = []
    for row in table[1:]:
        if len(row) < 3:
            continue
        title = _compact(str(row[1] or "").replace("\\n", " "))
        if not title:
            continue
        documents.append({"document": title, **_parse_number_and_date(row[2] or "")})
    return documents
