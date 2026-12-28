"""Read identities and explanatory culture passages with page-level evidence."""

import re
from ..protection.extraction import native_identity, grounded
from ..protection.evidence import compact, toc
from ..protection import llm
from ..protection.identity import ADDRESS, INSTITUTION, office_address, ranked_identity_pages
from ..protection.context import adjacent_window

_MGMT_PROSE_LOC_RE = re.compile(
    r"\b(?:berlokasi|beralamat|terletak|bertempat)\s+di\s+"
    r"(?=(?:jl|jln|jalan|kawasan|komplek[s]?|komp|desa|kelurahan|kel|gedung|ruko)\b)"
    r"((?:[^.\n]|(?<=\b(?:Jl|No|PT|CV|Gd|Gg|Lt))\.|(?<=\b(?:Jln|Kec|Kab|Kel|Gdg|Kav))\.|(?<=\bKomp)\.|\.(?=[a-z0-9]))+)",
    re.I,
)

_INST_STOP_WORDS = (
    r"tanggal|date|versi|status|pemilik|owner|sebagai|yang|dalam|untuk|berlokasi|beralamat|"
    r"berkomitmen|berupaya|melaksanakan|menetapkan|wajib|melakukan|termasuk|merupakan|adalah|"
    r"dengan|dan|atau"
)
_MGMT_PROSE_INST_RE = re.compile(
    r"(?i:dokumen\s+resmi|pemegang\s+izin(?:\s*\(pi\))?(?:\s+dari)?|pemohon\s+izin|milik|"
    r"tanggung\s+jawab\s+[^.\n]{0,40}\b(?:pada|oleh)|direktur(?:/pimpinan)?|pimpinan|manajer|manager)\s+"
    r"((?i:" + INSTITUTION + r")\.?\s+(?!(?i:" + _INST_STOP_WORDS + r")\b)[A-Z][A-Za-z0-9&'-]*"
    r"(?:\s+(?!(?i:" + _INST_STOP_WORDS + r")\b)[A-Z][A-Za-z0-9&'-]*){0,5})"
)


def _management_prose_institutions(pages):
    """Extract institution names from approval tables or applicant prose when unlabeled."""
    found = []
    for page in pages:
        if toc(page["text"]):
            continue
        source = (
            page["text"]
            if page.get("method") == "ocr"
            else (page.get("native_text") or page["text"])
        )
        clean = compact(source)
        if not clean:
            continue
        for match in _MGMT_PROSE_INST_RE.finditer(clean):
            inst = compact(match.group(1)).strip(" ,.;:")
            if len(inst) < 5 or len(inst) > 150:
                continue
            if re.search(r"\b(?:bapeten|pengawas\s+tenaga\s+nuklir)\b", inst, re.I):
                continue
            found.append(
                {
                    "institution": inst,
                    "page": page["page"],
                    "quote": match.group(0),
                    "method": page.get("method", "text"),
                }
            )
    return found


def _management_prose_addresses(pages):
    found = []
    for page in pages:
        if toc(page["text"]):
            continue
        source = (
            page["text"]
            if page.get("method") == "ocr"
            else (page.get("native_text") or page["text"])
        )
        for line in source.splitlines():
            clean = compact(line)
            if not clean:
                continue
            for match in _MGMT_PROSE_LOC_RE.finditer(clean):
                addr = compact(match.group(1)).strip(" ,.;:")
                parts = {re.sub(r"[^a-z]", "", m.lower()) for m in re.findall(ADDRESS, addr, re.I)}
                if len(addr) < 12 or len(addr) > 220 or len(parts) < 2:
                    continue
                if office_address(addr, source):
                    continue
                found.append(
                    {
                        "project_address": addr,
                        "page": page["page"],
                        "quote": clean,
                        "method": page.get("method", "text"),
                    }
                )
    return found


def identities(pages):
    records = []
    warnings = []
    for page in pages:
        if not toc(page["text"]):
            records.extend(native_identity([page]))
    if not any(r.get("institution") for r in records):
        records.extend(_management_prose_institutions(pages))
    if not any(r.get("project_address") for r in records):
        records.extend(_management_prose_addresses(pages))
    missing = [
        key for key in ("institution", "project_address") if not any(r.get(key) for r in records)
    ]
    if not missing:
        return records, warnings
    # Rank pages with structured identity/address cues ahead of generic mentions.
    candidates = ranked_identity_pages(pages, missing, toc_fn=toc)
    # One front-matter window when no cue exists, instead of scanning body prose.
    if not candidates:
        candidates = [p for p in pages if not toc(p["text"]) and p["text"].strip()][:1]
    covered = set()
    calls = 0
    for page in candidates:
        if page["page"] in covered:
            continue
        if calls >= 2:
            break
        if len(page["text"]) > 12000:
            warnings.append(
                f"Halaman {page['page']}: teks terlalu panjang untuk ekstraksi identitas tambahan."
            )
            continue
        try:
            window = adjacent_window(page, pages, max_chars=4500)
            calls += 1
            proposed = llm.extract("identity", window, only_fields=missing)
            covered.update(p["page"] for p in window)
            accepted = grounded(proposed, window, "identity")
            records.extend(accepted)
            missing = [key for key in missing if not any(r.get(key) for r in records)]
            if len(accepted) != len(proposed):
                warnings.append(f"Halaman {page['page']}: keluaran tanpa bukti sumber diabaikan.")
            if not missing:
                break
        except Exception as exc:
            warnings.append(
                f"Pembacaan identitas tambahan belum selesai ({type(exc).__name__}); periksa dokumen sumber."
            )
            break
    if any(p["page"] not in covered for p in candidates) and missing:
        warnings.append(
            "Pembacaan identitas dibatasi 2 kandidat terbaik; bagian lain perlu ditinjau."
        )
    return records, warnings


