"""Standalone FastAPI entry point for the Dev Sample Tester (port 8012)."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .api import dev
from .config import APP_VERSION

app = FastAPI(
    title="BAPETEN Kesehatan — Dev Sample Tester",
    version=APP_VERSION,
    docs_url=None,
    redoc_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5179",
        "http://127.0.0.1:5179",
        "http://localhost:8012",
        "http://127.0.0.1:8012",
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.get("/api/v1/health")
def dev_health():
    return {"status": "ok", "mode": "dev-sample-tester", "engine": f"bapeten-kesehatan/{APP_VERSION}"}


app.include_router(dev.router)

_DEFAULT_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
_DIST_DIR = Path(os.environ.get("BAPETEN_FRONTEND_DIST", str(_DEFAULT_DIST))).expanduser().resolve()
if (_DIST_DIR / "dev.html").is_file():
    @app.get("/", include_in_schema=False)
    def serve_dev_index():
        return FileResponse(_DIST_DIR / "dev.html", headers={"Cache-Control": "no-store"})

    if (_DIST_DIR / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(_DIST_DIR / "assets")), name="dev-assets")
    if (_DIST_DIR / "bapeten-logo.png").is_file():
        @app.get("/bapeten-logo.png", include_in_schema=False)
        def serve_logo():
            return FileResponse(_DIST_DIR / "bapeten-logo.png")
