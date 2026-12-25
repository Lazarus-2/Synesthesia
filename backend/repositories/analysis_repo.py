"""Repository for the ``song_analyses`` collection."""

from __future__ import annotations

from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase


class AnalysisRepo:
    """Owns reads/writes to ``song_analyses``.

    ``get_owned`` always filters by ``user_id`` so a caller can't read another
    user's analysis by guessing a job_id (ID-01). Pass the caller's own
    ``user_id``; a mismatch (or anonymous doc) returns ``None``.
    """

    def __init__(self, db: AsyncIOMotorDatabase) -> None:
        self._coll = db.song_analyses

    async def get_owned(self, job_id: str, user_id: str) -> dict[str, Any] | None:
        """Return the analysis doc iff it exists AND belongs to ``user_id``."""
        return await self._coll.find_one({"_id": job_id, "user_id": user_id})

    async def get(self, job_id: str) -> dict[str, Any] | None:
        """Return the analysis doc by id with no ownership check.

        Only for explicitly public/read-only paths (e.g. /share). Authenticated
        callers must use ``get_owned``.
        """
        return await self._coll.find_one({"_id": job_id})

    async def get_owner_id(self, job_id: str) -> tuple[bool, str | None]:
        """Return ``(exists, user_id)`` using a lightweight projection."""
        doc = await self._coll.find_one({"_id": job_id}, {"user_id": 1})
        if doc is None:
            return False, None
        return True, doc.get("user_id")

    async def get_by_file_hash(
        self, file_hash: str, analyzer_version: str | None = None
    ) -> dict[str, Any] | None:
        """Find cached analysis by file hash and optional analyzer version."""
        query: dict[str, Any] = {"file_hash": file_hash}
        if analyzer_version is not None:
            query["analyzer_version"] = analyzer_version
        return await self._coll.find_one(query)

    async def list_by_user(
        self,
        user_id: str | None,
        limit: int = 50,
        offset: int = 0,
        projection: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        query: dict[str, Any] = {"user_id": user_id}
        cursor = (
            self._coll.find(query, projection)
            .sort("created_at", -1)
            .skip(offset)
            .limit(limit)
        )
        docs: list[dict[str, Any]] = []
        async for doc in cursor:
            docs.append(doc)
        return docs

    async def count_by_user(self, user_id: str | None) -> int:
        return int(await self._coll.count_documents({"user_id": user_id}))

    async def list_by_ids(
        self,
        job_ids: list[str],
        projection: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        if not job_ids:
            return []
        cursor = self._coll.find({"_id": {"$in": job_ids}}, projection)
        docs: list[dict[str, Any]] = []
        async for doc in cursor:
            docs.append(doc)
        return docs

    async def resolve_readable(
        self, job_id: str, requester_user_id: str | None
    ) -> dict[str, Any] | None:
        """Return the doc the requester is allowed to read, else ``None`` (Phase 6 G1).

        The single ownership rule for every analysis-keyed media/read endpoint:

        - missing doc -> ``None`` (caller returns 404);
        - anonymous doc (``user_id is None``) or explicitly ``is_public=True`` -> readable by anyone;
        - owned doc -> readable only when ``requester_user_id`` matches the
          owner; any mismatch (or anonymous requester) -> ``None``.

        Endpoints map a ``None`` result to 404 (not 403) so an authenticated
        attacker can't use the response to confirm another user's job exists.
        """
        doc = await self.get(job_id)
        if doc is None:
            return None
        owner = doc.get("user_id")
        if owner is None or doc.get("is_public") is True:
            return doc  # anonymous / explicitly public — preserves anon + /share
        if requester_user_id is not None and requester_user_id == owner:
            return doc
        return None

    async def save(self, job_id: str, doc: dict[str, Any]) -> None:
        """Upsert ``doc`` keyed by ``job_id`` via a whole-document replace.

        WARNING — this is DESTRUCTIVE: ``replace_one`` replaces the entire
        document, not just the fields you pass.  Callers MUST supply the
        complete document including ``user_id``, ``status``, and ``file_hash``
        or those fields will be lost on re-save.  The canonical source is
        ``SongAnalysisModel.model_dump(by_alias=True)``.
        """
        await self._coll.replace_one({"_id": job_id}, doc, upsert=True)
