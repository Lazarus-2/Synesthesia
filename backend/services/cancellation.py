"""Taskiq cooperative cancellation framework and LangGraph resumption tokens.

Provides:
- TaskCancelledError: Exception raised when a background task is cancelled.
- CancellationContext: Listens to Redis Pub/Sub channel ``job:cancel:{job_id}`` and tracks cancellation status.
- CancellationMiddleware: Taskiq middleware checking cancellation tokens before and during execution.
- broadcast_cancellation(job_id): Broadcasts cancellation via Redis Pub/Sub and sets the cancellation cache key.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from taskiq import TaskiqMessage, TaskiqMiddleware, TaskiqResult

from backend.services.cache import cache

logger = logging.getLogger(__name__)

CANCEL_CHANNEL_PREFIX = "job:cancel:"
CANCEL_KEY_PREFIX = "job:cancelled:"


class TaskCancelledError(Exception):
    """Raised when a background task execution is cancelled cooperatively."""


def _cancel_channel(job_id: str) -> str:
    return f"{CANCEL_CHANNEL_PREFIX}{job_id}"


def _cancel_key(job_id: str) -> str:
    return f"{CANCEL_KEY_PREFIX}{job_id}"


async def broadcast_cancellation(job_id: str) -> None:
    """Set the cancellation flag and broadcast across Redis Pub/Sub."""
    # 1. Set key in cache with 24h TTL
    await cache.set(_cancel_key(job_id), "1", ttl_seconds=86400)

    # 2. Publish to Redis Pub/Sub channel if redis client is available and healthy
    channel = _cancel_channel(job_id)
    if cache.redis_client is not None and not cache._breaker_is_open():
        try:
            await cache.redis_client.publish(channel, "cancel")
            logger.info("Broadcasted cancellation on %s", channel)
        except Exception as e:
            cache._trip_breaker(e)
            logger.warning("Failed to publish cancellation to %s: %s", channel, e)

    # 3. Notify any in-process cancellation context
    ctx = _active_contexts.get(job_id)
    if ctx is not None:
        ctx.request_cancel()


_active_contexts: dict[str, CancellationContext] = {}


class CancellationContext:
    """Context manager and listener for job cancellation."""

    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        self._cancelled = False
        self._listener_task: asyncio.Task[None] | None = None
        self._pubsub: Any = None

    def request_cancel(self) -> None:
        """Mark this context as cancelled immediately."""
        self._cancelled = True

    async def is_cancelled(self) -> bool:
        """Check if job has been cancelled in memory or in Redis."""
        if self._cancelled:
            return True
        val = await cache.get(_cancel_key(self.job_id))
        if val == "1":
            self._cancelled = True
            return True
        return False

    async def check(self) -> None:
        """Raise TaskCancelledError if the job has been cancelled."""
        if await self.is_cancelled():
            raise TaskCancelledError(f"Job {self.job_id} was cancelled by user.")

    async def _listen_pubsub(self) -> None:
        if cache.redis_client is None or cache._breaker_is_open():
            return
        channel = _cancel_channel(self.job_id)
        try:
            self._pubsub = cache.redis_client.pubsub()
            await self._pubsub.subscribe(channel)
            async for message in self._pubsub.listen():
                if message and message.get("type") == "message":
                    logger.info("Received cancellation pubsub for job %s", self.job_id)
                    self._cancelled = True
                    break
        except asyncio.CancelledError:
            pass
        except Exception as e:
            cache._trip_breaker(e)
            logger.debug("Pub/sub listener ended for %s: %s", channel, e)
        finally:
            if self._pubsub is not None:
                try:
                    await self._pubsub.unsubscribe(channel)
                    await self._pubsub.close()
                except Exception:
                    pass

    async def __aenter__(self) -> CancellationContext:
        _active_contexts[self.job_id] = self
        # Check initial state
        if await self.is_cancelled():
            return self

        # Start background pub/sub listener
        if cache.redis_client is not None:
            self._listener_task = asyncio.create_task(self._listen_pubsub())
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        _active_contexts.pop(self.job_id, None)
        if self._listener_task is not None:
            self._listener_task.cancel()
            try:
                await self._listener_task
            except asyncio.CancelledError:
                pass
            self._listener_task = None


def get_cancellation_context(job_id: str) -> CancellationContext | None:
    """Retrieve an active in-memory CancellationContext for a job if running."""
    return _active_contexts.get(job_id)


class CancellationMiddleware(TaskiqMiddleware):
    """Taskiq middleware that checks cooperative cancellation tokens."""

    def _extract_job_id(self, message: TaskiqMessage) -> str | None:
        if message.kwargs and "job_id" in message.kwargs:
            return str(message.kwargs["job_id"])
        if message.args and len(message.args) > 0 and isinstance(message.args[0], str):
            return message.args[0]
        return None

    async def pre_execute(self, message: TaskiqMessage) -> TaskiqMessage:
        job_id = self._extract_job_id(message)
        if job_id:
            val = await cache.get(_cancel_key(job_id))
            if val == "1":
                logger.info("Task %s (job %s) cancelled prior to execution", message.task_name, job_id)
                raise TaskCancelledError(f"Job {job_id} was cancelled before execution.")
        return message

    async def post_execute(self, message: TaskiqMessage, result: TaskiqResult[Any]) -> None:
        return

    async def on_error(
        self,
        message: TaskiqMessage,
        result: TaskiqResult[Any],
        exception: BaseException,
    ) -> None:
        if isinstance(exception, TaskCancelledError):
            logger.info("Task %s gracefully stopped due to cancellation: %s", message.task_name, exception)
