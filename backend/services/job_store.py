"""Unified job state interface (Plan 2 A2).

Before this module, progress lived in Redis (fast, ephemeral) and the
final result lived in MongoDB (durable, queryable). Endpoints knew about
both stores directly, the SSE timeout was hardcoded, and worker
heartbeats were ad-hoc.

This module collapses that into a single :class:`JobStore` interface so
endpoints and the analysis task talk to *one* thing for the lifecycle of a
job. The default implementation (:class:`HybridJobStore`) routes
in-progress state to Redis and persistence to Mongo internally, so we
keep the original locality benefits without forcing endpoints to know
about the split.

Lifecycle
---------
    set_progress() ──repeatedly─→ get_progress() (SSE polls)
                                       │
                                       ▼
    heartbeat() ─periodically─→ is_stale() ── True ──→ progress="error"
                                       │
                                       ▼
                                finalize() ──→ get_result() (cache hits)

FT-03: progress and result live under *distinct* Redis keys:
    ``song:analysis:{job_id}:progress``  — ephemeral worker updates
    ``song:analysis:{job_id}:result``    — finalized AnalyzeResponse JSON
    ``song:analysis:{job_id}:hb``        — heartbeat timestamp

The ``JobStore`` is process-shared, not per-request — get the singleton
via :func:`get_job_store`.
"""

from __future__ import annotations

import inspect
import json
import logging
import time
from typing import Protocol, runtime_checkable

from backend.services.cache import cache

logger = logging.getLogger(__name__)


# Default heartbeat staleness window. If a job's last heartbeat is older
# than this, ``is_stale()`` reports True so the SSE handler can surface
# "worker likely crashed" instead of waiting indefinitely.
#
# Sized generously (5 minutes) because the yt-dlp download stage doesn't
# tick the heartbeat from inside its own progress callback — a HLS-fragment
# download for a typical 4-minute song can stretch past 60s without any
# JobStore writes, which was firing a spurious WORKER_STALE error in the
# SSE consumer while the worker was actually fine. The downstream ML
# stages (chord/key/beat) each take well under 30s, so genuine worker
# crashes still surface within the 5-minute envelope.
DEFAULT_HEARTBEAT_TIMEOUT_S = 5 * 60

# How long progress entries live in Redis before automatic eviction. Longer
# than any plausible analysis so a slow LLM doesn't lose its progress.
DEFAULT_PROGRESS_TTL_S = 24 * 60 * 60


def _progress_key(job_id: str) -> str:
    return f"song:analysis:{job_id}:progress"


def _result_key(job_id: str) -> str:
    return f"song:analysis:{job_id}:result"


def _heartbeat_key(job_id: str) -> str:
    return f"song:analysis:{job_id}:hb"


def _progress_channel(job_id: str) -> str:
    return f"job:progress:{job_id}"


def _owner_key(job_id: str) -> str:
    return f"song:analysis:{job_id}:owner"


@runtime_checkable
class JobStore(Protocol):
    """Storage interface for job lifecycle state."""

    async def set_progress(self, job_id: str, payload: dict) -> None: ...
    async def get_progress(self, job_id: str) -> dict | None: ...
    async def heartbeat(self, job_id: str) -> None: ...
    async def is_stale(self, job_id: str, *, timeout_s: int = DEFAULT_HEARTBEAT_TIMEOUT_S) -> bool: ...
    async def cache_response(self, job_id: str, response_json: str) -> None: ...
    async def get_cached_response(self, job_id: str) -> str | None: ...
    async def publish_progress(self, job_id: str, payload: dict | str) -> None: ...


