"""Select explicit dose-constraint statements, prioritising current operation."""

import re
from .evidence import compact, toc

_DOSE_UNIT_RE = re.compile(r"\d[\d.,]*\s*(?:mSv|µSv|μSv|uSv|Sv)\b", re.I)
_DOSE_CUE_RE = re.compile(r"pembatas(?:an)?\s+dosis|kendala\s+dosis|dose\s+constraint", re.I)
_NBD_TERM_RE = re.compile(
    r"nilai\s+batas\s+dosis|\bNBD\b|(?<!pem)batas(?:an)?\s+dosis\s+(?:umum|tahunan|pekerja|masyarakat|nasional)",
    re.I,
)
_FRACTION_NBD_RE = re.compile(
    r"(?:\b\d+\s*/\s*\d+|\b\d+(?:[.,]\d+)?\s*%|\bsetengah\b|\bseper\w+)\s*(?:\([^()]{1,40}\)\s*)?(?:dari\s+)?(?:nilai\s+batas\s+dosis|\bNBD\b)",
    re.I,
)
_ABBREV_PREFIX_RE = re.compile(
    r"(?:^|\s|\()(?:PT|CV|No|Dr|Ir|St|Jl|dkk|dsb|dll|tsb)\.$",
    re.I,
)
_LIST_PREFIX_RE = re.compile(r"(?:^|\s|\()(?:\d{1,2}|[A-Za-z])\.$")


def _sentence_ends(text: str) -> list[int]:
    ends = []
    for match in re.finditer(r"[.!?](?=\s|$|[A-Z][a-z]{3,})", text):
        if match.group(0) == ".":
            prefix = text[max(0, match.start() - 15) : match.start() + 1]
            if _ABBREV_PREFIX_RE.search(prefix) or _LIST_PREFIX_RE.search(prefix):
                continue
        ends.append(match.end())
    return ends


def _next_page_dose_continuation(pages, idx: int) -> dict | None:
    """Capture a continuing dose-constraint paragraph on the immediately following page (e.g. after a table)."""
    if idx + 1 >= len(pages):
        return None
    cur_page = pages[idx]
    next_page = pages[idx + 1]
    if next_page["page"] != cur_page["page"] + 1 or toc(next_page["text"]):
        return None
    raw_lines = next_page["text"].splitlines()
    # Skip repeating header block if present (e.g. down through "Halaman X dari Y" or header lines)
    start_idx = 0
    for li, line in enumerate(raw_lines[:15]):
        s = line.strip()
        if re.match(r"^(?:Halaman|Hal\.?|Page)\s+\d+", s, re.I) or re.match(r"^Revisi\s*:", s, re.I):
            start_idx = li + 1
    body_lines = []
    for line in raw_lines[start_idx:]:
        stripped = line.strip()
        if not body_lines:
            if not stripped:
                continue
            if re.search(
                r"^(?:No(?:mor)?\.?\s*(?:Dok)?|Tanggal|Revisi|Halaman|Hal\.?|Page|"
                r"PROGRAM\s+PROTEKSI|KESELAMATAN\s+RADIASI|RADIOLOGI|Jl\.|Jalan|Telp|Email|website)\b",
                stripped,
                re.I,
            ) or (stripped.isupper() and len(stripped) < 60):
                continue
        if re.match(r"^(?:BAB\s+[IVXLCDM\d]+\b|[IVXLCDM]+\.\d+|\d+\.\d+)\s+[A-Za-z]", stripped, re.I):
            break
        body_lines.append(stripped)
    cont_text = compact(" ".join(body_lines))
    if not cont_text:
        return None
    if not re.match(
        r"^(?:Untuk\s+(?:anggota\s+)?masyarakat|Sedangkan\s+pembatas|Pembatas(?:an)?\s+dosis|Dengan\s+ketentuan)",
        cont_text,
        re.I,
    ):
        return None
    stop_m = re.search(r"\b(?:BAB\s+(?:[IVXLCDM]+|\d+)|[IVXLCDM]+\.\d+|\d+\.\d+)\s+[A-Z]", cont_text)
    if stop_m:
        cont_text = cont_text[: stop_m.start()].strip()
    if _DOSE_UNIT_RE.search(cont_text) and len(cont_text) <= 900:
        return {"page": next_page["page"], "quote": cont_text}
    return None


