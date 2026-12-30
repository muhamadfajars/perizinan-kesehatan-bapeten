"""Semantic ownership checks for personnel documents, with literal source evidence."""

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from .personnel_policy import (
    format_date_id,
    format_personnel_doc_label,
    is_same_person_dual_role,
    person_role,
    resolve_expiry_range_end,
    select_person_for_role,
)
from .protection import llm
from .protection.evidence import compact
from .protection.identity import is_initial_name_match, person_key, person_similarity
from .protection.matching import compare
from .protection.service import make_row

INSTRUCTION = """Baca dokumen personel yang diberi nomor baris L1, L2, dst.
Identifikasi HANYA PEMILIK/PENERIMA sertifikat, pemegang izin bekerja (SIB), orang yang ditunjuk/diangkat, atau pekerja radiasi yang dipantau dosisnya.
JANGAN keluarkan penandatangan, direktur/pimpinan perusahaan di bagian 'Yang bertanda tangan di bawah ini' atau tanda tangan bawah, pejabat penerbit BAPETEN ('a.n. Kepala BAPETEN', 'Direktur Perizinan', atau nama ber-NIP), kepala lab, instruktur/penguji, atau 'Director' penandatangan di bagian bawah tanggal/kota penerbitan.
Pada SIB/Sertifikat BAPETEN dua kolom, baris jabatan penandatangan sering terselip di antara 'Nama / Name' dan nama pemilik tepat di bawahnya; pemilik adalah nama tepat di bawah 'Nama / Name', bukan pejabat ber-NIP di bagian bawah. JANGAN pernah memilih nama yang diikuti 'NIP.' (atau 'N1P.') di 1-2 baris bawahnya sebagai pemilik pada SIB/SIP/Sertifikat karena itu adalah pejabat penandatangan.
Isi per record:
- person: salin nama mentah pemilik saja (tanpa jabatan atau kalimat).
- role: profesi/keahlian/klasifikasi/jabatan pemilik yang tertulis di rentang bukti (kosongkan string jika tidak ada). Jangan ambil jabatan penandatangan atau daftar materi pelatihan.
- Pada surat penugasan / SK pengangkatan, jika terdapat jabatan struktural di biodata (mis. 'Jabatan: Radiografer') dan peran penugasan eksplisit (mis. 'diangkat/ditunjuk/ditugaskan sebagai Petugas Proteksi Radiasi (PPR)'), prioritaskan peran yang ditugaskan dan sertakan kalimat penugasan tersebut dalam start_line..end_line.
- Pada dokumen izin, profesi/klasifikasi dapat ditulis sebagai satu baris tepat di bawah nomor izin tanpa label 'profesi'; ambil jika tata letaknya menghubungkannya dengan pemilik dan sertakan seluruh konteks itu dalam rentang bukti.
- expiry: salin teks mentah tanggal akhir masa berlaku sertifikat/izin milik pemilik (kosongkan string jika tidak ada, jika hanya tanggal terbit/lahir/ujian/pelatihan, jika hanya durasi seperti '5 tahun sejak ...', atau jika hanya periode pemantauan dosis TLD/zero check). Bila ada rentang tanggal berlaku, salin rentang lengkap.
- start_line dan end_line (inklusif): rentang nomor baris sumber yang HARUS menyertakan baris label konteks pemilik (mis. 'Nama / Name', 'Nama Pekerja Radiasi', 'Dengan ini menugaskan kepada', 'memberikan sertifikat kepada', 'herewith CERTIFY that', 'Dengan ini menyatakan bahwa', 'Awarded/Presented to', atau bila tanpa label, sertakan baris keterangan penerima seperti 'Telah mengikuti' / 'has participated') SAMPAI baris nama pemilik (serta baris role dan expiry bila diisi). Untuk tabel pemantauan dosis atau tabel lampiran SK penunjukan (mis. kolom 'NAMA/NIK' dan 'JABATAN'), mulailah start_line dari baris header kolom tabel sampai baris nama & jabatan masing-masing petugas; ambil jabatan setiap petugas dari barisnya sendiri, bukan dari judul SK. Nomor baris hanya penanda, bukan isi dokumen.
Jika ada beberapa pemilik berbeda pada halaman yang sama, keluarkan semua pemiliknya. Jika benar-benar tidak ada pemilik yang terbaca, kembalikan records kosong."""

VALIDITY = re.compile(r"berlaku|berakhir|valid\s*(?:until|through|to)|expir\w*|hingga|sampai", re.I)
HOLDER_ANCHOR = re.compile(
    r"(?<!atas\s)\bnama\b|\bnama\s*[/|i1l]?\s*nik\b|\bname\b|kepada|certif(?:y|ies|ied)|menyatakan|menerangkan|"
    r"menunjuk|mengangkat|menugaskan|menetapkan|pemegang|penerima|pekerja|karyawan|"
    r"\bpeserta\b|\bholder\b|\brecipient\b|"
    r"(?:awarded|presented|granted|issued)\s+to\b|conferred\s+(?:upon|to)\b",
    re.I,
)
HOLDER_PREDICATE = re.compile(
    r"\btelah\s+(?:mengikuti|menyelesaikan|menjalani|lulus|menempuh)\b|"
    r"\bhas\s+(?:participated|completed|attended|passed|successfully\s+(?:completed|passed))\b|"
    r"\bhave\s+(?:participated|completed|attended|passed)\b|"
    r"\bdinyatakan\s+(?:lulus|kompeten|berhasil)\b|"
    r"\bdeclared\s+competent\b|"
    r"\blulus\s+(?:ujian|pelatihan|sertifikasi|kompetensi)\b|"
    r"\b(?:bertugas|ditugaskan|bekerja|diangkat|ditetapkan|menjabat)\s+sebagai\b",
    re.I,
)
HOLDER_CONTEXT_BARRIER = re.compile(
    r"\bat[ae]s\s+nama\b|\bon\s+behalf\s+of\b|\byang\s+bertanda\s+tangan\b|"
    r"\bditandatangani\b|\bmengetahui\b|\bdisahkan\b|"
    r"\b(?:direktur|director|pimpinan|ketua|penguji)\b|\bnip\.?\s*\d|\ba\.?\s*n\.?\s+kepala\b|"
    r"\b(?:januari|februari|maret|april|mei|juni|juli|agustus|september|oktober|november|desember|"
    r"january|february|march|april|may|june|july|august|september|october|november|december)\s+\d{4}\b|"
    r"\b(?:dipindai\s+dengan|scanned\s+with)\b",
    re.I,
)
_GRANTING_LINE_RE = re.compile(
    r"\b(?:memberikan|diberikan)\s+(?:ijin|izin)(?:\s+praktik)?\s+kepada\b|\b(?:ijin|izin)\s+praktik\s+kepada\b",
    re.I,
)
_NON_NAME_BIODATA_RE = re.compile(
    r"\b(?:jenis\s+kelamin|laki[\s\-]*laki|perempuan|golongan\s+darah|status\s+perkawinan|"
    r"kewarganegaraan|tempat(?:/|\s*,?\s*)t(?:gl|anggal)\s+lahir|agama|belum\s+kawin|wni|wna)\b",
    re.I,
)
SIGNER_TITLE_NEAR_NAME = re.compile(
    r"\b(?:direktur|director|pimpinan|ketua|penguji|manajer|manager|"
    r"kepala\s+(?:bapeten|lab|balai|instalasi)|mengetahui|ditandatangani|nip\.?\s*\d)\b",
    re.I,
)
TABLE_HOLDER_HEADER = re.compile(
    r"\bnama\s+(?:pekerja(?:\s+radiasi)?|personel|petugas|pemakai|peserta|karyawan)\b|"
    r"\bnama\s*[/|i1l]?\s*nik\b|\bnama\b.{0,20}\bjabatan\b|"
    r"\b(?:user|worker|employee|personnel|participant|full)\s+name\b",
    re.I,
)
TABLE_SECTION_BARRIER = re.compile(
    r"\bmetode\s+uji\b|\bcatatan\b|\blimit\s+deteksi\b|\bnilai\s+batas\s+dosis\b|"
    r"\bkepala\b|\bdirektur\b|\bdirector\b|\bpimpinan\b|\bketua\b|\bpenguji\b|"
    r"\byang\s+bertanda\s+tangan\b|\bditandatangani\b|\bmengetahui\b|\bdisahkan\b|"
    r"\bat[ae]s\s+nama\b|\bon\s+behalf\s+of\b|\bnip\.?\s*\d",
    re.I,
)
PERMIT_NUMBER_LABEL = re.compile(
    r"(?:no\.?|nomor)\s*(?:s[i1l]b|s[i1l]p|izin)|working\s+permit\W+number|licen[cs]e\W+number",
    re.I,
)
NAME_LABEL = re.compile(r"(?<!atas\s)\bnama\s*(?:/\s*name)?\b|\bname\b", re.I)
NIP_LINE_RE = re.compile(r"\bN[I1l]P\.?\s*[:.]?\s*\d{6,}", re.I)
RECIPIENT_NAME_LINE_RE = re.compile(
    r"^\s*(?:nama(?:\s+(?:lengkap|pegawai|petugas|pekerja))?|name)\s*[:/]",
    re.I,
)
RECIPIENT_FOLLOWUP_RE = re.compile(
    r"\b(?:jabatan|pangkat|golongan|unit\s+kerja|tempat(?:/|\s*,?\s*)t(?:gl|anggal)\s+lahir|alamat)\b",
    re.I,
)