def culture_sections(pages):
    """Prefer dedicated culture sections (e.g. BAB 9 Budaya Keselamatan (Safety Culture) or subchapters)."""
    bare_heading = (
        r"Budaya[ \t]+(?:Keselamatan|Keamanan)"
        r"(?:[ \t]+(?:dan|&|dan/atau)[ \t]+(?:Budaya[ \t]+)?(?:Keselamatan|Keamanan))?"
        r"(?:[ \t]+(?:Radiasi|Sumber(?:[ \t]+Radiasi)?(?:[ \t]+Pengion)?|Kerja|Perusahaan|Fasilitas))*"
        r"(?:[ \t]*\([^()\n]{1,40}\))?"
        r"[ \t]*:?[ \t]*$"
    )
    heading = re.compile(
        rf"(?im)^[ \t]*(?:BAB\s+(?:[IVXLCDM]+|\d+)\s*[-–:.]?[ \t\r]*\n+[ \t]*{bare_heading}|(?:BAB\s+(?:[IVXLCDM]+|\d+)\s*[-–:.]?|[IVXLCDM]+\.\d+(?:\.\d+)*\.?|\d+(?:\.\d+)*\.?|[A-Z][.)])\s+Budaya[ \t]+(?:Keselamatan|Keamanan)(?![^\n]*\b(?:adalah|merupakan|telah|akan|wajib)\b)[^\n]{{0,100}}$|{bare_heading})"
    )
    boundary = re.compile(
        rf"(?im)^[ \t]*(?:BAB\s+(?:[IVXLCDM]+|\d+)\b|[IVXLCDM]+\.\d+(?:\.\d+)*\.?\s+|\d+(?:\.\d+)+\.?\s+|[A-Z][.)]\s+|{bare_heading})"
    )
    sections = []
    active = False
    chapter_active = False
    for page in pages:
        if toc(page["text"]):
            continue
        text = page["text"]
        active_start = 0 if active else None
        for event in boundary.finditer(text):
            is_bab = bool(re.match(r"(?i)\s*BAB\b", text[event.start() : event.end()]))
            matched_heading = bool(heading.match(text, event.start()))
            next_active = (
                matched_heading
                if is_bab
                else (True if matched_heading or chapter_active else False)
            )
            if is_bab:
                chapter_active = matched_heading
            if active and not next_active:
                chunk = text[active_start : event.start()]
                if chunk.strip():
                    sections.append({**page, "text": chunk})
                active_start = None
            elif not active and next_active:
                active_start = event.start()
            active = next_active
        if active and active_start is not None and text[active_start:].strip():
            sections.append({**page, "text": text[active_start:]})
    return sections


_CULTURE_HEADING_STOP_RE = re.compile(
    r"^(?:(?:[IVXLCDM]+\.\d+|\d+\.\d+)\.?\s+|umum\b|pengantar\b|pendahuluan\b|latar\s+belakang\b|ruang\s+lingkup\b|tujuan\b)",
    re.I,
)


def culture_heading(sections):
    """Extract the chapter/section heading lines from the first matched culture section."""
    if not sections:
        return ""
    raw_lines = [compact(ln) for ln in (sections[0].get("text") or "").splitlines() if compact(ln)]
    out = []
    for ln in raw_lines[:4]:
        if out and _CULTURE_HEADING_STOP_RE.match(ln):
            break
        if out and (
            len(ln) > 75
            or (ln.endswith(".") and not re.match(r"^(?:BAB\b|\()", ln, re.I))
            or re.search(
                r"\b(?:adalah|merupakan|telah|akan|wajib|berkomitmen|menerapkan|mengacu|bertujuan|meliputi)\b",
                ln,
                re.I,
            )
        ):
            break
        if (
            re.match(r"^(?:BAB\s+(?:[IVXLCDM]+|\d+)\b|\(|BUDAYA\b)", ln, re.I)
            or (not out and re.search(r"budaya\s+(?:keselamatan|keamanan)", ln, re.I))
            or (out and ln.isupper() and len(ln) <= 45 and not ln.endswith("."))
        ):
            out.append(ln)
        elif out:
            break
    return "\n".join(out).strip()


def culture_evidence(pages):
    pages = culture_sections(pages)
    topics = []
    for label, pattern in (("Budaya Keselamatan", r"budaya\s+keselamatan"),):
        evidence = []
        for page in pages:
            if toc(page["text"]):
                continue
            text = compact(page["text"])
            for match in re.finditer(pattern, text, re.I):
                quote = text[match.start() : match.end() + 1100]
                # A title or a passing mention alone is not an explanation.
                explanation = re.search(
                    r"\b(?:merupakan|adalah|diterapkan|dilaksanakan|menerapkan|meliputi|mencakup|dilakukan|dengan\s+cara|diwujudkan|mengacu|bertujuan|berkomitmen|membangun|membentuk|memastikan|pencegahan|bertanggung[\s-]*jawab|berkewajiban|komitmen)\b",
                    quote[:380],
                    re.I,
                )
                if len(quote.split()) < 35 or not explanation:
                    continue
                # Skip unrelated section jump headings inside the snippet, but allow an intro subheading
                # like '1.1. Umum' directly under a BAB I safety-culture title.
                prefix_before_exp = quote[: explanation.start()]
                if re.search(
                    r"\b(?:[IVXLCDM]+\.\d+|\d+\.\d+)\.?\s+(?!umum\b|pendahuluan\b|latar\s+belakang\b|ruang\s+lingkup\b)",
                    prefix_before_exp,
                    re.I,
                ):
                    continue
                evidence.append({"page": page["page"], "quote": quote})
                break
        topics.append({"label": label, "found": bool(evidence), "evidence": evidence})
    return topics
