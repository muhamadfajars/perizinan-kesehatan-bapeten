"""Shared CPU-only RapidOCR (ONNX PaddleOCR) fallback helper for scanned pages."""

from __future__ import annotations

import io
import threading
from typing import Any

_ENGINE_LOCK = threading.Lock()
_ENGINE: Any = None
_ENGINE_FAILED = False


def _get_rapidocr():
    """Lazily initialize a thread-safe RapidOCR singleton."""
    global _ENGINE, _ENGINE_FAILED
    if _ENGINE is not None:
        return _ENGINE
    if _ENGINE_FAILED:
        return None
    with _ENGINE_LOCK:
        if _ENGINE is not None:
            return _ENGINE
        if _ENGINE_FAILED:
            return None
        try:
            from rapidocr_onnxruntime import RapidOCR

            _ENGINE = RapidOCR()
        except Exception:
            _ENGINE_FAILED = True
            return None
    return _ENGINE


def _group_boxes_to_lines(items: list[Any]) -> str:
    """Group RapidOCR [(box, text, score), ...] into reading-order lines by Y-center."""
    spans: list[tuple[float, float, float, str]] = []
    for entry in items:
        if not isinstance(entry, (list, tuple)) or len(entry) < 2:
            continue
        box, text = entry[0], str(entry[1] or "").strip()
        if not text or not box or len(box) < 4:
            continue
        try:
            ys = [float(pt[1]) for pt in box]
            xs = [float(pt[0]) for pt in box]
            y_mid = (min(ys) + max(ys)) / 2.0
            height = max(1.0, max(ys) - min(ys))
            x_left = min(xs)
            spans.append((y_mid, height, x_left, text))
        except (TypeError, ValueError, IndexError):
            continue

    if not spans:
        return ""

    spans.sort(key=lambda s: (s[0], s[2]))
    lines: list[list[tuple[float, float, float, str]]] = []
    for sp in spans:
        if not lines:
            lines.append([sp])
            continue
        last_line = lines[-1]
        avg_y = sum(x[0] for x in last_line) / len(last_line)
        avg_h = sum(x[1] for x in last_line) / len(last_line)
        if abs(sp[0] - avg_y) <= max(10.0, avg_h * 0.65):
            last_line.append(sp)
        else:
            lines.append([sp])

    rendered: list[str] = []
    for line in lines:
        line.sort(key=lambda s: s[2])
        rendered.append(" ".join(s[3] for s in line))
    return "\n".join(rendered)


def run_rapidocr_png(png_bytes: bytes) -> str:
    """Run RapidOCR on PNG image bytes and return reading-order text, or '' on failure."""
    if not png_bytes:
        return ""
    engine = _get_rapidocr()
    if engine is None:
        return ""
    try:
        import numpy as np
        from PIL import Image

        with Image.open(io.BytesIO(png_bytes)) as im:
            rgb = im.convert("RGB")
            arr = np.asarray(rgb)
        result, _ = engine(arr)
        if not result:
            return ""
        return _group_boxes_to_lines(result)
    except Exception:
        return ""
