"""FastAPI application for the Transform2Shape image-to-3D backend.

Primary endpoints:
    POST /generate       -> validate PNG/JPG (<= 10 MB), enqueue background job, return ID
    GET  /status/{id}    -> pending | processing | done | failed (+ error on failure)
    GET  /model/{id}     -> return generated GLB file
    GET  /model/{id}/stl -> convert GLB to STL via trimesh and return STL file
    GET  /health         -> health check & active provider info

Frontend compatibility aliases (matching lib/api.ts):
    POST /api/v1/generate
    GET  /api/v1/jobs/{job_id}
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel

from config import get_settings
from inference import get_active_provider_name
from jobs import JobRecord, JobStage, job_store

APP_VERSION = "0.1.0"
ALLOWED_CONTENT_TYPES = {"image/png", "image/jpeg", "image/jpg"}
ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg"}
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"

settings = get_settings()

app = FastAPI(
    title="Transform2Shape API",
    version=APP_VERSION,
    description="Convert uploaded PNG/JPG object images into 3D GLB and STL models.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_origin_regex=settings.cors_origin_regex,
    allow_credentials="*" not in settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Length", "Content-Disposition"],
)


class GenerateResponse(BaseModel):
    id: str
    job_id: str
    status: Literal["pending", "processing", "done", "failed"]


class StatusResponse(BaseModel):
    id: str
    status: Literal["pending", "processing", "done", "failed"]
    stage: JobStage
    elapsed_seconds: float
    error: str | None = None
    provider: str
    created_at: str
    completed_at: str | None = None
    glb_url: str | None = None
    stl_url: str | None = None


class HealthResponse(BaseModel):
    status: str
    version: str
    provider: str
    model: str


class FrontendJobResponse(BaseModel):
    job_id: str
    status: Literal["queued", "processing", "completed", "failed"]
    progress: int
    stage: str | None = None
    message: str | None = None
    model_url: str | None = None
    error: str | None = None
    created_at: str | None = None
    completed_at: str | None = None


def _active_model_label() -> str:
    current = get_settings()
    if current.provider == "hf_space":
        return current.hf_space_id or "hf_space"
    if current.provider == "fal_trellis":
        return current.fal_model
    return current.provider


async def _validate_and_save_upload(image: UploadFile, job_id: str) -> Path:
    """Validate PNG/JPG type + magic bytes + max size, then save into storage/uploads/."""
    current = get_settings()
    max_bytes = current.max_upload_bytes

    content_type = (image.content_type or "").split(";")[0].strip().lower()
    if content_type and content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported media type {content_type!r}. "
                "Only PNG and JPG/JPEG images are accepted."
            ),
        )

    suffix = Path(image.filename or "").suffix.lower()
    if suffix and suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported file extension {suffix!r}. "
                "Only .png, .jpg, and .jpeg files are accepted."
            ),
        )

    # Read streamed chunks so uploads larger than MAX_UPLOAD_BYTES fail fast.
    chunks: list[bytes] = []
    total_bytes = 0
    while True:
        chunk = await image.read(1024 * 1024)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > max_bytes:
            max_mb = max_bytes / (1024 * 1024)
            raise HTTPException(
                status_code=413,
                detail=f"Image exceeds maximum allowed size of {max_mb:.0f} MB.",
            )
        chunks.append(chunk)

    if total_bytes == 0:
        raise HTTPException(status_code=400, detail="Uploaded image file is empty.")

    payload = b"".join(chunks)

    if payload.startswith(PNG_MAGIC):
        detected_ext = ".png"
        expected_pil_format = "PNG"
    elif payload.startswith(JPEG_MAGIC):
        detected_ext = ".jpg"
        expected_pil_format = "JPEG"
    else:
        raise HTTPException(
            status_code=400,
            detail="Invalid image bytes. Only valid PNG and JPG/JPEG files are accepted.",
        )

    try:
        with Image.open(io.BytesIO(payload)) as img:
            img.verify()
            if img.format != expected_pil_format:
                raise HTTPException(
                    status_code=400,
                    detail=f"Unsupported image format {img.format!r}. Only PNG and JPG are accepted.",
                )
    except HTTPException:
        raise
    except (UnidentifiedImageError, OSError) as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Corrupted or unreadable PNG/JPG image: {exc}",
        ) from exc

    uploads_dir = current.storage_dir / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    saved_path = uploads_dir / f"{job_id}{detected_ext}"
    saved_path.write_bytes(payload)
    return saved_path


def _require_done_job(job_id: str) -> JobRecord:
    job = job_store.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Generation ID '{job_id}' not found.")

    if job.status == "failed":
        raise HTTPException(
            status_code=409,
            detail=job.error or "Generation failed.",
        )
    if job.status != "done":
        raise HTTPException(
            status_code=409,
            detail=f"Model is not ready yet (current status: {job.status}).",
        )
    if not job.glb_path or not Path(job.glb_path).is_file():
        raise HTTPException(
            status_code=404,
            detail=f"Generated GLB file for '{job_id}' could not be found on disk.",
        )
    return job


api_router = APIRouter()


@api_router.get("/health", response_model=HealthResponse, tags=["System"])
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        version=APP_VERSION,
        provider=get_active_provider_name(),
        model=_active_model_label(),
    )


@api_router.post("/generate", response_model=GenerateResponse, status_code=202, tags=["Generation"])
async def generate(
    background_tasks: BackgroundTasks,
    image: UploadFile = File(..., description="PNG or JPG object image (max 10 MB)"),
) -> GenerateResponse:
    job_id = job_store.new_job_id()
    saved_image = await _validate_and_save_upload(image, job_id)
    record = job_store.create_job(job_id, saved_image)
    background_tasks.add_task(job_store.run_generation_job, job_id)
    return GenerateResponse(id=record.id, job_id=record.id, status=record.status)


@api_router.get("/status/{id}", response_model=StatusResponse, tags=["Generation"])
def status(id: str, request: Request) -> StatusResponse:
    job = job_store.get_job(id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Generation ID '{id}' not found.")

    prefix = "/api" if request.url.path.startswith("/api/") else ""
    return StatusResponse(
        id=job.id,
        status=job.status,
        stage=job.stage,
        elapsed_seconds=job.elapsed_seconds(),
        error=job.error,
        provider=job.provider,
        created_at=job.created_at,
        completed_at=job.completed_at,
        glb_url=f"{prefix}/model/{job.id}" if job.status == "done" else None,
        stl_url=f"{prefix}/model/{job.id}/stl" if job.status == "done" else None,
    )


@api_router.get("/model/{id}", tags=["Models"])
def download_glb(id: str) -> FileResponse:
    job = _require_done_job(id)
    assert job.glb_path is not None
    return FileResponse(
        path=job.glb_path,
        media_type="model/gltf-binary",
        filename=f"{id}.glb",
    )


@api_router.get("/model/{id}/stl", tags=["Models"])
def download_stl(id: str) -> FileResponse:
    _require_done_job(id)
    try:
        stl_path = job_store.get_or_create_stl(id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return FileResponse(
        path=str(stl_path),
        media_type="model/stl",
        filename=f"{id}.stl",
    )


# Expose endpoints both at root (internal service bindings / local uvicorn)
# and under /api (Vercel Services rewrite: /api/(.*) -> backend).
app.include_router(api_router)
app.include_router(api_router, prefix="/api")


# ---------------------------------------------------------------------------
# Frontend compatibility aliases (matches lib/api.ts)
# ---------------------------------------------------------------------------


@app.post("/api/v1/generate", status_code=202, tags=["Frontend Compatibility"])
async def api_v1_generate(
    background_tasks: BackgroundTasks,
    image: UploadFile = File(..., description="PNG or JPG object image (max 10 MB)"),
) -> dict[str, str]:
    created = await generate(background_tasks=background_tasks, image=image)
    return {"job_id": created.job_id}


@app.get("/api/v1/jobs/{job_id}", response_model=FrontendJobResponse, tags=["Frontend Compatibility"])
def api_v1_job_status(job_id: str) -> FrontendJobResponse:
    job = job_store.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")

    status_map: dict[str, Literal["queued", "processing", "completed", "failed"]] = {
        "pending": "queued",
        "processing": "processing",
        "done": "completed",
        "failed": "failed",
    }
    return FrontendJobResponse(
        job_id=job.id,
        status=status_map[job.status],
        progress=100 if job.status in ("done", "failed") else 0,
        stage=job.stage,
        message=job.error if job.status == "failed" else f"{job.stage} ({job.elapsed_seconds():.1f}s)",
        model_url=f"/model/{job.id}" if job.status == "done" else None,
        error=job.error,
        created_at=job.created_at,
        completed_at=job.completed_at,
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host=settings.host, port=settings.port)
