"""Small in-memory job manager for research pipeline runs."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from threading import Lock
from typing import Any
from uuid import uuid4

from main import run_pipeline
from utils.platform import utc_now

from api.schemas import PipelineRunRequest, model_to_dict


@dataclass(slots=True)
class PipelineJob:
    id: str
    request: dict[str, Any]
    status: str = "queued"
    created_at: str = field(default_factory=lambda: utc_now().isoformat())
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None
    result: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "status": self.status,
            "request": self.request,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "error": self.error,
            "result": self.result,
        }


class PipelineJobManager:
    """Submit and track pipeline runs without blocking API requests."""

    def __init__(self, *, max_workers: int = 2, max_history: int = 50) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="pipeline")
        self._jobs: dict[str, PipelineJob] = {}
        self._order: list[str] = []
        self._lock = Lock()
        self._max_history = max_history

    def submit(self, request: PipelineRunRequest) -> PipelineJob:
        job = PipelineJob(id=uuid4().hex, request=model_to_dict(request))
        with self._lock:
            self._jobs[job.id] = job
            self._order.append(job.id)
            self._trim_locked()
        self._executor.submit(self._run, job.id)
        return job

    def get(self, job_id: str) -> PipelineJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list(self) -> list[PipelineJob]:
        with self._lock:
            return [self._jobs[job_id] for job_id in reversed(self._order) if job_id in self._jobs]

    def _run(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job.status = "running"
            job.started_at = utc_now().isoformat()

        try:
            result = run_pipeline(**job.request, verbose=False)
        except Exception as exc:  # noqa: BLE001 - API boundary records the failure.
            with self._lock:
                job = self._jobs[job_id]
                job.status = "failed"
                job.error = str(exc)
                job.finished_at = utc_now().isoformat()
            return

        with self._lock:
            job = self._jobs[job_id]
            job.status = "completed"
            job.result = result
            job.finished_at = utc_now().isoformat()

    def _trim_locked(self) -> None:
        while len(self._order) > self._max_history:
            stale_id = self._order.pop(0)
            self._jobs.pop(stale_id, None)
