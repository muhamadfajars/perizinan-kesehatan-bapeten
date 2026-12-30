"""Developer-only sample runner and cache inspection endpoints (BAPETEN_DEV_MODE=1)."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import multiprocessing
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import performance, storage
from ..analysis.constants import NAMES
from ..analysis.evidence import _personnel_title
from ..analysis.labels import _label_group
from ..analysis.calibration import _kalibrasi_group
from ..analysis.pipeline import finalize_legacy_rows
from ..analysis.reference import _to_form
from ..analysis.registry import HANDLERS
from ..classifier import classify_document
from ..config import CATEGORIES
from ..personnel_policy import group_sections as _group_personnel_sections
from .dependencies import authorize

router = APIRouter(prefix="/api/v1/dev", tags=["dev"])

SAMPLES_DIR = (Path(__file__).resolve().parents[2] / "samples").resolve()
_DEV_LOCK = threading.Lock()


class DevRunRequest(BaseModel):
    batch: str
    relpaths: list[str] = Field(min_length=1, max_length=100)
    category_override: Optional[str] = None
    subtype_override: Optional[str] = None
    overrides: dict[str, dict] = Field(default_factory=dict)
    use_cache: bool = True
    use_llm: bool = True
    use_vision: bool = True


class DevJobRequest(BaseModel):
    batch: Optional[str] = None
    relpaths: list[str] = Field(default_factory=list, max_length=100)
    all_batches: bool = False
    category: Optional[str] = None
    category_override: Optional[str] = None
    subtype_override: Optional[str] = None
    overrides: dict[str, dict] = Field(default_factory=dict)
    use_cache: bool = True
    use_llm: bool = True
    use_vision: bool = True


class DevClearCacheRequest(BaseModel):
    clear_ocr_cache: bool = False
    batches: list[str] = Field(default_factory=list, max_length=100)


_JOBS_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}


def _job_file(job_id: str) -> Path:
    return _dev_cache_dir() / f"job_{job_id}.json"


def _latest_job_file() -> Path:
    return _dev_cache_dir() / "latest_job.json"


def _save_job(job: dict) -> None:
    with _JOBS_LOCK:
        _JOBS[job["job_id"]] = dict(job)
        try:
            _atomic_json_write(_job_file(job["job_id"]), job)
            _atomic_json_write(_latest_job_file(), {"job_id": job["job_id"]})
        except OSError:
            pass


def _load_job(job_id: str) -> Optional[dict]:
    with _JOBS_LOCK:
        if job_id in _JOBS:
            return dict(_JOBS[job_id])
        path = _job_file(job_id)
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    if data.get("status") == "running":
                        data["status"] = "failed"
                        data["error"] = (
                            "Proses pengujian terhenti karena server dimuat ulang. Silakan jalankan ulang."
                        )
                        _atomic_json_write(path, data)
                    _JOBS[job_id] = data
                    return dict(data)
            except (OSError, ValueError):
                pass
    return None


def _dev_cache_dir() -> Path:
    d = storage.ROOT / "dev_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _resolve_sample(relpath: str) -> Path:
    if not relpath or relpath.startswith("/") or ".." in Path(relpath).parts:
        raise HTTPException(400, "Path sample tidak valid")
    target = (SAMPLES_DIR / relpath).resolve()
    try:
        target.relative_to(SAMPLES_DIR)
    except ValueError as exc:
        raise HTTPException(400, "Path berada di luar folder backend/samples") from exc
    if not target.is_file():
        raise HTTPException(404, f"Berkas sample tidak ditemukan: {relpath}")
    return target


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _atomic_json_write(path: Path, payload: dict) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".dev_cache_", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, default=str)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _load_or_parse_form(form_path: Path, use_cache: bool) -> tuple[dict, float, bool]:
    started = time.perf_counter()
    digest = _sha256_file(form_path)
    source_digest = performance.code_digest()[:12]
    cache_file = _dev_cache_dir() / f"form_{digest}_{source_digest}_v2.json"
    if use_cache and cache_file.is_file():
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("general"):
                return data, round(time.perf_counter() - started, 3), True
        except (OSError, ValueError):
            pass
    from src.parser import parse_application

    application = parse_application(str(form_path))
    if not isinstance(application, dict):
        raise HTTPException(500, "Parser formulir tidak mengembalikan data")
    try:
        _atomic_json_write(cache_file, application)
    except OSError:
        pass
    return application, round(time.perf_counter() - started, 3), False


def _classifier_cache_version() -> str:
    h = hashlib.sha256()
    app_dir = Path(__file__).resolve().parents[1]
    for name in ("classifier.py", "classification_rules.json"):
        p = app_dir / name
        if p.is_file():
            h.update(p.read_bytes())
    return h.hexdigest()[:8]


_CLASSIFIER_VERSION = _classifier_cache_version()


def _load_or_classify(sample_path: Path, use_content: bool = False) -> dict:
    if not use_content:
        return classify_document(sample_path.name)
    digest = _sha256_file(sample_path)
    cache_file = _dev_cache_dir() / f"cls_{digest}_{_CLASSIFIER_VERSION}.json"
    if cache_file.is_file():
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("category"):
                return data
        except (OSError, ValueError):
            pass
    res = classify_document(sample_path.name, sample_path.read_bytes())
    try:
        _atomic_json_write(cache_file, res)
    except OSError:
        pass
    return res


@router.get("/samples", dependencies=[Depends(authorize)])
def list_samples():
    if not SAMPLES_DIR.is_dir():
        return {"samples_dir": str(SAMPLES_DIR), "batches": []}
    batches = []
    for folder in sorted(p for p in SAMPLES_DIR.iterdir() if p.is_dir() and not p.name.startswith(".")):
        form_entry = None
        docs = []
        for f in sorted(p for p in folder.rglob("*") if p.is_file() and not p.name.startswith(".")):
            rel = str(f.relative_to(SAMPLES_DIR))
            cls = _load_or_classify(f, use_content=True)
            item = {
                "relpath": rel,
                "filename": f.name,
                "size": f.stat().st_size,
                "category": cls.get("category") or "unknown",
                "subtype": cls.get("subtype"),
            }
            if item["category"] == "formulir" and form_entry is None:
                form_entry = item
            else:
                docs.append(item)
        batches.append({"batch": folder.name, "form": form_entry, "documents": docs})
    return {"samples_dir": str(SAMPLES_DIR), "batches": batches}


@router.get("/file", dependencies=[Depends(authorize)])
def get_sample_file(relpath: str = Query(...)):
    target = _resolve_sample(relpath)
    media_type, _ = mimetypes.guess_type(target.name)
    return FileResponse(
        path=target,
        media_type=media_type or "application/octet-stream",
        filename=target.name,
        content_disposition_type="inline",
        headers={"Cache-Control": "private, max-age=300"},
    )


def _clear_batch_cache(batches: list[str], *, clear_ocr_cache: bool = False) -> int:
    samples_root = SAMPLES_DIR.resolve()
    target_batches: set[str] = set()
    file_digests: set[str] = set()
    for raw_name in batches:
        name = str(raw_name or "").strip()
        if not name:
            continue
        folder = (samples_root / name).resolve()
        try:
            folder.relative_to(samples_root)
        except ValueError as exc:
            raise HTTPException(400, f"Nama batch tidak valid: {name}") from exc
        if not folder.is_dir():
            raise HTTPException(404, f"Batch sample tidak ditemukan: {name}")
        target_batches.add(folder.name)
        for f in folder.rglob("*"):
            if f.is_file() and not f.name.startswith("."):
                try:
                    file_digests.add(_sha256_file(f))
                except OSError:
                    pass

    if not target_batches:
        return 0

    prefixes = tuple(f"{b}/" for b in target_batches)
    removed = 0
    cache_dir = _dev_cache_dir()
    if cache_dir.is_dir():
        for child in cache_dir.iterdir():
            if not child.is_file():
                continue
            fname = child.name
            should_remove = False
            if fname.startswith("form_"):
                parts = fname.split("_", 2)
                if len(parts) >= 2 and parts[1] in file_digests:
                    should_remove = True
            elif fname.startswith("eval_") and fname.endswith(".json"):
                try:
                    data = json.loads(child.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    data = None
                if isinstance(data, dict):
                    if data.get("batch") in target_batches:
                        should_remove = True
                    else:
                        rows = data.get("rows")
                        if isinstance(rows, list) and any(
                            isinstance(r, dict)
                            and str(r.get("document_id") or "").startswith(prefixes)
                            for r in rows
                        ):
                            should_remove = True
            if should_remove:
                try:
                    child.unlink()
                    removed += 1
                except OSError:
                    pass

    dev_ext_dir = storage.ROOT / "extraction_cache" / "dev"
    if dev_ext_dir.is_dir():
        for child in dev_ext_dir.rglob("*.json"):
            try:
                data = json.loads(child.read_text(encoding="utf-8"))
                rows = data.get("rows") if isinstance(data, dict) else None
                if isinstance(rows, list) and any(
                    isinstance(r, dict)
                    and str(r.get("document_id") or "").startswith(prefixes)
                    for r in rows
                ):
                    child.unlink()
                    removed += 1
            except (OSError, ValueError):
                pass

    if clear_ocr_cache:
        for directory in (storage.ROOT / "ocr_page_cache", storage.ROOT / "llm_response_cache"):
            if directory.is_dir():
                for child in directory.iterdir():
                    try:
                        if child.is_dir():
                            shutil.rmtree(child)
                        else:
                            child.unlink()
                        removed += 1
                    except OSError:
                        pass
    return removed


@router.post("/clear-cache", dependencies=[Depends(authorize)])
def clear_cache(payload: DevClearCacheRequest):
    if payload.batches:
        removed = _clear_batch_cache(payload.batches, clear_ocr_cache=payload.clear_ocr_cache)
        return {
            "removed": removed,
            "cleared_ocr_cache": payload.clear_ocr_cache,
            "batches": payload.batches,
        }
    removed = 0
    targets = [_dev_cache_dir(), storage.ROOT / "extraction_cache"]
    if payload.clear_ocr_cache:
        targets.append(storage.ROOT / "ocr_page_cache")
        targets.append(storage.ROOT / "llm_response_cache")
    for directory in targets:
        if directory.is_dir():
            for child in directory.iterdir():
                try:
                    if child.is_dir():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
                    removed += 1
                except OSError:
                    pass
    return {"removed": removed, "cleared_ocr_cache": payload.clear_ocr_cache, "batches": []}


def _execute_batch(
    batch: str,
    relpaths: list[str],
    *,
    category_override: Optional[str] = None,
    subtype_override: Optional[str] = None,
    overrides: Optional[dict[str, dict]] = None,
    use_cache: bool = True,
    use_llm: bool = False,
    use_vision: bool = False,
) -> dict:
    batch_dir = (SAMPLES_DIR / batch).resolve()
    try:
        batch_dir.relative_to(SAMPLES_DIR)
    except ValueError as exc:
        raise HTTPException(400, "Nama batch tidak valid") from exc
    if not batch_dir.is_dir():
        raise HTTPException(404, f"Batch tidak ditemukan: {batch}")

    form_candidates = []
    for p in sorted(batch_dir.rglob("*.pdf")):
        if not p.is_file():
            continue
        cls = _load_or_classify(p, use_content=True)
        if cls.get("category") == "formulir":
            form_candidates.append((0 if cls.get("layer") == 2 else 1, p))
    form_candidates.sort(key=lambda item: (item[0], item[1].name))
    if not form_candidates:
        raise HTTPException(400, f"Formulir Permohonan tidak ditemukan di batch {batch}")
    form_path = form_candidates[0][1]

    total_started = time.perf_counter()
    application, form_seconds, form_cached = _load_or_parse_form(form_path, use_cache)
    form = _to_form(application)
    reference = {
        "nama_fasilitas": form["facility"],
        "instansi": (application.get("general") or {}).get("instansi"),
        "alamat_proyek": form["address"],
        "personnel": application.get("personnel") or [],
        "equipment": application.get("equipment") or [],
        "general": application.get("general") or {},
        "administration": application.get("administration") or {},
    }
    r_digest = hashlib.sha256(
        json.dumps(reference, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()
    source_digest = performance.code_digest()

    sections = []
    timings = []
    warnings = []
    errors = []

    docs = []
    per_file_overrides = overrides or {}
    for rel in relpaths:
        target = _resolve_sample(rel)
        ov = per_file_overrides.get(rel) if isinstance(per_file_overrides.get(rel), dict) else None
        ov_cat = (ov.get("category") if ov else None) or category_override
        ov_sub = (ov.get("subtype") if ov else None) or subtype_override
        if ov_cat:
            if ov_cat not in CATEGORIES or ov_cat == "formulir":
                raise HTTPException(400, f"Kategori tidak valid: {ov_cat}")
            cat = ov_cat
            sub = ov_sub if cat == "personel" else None
        else:
            cls = _load_or_classify(target, use_content=True)
            cat = cls.get("category") or "unknown"
            sub = cls.get("subtype") if cat == "personel" else None
            if cat not in HANDLERS:
                if len(relpaths) == 1:
                    raise HTTPException(
                        400,
                        f"Kategori '{cat}' untuk {target.name} belum dikenali otomatis; pilih kategori override.",
                    )
                errors.append(
                    {
                        "document_id": rel,
                        "category": cat,
                        "filename": target.name,
                        "error": f"Kategori '{cat}' belum dikenali otomatis; pilih kategori override pada tabel berkas.",
                    }
                )
                continue
        docs.append(
            {
                "id": rel,
                "app_id": "dev",
                "category": cat,
                "subtype": sub,
                "filename": target.name,
                "disk_filename": target.name,
                "size": target.stat().st_size,
                "sha256": _sha256_file(target),
                "extra_categories": [],
                "_analysis_path": str(target),
            }
        )

    with _DEV_LOCK:
        prev_llm = os.environ.get("BAPETEN_PROTECTION_LLM")
        prev_vision = os.environ.get("BAPETEN_VISION_OCR")
        prev_ocr_cache = os.environ.get("BAPETEN_OCR_PAGE_CACHE")
        os.environ["BAPETEN_PROTECTION_LLM"] = "1" if use_llm else "0"
        os.environ["BAPETEN_VISION_OCR"] = "1" if use_vision else "0"
        os.environ["BAPETEN_OCR_PAGE_CACHE"] = "1"
        try:
            label_docs = [d for d in docs if d["category"] == "label"]
            kalibrasi_docs = [d for d in docs if d["category"] == "kalibrasi"]
            other_docs = [d for d in docs if d["category"] not in ("label", "kalibrasi")]

            def _run_cached_group(cat_name: str, group_docs: list[dict], fn, info_text: str) -> None:
                started = time.perf_counter()
                cache_hit = False
                group_key = hashlib.sha256(
                    json.dumps(
                        {
                            "cat": cat_name,
                            "files": [(d["id"], d["sha256"]) for d in group_docs],
                            "ref": r_digest,
                            "src": source_digest,
                        },
                        sort_keys=True,
                    ).encode()
                ).hexdigest()
                cache_file = (
                    _dev_cache_dir()
                    / f"eval_group_{cat_name}_{group_key}_llm{int(use_llm)}_vis{int(use_vision)}.json"
                )
                try:
                    rows = None
                    if use_cache and cache_file.is_file():
                        try:
                            cached = json.loads(cache_file.read_text(encoding="utf-8"))
                            if isinstance(cached, dict) and isinstance(cached.get("rows"), list):
                                rows = cached["rows"]
                                cache_hit = True
                        except (OSError, ValueError):
                            rows = None
                    if rows is None:
                        rows = fn(group_docs, application, reference)
                        if use_cache:
                            try:
                                _atomic_json_write(cache_file, {"batch": batch, "rows": rows})
                            except OSError:
                                pass
                    sections.append(
                        {
                            "id": group_docs[0]["id"],
                            "category": cat_name,
                            "name": f"{NAMES[cat_name]} · {len(group_docs)} file",
                            "document_id": group_docs[0]["id"],
                            "source_documents": [
                                {"id": d["id"], "filename": d["filename"]} for d in group_docs
                            ],
                            "rows": rows,
                            "info": info_text,
                        }
                    )
                    timings.append(
                        {
                            "category": cat_name,
                            "filename": " + ".join(d["filename"] for d in group_docs),
                            "seconds": round(time.perf_counter() - started, 3),
                            "cache_hit": cache_hit,
                        }
                    )
                except Exception as exc:
                    errors.append(
                        {
                            "document_id": group_docs[0]["id"],
                            "category": cat_name,
                            "filename": " + ".join(d["filename"] for d in group_docs),
                            "error": str(exc),
                        }
                    )

            if label_docs:
                _run_cached_group(
                    "label",
                    label_docs,
                    _label_group,
                    "Matching gabungan label (Dev Runner)",
                )

            if kalibrasi_docs:
                _run_cached_group(
                    "kalibrasi",
                    kalibrasi_docs,
                    _kalibrasi_group,
                    "Matching gabungan Sertifikat Kalibrasi Alat Ukur Radiasi (Dev Runner)",
                )

            for d in other_docs:
                started = time.perf_counter()
                cache_hit = False
                key = performance.cache_key(d, r_digest, source_digest)
                cache_file = (
                    _dev_cache_dir()
                    / f"eval_{key}_llm{int(use_llm)}_vis{int(use_vision)}.json"
                )
                try:
                    rows = None
                    if use_cache and cache_file.is_file():
                        try:
                            cached = json.loads(cache_file.read_text(encoding="utf-8"))
                            if isinstance(cached, dict) and isinstance(cached.get("rows"), list):
                                rows = cached["rows"]
                                cache_hit = True
                        except (OSError, ValueError):
                            rows = None

                    if rows is None:
                        handler = HANDLERS[d["category"]]
                        raw_rows = handler(d, application, reference)
                        rows = (
                            raw_rows
                            if d["category"]
                            in (
                                "proteksi",
                                "manajemen",
                                "personel",
                                "impor",
                                "spesifikasi",
                                "kesesuaian",
                                "perawatan",
                                "teknis",
                            )
                            else finalize_legacy_rows(raw_rows, d)
                        )
                        if use_cache:
                            try:
                                _atomic_json_write(cache_file, {"batch": batch, "rows": rows})
                            except OSError:
                                pass

                    name = (
                        _personnel_title(d, rows)
                        if d["category"] == "personel"
                        else NAMES.get(d["category"], d["category"])
                    )
                    sections.append(
                        {
                            "id": d["id"],
                            "category": d["category"],
                            "name": name,
                            "document_id": d["id"],
                            "source_documents": [{"id": d["id"], "filename": d["filename"]}],
                            "rows": rows,
                            "info": f"Sumber: {d['filename']}",
                        }
                    )
                    timings.append(
                        {
                            "category": d["category"],
                            "filename": d["filename"],
                            "seconds": round(time.perf_counter() - started, 3),
                            "cache_hit": cache_hit,
                        }
                    )
                except Exception as exc:
                    errors.append(
                        {
                            "document_id": d["id"],
                            "category": d["category"],
                            "filename": d["filename"],
                            "error": str(exc),
                        }
                    )
        finally:
            if prev_llm is None:
                os.environ.pop("BAPETEN_PROTECTION_LLM", None)
            else:
                os.environ["BAPETEN_PROTECTION_LLM"] = prev_llm
            if prev_vision is None:
                os.environ.pop("BAPETEN_VISION_OCR", None)
            else:
                os.environ["BAPETEN_VISION_OCR"] = prev_vision
            if prev_ocr_cache is None:
                os.environ.pop("BAPETEN_OCR_PAGE_CACHE", None)
            else:
                os.environ["BAPETEN_OCR_PAGE_CACHE"] = prev_ocr_cache

    sections = _group_personnel_sections(sections, personnel=form.get("personnel") or [])
    from ..exposure_hybrid import annotate_housing_serial_crossrefs

    sections = annotate_housing_serial_crossrefs(sections)
    return {
        "batch": batch,
        "form_reference": form,
        "matching_sections": sections,
        "timings": timings,
        "form_seconds": form_seconds,
        "form_cached": form_cached,
        "total_seconds": round(time.perf_counter() - total_started, 3),
        "llm_enabled": use_llm,
        "vision_enabled": use_vision,
        "warnings": warnings,
        "errors": errors,
    }


@router.post("/run", dependencies=[Depends(authorize)])
def run_dev_sample(payload: DevRunRequest):
    return _execute_batch(
        payload.batch,
        payload.relpaths,
        category_override=payload.category_override,
        subtype_override=payload.subtype_override,
        overrides=payload.overrides,
        use_cache=payload.use_cache,
        use_llm=payload.use_llm,
        use_vision=payload.use_vision,
    )


def _dev_batch_process_worker(
    batch_name: str,
    relpaths: list[str],
    use_cache: bool,
    use_llm: bool,
    use_vision: bool,
    category_override: Optional[str] = None,
) -> dict:
    engine_dir = str((Path(__file__).resolve().parents[2] / "engine").resolve())
    if engine_dir not in sys.path:
        sys.path.insert(0, engine_dir)
    return _execute_batch(
        batch_name,
        relpaths,
        category_override=category_override,
        use_cache=use_cache,
        use_llm=use_llm,
        use_vision=use_vision,
    )


def _run_dev_job_worker(job_id: str, payload: DevJobRequest) -> None:
    started = time.perf_counter()
    job = _load_job(job_id) or {"job_id": job_id, "created_at": time.time()}
    try:
        if payload.all_batches:
            category = payload.category or ""
            batches = sorted(
                p.name for p in SAMPLES_DIR.iterdir() if p.is_dir() and not p.name.startswith(".")
            )
            total = max(len(batches), 1)
            results_by_idx: dict[int, dict] = {}
            pending_tasks: list[tuple[int, str, list[str]]] = []

            for idx, batch_name in enumerate(batches):
                batch_dir = SAMPLES_DIR / batch_name
                relpaths = []
                for f in sorted(
                    p for p in batch_dir.rglob("*") if p.is_file() and not p.name.startswith(".")
                ):
                    cls = _load_or_classify(f, use_content=True)
                    if cls.get("category") == category or any(
                        e.get("category") == category for e in (cls.get("extra_categories") or [])
                    ):
                        relpaths.append(str(f.relative_to(SAMPLES_DIR)))
                if not relpaths:
                    results_by_idx[idx] = {
                        "batch": batch_name,
                        "form_reference": None,
                        "matching_sections": [],
                        "timings": [],
                        "form_seconds": 0.0,
                        "form_cached": True,
                        "total_seconds": 0.0,
                        "llm_enabled": payload.use_llm,
                        "vision_enabled": payload.use_vision,
                        "warnings": [],
                        "errors": [],
                        "note": f"Tidak ada dokumen berkategori {category} di batch ini.",
                    }
                else:
                    pending_tasks.append((idx, batch_name, relpaths))

            def publish_partial(msg: str) -> None:
                ordered = [results_by_idx[i] for i in sorted(results_by_idx)]
                job.update(
                    status="running",
                    progress=min(98, int((len(results_by_idx) / total) * 90) + 5),
                    message=msg,
                    result={
                        "mode": "all_batches",
                        "category": category,
                        "batch_results": ordered,
                        "total_seconds": round(time.perf_counter() - started, 3),
                        "llm_enabled": payload.use_llm,
                        "vision_enabled": payload.use_vision,
                    },
                )
                _save_job(job)

            if not payload.use_llm and not payload.use_vision and len(pending_tasks) > 1:
                publish_partial(
                    f"Memproses paralel {len(pending_tasks)} batch (kategori {category})..."
                )
                ctx = multiprocessing.get_context("spawn")
                with ProcessPoolExecutor(
                    max_workers=min(6, len(pending_tasks)), mp_context=ctx
                ) as executor:
                    futures = {
                        executor.submit(
                            _dev_batch_process_worker,
                            bname,
                            rels,
                            payload.use_cache,
                            payload.use_llm,
                            payload.use_vision,
                            category or None,
                        ): (idx, bname)
                        for idx, bname, rels in pending_tasks
                    }
                    for fut in as_completed(futures):
                        idx, bname = futures[fut]
                        results_by_idx[idx] = fut.result()
                        publish_partial(
                            f"Selesai {len(results_by_idx)}/{total} batch ({bname})..."
                        )
            else:
                for step_num, (idx, batch_name, relpaths) in enumerate(pending_tasks, 1):
                    publish_partial(
                        f"Batch {step_num}/{len(pending_tasks)}: {batch_name} (kategori {category})..."
                    )
                    results_by_idx[idx] = _execute_batch(
                        batch_name,
                        relpaths,
                        category_override=category or None,
                        use_cache=payload.use_cache,
                        use_llm=payload.use_llm,
                        use_vision=payload.use_vision,
                    )
                    publish_partial(
                        f"Selesai {len(results_by_idx)}/{total} batch ({batch_name})..."
                    )

            batch_results = [results_by_idx[i] for i in sorted(results_by_idx)]
            result_payload = {
                "mode": "all_batches",
                "category": category,
                "batch_results": batch_results,
                "total_seconds": round(time.perf_counter() - started, 3),
                "llm_enabled": payload.use_llm,
                "vision_enabled": payload.use_vision,
            }
        else:
            job.update(
                status="running",
                progress=25,
                message=f"Memproses {len(payload.relpaths)} dokumen di {payload.batch}...",
            )
            _save_job(job)
            res = _execute_batch(
                payload.batch or "",
                payload.relpaths,
                category_override=payload.category_override,
                subtype_override=payload.subtype_override,
                overrides=payload.overrides,
                use_cache=payload.use_cache,
                use_llm=payload.use_llm,
                use_vision=payload.use_vision,
            )
            result_payload = {
                "mode": "single_batch",
                "category": payload.category_override,
                "batch_results": [res],
                "total_seconds": res["total_seconds"],
                "llm_enabled": payload.use_llm,
                "vision_enabled": payload.use_vision,
            }
        job.update(
            status="completed",
            progress=100,
            message="Selesai",
            result=result_payload,
            error=None,
            finished_at=time.time(),
        )
        _save_job(job)
    except Exception as exc:
        detail = getattr(exc, "detail", None) or str(exc)
        job.update(
            status="failed",
            progress=100,
            message="Gagal",
            error=str(detail),
            finished_at=time.time(),
        )
        _save_job(job)


@router.post("/jobs", dependencies=[Depends(authorize)])
def create_dev_job(payload: DevJobRequest):
    if payload.all_batches:
        if not payload.category or payload.category not in HANDLERS:
            raise HTTPException(400, f"Kategori tidak valid untuk uji lintas batch: {payload.category}")
    else:
        if not payload.batch or not payload.relpaths:
            raise HTTPException(400, "Batch dan relpaths wajib diisi")
    job_id = uuid.uuid4().hex
    job = {
        "job_id": job_id,
        "status": "running",
        "progress": 5,
        "message": "Menyiapkan pengujian...",
        "result": None,
        "error": None,
        "created_at": time.time(),
        "finished_at": None,
    }
    _save_job(job)
    thread = threading.Thread(
        target=_run_dev_job_worker,
        args=(job_id, payload),
        daemon=True,
        name=f"bapeten-dev-job-{job_id[:8]}",
    )
    thread.start()
    return {
        "job_id": job_id,
        "status": job["status"],
        "progress": job["progress"],
        "message": job["message"],
    }


@router.get("/jobs/latest", dependencies=[Depends(authorize)])
def get_latest_dev_job():
    latest_path = _latest_job_file()
    if not latest_path.is_file():
        return {"job": None}
    try:
        meta = json.loads(latest_path.read_text(encoding="utf-8"))
        jid = meta.get("job_id")
        if not jid:
            return {"job": None}
        job = _load_job(jid)
        return {"job": job}
    except (OSError, ValueError):
        return {"job": None}


@router.get("/jobs/{job_id}", dependencies=[Depends(authorize)])
def get_dev_job(job_id: str):
    job = _load_job(job_id)
    if not job:
        raise HTTPException(404, f"Job dev tidak ditemukan: {job_id}")
    return job
