"""SQLite repository for user profiles with WAL mode and JSON1 indexing."""

from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any

from backend.repositories.base import UserRepository
from backend.repositories.sqlite import SqliteBaseRepo


class SqliteUserRepository(SqliteBaseRepo, UserRepository):
    """SQLite implementation of UserRepository."""

    async def get(self, user_id: str) -> dict[str, Any] | None:
        """Alias for get_by_id matching Mongo UserRepo."""
        return await self.get_by_id(user_id)

    async def get_by_id(self, user_id: str) -> dict[str, Any] | None:
        """Fetch a user record by their ID."""
        async with self.get_conn() as conn:
            await self.init_table(conn)
            cursor = await conn.execute(
                "SELECT id, email, hashed_password, created_at, profile FROM users WHERE id = ?",
                (str(user_id),),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            return self._row_to_dict(row)

    async def get_by_email(self, email: str) -> dict[str, Any] | None:
        """Fetch a user record by email address."""
        async with self.get_conn() as conn:
            await self.init_table(conn)
            cursor = await conn.execute(
                "SELECT id, email, hashed_password, created_at, profile FROM users WHERE email = ?",
                (str(email),),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            return self._row_to_dict(row)

    async def get_by_username(self, username: str) -> dict[str, Any] | None:
        """Fetch a user record by username from profile JSON1 index."""
        async with self.get_conn() as conn:
            await self.init_table(conn)
            cursor = await conn.execute(
                """
                SELECT id, email, hashed_password, created_at, profile
                FROM users
                WHERE json_extract(profile, '$.username') = ?
                """,
                (str(username),),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            return self._row_to_dict(row)

    async def create_user(self, doc: dict[str, Any]) -> bool:
        """Insert a new user atomically; return False if username already exists."""
        username = doc.get("username")
        if username:
            existing = await self.get_by_username(str(username))
            if existing is not None:
                return False
        try:
            await self.save(doc)
            return True
        except Exception:
            return False

    async def upsert(
        self,
        user_id: str,
        fields: dict[str, Any],
        *,
        defaults_on_insert: dict[str, Any] | None = None,
    ) -> None:
        """Merge mutable ``fields`` onto an existing user or insert with defaults."""
        existing = await self.get_by_id(user_id)
        if existing is None:
            merged: dict[str, Any] = dict(defaults_on_insert or {})
            merged.update({k: v for k, v in fields.items() if k not in ("_id", "id", "created_at")})
            merged["id"] = user_id
            merged["_id"] = user_id
            await self.save(merged)
        else:
            profile = dict(existing.get("profile") or {})
            for k, v in fields.items():
                if k not in ("_id", "id", "created_at", "email", "hashed_password", "password_hash"):
                    profile[k] = v
            updated = dict(existing)
            updated["profile"] = profile
            if "email" in fields:
                updated["email"] = fields["email"]
            if "password_hash" in fields:
                updated["hashed_password"] = fields["password_hash"]
            if "hashed_password" in fields:
                updated["hashed_password"] = fields["hashed_password"]
            await self.save(updated)

    async def save(self, user: dict[str, Any]) -> None:
        """Insert or update a user record."""
        user_id = str(user.get("id") or user.get("_id") or "")
        if not user_id:
            raise ValueError("User record must contain an 'id' or '_id'")

        email = user.get("email")
        hashed_password = user.get("hashed_password") or user.get("password_hash")

        created_at_raw = user.get("created_at")
        if isinstance(created_at_raw, datetime):
            created_at = created_at_raw.timestamp()
        elif isinstance(created_at_raw, (int, float)):
            created_at = float(created_at_raw)
        else:
            created_at = time.time()

        if "profile" in user and isinstance(user["profile"], dict):
            profile_dict = dict(user["profile"])
        else:
            profile_dict = {
                k: v
                for k, v in user.items()
                if k not in ("id", "_id", "email", "hashed_password", "password_hash", "created_at")
            }
        profile_json = json.dumps(profile_dict, default=str)

        async with self.write_lock():
            async with self.get_conn() as conn:
                await self.init_table(conn)
                await conn.execute(
                    """
                    INSERT INTO users (id, email, hashed_password, created_at, profile)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        email = COALESCE(excluded.email, users.email),
                        hashed_password = COALESCE(excluded.hashed_password, users.hashed_password),
                        profile = excluded.profile
                    """,
                    (user_id, email, hashed_password, created_at, profile_json),
                )
                await conn.commit()

    async def delete(self, user_id: str) -> bool:
        """Delete a user record by ID. Returns True if deleted, False if not found."""
        async with self.write_lock():
            async with self.get_conn() as conn:
                await self.init_table(conn)
                cursor = await conn.execute(
                    "DELETE FROM users WHERE id = ?",
                    (str(user_id),),
                )
                await conn.commit()
                return cursor.rowcount > 0

    @staticmethod
    def _row_to_dict(row: Any) -> dict[str, Any]:
        """Convert a database row into a user dictionary."""
        profile_raw = row["profile"]
        profile = json.loads(profile_raw) if isinstance(profile_raw, str) else dict(profile_raw or {})
        result = {
            "id": row["id"],
            "_id": row["id"],
            "email": row["email"],
            "hashed_password": row["hashed_password"],
            "password_hash": row["hashed_password"],
            "created_at": row["created_at"],
            "profile": profile,
        }
        # Flatten profile fields for backward compatibility
        for k, v in profile.items():
            if k not in result:
                result[k] = v
        return result
