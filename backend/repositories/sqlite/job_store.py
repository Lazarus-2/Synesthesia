"""SQLite job state storage replacing Redis in zero-config embedded mode."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from backend.repositories.base import JobStore
from backend.repositories.sqlite import SqliteBaseRepo

logger = logging.getLogger(__name__)


class SqliteJobStore(SqliteBaseRepo, JobStore):
    """SQLite implementation of JobStore with automatic table creation and WAL mode."""

    async def publish_progress(self, job_id: str, payload: dict[str, Any] | str) -> None:
        """No-op pubsub hook for parity with HybridJobStore (progress is read from SQLite)."""
        _ = (job_id, payload)

    async def get_cached_response(self, job_id: str) -> str | None:
        """Get cached finalized JSON response string for a job. Returns None if expired or missing."""
        async with self.get_conn() as conn:
            await self.init_table(conn)
            cursor = await conn.execute(
                "SELECT response, expires_at FROM jobs WHERE job_id = ?",
                (str(job_id),),
            )
            row = await cursor.fetchone()
            if row is None or not row["response"]:
                return None
            expires_at = row["expires_at"]
            if expires_at is not None and float(expires_at) < time.time():
                return None
            resp_raw = row["response"]
            if isinstance(resp_raw, str):
                return resp_raw
            return json.dumps(resp_raw, default=str)

    async def cache_response(
        self, job_id: str, data: dict[str, Any] | str, ttl_s: int = 86400
    ) -> None:
        """Cache the finalized response for a job with an expiration timestamp."""
        now = time.time()
        expires_at = now + ttl_s
        if isinstance(data, str):
            resp_json = data
        else:
            resp_json = json.dumps(data, default=str)

        async with self.write_lock():
            async with self.get_conn() as conn:
                await self.init_table(conn)
                await conn.execute(
                    """
                    INSERT INTO jobs (job_id, status, response, updated_at, expires_at)
                    VALUES (?, 'completed', ?, ?, ?)
                    ON CONFLICT(job_id) DO UPDATE SET
                        status = 'completed',
                        response = excluded.response,
                        updated_at = excluded.updated_at,
                        expires_at = excluded.expires_at
                    """,
                    (str(job_id), resp_json, now, expires_at),
                )
                await conn.commit()

    async def set_progress(self, job_id: str, progress: dict[str, Any] | str) -> None:
        """Record progress state and update heartbeat timestamp."""
        now = time.time()
        if isinstance(progress, str):
            prog_json = progress
            try:
                parsed = json.loads(progress)
                status = parsed.get("status", "processing") if isinstance(parsed, dict) else "processing"
            except json.JSONDecodeError:
                status = "processing"
        else:
            prog_json = json.dumps(progress, default=str)
            status = progress.get("status", "processing")

        async with self.write_lock():
            async with self.get_conn() as conn:
                await self.init_table(conn)
                await conn.execute(
                    """
                    INSERT INTO jobs (job_id, status, progress, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(job_id) DO UPDATE SET
                        status = excluded.status,
                        progress = excluded.progress,
                        updated_at = excluded.updated_at
                    """,
                    (str(job_id), status, prog_json, now),
                )
                await conn.commit()

    async def get_progress(self, job_id: str) -> dict[str, Any] | None:
        """Fetch current progress payload for a job."""
        async with self.get_conn() as conn:
            await self.init_table(conn)
            cursor = await conn.execute(
                "SELECT progress FROM jobs WHERE job_id = ?",
                (str(job_id),),
            )
            row = await cursor.fetchone()
            if row is None or not row["progress"]:
                return None
            prog_raw = row["progress"]
            if isinstance(prog_raw, str):
                try:
                    decoded = json.loads(prog_raw)
                    return decoded if isinstance(decoded, dict) else None
                except json.JSONDecodeError:
                    return None
            return dict(prog_raw)

    async def is_stale(self, job_id: str, timeout_s: int = 300) -> bool:
        """Check if job heartbeat has expired."""
        async with self.get_conn() as conn:
            await self.init_table(conn)
            cursor = await conn.execute(
                "SELECT updated_at, status FROM jobs WHERE job_id = ?",
                (str(job_id),),
            )
            row = await cursor.fetchone()
            if row is None:
                return False
            updated_at = row["updated_at"]
            if not updated_at:
                return False
            return (time.time() - float(updated_at)) > timeout_s

    async def heartbeat(self, job_id: str) -> None:
        """Update heartbeat timestamp for a running job."""
        now = time.time()
        async with self.write_lock():
            async with self.get_conn() as conn:
                await self.init_table(conn)
                await conn.execute(
                    """
                    INSERT INTO jobs (job_id, status, updated_at)
                    VALUES (?, 'processing', ?)
                    ON CONFLICT(job_id) DO UPDATE SET
                        updated_at = excluded.updated_at
                    """,
                    (str(job_id), now),
                )
                await conn.commit()

    async def get_status(self, job_id: str) -> str | None:
        """Fetch current status of a job."""
        async with self.get_conn() as conn:
            await self.init_table(conn)
            cursor = await conn.execute(
                "SELECT status FROM jobs WHERE job_id = ?",
                (str(job_id),),
            )
            row = await cursor.fetchone()
            return str(row["status"]) if row and row["status"] is not None else None

    async def cleanup_expired(self) -> int:
        """Remove jobs where expires_at has passed. Returns count of deleted records."""
        now = time.time()
        async with self.write_lock():
            async with self.get_conn() as conn:
                await self.init_table(conn)
                cursor = await conn.execute(
                    "DELETE FROM jobs WHERE expires_at IS NOT NULL AND expires_at < ?",
                    (now,),
                )
                await conn.commit()
                return cursor.rowcount
