"""Background analysis task — extracted from main.py to break the
API<->worker circular import.

``main.py`` used to define ``run_analysis_pipeline`` AND import ``broker``
from ``worker.py``; the worker CLI then imported the whole FastAPI app
(``taskiq worker backend.worker:broker backend.main``) just to register the
task. That made ``main`` <-> ``worker`` a cycle and forced the worker
process to load every route/chain/middleware.

This module owns the task. It imports ``broker`` from ``backend.worker``
(one direction only) and is what both the worker CLI and ``main.py`` import
to find / enqueue the task. It must NOT import ``backend.main``.
"""

from __future__ import annotations

import inspect
import json
import logging
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import NonCallableMock

from taskiq import Context, TaskiqDepends

from backend.config import ANALYZER_VERSION, get_settings
from backend.models import SongAnalysisModel
from backend.repositories import get_analysis_repo
from backend.schemas import AnalyzeResponse, SongAnalysis
from backend.services.job_store import get_job_store
from backend.services.similar_songs import fetch_similar_songs
from backend.tools.synesthesia_colors import get_vibe_palette
from backend.worker import broker, general_broker, ml_broker

logger = logging.getLogger(__name__)


def _clean_audio_title(audio_path: str | None, youtube_url: str | None) -> str:
    """Render a human-friendly song title from the staged path or source URL."""
    if not audio_path:
        return "YouTube Analysis" if youtube_url else "Audio Breakdown"
    stem = Path(audio_path).stem
    if (
        len(stem) > 37
        and stem[8] == "-"
        and stem[13] == "-"
        and stem[18] == "-"
        and stem[23] == "-"
        and stem[36] == "_"
    ):
        stem = stem[37:]
    return stem.replace("_", " ").replace("-", " ").strip().title() or "Audio Breakdown"


