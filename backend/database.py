"""Async MongoDB client lifecycle.

Connections are established in :func:`init_mongodb` (called from the FastAPI
``lifespan`` hook) and torn down in :func:`close_mongodb`. Request handlers
get the live database via the :func:`get_mongodb` dependency.

Previously this module had a lazy-init path with module-level globals mutated
on first request, which raced under concurrent first-request load and could
create multiple Motor clients.
"""

from __future__ import annotations

import logging

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from backend.config import get_settings

logger = logging.getLogger(__name__)

_client: AsyncIOMotorClient | None = None
_db: AsyncIOMotorDatabase | None = None


# 90 days in seconds — applied as Mongo TTL on the created_at field of
# transient collections (analyses, failed jobs). Tweak via env if you need
# longer retention for compliance / debugging.
_TTL_SECONDS_90_DAYS = 60 * 60 * 24 * 90


async def _create_indexes(db) -> None:
    """Create all Mongo indexes used by the app. Idempotent — Mongo
    silently no-ops re-creating an identical index."""
    # User lookup by username (login flow) — UNIQUE so concurrent signups can't
    # create duplicate accounts (the endpoint's check-then-insert isn't atomic;
    # the DB constraint is the real guard). Migrate from the original non-unique
    # index, and tolerate failure (a legacy non-unique index or pre-existing
    # duplicate usernames) so startup never breaks.
    try:
        await db.users.create_index("username", unique=True, name="uniq_username")
    except Exception as e:  # noqa: BLE001
        try:
            await db.users.drop_index("username_1")
            await db.users.create_index("username", unique=True, name="uniq_username")
        except Exception:  # noqa: BLE001
            logger.warning(
                "Could not create unique username index (legacy index or duplicate "
                "usernames present — dedupe then retry): %s",
                e,
            )

    # Chat sessions: list/lookup by user; sorted-by-recency.
    await db.chat_sessions.create_index([("user_id", 1), ("created_at", -1)])

    # Song analyses:
    # - file_hash for upload deduplication.
    # - user_id for per-user library filtering (sparse: anonymous uploads
    #   have no owner). See ID-01.
    # - created_at TTL so abandoned analyses age out after 90 days.
    await db.song_analyses.create_index("file_hash", sparse=True)
    # Compound index matching the upload-dedup query shape
    # ({file_hash, analyzer_version}) so it doesn't degrade to a partial scan as
    # multiple analyzer versions accumulate per hash.
    await db.song_analyses.create_index(
        [("file_hash", 1), ("analyzer_version", 1)], sparse=True
    )
    await db.song_analyses.create_index("user_id", sparse=True)
    await db.song_analyses.create_index(
        "created_at",
        expireAfterSeconds=_TTL_SECONDS_90_DAYS,
    )

    # Collections / setlists: list/lookup by owner, sorted-by-recency.
    await db.collections.create_index([("user_id", 1), ("created_at", -1)])

    # Dead-letter queue (failed_jobs): lookup by job_id for triage; TTL on
    # created_at so the collection self-bounds.
    await db.failed_jobs.create_index("job_id")
    await db.failed_jobs.create_index(
        "created_at",
        expireAfterSeconds=_TTL_SECONDS_90_DAYS,
    )


async def init_mongodb() -> None:
    """Connect to MongoDB and create indexes. Idempotent."""
    global _client, _db
    if _db is not None:
        return
    settings = get_settings()
    _client = AsyncIOMotorClient(settings.mongo_uri)
    _db = _client[settings.mongo_db_name]
    await _create_indexes(_db)


async def close_mongodb() -> None:
    """Close the MongoDB client. Idempotent."""
    global _client, _db
    if _client is not None:
        _client.close()
    _client = None
    _db = None


def get_mongodb() -> AsyncIOMotorDatabase | None:
    """FastAPI dependency that returns the initialized database (or None in SQLite mode).

    Raises RuntimeError in MongoDB mode if called before :func:`init_mongodb`.
    """
    settings = get_settings()
    if settings.database_backend == "sqlite":
        return None
    if _db is None:
        raise RuntimeError("MongoDB not initialized. Did the FastAPI lifespan hook run?")
    return _db


async def init_db() -> None:
    """Initialize the configured database backend (MongoDB or SQLite WAL)."""
    settings = get_settings()
    if settings.database_backend == "sqlite":
        from backend.repositories.sqlite import init_sqlite_db

        await init_sqlite_db(settings.sqlite_db_path)
        logger.info("Initialized SQLite WAL backend at %s", settings.sqlite_db_path)
        return
    await init_mongodb()


async def close_db() -> None:
    """Close the configured database backend."""
    settings = get_settings()
    if settings.database_backend == "sqlite":
        return
    await close_mongodb()


# --- Legacy Compatibility Stubs (kept; other modules may still import these) ---
def create_db_and_tables() -> None:
    """Stub to support legacy startup sequences."""


def get_session():
    """Stub to prevent SQL dependency generation issues."""
    yield None


class DummyEngine:
    pass


engine = DummyEngine()
