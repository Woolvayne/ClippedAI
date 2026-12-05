"""Minimal FastAPI front end: one form field for a URL or file, plus ``/media`` for Buffer.

Run with::

    python -m clippedai serve --port 8000

The page posts to ``/api/jobs`` (form field ``source`` - a YouTube URL) or ``/api/upload``
(multipart ``file``).  Jobs run in a background thread so the browser gets an immediate answer and
can poll ``/api/jobs/{id}``.  ``/media/<file>.mp4`` serves the rendered clips publicly, which is
what Buffer fetches when it publishes a post (see ``PUBLIC_BASE_URL``).
"""

from __future__ import annotations

import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict

from contextlib import asynccontextmanager

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates

from .config import Config, ConfigError, load_config, load_secrets
from .utils import get_logger, setup_logging

TEMPLATES_DIR = Path(__file__).with_name("templates")
JOBS: Dict[str, Dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()

@asynccontextmanager
async def lifespan(_: FastAPI):
    _startup()
    yield


app = FastAPI(title="ClippedAI", version="2.0.0", docs_url="/api/docs", lifespan=lifespan)
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
logger = get_logger()


def get_config() -> Config:
    return load_config(allow_placeholder=True)


# ---------------------------------------------------------------------------
# pages
# ---------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    cfg = get_config()
    context = {
            "brand_placeholder": cfg.is_brand_placeholder,
            "brand_name": cfg.brand_name,
            "dry_run": cfg.dry_run,
            "schedule": ", ".join(cfg.schedule_times),
            "max_clips": cfg.max_clips_per_video,
        }
    # Starlette >= 0.29 style: (request, name, context)
    return templates.TemplateResponse(request, "index.html", context)


@app.get("/api/health")
def health():
    return {"ok": True, "jobs": len(JOBS)}


@app.get("/media/{filename}")
def media(filename: str):
    """Public clip hosting for Buffer (stable HTTPS URL, no auth)."""
    from fastapi.responses import FileResponse

    cfg = get_config()
    safe = Path(filename).name
    for candidate in sorted(Path(cfg.output_dir).glob(f"*/{safe}")) + [Path(cfg.output_dir) / safe]:
        if candidate.is_file():
            return FileResponse(candidate, media_type="video/mp4", filename=safe)
    raise HTTPException(status_code=404, detail="clip not found")


# ---------------------------------------------------------------------------
# jobs
# ---------------------------------------------------------------------------
def _run_job(job_id: str, source: str, cfg: Config) -> None:
    from .pipeline import Pipeline, PipelineError
    from .source import InputError

    job = JOBS[job_id]

    def progress(stage: str, info: Dict[str, Any]) -> None:
        job["stage"] = stage
        job["info"] = info
        job["updated_at"] = time.time()

    try:
        pipeline = Pipeline(cfg, secrets=load_secrets(), progress=progress)
        result = pipeline.run(source)
        job["result"] = result.as_dict()
        job["state"] = "done"
        job["out_dir"] = str(result.out_dir)
        job["dry_run"] = result.dry_run
    except (InputError, PipelineError, ConfigError) as exc:
        job["state"] = "error"
        job["error"] = str(exc)
    except Exception as exc:  # noqa: BLE001
        job["state"] = "error"
        job["error"] = f"{type(exc).__name__}: {exc}"
        logger.exception("job %s crashed", job_id)
    finally:
        job["updated_at"] = time.time()


def _start(source: str, cfg: Config) -> Dict[str, Any]:
    if cfg.is_brand_placeholder:
        raise HTTPException(
            status_code=400,
            detail=(
                "BRAND_NAME is still the placeholder. Set your channel name in config.yaml "
                "(BRAND_NAME: \"Mein Kanal\") and reload this page."
            ),
        )
    job_id = uuid.uuid4().hex[:12]
    with JOBS_LOCK:
        JOBS[job_id] = {
            "id": job_id,
            "source": source,
            "state": "queued",
            "stage": "queued",
            "created_at": time.time(),
            "updated_at": time.time(),
            "out_dir": "",
            "error": "",
            "info": {},
        }
    thread = threading.Thread(target=_run_job, args=(job_id, source, cfg), daemon=True)
    thread.start()
    return {"job_id": job_id, "state": "queued"}


@app.post("/api/jobs")
def create_job(source: str = Form(..., description="YouTube URL")):
    source = (source or "").strip()
    if not source:
        raise HTTPException(status_code=400, detail="Bitte eine YouTube-URL eingeben.")
    return _start(source, get_config())


@app.post("/api/upload")
async def upload(file: UploadFile = File(...)):
    cfg = get_config()
    if not file.filename:
        raise HTTPException(status_code=400, detail="Keine Datei erhalten.")
    suffix = Path(file.filename).suffix.lower()
    if suffix not in {".mp4", ".mkv", ".mov", ".webm", ".m4v"}:
        raise HTTPException(status_code=400, detail=f"Dateityp {suffix} wird nicht unterstützt.")
    target_dir = Path(cfg.source_path) / "input"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"upload-{int(time.time())}{suffix}"
    with target.open("wb") as fh:
        shutil.copyfileobj(file.file, fh)
    return _start(str(target), cfg)


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="unbekannter Job")
    return JSONResponse(job)


@app.get("/api/jobs")
def list_jobs():
    return sorted(JOBS.values(), key=lambda j: j["created_at"], reverse=True)[:20]


@app.get("/api/config")
def config_info():
    cfg = get_config()
    return {
        "brand_name": cfg.brand_name,
        "brand_placeholder": cfg.is_brand_placeholder,
        "dry_run": cfg.dry_run,
        "publish_backend": cfg.publish_backend,
        "emoji_mode": cfg.emoji_mode,
        "caption_y_ratio": cfg.caption_y_ratio,
        "render": [cfg.render_width, cfg.render_height],
        "schedule_times": cfg.schedule_times,
        "max_clips_per_video": cfg.max_clips_per_video,
        "public_base_url": cfg.public_base_url,
    }


def _startup() -> None:
    setup_logging()
    cfg = get_config()
    if cfg.is_brand_placeholder:
        logger.warning(
            "BRAND_NAME is still the placeholder %r - the web form will refuse jobs until you set it "
            "(or pass --brand-name on the CLI).",
            cfg.brand_name,
        )
    logger.info(
        "ClippedAI web UI ready (dry_run=%s, clips served under /media from %s)",
        cfg.dry_run,
        cfg.output_dir,
    )