_LIST_CONT_RE = re.compile(r"^\s*(?:dan\s+)?(?:\d{1,2}|[a-z])\.\s+[A-Z]")


def _extend_list_items(text: str, start: int, end: int, ends: list[int]) -> int:
    """Include consecutive numbered/lettered dose list items (e.g. '1. ... 2. ...') in the same quote."""
    cur = end
    while cur < len(text):
        tail = text[cur:]
        if not _LIST_CONT_RE.match(tail):
            break
        nxt = next((e for e in ends if e > cur), len(text))
        item_text = text[cur:nxt]
        if not _DOSE_UNIT_RE.search(item_text) or nxt - start > 1500:
            break
        cur = nxt
    return cur


def _has_constraint_dose(quote: str) -> bool:
    for unit_match in _DOSE_UNIT_RE.finditer(quote):
        before = quote[max(0, unit_match.start() - 100) : unit_match.start()]
        nbd_pos = max((m.start() for m in _NBD_TERM_RE.finditer(before)), default=-1)
        if nbd_pos < 0:
            return True
        cue_pos = max((m.start() for m in _DOSE_CUE_RE.finditer(before)), default=-1)
        if cue_pos > nbd_pos or _FRACTION_NBD_RE.search(before):
            return True
    return False


def dose_statements(pages):
    candidates = []
    for idx, page in enumerate(pages):
        if toc(page["text"]):
            continue
        text = compact(
            page["text"] if page.get("method") == "ocr" else page.get("native_text") or page["text"]
        )
        ends = _sentence_ends(text)
        seen = set()
        for hit in _DOSE_CUE_RE.finditer(text):
            start = max((end for end in ends if end <= hit.start()), default=0)
            end = next((end for end in ends if end >= hit.end()), len(text))
            end = _extend_list_items(text, start, end, ends)
            quote = text[start:end].strip()
            if not _DOSE_UNIT_RE.search(quote) and end < len(text):
                tail = text[end : min(len(text), end + 380)]
                stop = len(tail)
                for stopper in (
                    re.search(
                        r"(?:^|[.!?]\s+)(?:nilai\s+batas\s+dosis|\bNBD\b)|\bnilai\s+batas\s+dosis\s+(?:pekerja|masyarakat|tahunan|umum|adalah|sebesar)\b|\bBAB\s+(?:[IVXLCDM]+|\d+)\b",
                        tail,
                        re.I,
                    ),
                    re.search(r"\b\d+\.\d+(?:\.\d+)?\s+(?!(?:mSv|µSv|μSv|uSv|Sv)\b)[A-Z][A-Za-z]{2,}", tail),
                ):
                    if stopper:
                        stop = min(stop, stopper.start())
                tail = tail[:stop]
                unit_matches = list(_DOSE_UNIT_RE.finditer(tail))
                if unit_matches:
                    last_unit_end = end + unit_matches[-1].end()
                    final_end = next(
                        (e for e in ends if e >= last_unit_end and e <= end + stop),
                        min(len(text), end + stop),
                    )
                    quote = text[start:final_end].strip()
            # Append direct next-page continuation when a dose table/statement ends at page bottom.
            cont = None
            if len(text) - (text.find(quote) + len(quote) if quote in text else end) < 80:
                cont = _next_page_dose_continuation(pages, idx)
                if cont and cont["quote"] not in quote and len(quote) + len(cont["quote"]) <= 1500:
                    quote = f"{quote} {cont['quote']}".strip()
            if (
                quote in seen
                or len(quote) > 1500
                or not _DOSE_UNIT_RE.search(quote)
                or not _has_constraint_dose(quote)
            ):
                continue
            seen.add(quote)
            score = sum(
                weight
                for pattern, weight in (
                    (r"saat\s+ini|saat\s+sekarang|saat\s+beroperasi", 40),
                    (r"operasional|operasi", 10),
                    (r"digunakan|ditetapkan|menetapkan|sebesar|menggunakan|tidak\s+melebihi|maksimal", 5),
                    (r"pekerja\s+radiasi|anggota\s+masyarakat", 3),
                    (r"nilai\s+pembatas\s+dosis", 5),
                    (r"tahap", 3),
                )
                if re.search(pattern, quote, re.I)
            )
            record = {"page": page["page"], "quote": quote}
            if cont:
                record["continuation"] = cont
            candidates.append((score, record))
    return [record for _, record in sorted(candidates, key=lambda item: -item[0])]
