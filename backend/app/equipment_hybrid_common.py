"""Shared deterministic equipment parsing utilities for hybrid evaluators."""

from __future__ import annotations

import re

from .exposure_hybrid import (
    _absent,
    _in_detector_only_context,
    _is_generic_device_noun,
    _space,
)
from .protection.extraction import norm

_CLEAN_UNDERLINE_RE = re.compile(r"[_|]+")

_FIELD_LINE_PATTERNS = {
    "merk_unit": re.compile(
        r"(?i)^(?:manufacturer|merek(?:\s+unit)?|merk(?:\s+unit)?|pabrikan(?:\s+unit)?|pabrik(?:\s+pembuat)?|brand)\s*[:|]\s*(.+)$"
    ),
    "tipe_unit": re.compile(
        r"(?i)^(?:instrument\s+model|(?:unit\s+)?model\s*/?\s*type|model(?:\s+unit)?|tipe(?:\s*/\s*model)?(?:\s+unit)?|type(?:\s*/\s*model)?)\s*[:|]\s*(.+)$"
    ),
    "nomor_seri_unit": re.compile(
        r"(?i)^(?:instrument\s+serial(?:\s+(?:number|no\.?))?|(?:unit\s+)?serial(?:\s+(?:number|no\.?))?|no\.?\s*seri(?:\s+(?:unit|alat))?|nomor\s+seri(?:\s+(?:unit|alat))?|s\s*/\s*n)\s*[:|#]?\s*(.+)$"
    ),
    "merk_tabung": re.compile(
        r"(?i)^(?:tube\s+manufacturer|merek\s+tabung|merk\s+tabung)\s*[:|]\s*(.+)$"
    ),
    "tipe_tabung": re.compile(
        r"(?i)^(?:tube\s+(?:model|type)|tipe\s+tabung|model\s+tabung)\s*[:|]\s*(.+)$"
    ),
    "nomor_seri_tabung": re.compile(
        r"(?i)^(?:tube\s+serial(?:\s+(?:number|no\.?))?|serial(?:\s+(?:number|no\.?))?\s+tabung|no\.?\s*seri\s+(?:insersi|tabung)|nomor\s+seri\s+(?:insersi|tabung))\s*[:|#]?\s*(.+)$"
    ),
}

_DATE_PATTERNS = {
    "manufacture_date": re.compile(
        r"(?i)^(?:manufacture\s+date|tanggal\s+produksi|production\s+date|mfg\.?\s*date)\s*[:|]\s*(.+)$"
    ),
    "calibration_date": re.compile(
        r"(?i)^(?:calibration\s+date|tanggal\s+kalibrasi|test\s+date|tanggal\s+uji|inspection\s+date)\s*[:|]\s*(.+)$"
    ),
}

_APPROVAL_LINE_RE = re.compile(
    r"(?i)\b(?:approved(?:\s+by)?|checked(?:\s+by)?|verified(?:\s+by)?|tested\s+by|"
    r"quality\s+control|disahkan|mengetahui|pengesahan|qc\s*[-]?\s*\d{1,3})\b"
)


def _clean_val(raw: str) -> str:
    val = _CLEAN_UNDERLINE_RE.sub(" ", str(raw or ""))
    return _space(val).strip(" :;,-")


def extract_deterministic(pages: list[dict]) -> dict:
    """Fast deterministic key-value extraction across native/OCR pages."""
    merged: dict[str, str] = {}
    meta: dict[str, dict] = {}
    approval: dict | None = None

    for pg in pages:
        pg_num = pg["page"]
        text = pg.get("text") or ""
        for raw_line in text.splitlines():
            line = _clean_val(raw_line)
            if not line:
                continue

            for key, pat in _FIELD_LINE_PATTERNS.items():
                if key in merged:
                    continue
                m = pat.match(line)
                if not m:
                    continue
                val = _clean_val(m.group(1))
                if _absent(val) or _in_detector_only_context(val, text):
                    continue
                if key in ("tipe_unit", "tipe_tabung") and _is_generic_device_noun(val):
                    continue
                merged[key] = val
                meta[key] = {"page": pg_num, "quote": _space(raw_line)[:220]}

            for dkey, pat in _DATE_PATTERNS.items():
                if dkey in merged:
                    continue
                m = pat.match(line)
                if not m:
                    continue
                val = _clean_val(m.group(1))
                if not _absent(val) and any(ch.isdigit() for ch in val):
                    merged[dkey] = val
                    meta[dkey] = {"page": pg_num, "quote": _space(raw_line)[:220]}

            if approval is None and _APPROVAL_LINE_RE.search(line):
                approval = {"page": pg_num, "quote": _space(raw_line)[:220]}

    return {"fields": merged, "meta": meta, "approval": approval}


def _select_form_index(combined: dict, equipments: list[dict]) -> int | None:
    if not equipments:
        return None
    if len(equipments) == 1:
        return 0
    u_sn = norm(combined.get("nomor_seri_unit"))
    t_sn = norm(combined.get("nomor_seri_tabung"))
    hits = [
        idx
        for idx, eq in enumerate(equipments)
        if (u_sn and norm(eq.get("nomor_seri_unit")) == u_sn)
        or (t_sn and norm(eq.get("nomor_seri_tabung")) == t_sn)
    ]
    return hits[0] if len(hits) == 1 else None
