"""Bounded blind Vision LLM fallback for handwritten equipment serial/model cells on scanned reports."""

from __future__ import annotations

import logging
import os
import re

from src.extraction.personnel_ocr_retry import _box_bounds, _has_ink, _vlm_transcribe_line_crop

_LOGGER = logging.getLogger("uvicorn.error")

_TARGET_FIELDS = ("nomor_seri_unit", "tipe_unit", "nomor_seri_tabung", "tipe_tabung")

_EQUIPMENT_SECTION_RE = re.compile(
    r"(?i)\b(?:identitas\s+peralatan|data\s+peralatan|data\s+pesawat|data\s+unit|"
    r"spesifikasi\s+(?:alat|unit|pesawat)|packing\s+list)\b"
)
_DETECTOR_SECTION_RE = re.compile(
    r"(?i)\b(?:identitas\s+penguji|alat\s+ukur|surve[iy]\s*meter|dosimeter|kalibrator)\b"
)
_FIELD_LABELS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "nomor_seri_tabung",
        re.compile(
            r"(?i)^\s*(?:nomor\s+seri\s+tabung|no\.?\s*seri\s+(?:insersi\s+)?tabung|"
            r"tube\s+serial(?:\s+number)?)\s*:?\s*$"
        ),
    ),
    (
        "tipe_tabung",
        re.compile(
            r"(?i)^\s*(?:tipe\s*(?:/\s*model\s*)?tabung|model\s+tabung|tube\s+(?:type|model))\s*:?\s*$"
        ),
    ),
    (
        "nomor_seri_unit",
        re.compile(
            r"(?i)^\s*(?:nomor\s+seri(?:\s+unit)?|no\.?\s*seri(?:\s+unit)?|serial\s+number|s\s*/\s*n)\s*:?\s*$"
        ),
    ),
    (
        "tipe_unit",
        re.compile(
            r"(?i)^\s*(?:tipe\s*/\s*model|tipe(?:\s+unit)?|model(?:\s+unit)?)\s*:?\s*$"
        ),
    ),
)

_STATUS_RANK = {"MISSING": 0, "MISMATCH": 1, "REVIEW": 2, "MATCH": 3}


def _load_scanned_page_images(path: str, *, max_pages: int = 3) -> list[tuple[int, object]]:
    """Render scanned PDF pages (or load image file) to BGR numpy arrays for cell cropping."""
    if not path or not os.path.isfile(path):
        return []
    lower = path.lower()
    if lower.endswith((".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff")):
        import cv2

        img = cv2.imread(path)
        return [(1, img)] if img is not None and img.size else []
    if not lower.endswith(".pdf"):
        return []

    import cv2
    import fitz
    import numpy as np

    pages: list[tuple[int, object]] = []
    with fitz.open(path) as pdf:
        num = len(pdf)
        candidate_indices = [i for i in range(min(num, 4))]
        if num > 4:
            candidate_indices.append(num - 1)
        for idx in candidate_indices:
            if len(pages) >= max_pages:
                break
            page = pdf[idx]
            native = (page.get_text("text", sort=True) or "").strip()
            page_area = page.rect.get_area() or 1.0
            large_scan = any(
                (x["bbox"][2] - x["bbox"][0]) * (x["bbox"][3] - x["bbox"][1]) >= page_area * 0.30
                for x in page.get_image_info()
            )
            if len(re.sub(r"\s+", "", native)) >= 150 and not large_scan:
                continue
            pix = page.get_pixmap(dpi=200, alpha=False)
            arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
            bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR) if pix.n >= 3 else cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
            pages.append((idx + 1, bgr))
    return pages


