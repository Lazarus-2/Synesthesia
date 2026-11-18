"""Shared API helpers used across more than one router module.

Only helpers needed on BOTH sides of a router split live here. Imports are
restricted to config/auth/database/repositories/services/schemas — never
``backend.main`` or any router module, to avoid import cycles.
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import HTTPException

from backend.auth import UserPrincipal

_SAFE_JOB_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


async def _enforce_owned_read(
    job_id: str,
    principal: UserPrincipal | None,
    db: Any,
    *,
    allow_missing: bool = False,
) -> None:
    """404 when an unauthorized caller requests an OWNED job (Phase 6 G2 / REM-01).

    Enforces canonical ownership semantics:
    - Missing doc -> 404 (or no-op if allow_missing=True)
    - Anonymous doc (owner is None) -> readable by anyone, including token-less callers
    - Owned doc (owner is not None) -> readable ONLY by matching principal.user_id
    """
    if not hasattr(db, "song_analyses"):
        if allow_missing:
            return
        raise HTTPException(status_code=404, detail="Not found")

    doc = await db.song_analyses.find_one({"_id": job_id}, {"user_id": 1})
    if doc is None:
        if allow_missing:
            return
        raise HTTPException(status_code=404, detail="Not found")
    owner = doc.get("user_id")
    if owner is not None:
        if principal is None or principal.user_id != owner:
            raise HTTPException(status_code=404, detail="Not found")


def _reject_job_id_traversal(job_id: str) -> None:
    """Reject a job_id that is not a safe slug/UUID or attempts glob/traversal (REM-02)."""
    if not _SAFE_JOB_ID_RE.fullmatch(job_id) or ".." in job_id:
        raise HTTPException(status_code=404, detail="Not found")