async def _write_dlq(
    db: Any,
    *,
    job_id: str,
    payload: dict[str, Any],
    error: BaseException,
    attempt: int,
    max_attempts: int,
) -> None:
    """Persist a permanently-failed job to the dead-letter collection/table."""
    try:
        settings = get_settings()
        if db is None and settings.database_backend == "sqlite":
            from backend.repositories.sqlite import SqliteBaseRepo

            base_repo = SqliteBaseRepo(db_path=settings.sqlite_db_path)
            async with base_repo.write_lock():
                async with base_repo.get_conn() as conn:
                    await base_repo.init_table(conn)
                    await conn.execute(
                        """
                        INSERT INTO failed_jobs
                            (job_id, payload, error, error_type, attempts, max_attempts, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            job_id,
                            json.dumps(payload, default=str),
                            repr(error),
                            type(error).__name__,
                            attempt,
                            max_attempts,
                            time.time(),
                        ),
                    )
                    await conn.commit()
            return

        if db is not None:
            await db.failed_jobs.insert_one(
                {
                    "job_id": job_id,
                    "payload": payload,
                    "error": repr(error),
                    "error_type": type(error).__name__,
                    "attempts": attempt,
                    "max_attempts": max_attempts,
                    "created_at": datetime.now(UTC),
                }
            )
    except Exception:
        logger.exception("DLQ insert failed for job %s", job_id)


@general_broker.task
async def reap_orphaned_media_task() -> dict[str, int]:
    """Delete upload/stem files older than the retention window (Phase 6 G5)."""
    from backend.services.disk_reaper import reap_orphaned_media

    s = get_settings()
    return reap_orphaned_media(
        s.audio_upload_dir,
        s.stems_dir,
        max_age_s=s.media_retention_days * 86400.0,
        now_ts=time.time(),
    )


async def execute_analysis_pipeline(
    job_id: str,
    youtube_url: str | None,
    audio_path: str | None,
    instrument: str,
    difficulty: str,
    user_id: str | None,
    file_hash: str | None = None,
    *,
    attempt: int = 1,
    max_attempts: int = 2,
) -> None:
    """Core analysis pipeline execution shared by Taskiq workers and embedded asyncio runner."""
    import backend.graph.graph as graph_mod

    settings = get_settings()
    is_final_attempt = attempt >= max_attempts

    initial_payload = {
        "job_id": job_id,
        "youtube_url": youtube_url,
        "audio_path": audio_path,
        "instrument": instrument,
        "difficulty": difficulty,
        "user_id": user_id,
        "file_hash": file_hash,
    }
    logger.info(
        "run_analysis_pipeline: job_id=%s attempt=%d/%d backend=%s",
        job_id,
        attempt,
        max_attempts,
        settings.database_backend,
    )

    job_store = get_job_store()

    async def _progress(pct: int, msg: str, status: str = "processing"):
        """Push incremental progress + heartbeat to the unified JobStore."""
        await job_store.set_progress(
            job_id,
            {"job_id": job_id, "status": status, "progress": pct, "message": msg},
        )

    db: Any = None
    if settings.database_backend != "sqlite":
        from backend.database import get_mongodb

        db = get_mongodb()

    analysis_repo = get_analysis_repo(db)

    try:
        existing = await analysis_repo.get(job_id)
    except Exception:
        existing = None

    if existing:
        logger.info("Job %s already complete in DB; idempotent return", job_id)
        cached = await job_store.get_cached_response(job_id)
        if not cached:
            try:
                replay = AnalyzeResponse(
                    job_id=job_id,
                    status="done",
                    analysis=SongAnalysis.model_validate(existing),
                    instrument_guide=None,
                )
                await job_store.cache_response(job_id, replay.model_dump_json())
            except Exception:
                logger.exception("Failed to rebuild cached response for %s", job_id)
        return

    if settings.database_backend == "sqlite" and not getattr(graph_mod, "_get_graph_patched", False):
        # Use AsyncSqliteSaver when running against SQLite unless test patched get_graph.
        default_fn = getattr(graph_mod, "_default_get_graph", None)
        if default_fn is None or graph_mod.get_graph is default_fn:
            graph = await graph_mod.aget_graph()
        else:
            graph = graph_mod.get_graph()
    else:
        graph = graph_mod.get_graph()

    initial_state = {
        "job_id": job_id,
        "youtube_url": youtube_url,
        "audio_path": audio_path,
        "instrument": instrument,
        "difficulty": difficulty,
        "user_id": user_id,
        "errors": [],
        "retries": 0,
    }

    await _progress(0, "Queued for analysis", "queued")

    from backend.services.cancellation import CancellationContext, TaskCancelledError

    try:
        async with CancellationContext(job_id) as cancel_ctx:
            await cancel_ctx.check()

            await _progress(5, "Loading audio…" if audio_path else "Fetching audio…")
            result: dict[str, Any] = initial_state
            emitted: set[str] = set()

            async def _milestone(flag: str, pct: int, msg: str) -> None:
                if flag not in emitted:
                    emitted.add(flag)
                    await _progress(pct, msg)

            checkpoint_config = {"configurable": {"thread_id": job_id}}
            stream_input: dict[str, Any] | None = initial_state
            checkpointer = getattr(graph, "checkpointer", None)
            aget_fn = getattr(checkpointer, "aget", None) if checkpointer is not None else None
            if aget_fn is not None and (
                inspect.iscoroutinefunction(aget_fn)
                or (
                    callable(aget_fn)
                    and not isinstance(checkpointer, NonCallableMock)
                    and not isinstance(aget_fn, NonCallableMock)
                )
            ):
                try:
                    existing_cp = await aget_fn(config=checkpoint_config)
                    if existing_cp is not None:
                        logger.info("Found existing checkpoint for job %s; resuming execution", job_id)
                        stream_input = None
                except Exception as cp_err:
                    logger.warning("Checkpoint lookup failed for job %s: %s; using initial_state", job_id, cp_err)
                    stream_input = initial_state

            # Support both real LangGraph (astream) and mocked test graphs (ainvoke only)
            astream_fn = getattr(graph, "astream", None)
            if astream_fn is not None and (
                inspect.isasyncgenfunction(astream_fn)
                or (
                    callable(astream_fn)
                    and not isinstance(graph, NonCallableMock)
                    and not isinstance(astream_fn, NonCallableMock)
                )
            ):
                async for state in astream_fn(
                    stream_input,
                    config=checkpoint_config,
                    stream_mode="values",
                ):
                    await cancel_ctx.check()
                    result = state
                    if state.get("instrument_guide") is not None or state.get("theory") is not None:
                        await _milestone("llm", 80, "Finalizing analysis…")
                    elif state.get("roman") is not None:
                        await _milestone("roman", 65, "Mapping Roman numerals…")
                        await _milestone("llm_start", 70, "Writing theory & instrument guide…")
                    elif state.get("chords") is not None:
                        await _milestone("features", 55, "Detected chords, key & tempo…")
                    elif state.get("audio_path"):
                        await _milestone("ingested", 30, "Audio ready — extracting features…")
            else:
                result = await graph.ainvoke(initial_state)

        await _progress(80, "Building analysis results...")

        from backend.graph.status import derive_status

        status = derive_status(result)
        errors = result.get("errors", [])
        if status == "failed":
            err_msg = "; ".join(errors) or "Analysis failed"
            await _progress(0, err_msg, "error")
            await job_store.cache_response(
                job_id,
                AnalyzeResponse(job_id=job_id, status="error", error=err_msg).model_dump_json(),
            )
            return

        chords = result.get("chords", [])
        chord_names = [c.chord for c in chords]
        vibe_pal = get_vibe_palette(result.get("key", "C major"), chord_names)

        similar_songs_result = await fetch_similar_songs(
            result.get("title") or _clean_audio_title(audio_path, youtube_url),
            result.get("artist") or ("Local Engine" if audio_path else "YouTube Stream"),
            limit=8,
        )

        analysis = SongAnalysis(
            title=result.get("title") or _clean_audio_title(audio_path, youtube_url),
            artist=result.get("artist") or ("Local Engine" if audio_path else "YouTube Stream"),
            duration=float(chords[-1].end) if chords else 180.0,
            key=result.get("key", "C major"),
            key_confidence=result.get("key_confidence"),
            tempo=result.get("tempo", 120.0),
            tempo_confidence=result.get("tempo_confidence"),
            time_signature=result.get("time_signature", "4/4"),
            time_signature_confidence=result.get("time_signature_confidence"),
            chords=chords,
            beats=result.get("beats", []),
            sections=result.get("sections", []),
            roman=result.get("roman"),
            vibe_palette=vibe_pal,
            theory=result.get("theory"),
            theory_explanation=result.get("theory_explanation"),
            instrument_guides={},
            stems=result.get("stems", {}),
            similar_songs=similar_songs_result,
        )

        await _progress(90, "Saving to database...")

        existing_for_merge = await analysis_repo.get(job_id)
        guides = {}
        if existing_for_merge and "instrument_guides" in existing_for_merge:
            guides = dict(existing_for_merge["instrument_guides"])

        if result.get("instrument_guide"):
            guide_obj = result.get("instrument_guide")
            guides[instrument] = guide_obj.model_dump() if hasattr(guide_obj, "model_dump") else guide_obj

        analysis_record = SongAnalysisModel(
            id=job_id,
            file_hash=file_hash,
            user_id=user_id,
            title=analysis.title,
            artist=analysis.artist,
            duration=analysis.duration,
            key=analysis.key,
            key_confidence=analysis.key_confidence,
            tempo=analysis.tempo,
            tempo_confidence=analysis.tempo_confidence,
            time_signature=analysis.time_signature,
            time_signature_confidence=analysis.time_signature_confidence,
            analyzer_version=ANALYZER_VERSION,
            chords=analysis.chords,
            beats=analysis.beats,
            sections=analysis.sections,
            roman=analysis.roman,
            vibe_palette=analysis.vibe_palette,
            theory_explanation=analysis.theory_explanation,
            theory=analysis.theory,
            instrument_guides=guides,
            stems=analysis.stems,
            similar_songs=analysis.similar_songs,
            status=status,
        )

        await analysis_repo.save(job_id, analysis_record.model_dump(by_alias=True))

        done_response = AnalyzeResponse(
            job_id=job_id,
            status="done",
            analysis=analysis,
            instrument_guide=result.get("instrument_guide"),
            audio_url=f"/api/v1/audio/{job_id}",
        )
        await job_store.cache_response(job_id, done_response.model_dump_json())

    except TaskCancelledError as e:
        logger.info("run_analysis_pipeline: job_id=%s cancelled: %s", job_id, e)
        await _progress(0, "Analysis cancelled by user", "cancelled")
        raise
    except Exception as e:
        err_msg = f"Analysis pipeline crashed: {e}"
        await _progress(0, err_msg, "error")
        try:
            await job_store.cache_response(
                job_id,
                AnalyzeResponse(job_id=job_id, status="error", error=err_msg).model_dump_json(),
            )
        except Exception:
            pass
        if is_final_attempt:
            logger.error(
                "run_analysis_pipeline: job_id=%s exhausted retries (attempt %d/%d)",
                job_id,
                attempt,
                max_attempts,
            )
            await _write_dlq(
                db,
                job_id=job_id,
                payload=initial_payload,
                error=e,
                attempt=attempt,
                max_attempts=max_attempts,
            )
        raise


@ml_broker.task(retry_on_error=True, max_retries=2)
async def run_analysis_pipeline(
    job_id: str,
    youtube_url: str | None,
    audio_path: str | None,
    instrument: str,
    difficulty: str,
    user_id: str | None,
    file_hash: str | None = None,
    *,
    context: Context = TaskiqDepends(),
):
    """Taskiq worker task on the ``audio-ml`` queue executing the analysis pipeline."""
    labels = context.message.labels
    attempt = int(labels.get("_retries", 0)) + 1
    max_attempts = int(labels.get("max_retries", 2))
    await execute_analysis_pipeline(
        job_id=job_id,
        youtube_url=youtube_url,
        audio_path=audio_path,
        instrument=instrument,
        difficulty=difficulty,
        user_id=user_id,
        file_hash=file_hash,
        attempt=attempt,
        max_attempts=max_attempts,
    )


assert run_analysis_pipeline.task_name in broker.get_all_tasks()
