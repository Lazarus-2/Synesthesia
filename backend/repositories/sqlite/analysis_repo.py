"""SQLite repository for song analyses with WAL mode and JSON1 indexing."""

from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any

from backend.repositories.base import AnalysisRepository
from backend.repositories.sqlite import SqliteBaseRepo


class SqliteAnalysisRepository(SqliteBaseRepo, AnalysisRepository):
    """SQLite implementation of AnalysisRepository with JSON1 querying."""

    async def get(self, job_id: str) -> dict[str, Any] | None:
        """Alias for get_by_id matching Mongo AnalysisRepo."""
        return await self.get_by_id(job_id)

    async def get_owned(self, job_id: str, user_id: str) -> dict[str, Any] | None:
        """Return the analysis doc iff it exists AND belongs to ``user_id``."""
        async with self.get_conn() as conn:
            await self.init_table(conn)
            cursor = await conn.execute(
                "SELECT id, user_id, created_at, title, data FROM analyses WHERE id = ? AND user_id = ?",
                (str(job_id), str(user_id)),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            return self._row_to_dict(row)

    async def get_owner_id(self, job_id: str) -> tuple[bool, str | None]:
        """Return ``(exists, user_id)`` for ownership enforcement."""
        async with self.get_conn() as conn:
            await self.init_table(conn)
            cursor = await conn.execute(
                "SELECT user_id FROM analyses WHERE id = ?",
                (str(job_id),),
            )
            row = await cursor.fetchone()
            if row is None:
                return False, None
            return True, row["user_id"]

    async def resolve_readable(
        self, job_id: str, requester_user_id: str | None
    ) -> dict[str, Any] | None:
        """Return the doc the requester is allowed to read, else ``None``."""
        doc = await self.get_by_id(job_id)
        if doc is None:
            return None
        owner = doc.get("user_id")
        if owner is None or doc.get("is_public") is True:
            return doc
        if requester_user_id is not None and requester_user_id == owner:
            return doc
        return None

    async def list_by_ids(
        self,
        job_ids: list[str],
        projection: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch multiple analysis summaries by ID."""
        if not job_ids:
            return []
        placeholders = ", ".join("?" for _ in job_ids)
        async with self.get_conn() as conn:
            await self.init_table(conn)
            cursor = await conn.execute(
                f"SELECT id, user_id, created_at, title, data FROM analyses WHERE id IN ({placeholders})",
                tuple(str(jid) for jid in job_ids),
            )
            rows = await cursor.fetchall()
            _ = projection
            return [self._row_to_dict(row) for row in rows]

    async def get_by_id(self, analysis_id: str) -> dict[str, Any] | None:
        """Fetch an analysis record by its ID."""
        async with self.get_conn() as conn:
            await self.init_table(conn)
            cursor = await conn.execute(
                "SELECT id, user_id, created_at, title, data FROM analyses WHERE id = ?",
                (str(analysis_id),),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            return self._row_to_dict(row)

    async def save(
        self,
        analysis: dict[str, Any] | str,
        doc: dict[str, Any] | None = None,
    ) -> None:
        """Insert or replace an analysis record. Supports save(doc) or save(job_id, doc)."""
        if isinstance(analysis, str) and doc is not None:
            payload_src = dict(doc)
            payload_src.setdefault("id", analysis)
            payload_src.setdefault("_id", analysis)
        elif isinstance(analysis, dict):
            payload_src = analysis
        else:
            raise ValueError("save() expects a dict or (job_id, dict)")

        analysis_id = str(payload_src.get("id") or payload_src.get("_id") or "")
        if not analysis_id:
            raise ValueError("Analysis record must contain an 'id' or '_id'")

        user_id = payload_src.get("user_id")
        title = payload_src.get("title")

        created_at_raw = payload_src.get("created_at")
        if isinstance(created_at_raw, datetime):
            created_at = created_at_raw.timestamp()
        elif isinstance(created_at_raw, (int, float)):
            created_at = float(created_at_raw)
        else:
            created_at = time.time()

        # Build comprehensive data payload with JSON-safe values
        if "data" in payload_src and isinstance(payload_src["data"], dict):
            payload = dict(payload_src["data"])
        else:
            payload = dict(payload_src)

        payload["id"] = analysis_id
        payload["_id"] = analysis_id
        if user_id is not None:
            payload["user_id"] = user_id
        if title is not None:
            payload["title"] = title
        payload["created_at"] = created_at

        data_json = json.dumps(payload, default=str)

        async with self.write_lock():
            async with self.get_conn() as conn:
                await self.init_table(conn)
                await conn.execute(
                    """
                    INSERT INTO analyses (id, user_id, created_at, title, data)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        user_id = excluded.user_id,
                        created_at = excluded.created_at,
                        title = excluded.title,
                        data = excluded.data
                    """,
                    (analysis_id, user_id, created_at, title, data_json),
                )
                await conn.commit()

    async def list_by_user(
        self,
        user_id: str | None,
        limit: int = 50,
        offset: int = 0,
        projection: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """List analysis records belonging to a user (or anonymous if None), newest first."""
        _ = projection
        async with self.get_conn() as conn:
            await self.init_table(conn)
            if user_id is None:
                cursor = await conn.execute(
                    """
                    SELECT id, user_id, created_at, title, data
                    FROM analyses
                    WHERE user_id IS NULL
                    ORDER BY created_at DESC
                    LIMIT ? OFFSET ?
                    """,
                    (limit, offset),
                )
            else:
                cursor = await conn.execute(
                    """
                    SELECT id, user_id, created_at, title, data
                    FROM analyses
                    WHERE user_id = ?
                    ORDER BY created_at DESC
                    LIMIT ? OFFSET ?
                    """,
                    (str(user_id), limit, offset),
                )
            rows = await cursor.fetchall()
            return [self._row_to_dict(row) for row in rows]

    async def count_by_user(self, user_id: str | None) -> int:
        """Count total analysis records belonging to a user (or anonymous if None)."""
        async with self.get_conn() as conn:
            await self.init_table(conn)
            if user_id is None:
                cursor = await conn.execute("SELECT count(*) FROM analyses WHERE user_id IS NULL")
            else:
                cursor = await conn.execute(
                    "SELECT count(*) FROM analyses WHERE user_id = ?",
                    (str(user_id),),
                )
            row = await cursor.fetchone()
            return int(row[0]) if row else 0

    async def delete(self, analysis_id: str) -> bool:
        """Delete an analysis record by ID. Returns True if deleted, False if not found."""
        async with self.write_lock():
            async with self.get_conn() as conn:
                await self.init_table(conn)
                cursor = await conn.execute(
                    "DELETE FROM analyses WHERE id = ?",
                    (str(analysis_id),),
                )
                await conn.commit()
                return cursor.rowcount > 0

    async def get_by_file_hash(
        self, file_hash: str, analyzer_version: str | None = None
    ) -> dict[str, Any] | None:
        """Find cached analysis by file hash and optional analyzer version using JSON1 index."""
        async with self.get_conn() as conn:
            await self.init_table(conn)
            if analyzer_version is not None:
                cursor = await conn.execute(
                    """
                    SELECT id, user_id, created_at, title, data 
                    FROM analyses 
                    WHERE json_extract(data, '$.file_hash') = ? 
                      AND json_extract(data, '$.analyzer_version') = ?
                    ORDER BY created_at DESC LIMIT 1
                    """,
                    (file_hash, analyzer_version),
                )
            else:
                cursor = await conn.execute(
                    """
                    SELECT id, user_id, created_at, title, data 
                    FROM analyses 
                    WHERE json_extract(data, '$.file_hash') = ?
                    ORDER BY created_at DESC LIMIT 1
                    """,
                    (file_hash,),
                )
            row = await cursor.fetchone()
            if row is None:
                return None
            return self._row_to_dict(row)

    @staticmethod
    def _row_to_dict(row: Any) -> dict[str, Any]:
        """Convert a database row into an analysis document."""
        data_raw = row["data"]
        result = json.loads(data_raw) if isinstance(data_raw, str) else dict(data_raw or {})
        result["id"] = row["id"]
        result["_id"] = row["id"]
        if row["user_id"] is not None:
            result["user_id"] = row["user_id"]
        if row["title"] is not None:
            result["title"] = row["title"]
        if row["created_at"] is not None and "created_at" not in result:
            result["created_at"] = row["created_at"]
        return result