def _is_nip_signer_on_page(lines, person):
    """Return True when every occurrence of person on the page sits in a signature block followed by NIP."""
    target = compact(person).casefold()
    if not target or not lines:
        return False
    nonempty = [compact(line) for line in lines if compact(line)]
    hits = [idx for idx, line in enumerate(nonempty) if target in line.casefold()]
    if not hits:
        return False
    for idx in hits:
        line = nonempty[idx]
        prev_line = nonempty[idx - 1] if idx > 0 else ""
        # Recipient biodata blocks (e.g. SK Penunjukan PNS: 'Nama : ... \n NIP : ... \n Jabatan : ...')
        # start with an explicit 'Nama :' label and are followed by biodata fields.
        if RECIPIENT_NAME_LINE_RE.search(line) or (
            RECIPIENT_NAME_LINE_RE.search(prev_line)
            and not SIGNER_TITLE_NEAR_NAME.search(prev_line)
        ):
            return False
        next_two = nonempty[idx + 1 : idx + 3]
        nip_offset = next((off for off, nxt in enumerate(next_two) if NIP_LINE_RE.search(nxt)), None)
        if nip_offset is None:
            return False
        after_nip = nonempty[idx + 1 + nip_offset + 1 : idx + 1 + nip_offset + 3]
        if any(RECIPIENT_FOLLOWUP_RE.search(nxt) for nxt in after_nip):
            return False
    return True


def _recover_labelled_form_holder(pages, people):
    """Recover a unique form worker anchored right under 'Nama / Name' when 2-column OCR confused the LLM."""
    if not pages or not people:
        return None
    matches = {}
    for page in pages:
        lines = [compact(line) for line in page["text"].splitlines() if compact(line)]
        for name_idx, line in enumerate(lines):
            if not NAME_LABEL.search(line):
                continue
            window_end = min(len(lines), name_idx + 5)
            for cand_idx in range(name_idx, window_end):
                cand_line = lines[cand_idx]
                if not cand_line or NIP_LINE_RE.search(cand_line):
                    continue
                cand_key = person_key(cand_line)
                if not cand_key:
                    continue
                for person in people:
                    expected = compact(person.get("nama") or person.get("name"))
                    exp_key = person_key(expected)
                    if not exp_key or len(exp_key) < 4:
                        continue
                    if exp_key == cand_key or (
                        exp_key in cand_key and len(exp_key) / len(cand_key) >= 0.45
                    ):
                        if _is_nip_signer_on_page(lines, expected):
                            continue
                        matches.setdefault(
                            exp_key,
                            {
                                "kind": "holder",
                                "page": page["page"],
                                "person": cand_line if cand_key == exp_key else expected,
                                "value": cand_line if cand_key == exp_key else expected,
                                "quote": compact(" ".join(lines[name_idx : cand_idx + 1])),
                                "method": "layout",
                            },
                        )
    if len(matches) == 1:
        return next(iter(matches.values()))
    return None


_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]+")


def _clean_nonempty_lines(text):
    lines = []
    for raw in str(text or "").replace("\u00ad", "").splitlines():
        line = re.sub(r"\s+", " ", _ZERO_WIDTH_RE.sub(" ", raw)).strip()
        if line and re.search(r"[a-zA-Z0-9]", line):
            lines.append(line)
    return "\n".join(lines)


