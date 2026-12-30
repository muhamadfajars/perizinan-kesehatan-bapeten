"""Filename hints checked against bounded document content at upload time."""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Tuple, Optional

from .classification_reader import extract_document_text

CATEGORIES = (
    "formulir",
    "proteksi",
    "manajemen",
    "perawatan",
    "teknis",
    "personel",
    "spesifikasi",
    "label",
    "impor",
    "fungsi",
    "kesesuaian",
    "paparan",
    "kebocoran",
    "kalibrasi",
)

# One source for browser and backend filename rules. Keep this JSON with the
# backend package; the frontend bundles the same file during its build.
_RULES = json.loads(
    Path(__file__).with_name("classification_rules.json").read_text(encoding="utf-8")
)
NAME_PATTERNS: list[tuple[str, str, Optional[str]]] = [
    (f"(?{_RULES['flags']}){rule['pattern']}", rule["category"], rule["subtype"])
    for rule in _RULES["filenamePatterns"]
]

# Layer 2: Regex on extracted text content
CONTENT_PATTERNS: list[tuple[str, str, Optional[str]]] = [
    (
        r"(?i)FOTO\s+(?:LABEL\s+)?(?:PESAWAT(?:\s+(?:X[- ]?RAY|SINAR[- ]?X))?|X[- ]?RAY|SINAR[- ]?X|UNIT|TABUNG|GENERATOR)\b",
        "label",
        None,
    ),
    (r"(?i)(?:[A-Z0-9-]+[ \t]+){0,2}RADIATION\s+SURVEY\s+CERTIFICATE", "paparan", None),
    # Formulir
    (
        r"(?i)FORMULIR\s+PERMOHONAN|BADAN\s+PENGAWAS\s+TENAGA\s+NUKLIR\s+.*PERMOHONAN",
        "formulir",
        None,
    ),
    # Proteksi
    (
        r"(?i)PROGRAM\s+PROTEKSI\s+DAN\s+KESELAMATAN\s+RADIASI|PROGRAM\s+PROTEKSI\s+RADIASI",
        "proteksi",
        None,
    ),
    # Manajemen
    (
        r"(?i)SISTEM\s+MANAJEMEN\s+FASILITAS|SISTEM\s+MANAJEMEN\s+KESELAMATAN|SISTEM\s+MANAJEMEN\b|ASSURANCE\s+QUALIT|QUALITY\s+SYSTEM",
        "manajemen",
        None,
    ),
    # Perawatan & Dokumen Teknis
    (
        r"(?i)PROGRAM\s+PERAWATAN(?:\s+PESAWAT\s+SINAR[- ]?X)?",
        "perawatan",
        None,
    ),
    (
        r"(?i)(?:RENCANA\s+)?TEKNIS\s+(?:FASILITAS|BANGUNAN\s+PENAHAN\s+RADIASI)|BANGUNAN\s+PENAHAN\s+RADIASI",
        "teknis",
        None,
    ),
    # Personel
    (r"(?i)SURAT\s+KETERANGAN\s+(?:BE)?KERJA", "personel", "Surat Penugasan / Keterangan Kerja"),
    (
        r"(?i)SURAT\s+PENUNJUK{1,2}AN\s+(?:TUGAS|(?:SEBAGAI\s+)?(?:PPR\b|PETUGAS\s+PROTEKSI(?:\s+RADIASI)?))|PENETAPAN\s+(?:PEKERJA\s+RADIASI|PETUGAS\s+PROTEKSI(?:\s+RADIASI)?|PPR\b|RADIOGRAFER|FISIKAWAN\s+MEDIK)|PENUNJUKAN\s+(?:PPR\b|PETUGAS\s+PROTEKSI\s+RADIASI)|SURAT\s+KEPUTUSAN\s+PENUNJUKAN|PENGANGKATAN\s+PETUGAS\s+PROTEKSI",
        "personel",
        "Surat Penugasan / Keterangan Kerja",
    ),
    (
        r"(?i)SURAT\s+(?:PERINTAH|TUGAS|PENUGASAN)\b",
        "personel",
        "Surat Penugasan / Keterangan Kerja",
    ),
    (
        r"(?i)SERTIFIKAT\s+KOMPETENSI|SERTIFIKAT\s+LULUS\s+UJI\s+KOMPETENSI|COMPETENCY\s+CERTIFICATE",
        "personel",
        "Sertifikat Kompetensi PPR",
    ),
    (
        r"(?i)SERTIFIKAT\s+PELATIHAN\s+(?:PETUGAS\s+PROTEKSI\s+RADIASI|PPR)\b",
        "personel",
        "Sertifikat Pelatihan PPR",
    ),
    (
        r"(?i)(?:SURAT\s+)?IZIN\s+BEKERJA\s+PETUGAS|SURAT\s+IZIN\s+BEKERJA\s+\(SIB\)|SIB\s+PPR",
        "personel",
        "Surat Izin Bekerja (SIB)",
    ),
    (
        r"(?i)SURAT\s+IZIN\s+(?:PRAKTIK|KERJA)\s+(?:DOKTER|RADIOGRAFER|TENAGA\s+KESEHATAN)|SURAT\s+IZIN\s+PRAKTIK\s*\(SIP\)",
        "personel",
        "SIP / SIPR / SIKR",
    ),
    (
        r"(?i)SURAT\s+TANDA\s+REGISTRASI(?:\s+(?:RADIOGRAFER|DOKTER|TENAGA\s+KESEHATAN|ELEKTROMEDIS|FISIKAWAN\s+MEDIK))?|REGISTRATION\s+CERTIFICATE\s+OF\s+(?:RADIOGRAPHER|DOCTOR|MEDICAL)",
        "personel",
        "STR (Surat Tanda Registrasi)",
    ),
    (
        r"(?i)ZERO\s+CHECK|ZERO\s+CEK|(?:LAPORAN\s+)?(?:HASIL\s+(?:UJI\s+)?)?(?:EVALUASI|PEMBACAAN|PEMANTAUAN)\s+DOSIS(?:\s+(?:PERORANGAN|PEKERJA|RADIASI))?|LAPORAN\s+DOSIS|DOSIS\s+AWAL|DOSIS\s+RADIASI\s+(?:TLD|OSL)|PERSONAL\s+DOSIMETRY\s+REPORT|DOSE\s+REPORT",
        "personel",
        "Evaluasi Dosis / Zero Check",
    ),
    # Spesifikasi
    (
        r"(?i)SPESIFIKASI|SPECIFICATIONS?|BROCHURE|TECHNICAL\s+SPECIFICATIONS?|PRODUCT\s+DATA",
        "spesifikasi",
        None,
    ),
    # Impor
    (
        r"(?i)PERSETUJUAN\s+IMPOR|SURAT\s+PERSETUJUAN\s+IMPOR|IMPORT\s+APPROVAL",
        "impor",
        None,
    ),
    # Fungsi
    (
        r"(?i)ACCEPTANCE\s+TEST|FUNCTIONAL\s+TEST\s+REPORT|INSTALLATION\s+AND\s+VERIFICATION|SERVICE\s+REPORT|BERITA\s+ACARA\s+(?:PELAKSANAAN\s+)?INSTAL{1,2}ASI|BERITA\s+ACARA\s+UJI\s+FUNGSI|HASIL\s+UJI\s+FUNGSI",
        "fungsi",
        None,
    ),
    # Uji Kesesuaian
    (
        r"(?i)SERTIFIKAT\s+UJI\s+KESESUAIAN|LAPORAN\s+HASIL\s+UJI\s+KESESUAIAN|UJI\s+KESESUAIAN\s+PESAWAT\s+SINAR[- ]?X|FORM\s+PERMOHONAN\s+HASIL\s+UJI|DATA\s+PERMOHONAN\s+LHU",
        "kesesuaian",
        None,
    ),
    # Paparan & Kebocoran
    (
        r"(?i)PENGUKURAN\s*KEBOCORAN\s*(?:WADAH\s*)?TABUNG|UJI\s*KEBOCORAN\s*(?:WADAH\s*)?TABUNG",
        "kebocoran",
        None,
    ),
    (
        r"(?i)PENGUKURAN\s*PAPARAN\s*RADIASI|UJI\s*PAPARAN\s*RADIASI|LAJU\s*DOSIS\s*PAPARAN",
        "paparan",
        None,
    ),
]


