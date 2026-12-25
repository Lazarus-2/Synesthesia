"""SQLite repository for user collections & ordered setlists."""

from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any

from backend.repositories.sqlite import SqliteBaseRepo


class SqliteCollectionRepository(SqliteBaseRepo):
    """SQLite implementation of CollectionRepo with ownership scoping."""

    async def get_owned(self, cid: str, user_id: str) -> dict[str, Any] | None:
        async with self.get_conn() as conn:
            await self.init_table(conn)
            cursor = await conn.execute(
                """
                SELECT id, user_id, name, kind, description, song_ids, created_at, updated_at
                FROM collections
                WHERE id = ? AND user_id = ?
                """,
                (str(cid), str(user_id)),
            )
            row = await cursor.fetchone()
            return self._row_to_dict(row) if row is not None else None

    async def list_owned(
        self, user_id: str, skip: int = 0, limit: int = 50
    ) -> tuple[list[dict[str, Any]], int]:
        async with self.get_conn() as conn:
            await self.init_table(conn)
            count_cur = await conn.execute(
                "SELECT count(*) FROM collections WHERE user_id = ?",
                (str(user_id),),
            )
            count_row = await count_cur.fetchone()
            total = int(count_row[0]) if count_row else 0

            cursor = await conn.execute(
                """
                SELECT id, user_id, name, kind, description, song_ids, created_at, updated_at
                FROM collections
                WHERE user_id = ?
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
                """,
                (str(user_id), int(limit), int(skip)),
            )
            rows = await cursor.fetchall()
            return [self._row_to_dict(r) for r in rows], total

    async def save(self, cid: str | dict[str, Any], doc: dict[str, Any] | None = None) -> None:
        if isinstance(cid, dict) and doc is None:
            payload = dict(cid)
            collection_id = str(payload.get("id") or payload.get("_id") or "")
        else:
            collection_id = str(cid)
            payload = dict(doc or {})
        if not collection_id:
            raise ValueError("Collection must contain an 'id' or '_id'")

        user_id = str(payload.get("user_id") or "")
        name = str(payload.get("name") or "")
        kind = str(payload.get("kind") or "collection")
        description = payload.get("description")
        song_ids = list(payload.get("song_ids") or [])
        created_at = self._to_epoch(payload.get("created_at"))
        updated_at_raw = payload.get("updated_at")
        updated_at = self._to_epoch(updated_at_raw) if updated_at_raw is not None else None

        async with self.write_lock():
            async with self.get_conn() as conn:
                await self.init_table(conn)
                await conn.execute(
                    """
                    INSERT INTO collections
                        (id, user_id, name, kind, description, song_ids, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        user_id = excluded.user_id,
                        name = excluded.name,
                        kind = excluded.kind,
                        description = excluded.description,
                        song_ids = excluded.song_ids,
                        updated_at = excluded.updated_at
                    """,
                    (
                        collection_id,
                        user_id,
                        name,
                        kind,
                        description,
                        json.dumps(song_ids),
                        created_at,
                        updated_at,
                    ),
                )
                await conn.commit()

    async def delete(self, cid: str, user_id: str) -> bool:
        async with self.write_lock():
            async with self.get_conn() as conn:
                await self.init_table(conn)
                cursor = await conn.execute(
                    "DELETE FROM collections WHERE id = ? AND user_id = ?",
                    (str(cid), str(user_id)),
                )
                await conn.commit()
                return cursor.rowcount > 0

    async def update(self, cid: str, user_id: str, fields: dict[str, Any]) -> bool:
        allowed_cols = {"name", "kind", "description", "song_ids"}
        sets: list[str] = []
        params: list[Any] = []
        for key, value in fields.items():
            if key not in allowed_cols:
                continue
            if key == "song_ids":
                sets.append("song_ids = ?")
                params.append(json.dumps(list(value or [])))
            else:
                sets.append(f"{key} = ?")
                params.append(value)

        sets.append("updated_at = ?")
        params.append(time.time())
        params.extend([str(cid), str(user_id)])

        async with self.write_lock():
            async with self.get_conn() as conn:
                await self.init_table(conn)
                cursor = await conn.execute(
                    f"UPDATE collections SET {', '.join(sets)} WHERE id = ? AND user_id = ?",
                    tuple(params),
                )
                await conn.commit()
                return cursor.rowcount > 0

    async def add_song(self, cid: str, user_id: str, job_id: str) -> bool:
        async with self.write_lock():
            async with self.get_conn() as conn:
                await self.init_table(conn)
                cursor = await conn.execute(
                    "SELECT song_ids FROM collections WHERE id = ? AND user_id = ?",
                    (str(cid), str(user_id)),
                )
                row = await cursor.fetchone()
                if row is None:
                    return False
                song_ids = json.loads(row["song_ids"] or "[]")
                if job_id not in song_ids:
                    song_ids.append(job_id)
                await conn.execute(
                    "UPDATE collections SET song_ids = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                    (json.dumps(song_ids), time.time(), str(cid), str(user_id)),
                )
                await conn.commit()
                return True

    async def remove_song(self, cid: str, user_id: str, job_id: str) -> bool:
        async with self.write_lock():
            async with self.get_conn() as conn:
                await self.init_table(conn)
                cursor = await conn.execute(
                    "SELECT song_ids FROM collections WHERE id = ? AND user_id = ?",
                    (str(cid), str(user_id)),
                )
                row = await cursor.fetchone()
                if row is None:
                    return False
                song_ids = [s for s in json.loads(row["song_ids"] or "[]") if s != job_id]
                await conn.execute(
                    "UPDATE collections SET song_ids = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                    (json.dumps(song_ids), time.time(), str(cid), str(user_id)),
                )
                await conn.commit()
                return True

    @staticmethod
    def _to_epoch(val: Any) -> float:
        if isinstance(val, datetime):
            return val.timestamp()
        if isinstance(val, (int, float)):
            return float(val)
        return time.time()

    @staticmethod
    def _row_to_dict(row: Any) -> dict[str, Any]:
        song_ids_raw = row["song_ids"]
        song_ids = json.loads(song_ids_raw) if isinstance(song_ids_raw, str) else list(song_ids_raw or [])
        return {
            "_id": row["id"],
            "id": row["id"],
            "user_id": row["user_id"],
            "name": row["name"],
            "kind": row["kind"],
            "description": row["description"],
            "song_ids": song_ids,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
