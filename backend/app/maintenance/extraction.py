"""Extract BAB IV Uji Kesesuaian (Constancy Test) clause from Program Perawatan pages."""

import re
from ..protection.evidence import compact, toc

_HEADING_RE = re.compile(
    r"(?im)^[ \t]*(?:(?:\d+(?:[.,]\d+)*[.,]?\s+)|(?:[A-Z][.)]\s+))?"
    r"Uji\s+Kesesu[a-z]{2,5}n(?:\s*\(\s*Constancy\s+Test\s*\))?\b[^\n]{0,40}$"
)
_NUMBERED_PREFIX_ONLY_RE = re.compile(r"^\s*(\d+(?:[.,]\d+)+)[.,]?\s*$")
_NUMBERED_HEADING_RE = re.compile(r"^\s*(\d+(?:[.,]\d+)+)[.,]?(?:\s+|$)")
_BAB_HEADING_RE = re.compile(r"(?i)^\s*BAB\s+(?:[IVXLCDM]+|\d+)\b")
_RUNNING_NOISE_RE = re.compile(
    r"(?i)^(?:"
    r"PROGRAM\s+PERAWATAN(?:\s+PESAWAT|\s*$)|"
    r"PESAWAT\s+SINAR[\s-]*X\b|"
    r"DAN\s+INTERVENSIONAL\s*$|"
    r"(?:Email|Telepon|Telp\.?|HP\.?|Website)\s*[:.]|"
    r"No\.?\s*Dok(?:umen)?\s*[:.]|"
    r"(?:Nomor|Tanggal|Revisi)\s*$|"
    r"(?:Nomor|Tanggal|Revisi)\s*[:.]|"
    r"Halaman\s*:?\s*\d+\s*(?:dari|/)\s*\d+|"
    r"Halaman\s*$|"
    r"\d{1,3}\s*$|(?:Detail\s*)+$"
    r")"
)
_SECTION_LABEL_RE = re.compile(
    r"^(Tujuan|Pelaksana|Frekuensi|Parameter\s+yang\s+diuji(?:\s+meliputi)?|"
    r"Hasil\s+dan\s+Evaluasi|Prosedur|Dokumentasi)\s*[:：]?(.*)$",
    re.I,
)
_BULLET_RE = re.compile(r"^(?:[▪•●○◦■□\-–*]\s*|\d+\.\s+)(.*)$")


def _parse_section_tuple(text: str) -> tuple[int, ...] | None:
    m = _NUMBERED_HEADING_RE.match(text or "")
    if not m:
        return None
    return tuple(int(part) for part in re.split(r"[.,]", m.group(1)))


def _is_stop_heading(line: str, open_prefix: tuple[int, ...] | None) -> bool:
    if not line:
        return False
    if _BAB_HEADING_RE.match(line):
        return True
    cand = _parse_section_tuple(line)
    if cand is None:
        return False
    if open_prefix is None:
        return True
    if cand == open_prefix:
        return False
    # Allow child sub-numbering (e.g. 4.4.3.1 inside 4.4.3), stop on sibling or parent sections.
    if len(cand) > len(open_prefix) and cand[: len(open_prefix)] == open_prefix:
        return False
    return True


def _strip_top_kop_block(lines: list[str]) -> list[str]:
    """Strip a repeating top-of-page table kop block (Nomor/Tanggal/Revisi/Halaman) on continuation pages."""
    head = [l for l in lines[:10] if l]
    if not head:
        return lines
    has_num_or_date = any(re.search(r"\b(?:Nomor|No\.?\s*Dok|Tanggal|Date)\b", l, re.I) for l in head)
    has_rev_or_page = any(re.search(r"\b(?:Revisi|Halaman|Page)\b", l, re.I) for l in head)
    if not (has_num_or_date and has_rev_or_page):
        return lines
    cut = 0
    for idx, line in enumerate(lines[:12]):
        if re.search(
            r"\b(?:Halaman|Page|Revisi|INTERVENSIONAL|DIAGNOSTIK|PROGRAM\s+PERAWATAN|Tanggal|Nomor)\b",
            line,
            re.I,
        ):
            cut = idx + 1
    return lines[cut:] if cut else lines


def _strip_running_noise(raw: str, *, header_meta_lines: set[str]) -> list[str]:
    """Remove repeating page header/footer lines from a PDF page before joining subsections."""
    cleaned: list[str] = []
    for line in raw.splitlines():
        s = line.strip()
        if not s:
            cleaned.append("")
            continue
        norm_s = compact(s).casefold()
        if norm_s in header_meta_lines or _RUNNING_NOISE_RE.match(s):
            continue
        s = re.sub(r"(?:\s*\b(?:Detail)+)+\s*$", "", s).strip()
        if not s:
            continue
        cleaned.append(s)
    return _strip_top_kop_block(cleaned)