def _semantic_page_text(page):
    """Prefer clean native PDF text; avoid appending noisy OCR duplicates of the same page."""
    native = _clean_nonempty_lines(re.sub(r"[^\S\n]+", " ", page.get("native_text") or ""))
    ocr_lines = [compact(item.get("text")) for item in (page.get("ocr") or []) if item.get("text")]
    if len(native) < 80:
        from src.extraction.personnel_document import get_page_text

        return _clean_nonempty_lines(re.sub(r"[^\S\n]+", " ", get_page_text(page)))
    native_key = re.sub(r"[^a-z0-9]", "", native.casefold())
    native_tokens = set(re.findall(r"[a-z0-9]{3,}", native.casefold()))
    significant = 0
    matched = 0
    extra = []
    for line in ocr_lines:
        key = re.sub(r"[^a-z0-9]", "", line.casefold())
        if len(key) < 6:
            continue
        significant += 1
        tokens = set(re.findall(r"[a-z0-9]{3,}", line.casefold()))
        if key in native_key or (tokens and len(tokens & native_tokens) / len(tokens) >= 0.4):
            matched += 1
            continue
        extra.append(line)
    # Suppress scattered seal/watermark OCR typos when native text already covers the page.
    if len(native) >= 150 and (matched >= max(3, significant // 2) or len(extra) <= 5):
        return native
    return native if not extra else native + "\n" + "\n".join(extra)


def permit_role_evidence(pages, owner_name):
    """Read an unlabeled permit classification placed between permit number and holder name."""
    owner = compact(owner_name)
    for page in pages:
        lines = [compact(line) for line in page["text"].splitlines() if compact(line)]
        for name_index, line in enumerate(lines):
            if not NAME_LABEL.search(line):
                continue
            owner_index = next(
                (
                    i
                    for i in range(name_index, min(len(lines), name_index + 4))
                    if owner.casefold() in lines[i].casefold()
                ),
                None,
            )
            if owner_index is None:
                continue
            permit_index = next(
                (
                    i
                    for i in range(name_index - 1, max(-1, name_index - 15), -1)
                    if PERMIT_NUMBER_LABEL.search(lines[i])
                ),
                None,
            )
            if permit_index is None:
                continue
            between = lines[permit_index + 1 : name_index]
            candidates = [
                value
                for value in between
                if re.search(r"[A-Za-z]{3,}", value)
                and not re.fullmatch(r"[\d./\-–—\s,:;]+", value)
                and not PERMIT_NUMBER_LABEL.search(value)
                and not HOLDER_CONTEXT_BARRIER.search(value)
                and len(re.sub(r"[^A-Za-z]", "", value)) >= 4
            ]
            if not candidates:
                continue
            value = compact(" ".join(candidates))
            value = compact(
                re.sub(
                    r"\s*(?:a\.?\s*n\.?\s*(?:kepala\s*bapeten|head\s*of)|b\.?\s*p\.?\s*chairman|\bnip\.?\s*\d).*$",
                    "",
                    value,
                    flags=re.I,
                )
            )
            if not (3 <= len(value) <= 240):
                continue
            return {
                "kind": "role",
                "page": page["page"],
                "person": owner,
                "value": value,
                "quote": compact(" ".join(lines[permit_index : owner_index + 1])),
                "method": "layout",
            }
    return None


def _has_holder_evidence(raw_quote, person):
    """Verify source quote links person as document holder/recipient, not signer."""
    text = compact(raw_quote)
    if HOLDER_ANCHOR.search(text):
        return True
    target = compact(person)
    if not target:
        return False
    match = re.search(re.escape(target), text, re.I)
    if not match:
        return False
    after = text[match.end() :]
    pred = HOLDER_PREDICATE.search(after)
    if not pred:
        return False
    return not SIGNER_TITLE_NEAR_NAME.search(after[: pred.start()])


def _extend_holder_lines(lines, start, end, person):
    """Include immediate intro/predicate lines when the model clipped right around the name."""
    base = "\n".join(lines[start - 1 : end])
    target = compact(person)
    if not target:
        return base
    if target.casefold() not in compact(base).casefold():
        if 1 <= start <= len(lines) and TABLE_HOLDER_HEADER.search(compact(lines[start - 1])):
            for row_idx in range(start, min(len(lines), start + 18)):
                row_line = compact(lines[row_idx])
                if not row_line:
                    continue
                if TABLE_SECTION_BARRIER.search(row_line):
                    break
                if target.casefold() in row_line.casefold():
                    candidate = "\n".join(lines[start - 1 : row_idx + 1])
                    if len(compact(candidate)) <= 2500:
                        return candidate
                    break
        snapped = None
        for delta in (1, -1, 2, -2):
            cand_idx = (start - 1) + delta
            if 0 <= cand_idx < len(lines) and target.casefold() in compact(lines[cand_idx]).casefold():
                snapped = (cand_idx, delta)
                break
        if snapped is None:
            return base
        cand_idx, delta = snapped
        start = cand_idx + 1
        end = max(start, min(len(lines), end + delta))
        base = "\n".join(lines[start - 1 : end])
    # Step up at most 3 contiguous non-empty lines only when no explicit label/intro
    # already sits inside start..end, stopping at any signer/date/predicate barrier.
    if not HOLDER_ANCHOR.search(compact(base)):
        best_start = start
        scanned = 0
        for idx in range(start - 2, -1, -1):
            line = compact(lines[idx])
            if not line:
                continue
            scanned += 1
            if scanned > 3:
                break
            if (
                HOLDER_CONTEXT_BARRIER.search(line) and not _GRANTING_LINE_RE.search(line)
            ) or HOLDER_PREDICATE.search(line):
                break
            if HOLDER_ANCHOR.search(line):
                best_start = idx + 1
                continue
            if best_start < start:
                break
        if best_start < start:
            candidate = "\n".join(lines[best_start - 1 : end])
            if len(compact(candidate)) <= 2500:
                return candidate
        # 2-column permit/certificate OCR can interleave 1-3 right-column authority lines
        # (e.g. 'a.n. KEPALA BAPETEN' / 'Direktur Perizinan') between 'Nama / Name' and the holder.
        if not _is_nip_signer_on_page(lines, person):
            for back in range(1, 5):
                idx = start - 1 - back
                if idx < 0:
                    break
                line = compact(lines[idx])
                if not line:
                    continue
                if re.search(r"\bnama\s*/\s*name\b", line, re.I):
                    candidate = "\n".join(lines[idx:end])
                    if len(compact(candidate)) <= 2500:
                        return candidate
                    break
    if _has_holder_evidence(base, person):
        return base
    # If unlabelled above, peek up to 2 contiguous lines below for a recipient predicate.
    scanned_after = 0
    for idx in range(end, len(lines)):
        line = compact(lines[idx])
        if not line:
            continue
        scanned_after += 1
        if scanned_after > 2:
            break
        if HOLDER_CONTEXT_BARRIER.search(line):
            break
        candidate = "\n".join(lines[start - 1 : idx + 1])
        if len(compact(candidate)) <= 2500 and _has_holder_evidence(candidate, person):
            return candidate
    if not SIGNER_TITLE_NEAR_NAME.search(compact(base)) and not TABLE_SECTION_BARRIER.search(
        compact(base)
    ):
        scanned_table = 0
        for idx in range(start - 2, -1, -1):
            line = compact(lines[idx])
            if not line:
                continue
            scanned_table += 1
            if scanned_table > 60:
                break
            if TABLE_SECTION_BARRIER.search(line):
                break
            if TABLE_HOLDER_HEADER.search(line):
                candidate = "\n".join(lines[idx:end])
                if len(compact(candidate)) <= 2500:
                    return candidate
                break
    return base


def windows(pages):
    """Split on whole lines and retain absolute line numbers for source validation."""
    batch, size = [], 0
    for page in pages:
        lines = page["text"].splitlines()
        start = 0
        while start < len(lines):
            end, chars = start, 0
            while end < len(lines) and (chars + len(lines[end]) + 1 <= 6500 or end == start):
                chars += len(lines[end]) + 1
                end += 1
            chunk = "\n".join(lines[start:end])
            if batch and (
                size + len(chunk) > 9000 or any(p["page"] == page["page"] for p in batch)
            ):
                yield batch
                batch, size = [], 0
            batch.append({"page": page["page"], "text": chunk, "start_line": start + 1})
            size += len(chunk)
            if end >= len(lines):
                break
            # Preserve a small whole-line overlap so ownership context is not split.
            start = max(start + 1, end - 8)
    if batch:
        yield batch


def recover(pages):
    properties = {
        "page": {"type": "integer"},
        "person": {"type": "string"},
        "role": {"type": "string"},
        "expiry": {"type": "string"},
        "start_line": {"type": "integer"},
        "end_line": {"type": "integer"},
    }
    schema = {
        "type": "object",
        "properties": {
            "records": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": properties,
                    "required": list(properties),
                    "additionalProperties": False,
                },
            }
        },
        "required": ["records"],
        "additionalProperties": False,
    }
    evidence, warnings, candidate_warnings = [], [], []
    page_lookup = {p["page"]: p["text"].splitlines() for p in pages}
    batches = list(windows(pages))
    if len(batches) > 2:
        warnings.append("Konteks personel melebihi dua permintaan LLM; cakupan belum lengkap.")
    if not batches:
        return [], ["Teks belum terbaca; pemilik dokumen perlu diperiksa secara visual."]
    for batch in batches[:2]:
        try:
            numbered = [
                {
                    "page": p["page"],
                    "text": "\n".join(
                        f"L{i}: {line}"
                        for i, line in enumerate(p["text"].splitlines(), p["start_line"])
                    ),
                }
                for p in batch
            ]
            records = llm.request_records(
                schema,
                "Pemilik dan informasi dokumen personel",
                numbered,
                INSTRUCTION,
                output_limit=600,
            )
        except Exception as exc:
            warnings.append("Pembacaan otomatis dokumen belum optimal.")
            break
        expanded = []
        for record in records:
            if not isinstance(record, dict):
                warnings.append("Record LLM personel tidak valid.")
                continue
            item = dict(record)
            item.setdefault("kind", "holder")
            if "value" not in item:
                item["value"] = item.get("person", "")
            if "start_line" in item or "end_line" in item:
                start, end = item.get("start_line"), item.get("end_line")
                lines = page_lookup.get(item.get("page"), [])
                item["quote"] = (
                    _extend_holder_lines(lines, start, end, item.get("person", ""))
                    if (type(start) is int and type(end) is int and 1 <= start <= end <= len(lines))
                    else ""
                )
            expanded.append(item)
            if item["kind"] == "holder":
                for field in ("role", "expiry"):
                    if isinstance(item.get(field), str) and item[field].strip():
                        expanded.append({**item, "kind": field, "value": item[field]})
        for record in expanded:
            kind, page = record.get("kind"), record.get("page")
            values = [record.get(key) for key in ("person", "value", "quote")]
            if not all(isinstance(v, str) and v.strip() for v in values):
                if kind == "holder":
                    candidate_warnings.append("Nilai LLM personel tidak lengkap.")
                continue
            person, value, quote = map(compact, values)
            sources = ["\n".join(page_lookup[page])] if type(page) is int and page in page_lookup else []
            valid = (
                kind in ("holder", "role", "expiry")
                and 8 <= len(quote) <= 2500
                and any(quote.casefold() in compact(s).casefold() for s in sources)
                and person.casefold() in quote.casefold()
                and value.casefold() in quote.casefold()
            )
            if kind == "holder":
                page_lines = page_lookup.get(page, []) if type(page) is int else []
                is_nip_signer = _is_nip_signer_on_page(page_lines, person)
                valid = (
                    valid
                    and person_key(person) == person_key(value)
                    and not _NON_NAME_BIODATA_RE.search(person)
                    and _has_holder_evidence(quote, person)
                    and not is_nip_signer
                )
                if is_nip_signer:
                    candidate_warnings.append("NIP_SIGNER_REJECTED")
            if kind == "expiry":
                labels = list(VALIDITY.finditer(quote))
                valid = valid and any(
                    value.casefold() in quote[label.start() : label.end() + 250].casefold()
                    for label in labels
                )
            if not valid:
                if kind == "holder":
                    candidate_warnings.append(
                        "Nama pada dokumen belum disertai keterangan pemilik atau penerima yang terverifikasi."
                    )
                continue
            evidence.append(
                {
                    "kind": kind,
                    "page": page,
                    "person": person,
                    "value": value,
                    "quote": quote,
                    "method": "llm",
                }
            )
    if not any(item["kind"] == "holder" for item in evidence):
        warnings.extend(candidate_warnings)
    return list(
        {(r["kind"], r["page"], r["person"], r["value"], r["quote"]): r for r in evidence}.values()
    ), list(dict.fromkeys(warnings))