def _clean_cell_vlm_text(raw: str, *, field_key: str, brand: str = "") -> str:
    lines = [" ".join(ln.split()).strip(" :|\"'`") for ln in str(raw or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    val = lines[0]
    if field_key in ("tipe_unit", "tipe_tabung") and brand:
        brand_clean = " ".join(brand.split())
        if brand_clean and val.casefold().startswith(brand_clean.casefold() + " "):
            stripped = val[len(brand_clean) :].strip(" -:/")
            if len(stripped) >= 2:
                val = stripped
    if len(val) > 80:
        return ""
    return val


def _should_replace(existing: dict | None, new_status: str, new_score: float | None) -> bool:
    if existing is None:
        return True
    old_obs = str(existing.get("observed") or "").strip()
    if not old_obs or old_obs in ("—", "-", "Belum terbaca"):
        return True
    old_status = str(existing.get("status") or "REVIEW")
    old_rank = _STATUS_RANK.get(old_status, 1)
    new_rank = _STATUS_RANK.get(new_status, 1)
    if new_rank > old_rank:
        return True
    if new_rank == old_rank and (new_score or 0.0) > (existing.get("score") or 0.0) + 15.0:
        return True
    return False


def retry_handwritten_equipment_rows(
    doc: dict,
    path: str,
    equipments: list[dict],
    rows: list[dict],
    *,
    display_labels: dict[str, str] | None = None,
    eq_idx: int = 0,
) -> list[dict]:
    """Targeted blind glm-ocr fallback for unresolved handwritten serial/model cells."""
    if not equipments or eq_idx >= len(equipments):
        return rows
    from . import exposure_hybrid as eh
    from .protection import llm

    text_cfg = llm.configuration()
    vision_cfg = llm.vision_configuration()
    if text_cfg.get("enabled") != "1" or vision_cfg.get("enabled") != "1":
        return rows

    target_eq = equipments[eq_idx]
    existing_map: dict[str, dict] = {}
    for r in rows:
        ekey = eh._match_field_key(r.get("field") or "")
        if ekey:
            existing_map[ekey] = r

    unresolved = {
        ekey
        for ekey in _TARGET_FIELDS
        if eh._space(target_eq.get(ekey))
        and (ekey not in existing_map or existing_map[ekey].get("status") != "MATCH")
    }
    if not unresolved:
        return rows

    page_images = _load_scanned_page_images(path)
    if not page_images:
        return rows

    from src.extraction.label_ocr import extract_ocr

    labels_map = display_labels or eh.FIELD_LABELS
    brand = eh._space(target_eq.get("merk_unit"))
    vlm_budget = 4
    updated_rows = list(rows)

    for page_num, img in page_images:
        if not unresolved or vlm_budget <= 0:
            break
        records = extract_ocr(img)
        if not records:
            continue
        img_h, img_w = img.shape[:2]
        positioned = []
        for rec in records:
            bounds = _box_bounds(rec.get("box"))
            if bounds:
                positioned.append((bounds, rec))
        positioned.sort(key=lambda item: (item[0][1], item[0][0]))

        in_detector_section = False
        for (lx1, ly1, lx2, ly2), rec in positioned:
            if not unresolved or vlm_budget <= 0:
                break
            txt = " ".join(str(rec.get("text") or "").split())
            if not txt:
                continue
            if _EQUIPMENT_SECTION_RE.search(txt):
                in_detector_section = False
                continue
            if _DETECTOR_SECTION_RE.search(txt):
                in_detector_section = True
                continue
            if in_detector_section or len(txt) > 45:
                continue

            matched_key = next(
                (ekey for ekey, pat in _FIELD_LABELS if ekey in unresolved and pat.match(txt)),
                None,
            )
            if not matched_key:
                continue

            pad_y = max(8, int(round((ly2 - ly1) * 0.65)))
            left = min(img_w - 1, lx2 + 4)
            right = min(img_w, int(round(img_w * 0.94)))
            top = max(0, ly1 - pad_y)
            bottom = min(img_h, ly2 + pad_y)
            if right <= left + 24 or bottom <= top + 8:
                continue

            crop = img[top:bottom, left:right]
            if not _has_ink(crop):
                continue

            vlm_budget -= 1
            raw_vlm = _vlm_transcribe_line_crop(crop, max_w=768.0, max_h=160.0)
            vlm_val = _clean_cell_vlm_text(raw_vlm or "", field_key=matched_key, brand=brand)
            if not vlm_val:
                continue

            expected_val = eh._space(target_eq.get(matched_key))
            new_status, new_score, new_note = eh.evaluate_exposure_field(
                matched_key, expected_val, vlm_val
            )
            cur = existing_map.get(matched_key)
            if not _should_replace(cur, new_status, new_score):
                continue

            quote = f"{txt}: {vlm_val}" if not txt.endswith(":") else f"{txt} {vlm_val}"
            reason = new_note or "Terbaca otomatis melalui OCR visual dokumen"
            if cur is not None:
                cur.update(
                    {
                        "observed": vlm_val,
                        "status": new_status,
                        "score": new_score,
                        "page": page_num,
                        "quote": quote,
                        "reason": reason,
                        "evidence": [{"page": page_num, "quote": quote}],
                    }
                )
                if "note" in cur:
                    cur["note"] = reason
            else:
                from .analysis.rows import _row as build_row

                new_row = build_row(
                    f"Alat {eq_idx + 1}: {labels_map[matched_key]}",
                    expected_val,
                    vlm_val,
                    new_status,
                    new_score,
                    page_num,
                    reason,
                    doc["id"],
                    quote,
                )
                updated_rows.append(new_row)
                existing_map[matched_key] = new_row

            if new_status == "MATCH":
                unresolved.discard(matched_key)

    return updated_rows