def _collect_header_meta(pages: list[dict]) -> set[str]:
    """Identify short header/footer values (institution, address, doc no) repeated across pages."""
    counts: dict[str, int] = {}
    for page in pages[:12]:
        raw_lines = [compact(l) for l in (page.get("text") or "").splitlines() if compact(l)]
        edge_lines = raw_lines[:14] + raw_lines[-4:]
        for line in dict.fromkeys(edge_lines):
            key = line.casefold()
            if len(key) <= 110:
                counts[key] = counts.get(key, 0) + 1
    threshold = max(2, min(4, len(pages) // 3 or 2))
    return {k for k, v in counts.items() if v >= threshold}


def _find_clause_start(lines: list[str]) -> int | None:
    """Return index of the Uji Kesesuaian subsection heading within cleaned page lines."""
    for idx, line in enumerate(lines):
        if not line:
            continue
        if _HEADING_RE.match(line):
            window = "\n".join(lines[idx : idx + 14])
            if re.search(
                r"\b(?:Tujuan|Pelaksana|Frekuensi|Parameter|Constancy\s+Test)\b",
                window,
                re.I,
            ):
                if (
                    re.match(r"(?i)^Uji\s+Kesesu[a-z]{2,5}n", line)
                    and idx > 0
                    and _NUMBERED_PREFIX_ONLY_RE.match(lines[idx - 1])
                ):
                    return idx - 1
                return idx
    return None


def _format_clause_lines(raw_lines: list[str]) -> str:
    """Format wrapped PDF lines into clean labeled blocks and bullets without losing content."""
    merged: list[str] = []
    i = 0
    while i < len(raw_lines):
        line = compact(raw_lines[i])
        if not line:
            i += 1
            continue
        if line in ("▪", "•", "-", "–", "*") or re.fullmatch(r"\d+\.", line):
            j = i + 1
            while j < len(raw_lines) and not compact(raw_lines[j]):
                j += 1
            if j < len(raw_lines):
                merged.append(f"{line} {compact(raw_lines[j])}")
                i = j + 1
                continue
        merged.append(line)
        i += 1

    out: list[str] = []
    pending_heading: list[str] = []
    for line in merged:
        if not out and (_NUMBERED_PREFIX_ONLY_RE.match(line) or pending_heading):
            pending_heading.append(line)
            joined = compact(" ".join(pending_heading))
            if re.search(r"Uji\s+Kesesu[a-z]{2,5}n", joined, re.I):
                out.append(joined)
                pending_heading.clear()
            continue

        sec = _SECTION_LABEL_RE.match(line)
        if sec:
            label = sec.group(1).strip()
            label = label[0].upper() + label[1:]
            rest = sec.group(2).strip(" :：")
            out.append(f"{label}: {rest}" if rest else f"{label}:")
            continue

        bul = _BULLET_RE.match(line) if out else None
        if bul:
            prefix = "•" if line[0] in "▪•●○◦■□-–*" else line.split()[0]
            body = bul.group(1).strip()
            out.append(f"{prefix} {body}".strip())
            continue

        if out:
            prev = out[-1]
            if prev.endswith(":"):
                out.append(line)
            else:
                out[-1] = f"{prev} {line}"
        else:
            out.append(line)

    if pending_heading:
        out.insert(0, compact(" ".join(pending_heading)))
    return "\n".join(out).strip()


def constancy_clause_evidence(pages: list[dict]) -> list[dict]:
    """Locate and cleanly extract the Uji Kesesuaian (Constancy Test) subsection."""
    header_meta = _collect_header_meta(pages)
    cleaned_pages = [
        (
            p,
            _strip_running_noise(p.get("text") or "", header_meta_lines=header_meta),
        )
        for p in pages
    ]

    for pos, (page, lines) in enumerate(cleaned_pages):
        if toc(page.get("text") or ""):
            continue
        start_idx = _find_clause_start(lines)
        if start_idx is None:
            continue

        open_prefix = _parse_section_tuple(lines[start_idx])
        collected: list[str] = []
        used_pages: list[int] = [page["page"]]
        has_visual = bool(page.get("has_visual"))
        stopped = False

        for p_offset in range(pos, min(pos + 3, len(cleaned_pages))):
            cur_page, cur_lines = cleaned_pages[p_offset]
            if p_offset > pos and toc(cur_page.get("text") or ""):
                break
            iter_lines = cur_lines if p_offset > pos else cur_lines[start_idx:]
            page_added = False

            for line_idx, line in enumerate(iter_lines):
                if p_offset == pos and line_idx <= 1:
                    if line:
                        collected.append(line)
                        page_added = True
                    continue
                if _is_stop_heading(line, open_prefix):
                    stopped = True
                    break
                if line:
                    collected.append(line)
                    page_added = True
                if sum(len(x) for x in collected) >= 2400:
                    stopped = True
                    break

            if p_offset > pos and page_added:
                used_pages.append(cur_page["page"])
                has_visual = has_visual or bool(cur_page.get("has_visual"))
            if stopped:
                break

        formatted = _format_clause_lines(collected)
        if formatted:
            return [
                {
                    "page": used_pages[0],
                    "pages": used_pages,
                    "quote": formatted,
                    "has_visual": has_visual,
                }
            ]

    # Fallback 1: prose/table mention of Uji Kesesuaian (Constancy Test).
    for page, lines in cleaned_pages:
        if toc(page.get("text") or ""):
            continue
        joined = compact(" ".join(lines))
        match = re.search(
            r"uji\s+kesesuaian\s*\(\s*constancy\s+test\s*\)",
            joined,
            re.I,
        )
        if match:
            snippet = joined[max(0, match.start() - 80) : match.end() + 700].strip()
            return [
                {
                    "page": page["page"],
                    "pages": [page["page"]],
                    "quote": snippet,
                    "has_visual": bool(page.get("has_visual")),
                }
            ]

    # Fallback 2: Uji Kesesuaian mention paired with maintenance clause context (no Constancy Test tag).
    for page, lines in cleaned_pages:
        if toc(page.get("text") or ""):
            continue
        joined = compact(" ".join(lines))
        for match in re.finditer(r"\buji\s+kesesuaian\b", joined, re.I):
            window = joined[max(0, match.start() - 120) : match.end() + 320]
            if re.search(
                r"\b(?:tujuan|pelaksana|frekuensi|berkala|parameter|bapeten|tahun|bulan)\b",
                window,
                re.I,
            ):
                snippet = joined[max(0, match.start() - 80) : match.end() + 700].strip()
                return [
                    {
                        "page": page["page"],
                        "pages": [page["page"]],
                        "quote": snippet,
                        "has_visual": bool(page.get("has_visual")),
                    }
                ]
    return []