ASSIGNED_ROLE_RE = re.compile(
    r"\b(?:diangkat(?:\s+dan\s+ditunjuk)?|ditunjuk(?:\s+dan\s+diangkat)?|"
    r"ditugaskan|ditetapkan|mengangkat|menunjuk|menugaskan|menetapkan|"
    r"melaksanakan\s+tugas|bertugas|terhitung\s+mulai)\b"
    r".{0,220}?\bsebagai\s+"
    r"(Petugas\s+Proteksi\s+Radiasi(?:\s*\(\s*PPR\s*\))?(?:\s+(?:Medik|Industri)(?:\s+(?:Tingkat|Tk\.?)\s*[123I]+)?)?|"
    r"PPR(?:\s+(?:Medik|Industri)(?:\s+(?:Tingkat|Tk\.?)\s*[123I]+)?)?|"
    r"Dokter\s+Spesialis\s+Radiologi|Fisikawan\s+Medik|"
    r"Radiografer(?:\s+(?:Terampil|Ahli|Pelaksana|Penyelia|Mahir))?|"
    r"Operator\s+(?:Pesawat\s+)?(?:Sinar[\s-]?X|Radiologi))\b",
    re.I,
)


def _trim_word_slice(text, start, end):
    if start > 0 and not text[start - 1].isspace():
        ws = text.find(" ", start)
        if ws != -1 and ws < end:
            start = ws + 1
    if end < len(text) and not text[end].isspace():
        ws = text.rfind(" ", start, end)
        if ws != -1 and ws > start:
            end = ws
    return compact(text[start:end])


def assigned_role_evidence(pages, owner_name):
    """Extract explicit assigned role ('diangkat/ditunjuk/ditugaskan ... sebagai <role>') on ASSIGNMENT docs."""
    hits = []
    for page in pages or []:
        text = compact(page.get("text") or "")
        if not text:
            continue
        for m in ASSIGNED_ROLE_RE.finditer(text):
            val = compact(m.group(1))
            if not val:
                continue
            q_start = max(0, m.start() - 60)
            q_end = min(len(text), m.end() + 80)
            quote = _trim_word_slice(text, q_start, q_end) or compact(m.group(0))
            hits.append({"page": page["page"], "value": val, "quote": quote})
    if not hits:
        return None
    anchor_val = hits[0]["value"]
    if any((compare(anchor_val, h["value"], kind="role")[1] or 0.0) < 85.0 for h in hits[1:]):
        return None
    best = max(hits, key=lambda h: len(h["value"]))
    return {
        "kind": "role",
        "page": best["page"],
        "person": owner_name,
        "value": best["value"],
        "quote": best["quote"],
        "method": "layout",
    }