# Generic mentions must not outweigh an explicit document title (for example,
# a protection program or a zero-check report mentioning TLD).
WEAK_NAME_HINTS = set(_RULES["weakNameHints"])


def _filename_candidate_matches(filename: str) -> list[tuple[str, Optional[str], str, bool]]:
    clean_name = Path(filename).name
    matches = []
    for pattern, cat, subtype in NAME_PATTERNS:
        m = re.search(pattern, clean_name)
        if m:
            hint = re.sub(r"[\s_-]+", " ", m.group(0)).lower().strip()
            matches.append((cat, subtype, m.group(0), hint not in WEAK_NAME_HINTS))
    strong = [match for match in matches if match[3]]
    return strong or matches


def _filename_candidate_categories(filename: str) -> set[str]:
    return {cat for cat, _, _, _ in _filename_candidate_matches(filename)}


def _classify_filename_detailed(
    filename: str,
) -> Tuple[Optional[str], Optional[str], Optional[str], bool]:
    """Match filename pattern against known document rules, tracking weak hints."""
    candidates = _filename_candidate_matches(filename)
    if len({(cat, subtype) for cat, subtype, _, _ in candidates}) > 1:
        return (
            None,
            None,
            "Nama berkas mengarah ke beberapa kategori. Perlu Pilih Kategori.",
            False,
        )
    if candidates:
        cat, subtype, evidence, is_strong = candidates[0]
        return cat, subtype, f"Pola nama berkas cocok: {evidence}", not is_strong
    return None, None, None, False


