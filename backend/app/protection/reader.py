"""Read every page; retain layout and report unreadable evidence explicitly."""

import hashlib
import json
import os
import subprocess
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pymupdf


def _ocr_cache_enabled():
    return os.environ.get("BAPETEN_OCR_PAGE_CACHE", "").strip().lower() in ("1", "true", "yes") or (
        os.environ.get("BAPETEN_DEV_MODE", "").strip().lower() in ("1", "true", "yes")
    )


def _ocr_cache_path(path):
    from .. import storage

    file_path = Path(path)
    digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
    lang = re.sub(r"[^a-zA-Z0-9_+-]+", "_", os.getenv("BAPETEN_TESS_LANG") or "ind+eng")
    cache_dir = storage.ROOT / "ocr_page_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"{digest}_{lang}_v1.json"


def _merge_native_and_ocr(native, ocr):
    if not native:
        return ocr
    native_norm = re.sub(r"[^a-z0-9]", "", native.lower())
    extra = [
        line
        for line in ocr.splitlines()
        if line.strip() and re.sub(r"[^a-z0-9]", "", line.lower()) not in native_norm
    ]
    return native + "\n" + "\n".join(extra) if extra else native


def _run_tesseract(png: bytes) -> str:
    result = subprocess.run(
        [
            os.getenv("BAPETEN_TESSERACT_CMD") or "tesseract",
            "stdin",
            "stdout",
            "-l",
            os.getenv("BAPETEN_TESS_LANG") or "ind+eng",
            "--psm",
            "3",
        ],
        input=png,
        capture_output=True,
        timeout=45,
        env={**os.environ, "OMP_THREAD_LIMIT": "2"},
    )
    if result.returncode:
        raise RuntimeError("OCR gagal")
    return result.stdout.decode("utf-8", errors="replace").strip()


def read_document(path):
    cache_path = None
    if _ocr_cache_enabled():
        try:
            cache_path = _ocr_cache_path(path)
            if cache_path.is_file():
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and isinstance(cached.get("pages"), list):
                    return cached["pages"], list(cached.get("warnings") or [])
        except (OSError, ValueError):
            cache_path = None
    pages, warnings = [], []
    ocr_jobs: list[tuple[int, str, bytes]] = []
    ocr_failed = False
    with pymupdf.open(path) as pdf:
        for i, page in enumerate(pdf):
            native = page.get_text(sort=True).strip()
            page_area = page.rect.get_area() or 1
            page_height = page.rect.height or 1
            images = [
                x
                for x in page.get_image_info()
                if (x["bbox"][2] - x["bbox"][0]) * (x["bbox"][3] - x["bbox"][1]) > page_area * 0.08
            ]
            body_images = [
                x
                for x in images
                if not (
                    x["bbox"][3] <= page_height * 0.22
                    or x["bbox"][1] >= page_height * 0.88
                )
            ]
            large_scan = any(
                (x["bbox"][2] - x["bbox"][0]) * (x["bbox"][3] - x["bbox"][1]) >= page_area * 0.30
                for x in images
            )
            native_chars = len(re.sub(r"\s", "", native))
            # Scan pages may still carry native headers; skip OCR when only header/footer logos appear on readable native text.
            if native_chars < 100 or large_scan or (body_images and native_chars < 600):
                try:
                    png = page.get_pixmap(dpi=160, alpha=False).tobytes("png")
                    ocr_jobs.append((i, native, png))
                except Exception:
                    ocr_failed = True
                    warnings.append(
                        f"Halaman {i + 1}: OCR tidak tersedia atau melewati batas waktu."
                    )
            pages.append(
                {
                    "page": i + 1,
                    "text": native,
                    "method": "text",
                    "native_text": page.get_text(sort=False),
                    "has_visual": bool(images) or len(page.get_drawings()) > 8,
                }
            )
    if ocr_jobs:
        workers = min(4, len(ocr_jobs))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [(idx, native, executor.submit(_run_tesseract, png)) for idx, native, png in ocr_jobs]
            for idx, native, fut in futures:
                try:
                    ocr = fut.result()
                    if ocr:
                        pages[idx]["text"] = _merge_native_and_ocr(native, ocr)
                        pages[idx]["method"] = "ocr"
                    else:
                        warnings.append(
                            f"Halaman {idx + 1}: OCR belum menghasilkan teks yang terbaca."
                        )
                except (OSError, subprocess.TimeoutExpired, RuntimeError):
                    ocr_failed = True
                    warnings.append(
                        f"Halaman {idx + 1}: OCR tidak tersedia atau melewati batas waktu."
                    )
    if cache_path is not None and not ocr_failed and pages:
        try:
            fd, tmp = tempfile.mkstemp(prefix=".ocr_cache_", dir=cache_path.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump({"pages": pages, "warnings": warnings}, handle, ensure_ascii=False)
                os.replace(tmp, cache_path)
            except Exception:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        except OSError:
            pass
    return pages, warnings
