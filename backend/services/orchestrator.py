"""JobOrchestrator protocol boundary for durable background job execution (DEC-05).

Separates API route handlers from the underlying execution engine so:
- Multi-container production uses ``TaskiqOrchestrator`` (partitioned ``audio-ml`` /
  ``general`` queues over Redis).
- Zero-daemon embedded SQLite mode (``database_backend="sqlite"`` with Redis disabled)
  uses ``AsyncioLocalOrchestrator`` with bounded concurrency and cooperative cancellation.
- Enterprise multi-region Temporal workflows can plug in via ``JobOrchestrator``
  without changing FastAPI handlers or LangGraph nodes.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Protocol, runtime_checkable

from backend.config import get_settings
from backend.services.cancellation import broadcast_cancellation

logger = logging.getLogger(__name__)


@runtime_checkable
class JobOrchestrator(Protocol):
    """Abstract job submission and cancellation boundary."""

    async def enqueue_analysis(
        self,
        *,
        job_id: str,
        youtube_url: str | None,
        audio_path: str | None,
        instrument: str,
        difficulty: str,
        user_id: str | None,
        file_hash: str | None = None,
    ) -> None: ...

    async def cancel_job(self, job_id: str) -> None: ...

    async def shutdown(self) -> None: ...


class TaskiqOrchestrator:
    """Dispatches analysis jobs to the partitioned Taskiq ``audio-ml`` queue."""

    async def enqueue_analysis(
        self,
        *,
        job_id: str,
        youtube_url: str | None,
        audio_path: str | None,
        instrument: str,
        difficulty: str,
        user_id: str | None,
        file_hash: str | None = None,
    ) -> None:
        from backend.tasks import run_analysis_pipeline

        await run_analysis_pipeline.kiq(
            job_id,
            youtube_url,
            audio_path,
            instrument,
            difficulty,
            user_id,
            file_hash,
        )

    async def cancel_job(self, job_id: str) -> None:
        await broadcast_cancellation(job_id)

    async def shutdown(self) -> None:
        return


class AsyncioLocalOrchestrator:
    """In-process bounded asyncio runner for zero-daemon embedded SQLite mode."""

    def __init__(self, max_concurrency: int = 2) -> None:
        self._max_concurrency = max(1, max_concurrency)
        self._semaphores: dict[int, asyncio.Semaphore] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def _semaphore(self) -> asyncio.Semaphore:
        loop_id = id(asyncio.get_running_loop())
        sem = self._semaphores.get(loop_id)
        if sem is None:
            sem = asyncio.Semaphore(self._max_concurrency)
            self._semaphores[loop_id] = sem
        return sem

    async def enqueue_analysis(
        self,
        *,
        job_id: str,
        youtube_url: str | None,
        audio_path: str | None,
        instrument: str,
        difficulty: str,
        user_id: str | None,
        file_hash: str | None = None,
    ) -> None:
        from backend.tasks import execute_analysis_pipeline

        sem = self._semaphore()

        async def _runner() -> None:
            async with sem:
                try:
                    await execute_analysis_pipeline(
                        job_id=job_id,
                        youtube_url=youtube_url,
                        audio_path=audio_path,
                        instrument=instrument,
                        difficulty=difficulty,
                        user_id=user_id,
                        file_hash=file_hash,
                        attempt=1,
                        max_attempts=1,
                    )
                except Exception:
                    logger.debug("Local analysis job %s ended with exception", job_id, exc_info=True)
                finally:
                    self._tasks.pop(job_id, None)

        task = asyncio.create_task(_runner(), name=f"synesthesia-job-{job_id}")
        self._tasks[job_id] = task

    async def cancel_job(self, job_id: str) -> None:
        await broadcast_cancellation(job_id)

    async def shutdown(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()


_taskiq_orchestrator = TaskiqOrchestrator()
_local_orchestrator = AsyncioLocalOrchestrator()


def get_orchestrator() -> JobOrchestrator:
    """Resolve the active JobOrchestrator based on settings."""
    settings = get_settings()
    if settings.orchestrator_mode == "local":
        return _local_orchestrator
    if settings.orchestrator_mode == "taskiq":
        return _taskiq_orchestrator
    if settings.database_backend == "sqlite" and not settings.redis_enabled:
        return _local_orchestrator
    return _taskiq_orchestrator