def classify_by_filename(
    filename: str,
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Match filename pattern against known document rules.

    Returns:
        (category, subtype, reason) or (None, None, None)
    """
    return _classify_filename_detailed(filename)[:3]


def _heading_candidates(page_text: str) -> dict[tuple[str, Optional[str]], str]:
    """Find line-start heading matches against CONTENT_PATTERNS, excluding TOC rows."""
    candidates: dict[tuple[str, Optional[str]], str] = {}
    # Require a heading at the start of a line. Mentions within narrative text
    # are not enough evidence to choose a document category.
    for pattern, cat, subtype in CONTENT_PATTERNS:
        for m in re.finditer(pattern, page_text):
            line_start = page_text.rfind("\n", 0, m.start()) + 1
            prefix = page_text[line_start : m.start()]
            line_end = page_text.find("\n", m.end())
            suffix = page_text[m.end() : line_end if line_end >= 0 else len(page_text)]
            if re.search(r"\.{3,}|…|\s\d{1,3}\s*$", suffix):
                continue
            if re.fullmatch(
                r"\s*(?:(?:[IVX]{1,4}|\d{1,2})\.\s*)?(?:(?:DOKUMEN|FORMULIR|LEMBAR(?:\s*HASIL)?|HASIL|BERITA\s*ACARA|LAPORAN(?:\s*HASIL)?|TENTANG)\s*)?",
                prefix,
                re.IGNORECASE,
            ):
                candidates[(cat, subtype)] = m.group(0)
    return candidates


def classify_by_content(
    text: str,
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Match extracted document text against known content patterns.

    Returns:
        (category, subtype, reason) or (None, None, None)
    """
    if not text or len(text.strip()) < 10:
        return None, None, None
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    # A real application form lists every supporting document. Those entries
    # describe requirements, not additional document titles.
    first = text.split("\f")[0]
    if re.search(r"(?im)^\s*FORMULIR\s+PERMOHONAN", first[:1000]) and all(
        re.search(pattern, first, re.I)
        for pattern in (r"nomor\s+registrasi", r"lingkup\s+kegiatan", r"instansi")
    ):
        return "formulir", None, "Judul dan struktur Formulir Permohonan ditemukan"
    # Prioritize the opening page, while retaining conflicts among personnel
    # documents (e.g. SIB and certificate bundled in the same PDF).
    page_results = []
    if "\f" in text:
        for page in text.split("\f"):
            result = classify_by_content(page)
            if result[0] or result[2]:
                page_results.append(result)
        if not page_results:
            return None, None, None
        first_result = page_results[0]
        if first_result[0] == "personel" and any(
            (r[0] == "personel" and r[1] != first_result[1]) or (not r[0] and r[2])
            for r in page_results
        ):
            return (
                None,
                None,
                "Beberapa jenis dokumen personel ditemukan dalam satu file. Perlu Pilih Kategori.",
            )
        return first_result
    if (
        re.search(r"(?i)\b(?:sertifikat\s*kalibrasi|calibration\s*certificate)\b", text[:1500])
        and re.search(
            r"(?i)\b(?:alat\s*ukur\s*radiasi|dosimeter|surveymeter|elektrometer|detektor|ketelusuran|cs[-\s]*137|brin|bpafk|bpfk)\b",
            text,
        )
    ):
        return (
            "kalibrasi",
            None,
            "Judul Sertifikat Kalibrasi Alat Ukur Radiasi terdeteksi",
        )
    # Course syllabi list program/system titles; they are not those documents.
    if re.search(
        r"daftar\s+unit\s+kompetensi|mata\s+ajar|subjects\s+of\s+the\s+training", text[:1200], re.I
    ):
        return None, None, None
    # Personal radiation dosimetry registration forms (TLD/OSL monitoring).
    if (
        re.search(
            r"(?i)\b(?:registration(?:\s+form)?|pendaftaran|monitoring\s+period|periode\s+pemantauan)\b",
            text[:2000],
        )
        and re.search(
            r"(?i)\b(?:personal\s+monitoring|pemantauan\s+(?:dosis\s+)?perorangan|dosimet(?:er|ry)|tld|osl)\b",
            text[:2000],
        )
        and re.search(
            r"(?i)\b(?:osl\s*id|tld\s*id|badge\s*id|lens\s+dose\s+monitoring|user\s+information|p[-\s]*badan)\b",
            text,
        )
        and not re.search(
            r"(?i)\b(?:formulir\s+permohonan|program\s+proteksi|sistem\s+manajemen|program\s+perawatan|rencana\s+teknis)\b",
            text[:1500],
        )
    ):
        return (
            "personel",
            "Evaluasi Dosis / Zero Check",
            "Formulir pendaftaran pemantauan dosis personal (TLD/OSL) terdeteksi",
        )
    # STR (Konsil Kesehatan Indonesia / KTKI) — handles new KKI PDFs where title may be graphic.
    if (
        re.search(r"(?i)\bkonsil\s+(?:tenaga\s+)?kesehatan\s+indonesia\b", text[:1500])
        and re.search(
            r"(?i)\b(?:surat\s+tanda\s+registrasi|nomor\s+registrasi|berlaku\s+seumur\s+hidup|registration\s+certificate)\b",
            text,
        )
    ):
        return (
            "personel",
            "STR (Surat Tanda Registrasi)",
            "Struktur Surat Tanda Registrasi (KKI/KTKI) terdeteksi",
        )
    if (
        re.search(
            r"(?im)^\s*(?:SERTIFIKAT(?:\s+PELATIHAN)?|TRAINING\s+CERTIFICATE|CERTIFICATE)\b",
            text[:1200],
        )
        and re.search(
            r"telah\s+(?:mengikuti|menyelesaikan)|has\s+participated|pelatihan\s+petugas\s+proteksi\s+radiasi|ktun\s+penunjukk?an\s+lpk|dengan\s+kualifikasi",
            text,
            re.I,
        )
        and re.search(r"radiasi|radiation|\bPPR\b|\boperator\b", text, re.I)
    ):
        if re.search(r"(?im)^\s*(?:SURAT\s+)?IZIN\s+BEKERJA\s+PETUGAS", text):
            return (
                None,
                None,
                "Sertifikat dan izin bekerja ditemukan bersama. Perlu Pilih Kategori.",
            )
        is_training = bool(
            re.search(
                r"(?i)pelatihan\s+(?:petugas\s+proteksi\s+radiasi|ppr)|sertifikat\s+pelatihan|training\s+certificate|ktun\s+penunjukk?an\s+lpk|telah\s+menyelesaikan\s+pelatihan",
                text,
            )
        )
        if is_training and not re.search(r"(?i)ujian\s+sertifikasi\s+kompetensi|lulus\s+uji\s+kompetensi", text):
            return (
                "personel",
                "Sertifikat Pelatihan PPR",
                "Judul sertifikat dan keterangan pelatihan PPR terdeteksi",
            )
        return (
            "personel",
            "Sertifikat Kompetensi PPR",
            "Judul sertifikat dan keterangan kompetensi personel ditemukan",
        )
    if (
        re.search(r"(?im)^\s*SURAT\s+KETERANGAN\b", text[:1200])
        and re.search(
            r"(?i)\b(?:aktif\s+bekerja\s+sebagai|bekerja\s+sebagai\s+(?:radiografer|ppr|dokter|fisikawan|petugas)|keterangan\s+kerja)\b",
            text,
        )
    ):
        return (
            "personel",
            "Surat Penugasan / Keterangan Kerja",
            "Surat keterangan aktif bekerja personel terdeteksi",
        )
    if (
        re.search(r"(?im)^\s*(?:LAPORAN\s+(?:HASIL\s+)?)?.*UJI\s+PAPARAN\s+RADIASI\b", text[:1200])
        and re.search(r"(?i)\bUJI\s+(?:FUNGSI|KOMISIONING)\b", text[:1200])
    ):
        return "fungsi", None, "Laporan gabungan uji paparan dan uji fungsi/komisioning terdeteksi"
    candidates = _heading_candidates(text)
    if len(candidates) == 1:
        (cat, subtype), evidence = next(iter(candidates.items()))
        return cat, subtype, f"Judul dokumen cocok: {evidence}"
    if candidates and {cat for cat, _ in candidates} <= _BUNDLE_REPORT_CATS:
        (cat, subtype), _ = next(iter(candidates.items()))
        return cat, subtype, f"Judul dokumen gabungan terdeteksi: {', '.join(candidates.values())}"
    if candidates:
        return (
            None,
            None,
            "Judul dokumen mengarah ke beberapa kategori. Perlu Pilih Kategori.",
        )
    if (
        re.search(r"(?i)\bHp\s*\(\s*(?:10|0[.,]07|3)\s*\)", text)
        and re.search(
            r"(?i)\b(?:no\.?\s*lencana|periode\s+pemakaian|tanggal\s+dosimeter|dosis\s+tara|badge\s+no\.?|wear\s+period)\b",
            text,
        )
        and re.search(r"(?i)\b(?:lencana|dosimeter|tld|osl|pemantauan\s+dosis|evaluasi\s+dosis)\b", text)
    ):
        return (
            "personel",
            "Evaluasi Dosis / Zero Check",
            "Laporan pemantauan dosis perorangan (Hp(10)/dosimeter) terdeteksi",
        )
    if (
        re.search(r"(?i)\btest(?:ing)?\s+report\b", text[:1500])
        and re.search(
            r"(?i)\b(?:radiation\s+protection\s+detection|(?:x[-\s]*[γy]\s+)?radiation\s+dose\s+rate)\b",
            text,
        )
        and not re.search(r"(?i)\b(?:uji\s+fungsi|functional\s+test|acceptance\s+test)\b", text)
    ):
        return "paparan", None, "Laporan pengujian laju dosis / proteksi radiasi terdeteksi"
    if re.search(
        r"(?:CAUTION|DANGER|WARNING)\s+(?:X[\s-]*RAY|RADIATION)|"
        r"PRODUCES\s+RADIATION(?:\s+.*?)?\s+WHEN\s+ENERGIZED|"
        r"RADIATION\s+WHEN\s+ENERGIZED",
        text,
        re.I | re.S,
    ):
        return "label", None, "Label peringatan radiasi pada unit/tabung terdeteksi"
    if (
        len(text.strip()) < 800
        and re.search(r"(?i)\bMODEL\s*[:/]\s*\S+", text)
        and re.search(r"(?i)\b(?:SERIAL(?:\s*(?:NO\.?|NUMBER))?|S/?N)\s*[:#]?\s*[A-Z0-9-]{4,}", text)
    ):
        return "label", None, "Label spesifikasi/nomor seri unit atau tabung terdeteksi"
    if (
        len(text.strip()) < 1200
        and re.search(
            r"(?i)\b(?:x[\s\-/]*rays?|raios[\s\-]*x|tube\s+voltage|voltagem\s+do\s+tubo|total\s+filtration|filtra[cç][aã]o\s+total)\b",
            text,
        )
        and re.search(r"(?i)\bMODEL\s*[:/\]]?\s*[A-Z0-9][A-Z0-9\-]{2,}", text)
        and re.search(
            r"(?i)\b(?:SERIAL(?:\s*(?:NO\.?|NUMBER))?|S/?N)\b\s*[:#/\]]?\s*[A-Z0-9-]{4,}",
            text,
        )
    ):
        return "label", None, "Label spesifikasi/nomor seri unit atau tabung X-ray terdeteksi"
    return None, None, None


_BUNDLE_REPORT_CATS = {"fungsi", "paparan", "kebocoran"}


def detect_extra_categories(
    text: str,
    primary_category: Optional[str],
    primary_subtype: Optional[str] = None,
) -> list[dict[str, Optional[str]]]:
    """Detect co-occurring supporting categories bundled in the same document header."""
    if not text or not primary_category or primary_category not in _BUNDLE_REPORT_CATS:
        return []
    normalized = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    header = normalized.split("\f")[0][:1200]
    if re.search(
        r"daftar\s+unit\s+kompetensi|mata\s+ajar|subjects\s+of\s+the\s+training", header, re.I
    ):
        return []
    co_patterns = (
        (
            "fungsi",
            r"(?i)\b(?:uji\s+(?:fungsi|komisioning)|functional\s+test|acceptance\s+test|commissioning\s+test)\b",
        ),
        (
            "paparan",
            r"(?i)(?:(?:\b|(?:hasil|lembar|laporan)\s*)(?:uji|pengukuran)\s*paparan(?:\s*radiasi)?\b|\b(?:radiation\s+survey|dose\s+rate\s+(?:test|report))\b)",
        ),
        (
            "kebocoran",
            r"(?i)(?:(?:\b|(?:hasil|lembar|laporan)\s*)(?:uji|pengukuran|dan)\s*kebocoran\s*(?:wadah\s*)?tabung\b|\btube\s+leakage(?:\s+test)?\b)",
        ),
    )
    extras: list[dict[str, Optional[str]]] = []
    seen = {primary_category}
    for cat, pattern in co_patterns:
        if cat in seen:
            continue
        if re.search(pattern, header):
            seen.add(cat)
            extras.append({"category": cat, "subtype": None})
    return extras


def _is_photo_album_pdf(filename: str, file_bytes: bytes, ocr_text: str) -> bool:
    """Detect multi-photo PDFs (unit/label photos) that lack native text and OCR prose."""
    if Path(filename).suffix.lower() != ".pdf":
        return False
    if re.search(
        r"denah|lokasi|peta|layout|gedung|sertifikat|surat|formulir|laporan|uji|program|sistem|dosis",
        filename,
        re.I,
    ):
        return False
    if len(re.sub(r"\s+", "", ocr_text or "")) >= 120:
        return False
    import pymupdf

    with pymupdf.open(stream=file_bytes, filetype="pdf") as doc:
        native_chars = 0
        photo_pages = 0
        large_images = 0
        for page in doc[:6]:
            native_chars += len(re.sub(r"\s+", "", page.get_text("text") or ""))
            area = max(page.rect.width * page.rect.height, 1)
            page_large = sum(
                1
                for info in page.get_image_info()
                if pymupdf.Rect(info["bbox"]).get_area() / area >= 0.15
            )
            if page_large:
                photo_pages += 1
                large_images += page_large
        return native_chars < 30 and (photo_pages >= 2 or large_images >= 2)


def detect_content_categories(
    text: str,
) -> Tuple[Optional[str], Optional[str], Optional[str], list[dict[str, Optional[str]]]]:
    """Detect primary and any additional bundled categories across multi-page documents."""
    cat2, sub2, reason2 = classify_by_content(text)
    if cat2:
        extras = detect_extra_categories(text, cat2, sub2)
        if cat2 in _BUNDLE_REPORT_CATS:
            normalized = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
            seen_cats = {cat2, *(e["category"] for e in extras if e.get("category"))}
            for idx, page in enumerate(normalized.split("\f")):
                if idx > 0:
                    p_cat, _, _ = classify_by_content(page)
                    if p_cat in _BUNDLE_REPORT_CATS and p_cat not in seen_cats:
                        seen_cats.add(p_cat)
                        extras.append({"category": p_cat, "subtype": None})
                    # Strip numbered checklist items (e.g. '19 Uji fungsi') so inspection tables
                    # on continuation pages never trigger false extra report categories.
                    header_lines = [
                        ln
                        for ln in page[:400].splitlines()
                        if not re.match(r"^\s*\d{1,3}[.)]?\s+(?!\b(?:laporan|hasil|lembar|formulir|berita|pengukuran|uji\s+paparan|uji\s+kebocoran)\b)", ln, re.I)
                    ]
                    header_clean = "\n".join(header_lines)
                    for extra_item in detect_extra_categories(header_clean, cat2, sub2):
                        e_cat = extra_item.get("category")
                        if e_cat in _BUNDLE_REPORT_CATS and e_cat not in seen_cats:
                            seen_cats.add(e_cat)
                            extras.append({"category": e_cat, "subtype": None})
                p_cands = _heading_candidates(page)
                if p_cands and {c for c, _ in p_cands} <= _BUNDLE_REPORT_CATS:
                    for c, _ in p_cands:
                        if c not in seen_cats:
                            seen_cats.add(c)
                            extras.append({"category": c, "subtype": None})
        return cat2, sub2, reason2, extras

    if "\f" in text:
        normalized = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
        first = normalized.split("\f")[0]
        if re.search(r"(?im)^\s*FORMULIR\s+PERMOHONAN", first[:1000]):
            return None, None, reason2, []
        page_hits: list[tuple[str, str]] = []
        seen_pairs: set[tuple[str, str]] = set()
        has_conflict = False
        for page in normalized.split("\f"):
            p_cat, p_sub, p_reason = classify_by_content(page)
            if not p_cat:
                if p_reason:
                    has_conflict = True
                continue
            if p_cat != "personel" or not p_sub:
                has_conflict = True
                continue
            pair = (p_cat, p_sub)
            if pair not in seen_pairs:
                seen_pairs.add(pair)
                page_hits.append(pair)
        if not has_conflict and len(page_hits) >= 2:
            first_cat, first_sub = page_hits[0]
            extras = [{"category": c, "subtype": s} for c, s in page_hits[1:]]
            return (
                first_cat,
                first_sub,
                "Beberapa jenis dokumen personel terdeteksi dalam satu file (multi-kategori)",
                extras,
            )

    return None, None, reason2, []


_AUDIT_SUBTYPE_CANONICAL = {
    "Sertifikat Kompetensi": "Sertifikat Kompetensi PPR",
    "Evaluasi Dosis": "Evaluasi Dosis / Zero Check",
    "Surat Perintah": "Surat Penugasan / Keterangan Kerja",
    "Surat Keterangan Kerja": "Surat Penugasan / Keterangan Kerja",
    "Surat Penunjukan Tugas": "Surat Penugasan / Keterangan Kerja",
}

_AUDIT_CATEGORY_LABELS = {
    "fungsi": "Uji Fungsi / Acceptance Test",
    "paparan": "Uji Paparan Radiasi",
    "kebocoran": "Uji Kebocoran Tabung",
}

_AUDIT_REPORT_CATS = {"fungsi", "paparan", "kebocoran"}


def _canonical_pair(cat: Optional[str], sub: Optional[str]) -> tuple[str, Optional[str]]:
    c = str(cat or "").strip()
    if c == "personel":
        raw_sub = str(sub or "").strip()
        return c, _AUDIT_SUBTYPE_CANONICAL.get(raw_sub, raw_sub or None)
    return c, None


def audit_unselected_bundle_warnings(
    doc: dict[str, Any],
    page_texts: list[tuple[int, str]],
) -> list[str]:
    """Warn if already-read pages indicate another category/subtype not selected by user."""
    primary_cat = doc.get("category")
    if (
        doc.get("_virtual_extra")
        or not page_texts
        or primary_cat not in (_AUDIT_REPORT_CATS | {"personel", "spesifikasi"})
    ):
        return []

    selected: set[tuple[str, Optional[str]]] = {_canonical_pair(primary_cat, doc.get("subtype"))}
    for extra in doc.get("extra_categories") or []:
        if isinstance(extra, dict) and extra.get("category"):
            selected.add(_canonical_pair(extra.get("category"), extra.get("subtype")))

    warnings_out: list[str] = []
    seen_warned: set[tuple[str, Optional[str]]] = set()
    filename = Path(str(doc.get("filename") or "dokumen")).name

    def _record_candidate(cat: str, sub: Optional[str], pg: int) -> None:
        pair = _canonical_pair(cat, sub)
        if pair in selected or pair in seen_warned:
            return
        if primary_cat == "personel":
            if pair[0] != "personel" or not pair[1]:
                return
            label = f"Dokumen Personel ({pair[1]})"
        else:
            if pair[0] not in _AUDIT_REPORT_CATS:
                return
            label = _AUDIT_CATEGORY_LABELS.get(pair[0], pair[0])
        seen_warned.add(pair)
        warnings_out.append(
            f'Berkas "{filename}" terindikasi juga memuat {label} (hal. {pg}). Tambahkan kategori tersebut di menu Upload bila ingin ikut dievaluasi.'
        )

    for idx, (pg_num, raw_text) in enumerate(page_texts):
        text = str(raw_text or "")
        if len(text.strip()) < 10:
            continue
        pg = pg_num if isinstance(pg_num, int) and pg_num > 0 else idx + 1
        p_cat, p_sub, _ = classify_by_content(text)
        if p_cat:
            _record_candidate(p_cat, p_sub, pg)
        if idx == 0 and primary_cat in _AUDIT_REPORT_CATS:
            for item in detect_extra_categories(text, primary_cat, doc.get("subtype")):
                _record_candidate(item["category"], item.get("subtype"), pg)

    return warnings_out


def classify_document(filename: str, file_bytes: Optional[bytes] = None) -> dict[str, Any]:
    """Two-layer classification for a document.

    Layer 1: Filename heuristic analysis.
    Layer 2: Bounded content inspection of six opening pages, up to three OCR pages.
    """
    clean_name = Path(filename).name

    # Filename-only calls remain available, but uploaded bytes are always inspected.
    cat1, sub1, reason1, weak1 = _classify_filename_detailed(clean_name)
    if cat1 and file_bytes is None:
        return {
            "filename": clean_name,
            "category": cat1,
            "subtype": sub1,
            "layer": 1,
            "reason": reason1,
            "confidence": 0.95,
        }

    # Layer 2
    reason2 = None
    if file_bytes:
        try:
            text = extract_document_text(clean_name, file_bytes, max_pages=6)
        except Exception:
            return {
                "filename": clean_name,
                "category": "unknown",
                "subtype": None,
                "layer": 0,
                "confidence": 0.0,
                "reason": "Isi dokumen belum dapat diperiksa (file rusak, terkunci, atau OCR gagal). Silakan pilih kategori.",
            }
        cat2, sub2, reason2, extra2 = detect_content_categories(text)
        detected_cats = (
            {cat2, *(e["category"] for e in extra2 if e.get("category"))} if cat2 else set()
        )
        name_candidates = (
            _filename_candidate_matches(clean_name) if (reason1 and not cat1) else []
        )
        name_cats = {cat for cat, _, _, _ in name_candidates}
        name_multi_aligned = bool(
            cat2
            and name_cats
            and name_cats <= _BUNDLE_REPORT_CATS
            and cat2 in name_cats
        )
        name_personnel_multi = bool(
            name_cats == {"personel"}
            and len({sub for _, sub, _, _ in name_candidates if sub}) >= 2
            and (cat2 == "personel" or not cat2)
        )
        if name_multi_aligned:
            for c in sorted(name_cats - detected_cats):
                extra2.append({"category": c, "subtype": None})
                detected_cats.add(c)
        if name_personnel_multi:
            ordered_subs: list[str] = []
            if cat2 == "personel" and sub2:
                ordered_subs.append(sub2)
            for item in extra2:
                if isinstance(item, dict) and item.get("category") == "personel" and item.get("subtype"):
                    if item["subtype"] not in ordered_subs:
                        ordered_subs.append(item["subtype"])
            for _, sub, _, _ in name_candidates:
                if sub and sub not in ordered_subs:
                    ordered_subs.append(sub)
            if ordered_subs:
                cat2 = "personel"
                sub2 = ordered_subs[0]
                extra2 = [{"category": "personel", "subtype": s} for s in ordered_subs[1:]]
                detected_cats.add("personel")
                reason2 = reason2 or "Beberapa jenis dokumen personel terdeteksi dalam satu file (multi-kategori)"
        conflict = (
            (bool(reason1 and not cat1) and not name_multi_aligned and not name_personnel_multi)
            or bool(reason2 and not cat2)
            or bool(cat1 and cat2 and cat1 != cat2 and not weak1 and cat1 not in detected_cats)
        )
        if conflict:
            return {
                "filename": clean_name,
                "category": "unknown",
                "subtype": None,
                "layer": 0,
                "confidence": 0.0,
                "reason": reason2
                if reason2 and not cat2
                else "Nama berkas dan/atau isi menunjukkan jenis dokumen berbeda. Perlu Pilih Kategori.",
            }
        if not conflict and cat2 in _BUNDLE_REPORT_CATS and cat1 in detected_cats and cat1 != cat2:
            old_primary = cat2
            cat2 = cat1
            sub2 = None
            rebuilt_extras = []
            seen_extra = {cat2}
            if old_primary not in seen_extra:
                seen_extra.add(old_primary)
                rebuilt_extras.append({"category": old_primary, "subtype": None})
            for item in extra2:
                ecat = item.get("category") if isinstance(item, dict) else None
                if ecat and ecat not in seen_extra:
                    seen_extra.add(ecat)
                    rebuilt_extras.append(item)
            extra2 = rebuilt_extras
        if cat2:
            return {
                "filename": clean_name,
                "category": cat2,
                "subtype": sub2,
                "extra_categories": extra2,
                "layer": 2,
                "reason": reason2,
                "confidence": 0.90,
            }
        if cat1:
            return {
                "filename": clean_name,
                "category": cat1,
                "subtype": sub1,
                "layer": 1,
                "confidence": 0.65,
                "reason": f"{reason1}. Judul pada isi belum terkonfirmasi; periksa kategori.",
            }
        if not reason1 and not reason2 and _is_photo_album_pdf(clean_name, file_bytes, text):
            return {
                "filename": clean_name,
                "category": "label",
                "subtype": None,
                "layer": 2,
                "confidence": 0.80,
                "reason": "PDF berisi rangkaian foto fisik unit/label tanpa teks dokumen.",
            }

    # Unknown
    return {
        "filename": clean_name,
        "category": "unknown",
        "subtype": None,
        "layer": 0,
        "reason": reason1
        or reason2
        or "Dokumen belum teridentifikasi otomatis, silakan tentukan kategori",
        "confidence": 0.0,
    }
