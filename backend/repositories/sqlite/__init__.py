"""SQLite embedded repository layer using aiosqlite with WAL mode and JSON1 indexing.

Provides zero-config local storage for song analyses, user profiles, and job progress.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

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
]


async def init_sqlite_db(
    db_path: str = "synesthesia.db",
    connection: aiosqlite.Connection | None = None,
) -> None:
    """Initialize SQLite database with WAL pragmas, tables, and JSON1 indexes."""
    if connection is not None:
        for pragma in PRAGMAS:
            await connection.execute(pragma)
        for stmt in INIT_STATEMENTS:
            await connection.execute(stmt)
        await connection.commit()
    else:
        async with aiosqlite.connect(db_path) as conn:
            conn.row_factory = aiosqlite.Row
            for pragma in PRAGMAS:
                await conn.execute(pragma)
            for stmt in INIT_STATEMENTS:
                await conn.execute(stmt)
            await conn.commit()


class SqliteBaseRepo:
    """Base SQLite repository providing connection lifecycle and table initialization."""

    def __init__(
        self,
        db_path: str = "synesthesia.db",
        connection: aiosqlite.Connection | None = None,
    ) -> None:
        self.db_path = db_path
        self._shared_conn = connection
        self._memory_conn: aiosqlite.Connection | None = None
        self._initialized = False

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
from backend.repositories.sqlite.job_store import SqliteJobStore
from backend.repositories.sqlite.user_repo import SqliteUserRepository

__all__ = [
    "PRAGMAS",
    "INIT_STATEMENTS",
    "init_sqlite_db",
    "SqliteBaseRepo",
    "SqliteAnalysisRepository",
    "SqliteUserRepository",
    "SqliteJobStore",
]
