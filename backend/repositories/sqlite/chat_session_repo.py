"""SQLite repository for AURA chat sessions and persistent Bloom ScaffoldingState."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from typing import Any

from backend.repositories.sqlite import SqliteBaseRepo


class SqliteChatSessionRepository(SqliteBaseRepo):
    """SQLite implementation of ChatSessionRepo with ScaffoldingState persistence."""

    async def get_owned_session(
        self, session_id: str, user_id: str
    ) -> dict[str, Any] | None:
        async with self.get_conn() as conn:
            await self.init_table(conn)
            cursor = await conn.execute(
                """
                SELECT id, user_id, messages, scaffolding_states, created_at, updated_at
                FROM chat_sessions
                WHERE id = ? AND user_id = ?
                """,
                (str(session_id), str(user_id)),
            )
            row = await cursor.fetchone()
            return self._row_to_dict(row) if row is not None else None

    async def get_owner_id(self, session_id: str) -> tuple[bool, str | None]:
        """Return ``(exists, user_id)`` for session ownership resolution."""
        async with self.get_conn() as conn:
            await self.init_table(conn)
            cursor = await conn.execute(
                "SELECT user_id FROM chat_sessions WHERE id = ?",
                (str(session_id),),
            )
            row = await cursor.fetchone()
            if row is None:
                return False, None
            return True, row["user_id"]

    async def append_turn(
        self,
        session_id: str,
        role: str,
        content: str,
        user_id: str | None = None,
    ) -> None:
        now = time.time()
        entry = {
            "role": role,
            "content": content,
            "timestamp": datetime.now(UTC).isoformat(),
        }
        async with self.write_lock():
            async with self.get_conn() as conn:
                await self.init_table(conn)
                cursor = await conn.execute(
                    "SELECT user_id, messages FROM chat_sessions WHERE id = ?",
                    (str(session_id),),
                )
                row = await cursor.fetchone()
                if row is None:
                    messages = [entry]
                    await conn.execute(
                        """
                        INSERT INTO chat_sessions
                            (id, user_id, messages, scaffolding_states, created_at, updated_at)
                        VALUES (?, ?, ?, '{}', ?, ?)
                        """,
                        (str(session_id), user_id, json.dumps(messages), now, now),
                    )
                else:
                    messages = json.loads(row["messages"] or "[]")
                    messages.append(entry)
                    await conn.execute(
                        """
                        UPDATE chat_sessions
                        SET messages = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (json.dumps(messages), now, str(session_id)),
                    )
                await conn.commit()

    async def recent_turns(self, session_id: str, n: int) -> list[dict[str, Any]]:
        if n <= 0:
            raise ValueError(f"recent_turns: n must be positive, got {n}")
        async with self.get_conn() as conn:
            await self.init_table(conn)
            cursor = await conn.execute(
                "SELECT messages FROM chat_sessions WHERE id = ?",
                (str(session_id),),
            )
            row = await cursor.fetchone()
            if row is None or not row["messages"]:
                return []
            messages = json.loads(row["messages"] or "[]")
            window = messages[-n:]
            return [
                {"role": str(m.get("role", "")), "content": str(m.get("content", ""))}
                for m in window
            ]

    async def get_scaffolding_state(
        self, session_id: str, topic: str = "general"
    ) -> dict[str, Any] | None:
        async with self.get_conn() as conn:
            await self.init_table(conn)
            cursor = await conn.execute(
                "SELECT scaffolding_states FROM chat_sessions WHERE id = ?",
                (str(session_id),),
            )
            row = await cursor.fetchone()
            if row is None or not row["scaffolding_states"]:
                return None
            try:
                states = json.loads(row["scaffolding_states"])
            except json.JSONDecodeError:
                return None
            if isinstance(states, dict):
                val = states.get(topic)
                if isinstance(val, dict):
                    return val
            return None

    async def save_scaffolding_state(
        self,
        session_id: str,
        state: dict[str, Any],
        *,
        user_id: str | None = None,
        topic: str = "general",
    ) -> None:
        now = time.time()
        async with self.write_lock():
            async with self.get_conn() as conn:
                await self.init_table(conn)
                cursor = await conn.execute(
                    "SELECT scaffolding_states FROM chat_sessions WHERE id = ?",
                    (str(session_id),),
                )
                row = await cursor.fetchone()
                if row is None:
                    states = {topic: state}
                    await conn.execute(
                        """
                        INSERT INTO chat_sessions
                            (id, user_id, messages, scaffolding_states, created_at, updated_at)
                        VALUES (?, ?, '[]', ?, ?, ?)
                        """,
                        (str(session_id), user_id, json.dumps(states), now, now),
                    )
                else:
                    try:
                        states = json.loads(row["scaffolding_states"] or "{}")
                        if not isinstance(states, dict):
                            states = {}
                    except json.JSONDecodeError:
                        states = {}
                    states[topic] = state
                    await conn.execute(
                        """
                        UPDATE chat_sessions
                        SET scaffolding_states = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (json.dumps(states), now, str(session_id)),
                    )
                await conn.commit()

    @staticmethod
    def _row_to_dict(row: Any) -> dict[str, Any]:
        msgs_raw = row["messages"]
        messages = json.loads(msgs_raw) if isinstance(msgs_raw, str) else list(msgs_raw or [])
        scaff_raw = row["scaffolding_states"]
        scaff = json.loads(scaff_raw) if isinstance(scaff_raw, str) else dict(scaff_raw or {})
        return {
            "_id": row["id"],
            "id": row["id"],
            "user_id": row["user_id"],
            "messages": messages,
            "scaffolding_states": scaff,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
