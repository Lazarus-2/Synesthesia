"""Taskiq brokers for partitioned background jobs (DEC-05).

Queues
------
- ``ml_broker`` (queue ``audio-ml``, also aliased as ``broker``):
  Heavy ML inference tasks (Demucs stem separation, BTC chords, Basic Pitch).
  Run with bounded concurrency (1-2 workers/tasks) to prevent OOM/CPU thrashing.
- ``general_broker`` (queue ``general``):
  Lightweight I/O, maintenance, and metadata tasks (e.g., disk reaping).
  Run with higher concurrency (e.g., 16).
"""

from __future__ import annotations

import logging
import os

from taskiq import SimpleRetryMiddleware, TaskiqEvents, TaskiqState
from taskiq_redis import ListQueueBroker, RedisAsyncResultBackend

from backend.services.cancellation import CancellationMiddleware

logger = logging.getLogger(__name__)

redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")

result_backend: RedisAsyncResultBackend = RedisAsyncResultBackend(redis_url=redis_url)

ml_broker = (
    ListQueueBroker(url=redis_url, queue_name="audio-ml")
    .with_result_backend(result_backend)
    .with_middlewares(
        CancellationMiddleware(),
        SimpleRetryMiddleware(default_retry_count=3),
    )
)

general_broker = (
    ListQueueBroker(url=redis_url, queue_name="general")
    .with_result_backend(result_backend)
    .with_middlewares(
        CancellationMiddleware(),
        SimpleRetryMiddleware(default_retry_count=3),
    )
)

# Backwards-compatible canonical alias for `backend.worker:broker`.
broker = ml_broker


@ml_broker.on_event(TaskiqEvents.WORKER_STARTUP)
@general_broker.on_event(TaskiqEvents.WORKER_STARTUP)
async def _on_worker_startup(state: TaskiqState) -> None:
    from backend.observability.logging_config import configure_logging
    from backend.observability.tracing import configure_tracing

    configure_logging()
    configure_tracing(service_name="synesthesia-worker")
    logger.info("Taskiq worker started")


@ml_broker.on_event(TaskiqEvents.WORKER_SHUTDOWN)
@general_broker.on_event(TaskiqEvents.WORKER_SHUTDOWN)
async def _on_worker_shutdown(state: TaskiqState) -> None:
    logger.info("Taskiq worker shutdown event received; finishing in-flight jobs")
