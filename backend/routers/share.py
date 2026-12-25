"""Read-only share view of a completed analysis (Plan 3 B8, hardened REC-OPS-01)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from backend.api_common import _reject_job_id_traversal
from backend.auth import UserPrincipal, current_user
from backend.config import get_settings
from backend.database import get_mongodb
from backend.models import SongAnalysisModel
from backend.ratelimit import limiter
from backend.repositories import get_analysis_repo
from backend.schemas import AnalyzeResponse, SongAnalysis

router = APIRouter()


@router.get("/share/{job_id}", response_model=AnalyzeResponse)
@limiter.limit(lambda: get_settings().read_rate_limit)
async def share_analysis(
    request: Request,
    job_id: str,
    principal: Annotated[UserPrincipal | None, Depends(current_user)] = None,
    db=Depends(get_mongodb),
) -> AnalyzeResponse:
    """Read-only share view of a completed analysis (Plan 3 B8).

    Security (REC-OPS-01):
    - Rejects unsafe/traversal ``job_id`` slugs.
    - Enforces ``resolve_readable`` ownership/publicity: anonymous analyses
      (``user_id is None``) and explicitly ``is_public=True`` analyses are
      publicly shareable; private owned analyses return 404 to non-owners.
    - Rate-limited via ``read_rate_limit``.
    """
    _reject_job_id_traversal(job_id)
    requester_user_id = principal.user_id if principal is not None else None
    db_record = await get_analysis_repo(db).resolve_readable(job_id, requester_user_id)
    if not db_record:
        raise HTTPException(status_code=404, detail=f"Analysis {job_id} not found")
    song = SongAnalysisModel.model_validate(db_record)
    analysis = SongAnalysis(
        title=song.title,
        artist=song.artist,
        duration=song.duration,
        key=song.key,
        key_confidence=song.key_confidence,             # P4/P5 confidences
        tempo=song.tempo,
        tempo_confidence=song.tempo_confidence,
        time_signature=song.time_signature,
        time_signature_confidence=song.time_signature_confidence,
        chords=song.chords,
        beats=song.beats,
        sections=song.sections,
        roman=song.roman,
        vibe_palette=song.vibe_palette,
        theory=song.theory,                              # structured object (G2)
        theory_explanation=song.theory_explanation,
        similar_songs=song.similar_songs,               # online recommendations (G4)
    )
    return AnalyzeResponse(
        job_id=job_id,
        status="done",
        analysis=analysis,
        instrument_guide=None,
        audio_url=f"/api/v1/audio/{job_id}",
    )
