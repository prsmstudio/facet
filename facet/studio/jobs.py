"""Small in-memory background job runner for source prep and final renders."""

from __future__ import annotations

import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

ProgressCallback = Callable[[str, float], None]
Work = Callable[[ProgressCallback], dict[str, Any]]


@dataclass
class Job:
    id: str
    kind: str
    status: str = "queued"
    progress: float = 0.0
    stage: str = "Queued"
    message: str | None = None
    result: dict[str, Any] | None = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "progress": round(self.progress, 4),
            "stage": self.stage,
            "message": self.message,
            "result": self.result,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class JobManager:
    def __init__(self, max_workers: int = 2, keep: int = 60) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="facet-studio")
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._keep = keep

    def submit(self, kind: str, work: Work) -> str:
        job = Job(id=uuid.uuid4().hex[:12], kind=kind)
        with self._lock:
            self._prune_locked()
            self._jobs[job.id] = job

        def runner() -> None:
            self._update(job.id, status="running", stage="Starting", progress=0.01)
            try:
                result = work(lambda stage, progress: self._update(job.id, stage=stage, progress=progress))
            except BaseException as exc:  # noqa: BLE001 - report any worker failure to the UI
                if not isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    traceback.print_exc()
                message = str(exc).strip() or exc.__class__.__name__
                if isinstance(exc, SystemExit):
                    message = "The source returned no usable titles."
                self._update(job.id, status="error", message=message, stage="Stopped")
            else:
                self._update(job.id, status="done", stage="Done", progress=1.0, result=result)

        self._executor.submit(runner)
        return job.id

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.to_dict() if job else None

    def _update(self, job_id: str, **changes: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            for key, value in changes.items():
                if key == "progress":
                    value = max(0.0, min(1.0, float(value)))
                setattr(job, key, value)
            job.updated_at = time.time()

    def _prune_locked(self) -> None:
        if len(self._jobs) < self._keep:
            return
        finished = sorted(
            (j for j in self._jobs.values() if j.status in ("done", "error")),
            key=lambda j: j.updated_at,
        )
        for job in finished[: max(1, len(self._jobs) - self._keep + 1)]:
            self._jobs.pop(job.id, None)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