def assigned_holder(pages):
    """Narrow fallback: labelled recipient following an explicit assignment statement.

    Never search the signer's block or use application names to fill missing text.
    """
    found = []
    for page in pages:
        pattern = re.compile(
            r"(?:dengan\s+ini\s+)?(?:menugaskan|menunjuk|mengangkat|memerintahkan|menerangkan(?:\s+bahwa)?|menyatakan(?:\s+bahwa)?)\b(?:\s+kepada\b)?\s*:?"
            r"[^\S\n]*\n\s*Nama\s*(?:/\s*Name)?\s*(?::\s*|\n(?:\s*(?!:)[^\n:\d]{2,40}\n){0,5}\s*:\s*)(?![^\n]*:)([^\n:]+)",
            re.I,
        )
        for match in pattern.finditer(page['text']):
            name = compact(match[1])
            if not re.fullmatch(r"[^\W\d_][^\d:;|]{2,100}", name) or re.search(
                r"jabatan|direktur|tanggal|identitas|petugas|alamat", name, re.I
            ):
                continue
            found.append(dict(kind='holder', page=page['page'], person=name,
                              value=name, quote=compact(match.group()), method='layout'))
        if not found:
            grant_pat = re.compile(
                r"(?:memberikan|diberikan)\s+(?:ijin|izin)(?:\s+praktik)?\s+kepada\s*:?\s*\n+"
                r"\s*([^\n:]{3,100})",
                re.I,
            )
            for match in grant_pat.finditer(page["text"]):
                name = compact(match.group(1))
                if not re.fullmatch(r"[^\W\d_][^\d:;|]{2,100}", name) or re.search(
                    r"\b(?:nama|jabatan|direktur|kepala|tanggal|lahir|identitas|petugas|alamat|tempat|nomor|untuk|dengan|dasar|surat)\b",
                    name,
                    re.I,
                ):
                    continue
                found.append(
                    dict(
                        kind="holder",
                        page=page["page"],
                        person=name,
                        value=name,
                        quote=compact(match.group(0)),
                        method="layout",
                    )
                )
    return found


def sip_role_evidence(pages, owner_name):
    """Extract grounded SIP profession/role from explicit SIP clauses or title line."""
    patterns = (
        re.compile(r"(?im)^\s*Untuk\s+Praktik\s+Sebagai\s*[:.]?\s*([^\n]{3,80})$"),
        re.compile(r"(?im)Untuk\s+menjalankan\s+Praktik\s+([A-Za-z][A-Za-z\s]{2,45}?)\s+pada\b"),
        re.compile(r"(?im)^\s*Surat\s+(?:Ijin|Izin)\s+Praktik\s+([A-Za-z][A-Za-z\s]{2,45}?)\s*$"),
    )
    for pat in patterns:
        for page in pages:
            m = pat.search(page["text"])
            if not m:
                continue
            val = compact(m.group(1)).strip(" .:-")
            if 3 <= len(val) <= 60 and not re.search(r"\b(?:ini|tersebut|yang|nomor|berlaku|pada)\b", val, re.I):
                return {
                    "kind": "role",
                    "page": page["page"],
                    "person": owner_name,
                    "value": val,
                    "quote": compact(m.group(0)),
                    "method": "layout",
                }
    return None


_OCR_HOMOGLYPH_TRANS = str.maketrans({"l": "i", "1": "i", "0": "o"})


def _ocr_homoglyph_key(value):
    return person_key(value).translate(_OCR_HOMOGLYPH_TRANS)


def _apply_holder_review_status(row, values, link_mode, expected_name=""):
    if link_mode == "ocr_homoglyph":
        row.update(
            status="REVIEW",
            note="Nama pada dokumen memiliki perbedaan karakter ambiguitas OCR (mis. I/L/1 atau 0/O); periksa kesesuaiannya dengan data formulir.",
        )
    elif link_mode == "ocr_fuzzy":
        row.update(
            status="REVIEW",
            note="Nama pada dokumen memiliki perbedaan ejaan atau hasil OCR; periksa kesesuaiannya dengan data formulir.",
        )
    elif link_mode:
        row.update(
            status="REVIEW",
            note="Nama pada dokumen menggunakan singkatan inisial; periksa kesesuaiannya dengan data formulir.",
        )
    elif len({person_key(v) for v in values}) == 1:
        if (
            not expected_name
            or person_key(values[0]) == person_key(expected_name)
            or _ocr_homoglyph_key(values[0]) == _ocr_homoglyph_key(expected_name)
        ):
            row.update(
                status="MATCH",
                note="Nama pemilik sesuai setelah normalisasi gelar dan tanda baca; bukti sumber terverifikasi.",
            )


def _unique_candidate_person(owner_name, personnel):
    candidates = [p for p in (personnel or []) if p.get("nama") or p.get("name")]
    ranked = sorted(
        ((person_similarity(owner_name, p.get("nama") or p.get("name")), p) for p in candidates),
        key=lambda item: item[0],
        reverse=True,
    )
    if ranked and ranked[0][0] >= 0.88:
        top_score, top_person = ranked[0]
        top_key = person_key(top_person.get("nama") or top_person.get("name"))
        same_person = [p for _, p in ranked if person_key(p.get("nama") or p.get("name")) == top_key]
        next_other = next(
            ((s, p) for s, p in ranked if person_key(p.get("nama") or p.get("name")) != top_key),
            None,
        )
        if (len(same_person) == 1 or is_same_person_dual_role(same_person)) and (
            next_other is None or top_score - next_other[0] >= 0.08
        ):
            return top_person, False
    if ranked and ranked[0][0] >= 0.80:
        top_score, top_person = ranked[0]
        top_key = person_key(top_person.get("nama") or top_person.get("name"))
        same_person = [p for _, p in ranked if person_key(p.get("nama") or p.get("name")) == top_key]
        next_other = next(
            ((s, p) for s, p in ranked if person_key(p.get("nama") or p.get("name")) != top_key),
            None,
        )
        if (len(same_person) == 1 or is_same_person_dual_role(same_person)) and (
            next_other is None or top_score - next_other[0] >= 0.15
        ):
            return top_person, "ocr_fuzzy"
    initial_hits = [
        p for p in candidates if is_initial_name_match(owner_name, p.get("nama") or p.get("name"))
    ]
    if len(initial_hits) == 1 or is_same_person_dual_role(initial_hits):
        return initial_hits[0], True
    owner_hkey = _ocr_homoglyph_key(owner_name)
    if len(owner_hkey) >= 5:
        homoglyph_hits = [
            p
            for p in candidates
            if _ocr_homoglyph_key(p.get("nama") or p.get("name")) == owner_hkey
        ]
        if len(homoglyph_hits) == 1 or is_same_person_dual_role(homoglyph_hits):
            return homoglyph_hits[0], "ocr_homoglyph"
    return None, False


