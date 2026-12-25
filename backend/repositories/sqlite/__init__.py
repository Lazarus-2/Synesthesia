"""SQLite embedded repository layer using aiosqlite with WAL mode and JSON1 indexing.

Provides zero-config local storage for song analyses, user profiles, collections,
chat sessions (including AURA Bloom ScaffoldingState), failed jobs, and job progress.
Includes a per-process single-writer asyncio.Lock guard to eliminate SQLITE_BUSY
contention under concurrent async writes.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite

PRAGMAS: list[str] = [
    "PRAGMA journal_mode=WAL;",
    "PRAGMA synchronous=NORMAL;",
    "PRAGMA busy_timeout=5000;",
    "PRAGMA foreign_keys=ON;",
]

INIT_STATEMENTS: list[str] = [
    # Analyses table
    """
    CREATE TABLE IF NOT EXISTS analyses (
        id TEXT PRIMARY KEY,
        user_id TEXT,
        created_at REAL,
        title TEXT,
        data JSON
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_analyses_user_id ON analyses(user_id);",
    "CREATE INDEX IF NOT EXISTS idx_analyses_created_at ON analyses(created_at);",
    "CREATE INDEX IF NOT EXISTS idx_analyses_data_key ON analyses(json_extract(data, '$.key'));",
    "CREATE INDEX IF NOT EXISTS idx_analyses_data_tempo ON analyses(json_extract(data, '$.tempo'));",
    "CREATE INDEX IF NOT EXISTS idx_analyses_data_artist ON analyses(json_extract(data, '$.artist'));",
    "CREATE INDEX IF NOT EXISTS idx_analyses_data_file_hash ON analyses(json_extract(data, '$.file_hash'));",

    # Users table
    """
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        email TEXT UNIQUE,
        hashed_password TEXT,
        created_at REAL,
        profile JSON
    );
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email ON users(email);",
    "CREATE INDEX IF NOT EXISTS idx_users_created_at ON users(created_at);",
    "CREATE INDEX IF NOT EXISTS idx_users_profile_username ON users(json_extract(profile, '$.username'));",

    # Jobs table
    """
    CREATE TABLE IF NOT EXISTS jobs (
        job_id TEXT PRIMARY KEY,
        status TEXT,
        progress JSON,
        response JSON,
        updated_at REAL,
        expires_at REAL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);",
    "CREATE INDEX IF NOT EXISTS idx_jobs_updated_at ON jobs(updated_at);",
    "CREATE INDEX IF NOT EXISTS idx_jobs_expires_at ON jobs(expires_at);",

    # Collections & setlists table
    """
    CREATE TABLE IF NOT EXISTS collections (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        name TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'collection',
        description TEXT,
        song_ids JSON NOT NULL DEFAULT '[]',
        created_at REAL NOT NULL,
        updated_at REAL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_collections_user_created ON collections(user_id, created_at DESC);",

    # Chat sessions + AURA ScaffoldingState table
    """
    CREATE TABLE IF NOT EXISTS chat_sessions (
        id TEXT PRIMARY KEY,
        user_id TEXT,
        messages JSON NOT NULL DEFAULT '[]',
        scaffolding_states JSON NOT NULL DEFAULT '{}',
        created_at REAL NOT NULL,
        updated_at REAL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_chat_sessions_user_created ON chat_sessions(user_id, created_at DESC);",

    # Dead-letter queue for failed jobs
    """
    CREATE TABLE IF NOT EXISTS failed_jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT NOT NULL,
        payload JSON NOT NULL,
        error TEXT,
        error_type TEXT,
        attempts INTEGER,
        max_attempts INTEGER,
        created_at REAL NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_failed_jobs_job_id ON failed_jobs(job_id);",
]

# Per-process single-writer locks keyed by (event_loop_id, resolved_db_path).
_WRITE_LOCKS: dict[tuple[int, str], asyncio.Lock] = {}


def get_write_lock(db_path: str) -> asyncio.Lock:
    """Return the per-process single-writer asyncio.Lock for *db_path* on the running loop."""
    loop = asyncio.get_running_loop()
    norm = ":memory:" if db_path == ":memory:" else str(Path(db_path).resolve())
    key = (id(loop), norm)
    lock = _WRITE_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _WRITE_LOCKS[key] = lock
    return lock


async def init_sqlite_db(
    db_path: str = "synesthesia.db",
    connection: aiosqlite.Connection | None = None,
) -> None:
    """Initialize SQLite database with WAL pragmas, tables, and JSON1 indexes."""
    if connection is not None:
        async with get_write_lock(db_path):
            for pragma in PRAGMAS:
                await connection.execute(pragma)
            for stmt in INIT_STATEMENTS:
                await connection.execute(stmt)
            await connection.commit()
    else:
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        async with get_write_lock(db_path):
            async with aiosqlite.connect(db_path) as conn:
                conn.row_factory = aiosqlite.Row
                for pragma in PRAGMAS:
                    await conn.execute(pragma)
                for stmt in INIT_STATEMENTS:
                    await conn.execute(stmt)
                await conn.commit()


class SqliteBaseRepo:
    """Base SQLite repository providing connection lifecycle, single-writer lock, and schema init."""

    def __init__(
        self,
        db_path: str = "synesthesia.db",
        connection: aiosqlite.Connection | None = None,
    ) -> None:
        self.db_path = db_path
        self._shared_conn = connection
        self._memory_conn: aiosqlite.Connection | None = None
        self._initialized = False
        self._instance_write_locks: dict[int, asyncio.Lock] = {}

    @asynccontextmanager
    async def write_lock(self) -> AsyncIterator[None]:
        """Acquire single-writer asyncio.Lock for writes to this SQLite target."""
        if self.db_path == ":memory:":
            loop_id = id(asyncio.get_running_loop())
            lock = self._instance_write_locks.get(loop_id)
            if lock is None:
                lock = asyncio.Lock()
                self._instance_write_locks[loop_id] = lock
        else:
            lock = get_write_lock(self.db_path)
        async with lock:
            yield

    @asynccontextmanager
    async def get_conn(self) -> AsyncIterator[aiosqlite.Connection]:
        """Provide an active aiosqlite.Connection with WAL pragmas applied."""
        if self._shared_conn is not None:
            yield self._shared_conn
        elif self.db_path == ":memory:":
            if self._memory_conn is None:
                self._memory_conn = await aiosqlite.connect(":memory:")
                self._memory_conn.row_factory = aiosqlite.Row
                for pragma in PRAGMAS:
                    await self._memory_conn.execute(pragma)
            yield self._memory_conn
        else:
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
            conn = await aiosqlite.connect(self.db_path)
            conn.row_factory = aiosqlite.Row
            for pragma in PRAGMAS:
                await conn.execute(pragma)
            try:
                yield conn
            finally:
                await conn.close()

    async def init_table(self, conn: aiosqlite.Connection | None = None) -> None:
        """Ensure schema and JSON1 indexes are created."""
        if self._initialized:
            return
        if conn is not None:
            for stmt in INIT_STATEMENTS:
                await conn.execute(stmt)
            await conn.commit()
            self._initialized = True
        else:
            async with self.write_lock():
                async with self.get_conn() as c:
                    for stmt in INIT_STATEMENTS:
                        await c.execute(stmt)
                    await c.commit()
                    self._initialized = True

    async def close(self) -> None:
        """Close any cached in-memory database connection."""
        if self._memory_conn is not None:
            await self._memory_conn.close()
            self._memory_conn = None


from backend.repositories.sqlite.analysis_repo import SqliteAnalysisRepository
from backend.repositories.sqlite.chat_session_repo import SqliteChatSessionRepository
from backend.repositories.sqlite.collection_repo import SqliteCollectionRepository
from backend.repositories.sqlite.job_store import SqliteJobStore
from backend.repositories.sqlite.user_repo import SqliteUserRepository

__all__ = [
    "PRAGMAS",
    "INIT_STATEMENTS",
    "get_write_lock",
    "init_sqlite_db",
    "SqliteBaseRepo",
    "SqliteAnalysisRepository",
    "SqliteChatSessionRepository",
    "SqliteCollectionRepository",
    "SqliteUserRepository",
    "SqliteJobStore",
]