class HybridJobStore:
    """Redis-backed progress + heartbeats; result responses live behind the
    same cache layer (which also fronts MongoDB on cache miss in the
    endpoint).

    FT-03: progress and result are stored under distinct keys so
    ``cache_response`` no longer clobbers the in-flight progress payload.

    Why not stuff the durable result here too?
    ------------------------------------------
    Final analysis records live in Mongo via :class:`SongAnalysisModel` —
    that storage is queryable, indexed (Plan 2 E1), and TTL'd. Layering a
    second persistence path through this interface would obscure that
    canonical location and double the surface area. The endpoint pattern
    is: read progress from job_store; read final from Mongo via the
    existing ``song_analyses`` collection; cache the latter via
    :meth:`cache_response` for fast subsequent GETs.
    """

    async def publish_progress(self, job_id: str, payload: dict | str) -> None:
        """Publish serialized progress or terminal result to Redis Pub/Sub."""
        serialized = payload if isinstance(payload, str) else json.dumps(payload)
        redis_client = getattr(cache, "redis_client", None)
        breaker_open = getattr(cache, "_breaker_is_open", lambda: False)()
        if redis_client is not None and not breaker_open:
            try:
                await redis_client.publish(_progress_channel(job_id), serialized)
            except Exception as e:
                trip_breaker = getattr(cache, "_trip_breaker", None)
                if callable(trip_breaker):
                    trip_breaker(e)
                logger.debug("Failed to publish progress on channel %s: %s", _progress_channel(job_id), e)

    async def set_progress(self, job_id: str, payload: dict) -> None:
        serialized = json.dumps(payload)
        await cache.set(
            _progress_key(job_id), serialized, ttl_seconds=DEFAULT_PROGRESS_TTL_S
        )
        # Every progress write is itself a heartbeat — the worker is alive.
        await self.heartbeat(job_id)
        # Publish reactively over Redis Pub/Sub
        await self.publish_progress(job_id, serialized)

    async def get_progress(self, job_id: str) -> dict | None:
        raw = await cache.get(_progress_key(job_id))
        if not raw:
            return None
        try:
            decoded = json.loads(raw)
            if not isinstance(decoded, dict):
                return None
            return decoded
        except json.JSONDecodeError:
            logger.warning("malformed progress payload for job %s", job_id)
            return None

    async def heartbeat(self, job_id: str) -> None:
        await cache.set(
            _heartbeat_key(job_id), str(time.time()), ttl_seconds=DEFAULT_PROGRESS_TTL_S
        )

    async def is_stale(
        self, job_id: str, *, timeout_s: int = DEFAULT_HEARTBEAT_TIMEOUT_S
    ) -> bool:
        raw = await cache.get(_heartbeat_key(job_id))
        if not raw:
            # No heartbeat yet → not stale, just not started.
            return False
        try:
            last = float(raw)
        except ValueError:
            return False
        return (time.time() - last) > timeout_s

    async def cache_response(self, job_id: str, response_json: str) -> None:
        await cache.set(
            _result_key(job_id), response_json, ttl_seconds=DEFAULT_PROGRESS_TTL_S
        )
        await self.publish_progress(job_id, response_json)

    async def get_cached_response(self, job_id: str) -> str | None:
        return await cache.get(_result_key(job_id))

    async def set_owner(self, job_id: str, user_id: str | None) -> None:
        if user_id is None:
            return
        await cache.set(_owner_key(job_id), user_id, ttl_seconds=DEFAULT_PROGRESS_TTL_S)

    async def get_owner(self, job_id: str) -> str | None:
        raw = await cache.get(_owner_key(job_id))
        return raw if isinstance(raw, str) and raw else None


# Process-singleton — endpoints and the worker task both fetch via this.
_singleton: HybridJobStore = HybridJobStore()
_sqlite_store: object | None = None
_sqlite_store_path: str | None = None
_test_override: JobStore | None = None


def get_job_store() -> JobStore:
    global _sqlite_store, _sqlite_store_path
    if _test_override is not None:
        return _test_override
    from backend.config import get_settings

    settings = get_settings()
    if settings.database_backend == "sqlite":
        if _sqlite_store is None or _sqlite_store_path != settings.sqlite_db_path:
            from backend.repositories.sqlite.job_store import SqliteJobStore

            _sqlite_store = SqliteJobStore(db_path=settings.sqlite_db_path)
            _sqlite_store_path = settings.sqlite_db_path
        return _sqlite_store  # type: ignore[return-value]
    return _singleton


def set_job_store_for_tests(store: JobStore | None) -> None:
    """Override the singleton from a test fixture. No-op in production code."""
    global _test_override
    _test_override = store


async def set_job_owner(job_id: str, user_id: str | None) -> None:
    """Persist queued job ownership before analysis finishes writing to the DB."""
    if user_id is None:
        return
    store = get_job_store()
    setter = getattr(store, "set_owner", None)
    if callable(setter):
        res = setter(job_id, user_id)
        if inspect.isawaitable(res):
            await res
        return
    if type(store).__name__ == "SqliteJobStore" and hasattr(store, "cache_response"):
        res = store.cache_response(f"__owner__:{job_id}", user_id)
        if inspect.isawaitable(res):
            await res


async def get_job_owner(job_id: str) -> str | None:
    """Fetch queued job owner user_id if recorded, else None."""
    store = get_job_store()
    getter = getattr(store, "get_owner", None)
    if callable(getter):
        res = getter(job_id)
        if inspect.isawaitable(res):
            res = await res
        return res if isinstance(res, str) and res else None
    if type(store).__name__ == "SqliteJobStore" and hasattr(store, "get_cached_response"):
        res = store.get_cached_response(f"__owner__:{job_id}")
        if inspect.isawaitable(res):
            res = await res
        return res if isinstance(res, str) and res else None
    return None