def _multi_worker_dose_rows(parsed, rows, application, doc, records, holders):
    """Validate every Form worker listed in a collective DOSE table without flagging it as bundled."""
    dtype = parsed.get("document_type")
    personnel = application.get("personnel", [])
    grouped = {}
    for holder_key, holder_name in holders.items():
        matched_person, via_initial = _unique_candidate_person(holder_name, personnel)
        if not matched_person:
            continue
        expected_name = matched_person.get("nama") or matched_person.get("name") or ""
        if not expected_name:
            continue
        pid = person_key(expected_name)
        evidence = [
            r for r in records if r["kind"] == "holder" and person_key(r["person"]) == holder_key
        ]
        bucket = grouped.setdefault(
            pid, {"expected_name": expected_name, "evidence": [], "via_initial": True}
        )
        bucket["evidence"].extend(evidence)
        if not via_initial:
            bucket["via_initial"] = False
        elif via_initial == "ocr_homoglyph" and bucket["via_initial"] is True:
            bucket["via_initial"] = "ocr_homoglyph"
    if not grouped:
        return None
    name_rows = []
    for pid, entry in grouped.items():
        expected_name = entry["expected_name"]
        evidence = entry["evidence"]
        values = list(dict.fromkeys(r["value"] for r in evidence))
        row = make_row(
            doc["id"],
            "Nama",
            expected_name,
            " / ".join(values),
            evidence,
            kind="person_name",
            required=True,
            conflict=len(values) > 1,
        )
        row["detail"].update(
            type="personnel",
            source_label=format_personnel_doc_label(doc.get("subtype"), dtype),
            source_filename=doc["filename"],
            method="llm",
            ownership_verified=True,
            person_id=pid,
            person_name=expected_name,
        )
        _apply_holder_review_status(row, values, entry["via_initial"], expected_name)
        name_rows.append(row)
    return name_rows + [r for r in rows if r["field"] != "Nama"]


def _multi_worker_assignment_rows(parsed, rows, application, doc, records, holders):
    """Validate every Form worker listed in a collective ASSIGNMENT/SK document with per-person roles."""
    dtype = parsed.get("document_type")
    personnel = application.get("personnel", [])
    grouped = {}
    for holder_key, holder_name in holders.items():
        matched_person, via_initial = _unique_candidate_person(holder_name, personnel)
        if not matched_person:
            continue
        expected_name = matched_person.get("nama") or matched_person.get("name") or ""
        if not expected_name:
            continue
        pid = person_key(expected_name)
        evidence = [
            r for r in records if r["kind"] == "holder" and person_key(r["person"]) == holder_key
        ]
        role_ev = [
            r for r in records if r["kind"] == "role" and person_key(r["person"]) == holder_key
        ]
        bucket = grouped.setdefault(
            pid,
            {
                "expected_name": expected_name,
                "person": matched_person,
                "evidence": [],
                "role_evidence": [],
                "via_initial": True,
            },
        )
        bucket["evidence"].extend(evidence)
        bucket["role_evidence"].extend(role_ev)
        if not via_initial:
            bucket["via_initial"] = False
        elif via_initial == "ocr_homoglyph" and bucket["via_initial"] is True:
            bucket["via_initial"] = "ocr_homoglyph"
    if not grouped:
        return None
    out_rows = []
    for pid, entry in grouped.items():
        expected_name = entry["expected_name"]
        evidence = entry["evidence"]
        values = list(dict.fromkeys(r["value"] for r in evidence))
        name_row = make_row(
            doc["id"],
            "Nama",
            expected_name,
            " / ".join(values),
            evidence,
            kind="person_name",
            required=True,
            conflict=len(values) > 1,
        )
        name_row["detail"].update(
            type="personnel",
            source_label=format_personnel_doc_label(doc.get("subtype"), dtype),
            source_filename=doc["filename"],
            method="llm",
            ownership_verified=True,
            person_id=pid,
            person_name=expected_name,
        )
        _apply_holder_review_status(name_row, values, entry["via_initial"], expected_name)
        out_rows.append(name_row)

        role_evidence = entry["role_evidence"]
        if role_evidence:
            role_values = list(dict.fromkeys(r["value"] for r in role_evidence))
            same_person_entries = [
                p
                for p in personnel
                if person_key(p.get("nama") or p.get("name")) == pid
            ]
            selected = select_person_for_role(same_person_entries, role_values) or entry["person"]
            expected_role = person_role(selected)
            role_row = make_row(
                doc["id"],
                "Profesi / Keahlian",
                expected_role,
                " / ".join(role_values),
                role_evidence,
                kind="role",
                required=False,
                conflict=len(role_values) > 1,
            )
            role_row["detail"].update(
                type="personnel",
                source_label=format_personnel_doc_label(doc.get("subtype"), dtype),
                source_filename=doc["filename"],
                method="llm",
                ownership_verified=True,
                person_id=pid,
                person_name=expected_name,
            )
            out_rows.append(role_row)
    return out_rows + [r for r in rows if r["field"] not in ("Nama", "Profesi / Keahlian")]


def _select_candidate_pages(pages, application):
    """For multi-page (>= 3) personnel docs, prioritize pages with tables, annexes, name labels, or form names."""
    if len(pages) < 3:
        return pages
    form_keys = [
        person_key(p.get("nama") or p.get("name"))
        for p in (application.get("personnel") or [])
        if isinstance(p, dict) and len(person_key(p.get("nama") or p.get("name"))) >= 4
    ]
    selected = []
    for page in pages:
        text = page.get("text") or ""
        compact_key = re.sub(r"[^a-z0-9]", "", text.casefold())
        has_signal = (
            bool(TABLE_HOLDER_HEADER.search(text))
            or bool(re.search(r"\blampiran\b", text, re.I))
            or bool(
                re.search(
                    r"^\s*(?:nama(?:\s+(?:lengkap|pegawai|petugas|pekerja))?|name)\s*[:/]",
                    text,
                    re.I | re.M,
                )
            )
            or any(fk in compact_key for fk in form_keys)
        )
        if has_signal:
            selected.append(page)
    return selected if 0 < len(selected) < len(pages) else pages


