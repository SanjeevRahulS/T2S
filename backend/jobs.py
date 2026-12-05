"""Background job management, persistence, real stages, and GLB-to-STL conversion."""

from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import trimesh

from config import get_settings
from inference import generate_glb, get_active_provider_name
from inference.base import stage_callback_scope

JobStatus = Literal["pending", "processing", "done", "failed"]
JobStage = Literal[
    "queued",
    "waiting for provider",
    "generating",
    "converting",
    "done",
    "failed",
]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class JobRecord:
    """Metadata and artifact paths for a single image-to-3D generation job."""

    id: str
    status: JobStatus
    stage: JobStage
    provider: str
    input_path: str
    glb_path: str | None = None
    stl_path: str | None = None
    error: str | None = None
    created_at: str = ""
    completed_at: str | None = None
    created_at_ts: float = 0.0
    completed_at_ts: float | None = None

    def elapsed_seconds(self) -> float:
        end_ts = self.completed_at_ts if self.completed_at_ts is not None else time.time()
        return round(max(0.0, end_ts - self.created_at_ts), 2)


class JobStore:
    """Thread-safe job registry backed by JSON files in ``backend/storage/jobs/``."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, JobRecord] = {}
        self._load_existing()

    def _jobs_dir(self) -> Path:
        jobs_dir = get_settings().storage_dir / "jobs"
        jobs_dir.mkdir(parents=True, exist_ok=True)
        return jobs_dir

    def _job_file(self, job_id: str) -> Path:
        return self._jobs_dir() / f"{job_id}.json"

    def _save_locked(self, record: JobRecord) -> None:
        target = self._job_file(record.id)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(asdict(record), indent=2), encoding="utf-8")
        tmp.replace(target)

    def _load_existing(self) -> None:
        jobs_dir = self._jobs_dir()
        for path in jobs_dir.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                # Backfill new fields for jobs saved by earlier server versions.
                data.setdefault(
                    "stage",
                    "done" if data.get("status") == "done" else "failed",
                )
                data.setdefault("created_at_ts", time.time())
                data.setdefault("completed_at_ts", None)
                record = JobRecord(**data)
                if record.status in ("pending", "processing"):
                    record.status = "failed"
                    record.stage = "failed"
                    record.error = "Server restarted before generation completed."
                    record.completed_at = _utc_now_iso()
                    record.completed_at_ts = time.time()
                    self._save_locked(record)
                self._jobs[record.id] = record
            except Exception:
                continue

    def create_job(self, job_id: str, input_path: Path) -> JobRecord:
        record = JobRecord(
            id=job_id,
            status="pending",
            stage="queued",
            provider=get_active_provider_name(),
            input_path=str(input_path),
            created_at=_utc_now_iso(),
            created_at_ts=time.time(),
        )
        with self._lock:
            self._jobs[record.id] = record
            self._save_locked(record)
        return record

    def new_job_id(self) -> str:
        return uuid.uuid4().hex

    def get_job(self, job_id: str) -> JobRecord | None:
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                return None
            return JobRecord(**asdict(record))

    def _update_job(
        self,
        job_id: str,
        *,
        status: JobStatus | None = None,
        stage: JobStage | None = None,
        glb_path: str | None = None,
        stl_path: str | None = None,
        error: str | None = None,
        completed_at: str | None = None,
        completed_at_ts: float | None = None,
    ) -> None:
        with self._lock:
            record = self._jobs[job_id]
            if status is not None:
                record.status = status
            if stage is not None:
                record.stage = stage
            if glb_path is not None:
                record.glb_path = glb_path
            if stl_path is not None:
                record.stl_path = stl_path
            if error is not None:
                record.error = error
            if completed_at is not None:
                record.completed_at = completed_at
            if completed_at_ts is not None:
                record.completed_at_ts = completed_at_ts
            self._save_locked(record)

    def run_generation_job(self, job_id: str) -> None:
        """Execute inference in a background worker thread and record real stages."""
        job = self.get_job(job_id)
        if job is None:
            return

        valid_stages = {"queued", "waiting for provider", "generating", "converting"}

        def _on_stage(next_stage: str) -> None:
            if next_stage in valid_stages:
                self._update_job(job_id, stage=next_stage)  # type: ignore[arg-type]

        self._update_job(job_id, status="processing", stage="waiting for provider")
        try:
            with stage_callback_scope(_on_stage):
                glb_path = generate_glb(job.input_path)
            self._update_job(
                job_id,
                status="done",
                stage="done",
                glb_path=glb_path,
                completed_at=_utc_now_iso(),
                completed_at_ts=time.time(),
            )
        except Exception as exc:
            self._update_job(
                job_id,
                status="failed",
                stage="failed",
                error=str(exc) or exc.__class__.__name__,
                completed_at=_utc_now_iso(),
                completed_at_ts=time.time(),
            )

    def get_or_create_stl(self, job_id: str) -> Path:
        """Convert the job's saved GLB to binary STL with trimesh and return its path."""
        job = self.get_job(job_id)
        if job is None:
            raise FileNotFoundError(f"Job '{job_id}' not found.")
        if not job.glb_path or not Path(job.glb_path).is_file():
            raise FileNotFoundError(f"GLB file for job '{job_id}' is missing.")

        if job.stl_path and Path(job.stl_path).is_file():
            return Path(job.stl_path)

        glb_path = Path(job.glb_path)
        models_dir = get_settings().storage_dir / "models"
        models_dir.mkdir(parents=True, exist_ok=True)
        stl_path = models_dir / f"{job_id}.stl"
        temp_stl = stl_path.with_suffix(".stl.part")

        try:
            loaded = trimesh.load(str(glb_path))
            mesh = loaded.to_mesh() if isinstance(loaded, trimesh.Scene) else loaded
            if not isinstance(mesh, trimesh.Trimesh) or mesh.is_empty or len(mesh.faces) == 0:
                raise ValueError("Loaded GLB contains no convertible triangle geometry.")

            stl_bytes = mesh.export(file_type="stl")
            if not stl_bytes:
                raise ValueError("trimesh produced an empty STL export.")

            if isinstance(stl_bytes, str):
                temp_stl.write_text(stl_bytes, encoding="utf-8")
            else:
                temp_stl.write_bytes(stl_bytes)
            temp_stl.replace(stl_path)
        except Exception as exc:
            temp_stl.unlink(missing_ok=True)
            raise RuntimeError(f"Failed to convert GLB to STL: {exc}") from exc

        self._update_job(job_id, stl_path=str(stl_path))
        return stl_path


job_store = JobStore()
