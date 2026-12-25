"""Musicology OLAP analytics endpoints powered by hardened DuckDB (REC-ARCH-02)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from backend.auth import UserPrincipal, current_user
from backend.config import get_settings
from backend.database import get_mongodb
from backend.ratelimit import limiter
from backend.services.duckdb_analytics import EmbeddedMusicologyAnalytics

router = APIRouter(tags=["analytics"])


class HarmonicTransitionItem(BaseModel):
    source_chord: str
    target_chord: str
    transition_count: int
    transition_prob_pct: float


class TransitionsResponse(BaseModel):
    backend: str
    transitions: list[HarmonicTransitionItem]
    total: int


class ChordFrequencyItem(BaseModel):
    chord: str
    count: int


class KeyFrequencyItem(BaseModel):
    key: str
    count: int


class TempoStatsSummary(BaseModel):
    avg: float
    min: float
    max: float
    median: float
    count: int
    avg_tempo: float | None = None
    min_tempo: float | None = None
    max_tempo: float | None = None
    median_tempo: float | None = None


class ProgressionNgramItem(BaseModel):
    ngram: str
    count: int


class FrequenciesResponse(BaseModel):
    backend: str
    chords: list[ChordFrequencyItem]
    keys: list[KeyFrequencyItem]
    tempo_stats: TempoStatsSummary
    top_chords: list[ChordFrequencyItem]
    key_distribution: list[KeyFrequencyItem]
    tempo_statistics: TempoStatsSummary
    progression_ngrams: list[ProgressionNgramItem]


async def _build_analytics_engine(
    db: Any, requester_user_id: str | None
) -> tuple[EmbeddedMusicologyAnalytics, bool]:
    """Construct an EmbeddedMusicologyAnalytics instance scoped to the active backend.

    Returns ``(engine, should_scope_in_sql)``.
    """
    settings = get_settings()
    if settings.database_backend == "sqlite" and db is None:
        sqlite_path = Path(settings.sqlite_db_path)
        if not sqlite_path.exists():
            # Ensure schema exists cleanly so DuckDB never crashes on missing file.
            from backend.repositories.sqlite import init_sqlite_db

            await init_sqlite_db(str(sqlite_path))
        engine = await asyncio.to_thread(
            EmbeddedMusicologyAnalytics,
            duckdb_path=settings.duckdb_path,
            sqlite_path=sqlite_path,
        )
        return engine, True

    # MongoDB mode: load readable analyses (owner's + public anonymous) into in-memory DuckDB.
    engine = EmbeddedMusicologyAnalytics(duckdb_path=":memory:")
    if db is not None and hasattr(db, "song_analyses"):
        query: dict[str, Any]
        if requester_user_id is None:
            query = {"user_id": None}
        else:
            query = {"$or": [{"user_id": requester_user_id}, {"user_id": None}]}
        projection = {
            "_id": 1,
            "user_id": 1,
            "title": 1,
            "key": 1,
            "tempo": 1,
            "chords": 1,
            "created_at": 1,
        }
        docs: list[dict[str, Any]] = []
        cursor = db.song_analyses.find(query, projection)
        async for doc in cursor:
            docs.append(doc)
        if docs:
            engine.load_analyses(docs)
    return engine, True


@router.get("/analytics/transitions", response_model=TransitionsResponse)
@limiter.limit(lambda: get_settings().read_rate_limit)
async def get_harmonic_transitions(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    principal: Annotated[UserPrincipal | None, Depends(current_user)] = None,
    db=Depends(get_mongodb),
) -> TransitionsResponse:
    """Return harmonic chord bigram transition probabilities scoped to readable songs."""
    settings = get_settings()
    user_id = principal.user_id if principal is not None else None
    engine, scope_sql = await _build_analytics_engine(db, user_id)
    try:
        transitions = await asyncio.to_thread(
            engine.get_harmonic_transition_matrix,
            limit,
            user_id=user_id,
            scope_to_user=scope_sql,
        )
    finally:
        engine.close()
    items = [HarmonicTransitionItem.model_validate(t) for t in transitions]
    return TransitionsResponse(
        backend=settings.database_backend,
        transitions=items,
        total=len(items),
    )


@router.get("/analytics/frequencies", response_model=FrequenciesResponse)
@limiter.limit(lambda: get_settings().read_rate_limit)
async def get_musicology_frequencies(
    request: Request,
    limit: int = Query(default=20, ge=1, le=200),
    ngram: int = Query(default=2, ge=1, le=6),
    principal: Annotated[UserPrincipal | None, Depends(current_user)] = None,
    db=Depends(get_mongodb),
) -> FrequenciesResponse:
    """Return top chords, key distribution, tempo statistics, and progression n-grams."""
    settings = get_settings()
    user_id = principal.user_id if principal is not None else None
    engine, scope_sql = await _build_analytics_engine(db, user_id)
    try:
        def _query_all() -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
            top_chords = engine.get_top_chords(limit, user_id=user_id, scope_to_user=scope_sql)
            keys = engine.get_key_distribution(user_id=user_id, scope_to_user=scope_sql)
            tempos = engine.get_tempo_statistics(user_id=user_id, scope_to_user=scope_sql)
            ngrams = engine.get_progression_ngrams(
                n=ngram, limit=limit, user_id=user_id, scope_to_user=scope_sql
            )
            return top_chords, keys, tempos, ngrams

        top_chords, keys, tempos, ngrams = await asyncio.to_thread(_query_all)
    finally:
        engine.close()

    chord_items = [ChordFrequencyItem.model_validate(c) for c in top_chords]
    key_items = [KeyFrequencyItem.model_validate(k) for k in keys]
    tempo_summary = TempoStatsSummary.model_validate(tempos)
    ngram_items = [ProgressionNgramItem.model_validate(n) for n in ngrams]

    return FrequenciesResponse(
        backend=settings.database_backend,
        chords=chord_items,
        keys=key_items,
        tempo_stats=tempo_summary,
        top_chords=chord_items,
        key_distribution=key_items,
        tempo_statistics=tempo_summary,
        progression_ngrams=ngram_items,
    )