def enrich(parsed, rows, application, doc, *, today=None):
    """Rules provide candidates; LLM verifies semantic ownership before automatic matching.

    Existing rule matches have literal evidence, but no verified holder/signer
    relationship. They therefore require this fallback even when their score is 100.
    """
    from src.extraction.personnel_document import find_all_dates
    from .personnel_policy import PERMIT_TYPES

    dtype = parsed.get("document_type")
    if dtype == "DOSE":
        rows = [r for r in rows if r["field"] != "Profesi / Keahlian"]
        matched_dose_names = {
            r["detail"].get("person_id")
            for r in rows
            if r["field"] == "Nama"
            and r.get("status") == "MATCH"
            and r.get("detail", {}).get("person_id")
        }
        if len(matched_dose_names) >= 1:
            return rows

    pages = [
        {"page": p["page"], "text": _semantic_page_text(p)}
        for p in parsed.get("pages", [])
    ]
    pages = [p for p in pages if p["text"].strip()]
    candidate_pages = _select_candidate_pages(pages, application)
    records, warnings = recover(candidate_pages)
    llm_failed_candidate = any("Pembacaan otomatis dokumen belum optimal" in w for w in warnings)
    if (
        len(candidate_pages) < len(pages)
        and not llm_failed_candidate
        and not any(r["kind"] == "holder" for r in records)
    ):
        records, warnings = recover(pages)
    if any(p.get('recipient_unreadable') for p in parsed.get('pages', [])):
        warnings.append(
            'Nama penerima pada gambar (mis. huruf sambung/dekoratif atau kualitas pindai rendah) belum dapat dipastikan otomatis; periksa dokumen sumber.'
        )
    if not any(r['kind'] == 'holder' for r in records):
        fallback = assigned_holder(pages)
        if fallback:
            records.extend(fallback)
            warnings.append('Nama penerima terbaca pada blok penugasan; perlu pemeriksaan ulang.')
    holders = {person_key(r["person"]): r["person"] for r in records if r["kind"] == "holder"}
    nip_signer_rejected = "NIP_SIGNER_REJECTED" in warnings
    if nip_signer_rejected:
        warnings = [w for w in warnings if w != "NIP_SIGNER_REJECTED"]
    llm_failed = any("Pembacaan otomatis dokumen belum optimal" in w for w in warnings)
    if not llm_failed and dtype in ("SIB", "SIP", "COMPETENCE"):
        unmatched_single = (
            len(holders) == 1
            and _unique_candidate_person(next(iter(holders.values())), application.get("personnel", []))[0]
            is None
        )
        if (len(holders) == 0 and nip_signer_rejected) or unmatched_single:
            recovered = _recover_labelled_form_holder(pages, application.get("personnel", []))
            if recovered:
                rec_person = recovered["person"]
                reattributed = [
                    {**r, "person": rec_person}
                    for r in records
                    if r["kind"] == "expiry"
                    or (r["kind"] == "role" and not SIGNER_TITLE_NEAR_NAME.search(r.get("value", "")))
                ]
                records = [recovered] + reattributed
                holders = {person_key(rec_person): rec_person}
                warnings = [
                    w
                    for w in warnings
                    if "belum disertai keterangan pemilik" not in w
                ]
    # Multiple owners/documents require splitting; DOSE tables & collective ASSIGNMENT SKs legitimately list multiple workers.
    if len(holders) == 0:
        warnings.append(
            "Nama pemilik dokumen belum dapat dipastikan secara otomatis; silakan periksa dokumen sumber."
        )
    elif len(holders) > 1 and dtype not in ("DOSE", "ASSIGNMENT"):
        warnings.append(
            "Terdeteksi lebih dari satu nama pemilik pada dokumen; silakan periksa atau pisahkan bila merupakan dokumen gabungan."
        )
    if dtype == "DOSE" and len(holders) > 1 and not warnings:
        multi_rows = _multi_worker_dose_rows(parsed, rows, application, doc, records, holders)
        if multi_rows is not None:
            return multi_rows
        warnings.append(
            "Nama pekerja pada dokumen evaluasi dosis belum cocok dengan petugas pada formulir."
        )
    if dtype == "ASSIGNMENT" and len(holders) > 1 and not warnings:
        multi_rows = _multi_worker_assignment_rows(parsed, rows, application, doc, records, holders)
        if multi_rows is not None:
            return multi_rows
        warnings.append(
            "Nama pekerja pada surat penugasan belum cocok dengan petugas pada formulir."
        )
    if warnings:
        doc["_uncacheable"] = True
    if len(holders) != 1 or warnings:
        # Collective DOSE tables: if conditional_rows already matched 2+ distinct form workers
        # and LLM found no prose holder, keep those matched table rows without downgrading to REVIEW.
        matched_dose_names = [
            r
            for r in rows
            if r.get("field") == "Nama"
            and r.get("status") == "MATCH"
            and (r.get("detail") or {}).get("person_id")
        ]
        if dtype == "DOSE" and len(holders) == 0 and len(matched_dose_names) >= 2:
            return rows

        linked_person = None
        if len(holders) == 1:
            candidate_name = next(iter(holders.values()))
            linked_person, _ = _unique_candidate_person(
                candidate_name, application.get("personnel", [])
            )
        for row in rows:
            if row["field"] in (
                "Nama",
                "Profesi / Keahlian",
                "Informasi Pelatihan",
                "Masa Berlaku",
                "Periode Pemakaian",
            ):
                if row["field"] == "Nama" or row["status"] == "MATCH" or (
                    row["field"] == "Masa Berlaku" and row.get("detail", {}).get("pages")
                ):
                    row["status"] = "REVIEW"
                if (
                    row["field"] == "Periode Pemakaian"
                    and row.get("detail", {}).get("pages")
                ):
                    row["note"] = (
                        "Periode pemakaian terbaca pada dokumen; silakan periksa keterkaitannya dengan pemilik dokumen."
                    )
                else:
                    row["note"] = " ".join(dict.fromkeys(warnings))
                row.setdefault("detail", {})["review_required"] = True
            if linked_person:
                linked_name = linked_person.get("nama") or linked_person.get("name")
                row.setdefault("detail", {}).update(
                    person_id=person_key(linked_name), person_name=linked_name
                )
                if row['field'] == 'Nama':
                    holder = next(r for r in records if r['kind'] == 'holder')
                    row.update(expected=linked_name, observed=holder['person'],
                               score=round(person_similarity(holder['person'], linked_name) * 100, 1),
                               page=holder['page'], quote=holder['quote'])
                    row['detail'].update(pages=[holder['page']], evidence=[holder])
            else:
                row.get("detail", {}).pop("person_id", None)
                row.get("detail", {}).pop("person_name", None)
        return rows

    owner_key, owner_name = next(iter(holders.items()))
    records = [
        r
        for r in records
        if not (
            r["kind"] == "role"
            and re.search(
                r"direkt[aueo]?r\s+perizinan|fasilitas\s+[rb]adiasi\s+dan\s+za[tl]\s+radioak|kepala\s+bapeten|ketua\s+tim\s+pengelola",
                r.get("value") or "",
                re.I,
            )
        )
    ]
    if not any(r["kind"] == "role" and person_key(r["person"]) == owner_key for r in records):
        layout_role = permit_role_evidence(pages, owner_name)
        if not layout_role and dtype == "SIP":
            layout_role = sip_role_evidence(pages, owner_name)
        if layout_role:
            records.append(layout_role)
    if dtype == "ASSIGNMENT":
        assigned_role = assigned_role_evidence(pages, owner_name)
        if assigned_role:
            existing_roles = [
                r for r in records if r["kind"] == "role" and person_key(r["person"]) == owner_key
            ]
            if not existing_roles:
                records.append(assigned_role)
            elif all(
                (compare(r["value"], assigned_role["value"], kind="role")[1] or 0.0) < 85.0
                for r in existing_roles
            ):
                records = [
                    r
                    for r in records
                    if not (r["kind"] == "role" and person_key(r["person"]) == owner_key)
                ] + [assigned_role]
    matched_person, via_initial = _unique_candidate_person(
        owner_name, application.get("personnel", [])
    )
    person = matched_person or {}
    expected_name = person.get("nama") or person.get("name") or ""
    same_person_entries = (
        [
            p
            for p in application.get("personnel", [])
            if person_key(p.get("nama") or p.get("name")) == person_key(expected_name)
        ]
        if expected_name
        else []
    )
    role_evidence_vals = [
        r["value"] for r in records if r["kind"] == "role" and person_key(r["person"]) == owner_key
    ]
    selected_person = select_person_for_role(
        same_person_entries or ([person] if person else []),
        role_evidence_vals[0] if role_evidence_vals else "",
        parsed.get("text") or "",
    )
    expected_role = person_role(selected_person)
    result = [
        r
        for r in rows
        if r["field"] not in ("Nama", "Profesi / Keahlian", "Informasi Pelatihan", "Masa Berlaku")
    ]
    today = today or datetime.now(ZoneInfo("Asia/Jakarta")).date()
    dtype = parsed.get("document_type")
    role_field = "Profesi / Keahlian"
    for field, kind, expected in (
        ("Nama", "holder", expected_name),
        (role_field, "role", expected_role),
        ("Masa Berlaku", "expiry", ""),
    ):
        evidence = [
            r for r in records if r["kind"] == kind and person_key(r["person"]) == owner_key
        ]
        values = list(dict.fromkeys(r["value"] for r in evidence))
        if kind in ("role", "expiry") and dtype == "DOSE":
            continue
        if kind == "role" and not evidence and dtype not in PERMIT_TYPES:
            continue
        if kind == "expiry" and not evidence and dtype in PERMIT_TYPES:
            from .personnel_policy import EXPIRY_LABEL

            for pg in pages:
                pg_lines = pg["text"].splitlines()
                for idx_l, raw_l in enumerate(pg_lines):
                    if not EXPIRY_LABEL.search(raw_l):
                        continue
                    q_exp = compact(raw_l)
                    ds_exp = find_all_dates(q_exp)
                    if not ds_exp and idx_l + 1 < len(pg_lines):
                        q_exp = compact(raw_l + " " + pg_lines[idx_l + 1])
                        ds_exp = find_all_dates(q_exp)
                    if ds_exp:
                        evidence = [
                            {
                                "kind": "expiry",
                                "page": pg["page"],
                                "person": owner_name,
                                "value": q_exp,
                                "quote": q_exp,
                                "method": "layout",
                            }
                        ]
                        values = [q_exp]
                        break
                if evidence:
                    break
        if kind == "expiry" and not evidence and dtype not in PERMIT_TYPES:
            continue
        row_expected = expected
        row = make_row(
            doc["id"],
            field,
            row_expected,
            " / ".join(values),
            evidence,
            kind="person_name" if kind == "holder" else ("role" if kind == "role" else "text"),
            required=kind == "holder",
            conflict=len(values) > 1,
        )
        row["detail"].update(
            type="personnel",
            source_label=format_personnel_doc_label(doc.get("subtype"), parsed.get("document_type")),
            source_filename=doc["filename"],
            method="llm",
            ownership_verified=True,
        )
        if kind == "holder" and not person:
            row.update(
                status="REVIEW",
                score=None,
                note="Nama pemilik terbaca, tetapi belum cocok unik dengan petugas formulir.",
            )
        elif kind == "holder" and person and len({person_key(v) for v in values}) == 1:
            _apply_holder_review_status(row, values, via_initial, expected_name)
        if kind == "expiry" and not evidence:
            det_expiry = next(
                (
                    r
                    for r in rows
                    if r.get("field") == "Masa Berlaku"
                    and r.get("observed")
                    and not str(r.get("observed")).startswith("Belum")
                    and (r.get("detail") or {}).get("pages")
                ),
                None,
            )
            if det_expiry:
                preserved = dict(det_expiry)
                preserved.setdefault("detail", {}).update(
                    person_id=person_key(expected_name) if person else owner_key,
                    person_name=expected_name,
                )
                result.append(preserved)
                continue
        if kind != "holder" and not evidence:
            row.update(
                status="REVIEW" if dtype in PERMIT_TYPES else "INFO",
                score=None,
                observed="Belum ditemukan dalam teks terbaca",
                note=(
                    "Informasi wajib pada dokumen izin belum memiliki bukti yang terhubung dengan pemilik."
                    if dtype in PERMIT_TYPES
                    else "Informasi kondisional belum memiliki bukti yang terhubung dengan pemilik."
                ),
            )
        if kind == "expiry" and evidence:
            dates = {d["date"] for value in values for d in find_all_dates(value)}
            end_date = resolve_expiry_range_end(values, dates)
            has_duration_phrase = any(
                re.search(
                    r"\b\d+\s*(?:tahun|bulan|hari|years?|months?|days?)\b",
                    e["quote"][label.start() : label.end() + 250],
                    re.I,
                )
                for e in evidence
                for label in VALIDITY.finditer(e["quote"])
            )
            has_since_only = (
                len(dates) < 2
                and any(
                    re.search(
                        r"\b(?:sejak|terhitung|from)\b",
                        e["quote"][label.start() : label.end() + 250],
                        re.I,
                    )
                    for e in evidence
                    for label in VALIDITY.finditer(e["quote"])
                )
            )
            duration = has_duration_phrase or has_since_only
            row["score"] = None
            if end_date is None or duration:
                # Option A: on assignment/work letters, omit generic non-date validity phrases.
                if dtype in ("ASSIGNMENT", "SPRINT", "WORK_LETTER"):
                    continue
                row.update(
                    status="REVIEW",
                    note="Tanggal akhir belum tunggal atau berupa durasi/rentang; periksa sumber.",
                )
            else:
                observed_expiry = (
                    format_date_id(end_date)
                    if len(dates) == 1
                    else f"{format_date_id(min(dates))} s/d {format_date_id(end_date)}"
                )
                row.update(
                    observed=observed_expiry,
                    status="REVIEW" if end_date < today else "INFO",
                    note=f"Tanggal akhir ({format_date_id(end_date)}) {'telah' if end_date < today else 'belum'} terlewati pada {format_date_id(today)}.",
                )
        result.append(row)
    if person:
        pid = person_key(expected_name)
        for row in result:
            row["detail"].update(person_id=pid, person_name=expected_name)
    order = {"Nama": 0, "Profesi / Keahlian": 1, "Informasi Pelatihan": 1, "Masa Berlaku": 2}
    return sorted(result, key=lambda r: order.get(r["field"], 3))
