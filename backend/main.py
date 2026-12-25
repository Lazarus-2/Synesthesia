"""
FastAPI entry point for the Synesthesia Engine.
Implements high-concurrency MongoDB persistent storage via Motor, cached session handling,
multipart audio uploads, and AI Assistant routes.

Run with:
    uvicorn backend.main:app --reload
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.params import Depends as DependsParam
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel
from slowapi.errors import RateLimitExceeded
from sse_starlette.sse import EventSourceResponse, ServerSentEvent
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

# Allowed audio file extensions (lower-cased, without leading dot).
ALLOWED_AUDIO_EXTENSIONS = frozenset({"mp3", "wav", "m4a", "flac", "ogg", "aac", "opus"})

# Magic-byte signatures for common audio formats. Each entry is (offset, signature).
# Used to validate that the uploaded bytes actually look like audio, regardless of
# the client-supplied Content-Type (which is trivially spoofable).
_AUDIO_MAGIC_PATTERNS: tuple[tuple[int, bytes], ...] = (
    (0, b"ID3"),  # MP3 with ID3 tag
    (0, b"\xff\xfb"),  # MP3 MPEG-1 Layer 3
    (0, b"\xff\xf3"),  # MP3 MPEG-2 Layer 3
    (0, b"\xff\xf2"),  # MP3 MPEG-2.5 Layer 3
    (0, b"RIFF"),  # WAV (also AVI; downstream librosa rejects non-audio RIFFs)
    (0, b"fLaC"),  # FLAC
    (0, b"OggS"),  # OGG (Vorbis / Opus)
    (4, b"ftyp"),  # MP4 / M4A (offset 4)
)


def _safe_audio_filename(job_id: str, original: str | None) -> str:
    """Derive a path-safe filename for an upload.

    Strips any directory components from the client-supplied filename,
    rejects unrecognised extensions, and prefixes with the job ID for uniqueness.
    """
    base = Path(original or "upload").name  # strips ../, paths, NUL
    ext = base.rsplit(".", 1)[-1].lower() if "." in base else ""
    if ext not in ALLOWED_AUDIO_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported audio extension '.{ext}'. "
            f"Allowed: {', '.join(sorted(ALLOWED_AUDIO_EXTENSIONS))}.",
        )
    return f"{job_id}_{base}"


def _is_audio_magic(head: bytes) -> bool:
    """Return True if the byte prefix matches a known audio container signature."""
    for offset, sig in _AUDIO_MAGIC_PATTERNS:
        if head[offset : offset + len(sig)] == sig:
            return True
    return False


import taskiq_fastapi

from backend.api_common import _enforce_owned_read
from backend.auth import UserPrincipal, current_user, require_user
from backend.chains.aura_agent import get_scaffolding_state, run_aura, stream_aura
from backend.chains.aura_tools import current_user_id
from backend.config import ANALYZER_VERSION, get_settings
from backend.database import close_db, get_mongodb, init_db
from backend.models import SongAnalysisModel
from backend.ratelimit import get_client_ip, limiter
from backend.repositories import (
    get_analysis_repo,
    get_chat_session_repo,
    get_user_repo,
)
from backend.routers.analytics import router as analytics_router
from backend.routers.auth import router as auth_router
from backend.routers.collections import router as collections_router
from backend.routers.health import router as health_router
from backend.routers.jam import handle_webtransport_scope, shutdown_yjs_servers
from backend.routers.jam import router as jam_router
from backend.routers.library import router as library_router
from backend.routers.media import router as media_router
from backend.routers.search_lyrics import router as search_lyrics_router
from backend.routers.share import router as share_router
from backend.routers.theory import router as theory_router
from backend.routers.user import router as user_router
from backend.schemas import (
    AnalyzeResponse,
    ChatRequest,
    ChatResponse,
    SongAnalysis,
)
from backend.services.cache import cache
from backend.services.job_store import (
    DEFAULT_HEARTBEAT_TIMEOUT_S,
    get_job_store,
)
from backend.services.orchestrator import TaskiqOrchestrator, get_orchestrator
from backend.services.token_budget import check_and_consume
from backend.worker import broker

# The worker entrypoint imports backend.tasks (not backend.main), so the
# FastAPI app is never loaded in the worker. This init runs only when the API
# process imports main.py; it bridges the broker to the FastAPI lifespan and
# enables FastAPI-scoped TaskiqDepends resolution, so it points at the FastAPI app.
taskiq_fastapi.init(broker, "backend.main:app")


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Startup/shutdown lifecycle — replaces deprecated @app.on_event."""
    from backend.observability.logging_config import configure_logging
    from backend.observability.sentry import init_sentry
    from backend.observability.tracing import configure_tracing

    configure_logging()
    init_sentry()  # opt-in; no-op unless SENTRY_DSN is set
    configure_tracing()

    orchestrator = get_orchestrator()
    use_taskiq_broker = isinstance(orchestrator, TaskiqOrchestrator)
    if use_taskiq_broker and not broker.is_worker_process:
        await broker.startup()

    await init_db()
    try:
        yield
    finally:
        await shutdown_yjs_servers()
        await orchestrator.shutdown()
        await close_db()
        if use_taskiq_broker and not broker.is_worker_process:
            await broker.shutdown()
        from backend.services.cache import cache as _cache

        if _cache.redis_client is not None:
            await _cache.redis_client.aclose()


app = FastAPI(title="Synesthesia API", version="0.1.0", lifespan=lifespan)

# Populated at router mount time when allow_legacy_root_routes=True so the HTTP
# middleware emits RFC Deprecation headers only on unprefixed legacy routes.
_LEGACY_ROUTE_PATHS: set[str] = set()

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "HEAD"],
    allow_headers=["Content-Type", "Authorization", "Accept"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """Attach baseline security headers to every response.

    Uses ``setdefault`` throughout so a handler that deliberately set one of
    these headers is never clobbered. CSP is opt-in via the
    ``content_security_policy`` setting (default empty == off) so the SPA isn't
    broken by an over-strict default policy.
    """
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
    )
    csp = get_settings().content_security_policy
    if csp:
        response.headers.setdefault("Content-Security-Policy", csp)
    route = request.scope.get("route")
    route_path = getattr(route, "path", None)
    if (
        route_path
        and route_path in _LEGACY_ROUTE_PATHS
        and not request.url.path.startswith("/api/v1/")
        and request.url.path != "/api/v1"
    ):
        response.headers.setdefault("Deprecation", "true")
        response.headers.setdefault(
            "Link", f'</api/v1{request.url.path}>; rel="successor-version"'
        )
    return response


# ----------------------------------------------------------------------------
# Standard error envelope (Plan 2 D2)
# ----------------------------------------------------------------------------


class APIError(BaseModel):
    """Uniform error response shape for every non-2xx path.

    Clients can rely on ``status``, ``code``, and ``message`` being present;
    ``details`` carries machine-readable specifics (e.g. validation failures
    list the offending fields). Machine ``code`` is UPPER_SNAKE_CASE so it's
    easy to switch on in client code without parsing free-text messages.
    """

    status: Literal["error"] = "error"
    code: str
    message: str
    details: dict[str, Any] | None = None


_STATUS_CODE_NAMES: dict[int, str] = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    413: "PAYLOAD_TOO_LARGE",
    415: "UNSUPPORTED_MEDIA_TYPE",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
    500: "INTERNAL_ERROR",
    502: "BAD_GATEWAY",
    503: "SERVICE_UNAVAILABLE",
}


def _code_for_status(status_code: int) -> str:
    return _STATUS_CODE_NAMES.get(status_code, f"HTTP_{status_code}")


def _api_error_response(
    status_code: int,
    message: str,
    *,
    code: str | None = None,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    body = APIError(
        code=code or _code_for_status(status_code),
        message=message,
        details=details,
    )
    return JSONResponse(status_code=status_code, content=body.model_dump())


@app.exception_handler(StarletteHTTPException)
async def _http_exception_handler(_request: Request, exc: StarletteHTTPException):
    detail = exc.detail
    # If a caller raised HTTPException with a dict detail, treat it as
    # structured details rather than a string message.
    if isinstance(detail, dict):
        message = str(detail.get("message") or detail.get("detail") or "Error")
        return _api_error_response(exc.status_code, message, details=detail)
    return _api_error_response(exc.status_code, str(detail))


@app.exception_handler(RequestValidationError)
async def _validation_exception_handler(_request: Request, exc: RequestValidationError):
    return _api_error_response(
        422,
        "Request validation failed",
        details={"errors": exc.errors()},
    )


@app.exception_handler(Exception)
async def _generic_exception_handler(_request: Request, _exc: Exception):
    # logger.exception captures the active exception via sys.exc_info, so we
    # don't need to format _exc explicitly. The catch-all envelope hides the
    # raw exception text from clients (security: no stack-trace leakage).
    logger.exception("Unhandled exception in request handler")
    return _api_error_response(500, "An unexpected error occurred. The team has been notified.")


# ----------------------------------------------------------------------------
# Rate limiting (Plan 2 D5)
# ----------------------------------------------------------------------------
# slowapi uses ``key_func`` to identify the caller. Per-IP today via
# ``get_remote_address``; swap to per-user once D4 (auth) lands. The Redis
# storage URI shares counts across worker processes so the limit is global,
# not per-container.

app.state.limiter = limiter


def _chat_rate_limit_key(request: Request) -> str:
    """Rate-limit key for chat: authenticated user_id, else client IP.

    slowapi's ``key_func`` runs BEFORE the endpoint body executes, so we
    cannot rely on ``request.state.principal`` being populated yet.  Instead
    we decode the JWT directly from the ``Authorization`` header here — same
    call :func:`backend.auth.decode_token` does, just early.  Any decode
    failure (missing token, bad signature, expired) falls back silently to IP.
    """
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        try:
            from backend.auth import decode_token

            principal = decode_token(auth.split(" ", 1)[1])
            if principal and getattr(principal, "user_id", None):
                return f"user:{principal.user_id}"
        except Exception:
            pass
    return get_client_ip(request)


async def _resolve_session(
    repo: Any, session_id: str | None, user_id: str
) -> tuple[str, list[dict], bool]:
    """Return ``(session_id, history, session_is_new)``.

    Uses ``repo.get_owner_id`` so both MongoDB and SQLite WAL backends resolve
    ownership cleanly without leaking another user's session.
    """
    from backend.config import get_settings as _gs

    if not session_id:
        return str(uuid.uuid4()), [], True

    exists, owner_id = await repo.get_owner_id(session_id)
    if not exists:
        return session_id, [], True
    if owner_id != user_id and not (owner_id is None and user_id == "anonymous"):
        raise HTTPException(status_code=403, detail="Session not found")
    settings = _gs()
    history = await repo.recent_turns(session_id, settings.chat_history_turns)
    return session_id, history, False


def _estimate_tokens(message: str, history: list[dict]) -> int:
    """Cheap pre-call token estimate (~4 chars/token) for the budget gate."""
    chars = len(message) + sum(len(t.get("content", "")) for t in history)
    return max(1, chars // 4) + 512  # + headroom for the system prompt + reply


@app.exception_handler(RateLimitExceeded)
async def _rate_limit_handler(_request: Request, exc: RateLimitExceeded):
    return _api_error_response(
        429,
        f"Rate limit exceeded: {exc.detail}",
        details={"limit": str(exc.detail)},
    )


# ----------------------------------------------------------------------------
# Versioned API router (Plan 2 D1)
# ----------------------------------------------------------------------------
# All app endpoints below register on ``router``; at the bottom of this module
# we ``include_router`` it twice: once at ``/api/v1`` (the canonical mount)
# and once at root (legacy alias kept for the existing frontend until it
# migrates to the versioned base URL).
router = APIRouter()


@router.post("/analyze", response_model=AnalyzeResponse)
@limiter.limit(lambda: get_settings().analyze_rate_limit)
async def analyze(
    request: Request,
    youtube_url: str | None = Form(default=None),
    instrument: str = Form(default="guitar"),
    difficulty: str = Form(default="beginner"),
    file: UploadFile | None = File(default=None),
    principal: Annotated[UserPrincipal | None, Depends(current_user)] = None,
    db=Depends(get_mongodb),
) -> AnalyzeResponse:
    """Kicks off the audio chord and theory analysis pipeline.

    Security (Phase 6 G1): ownership is derived from the auth token, never a
    client-supplied field. Anonymous callers (default config, no token) get
    ``user_id=None`` — a public analysis, exactly as before.
    """
    user_id = principal.user_id if principal is not None else None
    settings = get_settings()
    job_id = str(uuid.uuid4())

    if not youtube_url and file is None:
        raise HTTPException(status_code=400, detail="Provide either youtube_url or a file upload")

    # Phase 6 G5: defense-in-depth disk guard (disabled when max_disk_usage_gb
    # is 0). Refuse new ingestion when storage is already over the limit so a
    # full disk degrades gracefully instead of corrupting writes mid-pipeline.
    from backend.services.disk_reaper import storage_over_limit

    if storage_over_limit(
        [settings.audio_upload_dir, settings.stems_dir], settings.max_disk_usage_gb
    ):
        raise HTTPException(
            status_code=503, detail="Server storage is full; please try again later."
        )

    # Preflight URL validation (Plan 3 live-test report 2): catch the
    # "user typed a file path into the URL field" case at the request edge
    # so the client gets a synchronous error envelope instead of seeing
    # "Analyzing…" → "pipeline crashed" via SSE 30s later. Same allowlist
    # as :func:`backend.graph.nodes._validate_youtube_url` so behaviour is
    # consistent whether rejection happens here or in the worker.
    if youtube_url and file is None:
        from backend.graph.nodes import _validate_youtube_url

        try:
            _validate_youtube_url(youtube_url)
        except ValueError as e:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid URL: {e}. Paste a YouTube link or upload an audio file.",
            )

    audio_path = None
    file_hash_val = None

    if file:
        settings.ensure_dirs()
        max_bytes = settings.max_upload_mb * 1024 * 1024

        # Reject up front based on Content-Length when the client declares one larger
        # than the cap. This is a multipart envelope so it includes form overhead;
        # allow a small slack. The per-chunk check below remains the authoritative
        # enforcer if the client lies or omits the header.
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > int(max_bytes * 1.1):
            raise HTTPException(
                status_code=413,
                detail=f"Declared upload size exceeds maximum of {settings.max_upload_mb}MB",
            )

        safe_filename = _safe_audio_filename(job_id, file.filename)
        dest_path = settings.audio_upload_dir / safe_filename

        try:
            total_written = 0
            hasher = hashlib.sha256()
            head_bytes = b""
            with open(dest_path, "wb") as buffer:
                while True:
                    chunk = await file.read(8192)
                    if not chunk:
                        break
                    total_written += len(chunk)
                    if total_written > max_bytes:
                        dest_path.unlink(missing_ok=True)
                        raise HTTPException(
                            status_code=413,
                            detail=f"File exceeds maximum size of {settings.max_upload_mb}MB",
                        )
                    buffer.write(chunk)
                    hasher.update(chunk)
                    if len(head_bytes) < 16:
                        head_bytes += chunk[: 16 - len(head_bytes)]

            # Validate magic bytes — the client-supplied Content-Type is unreliable.
            if not _is_audio_magic(head_bytes):
                dest_path.unlink(missing_ok=True)
                raise HTTPException(
                    status_code=415,
                    detail="Uploaded file does not look like a supported audio format.",
                )

            digest = hasher.hexdigest()
            # Deduplication check — keyed on (file_hash, analyzer_version) so a
            # re-upload after a pipeline upgrade re-analyzes instead of serving
            # the stale older-pipeline result forever (DEDUP-VER, Phase 4 G5).
            existing = await get_analysis_repo(db).get_by_file_hash(
                digest, ANALYZER_VERSION
            )
            if existing:
                dest_path.unlink(missing_ok=True)
                return AnalyzeResponse(
                    job_id=existing["_id"],
                    status="done",
                    analysis=SongAnalysis.model_validate(existing),
                    instrument_guide=None,
                    audio_url=f"/api/v1/audio/{existing['_id']}",
                )

            audio_path = str(dest_path)
            file_hash_val = digest
        except HTTPException:
            raise
        except Exception as e:
            dest_path.unlink(missing_ok=True)
            logger.exception("Failed to save uploaded file for job %s", job_id)
            raise HTTPException(status_code=500, detail=f"Failed to save uploaded file: {str(e)}")

    response = AnalyzeResponse(
        job_id=job_id,
        status="queued",
        audio_url=f"/api/v1/audio/{job_id}" if audio_path else None,
    )
    await get_job_store().cache_response(job_id, response.model_dump_json())

    await get_orchestrator().enqueue_analysis(
        job_id=job_id,
        youtube_url=youtube_url,
        audio_path=audio_path,
        instrument=instrument,
        difficulty=difficulty,
        user_id=user_id,
        file_hash=file_hash_val if file else None,
    )

    return response


@router.get("/analyze/{job_id}", response_model=AnalyzeResponse)
@limiter.limit(lambda: get_settings().read_rate_limit)
async def get_analysis(
    request: Request,
    job_id: str,
    instrument: str | None = None,
    principal: Annotated[UserPrincipal | None, Depends(current_user)] = None,
    db=Depends(get_mongodb),
) -> AnalyzeResponse:
    """Retrieves the current status or completed result of a song analysis job.

    Pass ``?instrument=guitar`` (etc.) to receive the matching instrument guide;
    omitting it returns no guide rather than an arbitrary one.

    Security (Phase 6 G2): an authenticated caller may only read an OWNED
    analysis they own; anonymous analyses (``user_id is None``) stay public —
    so the cache fast-path is preserved unchanged for anonymous deployments,
    and ownership is enforced *before* the cache can leak an owned payload.
    """
    if isinstance(db, DependsParam):
        db = None
    job_store = get_job_store()
    repo = get_analysis_repo(db)

    # Security (REM-01): resolve readability across both authenticated and anonymous
    # callers BEFORE consulting cache or returning data. Owned docs return 404 to
    # unauthorized or unauthenticated requesters without an existence oracle.
    requester_user_id = principal.user_id if principal is not None else None
    db_record = await repo.resolve_readable(job_id, requester_user_id)
    if db_record is None:
        raise HTTPException(status_code=404, detail=f"Analysis job {job_id} not found")

    # Fast-path cache lookup gated safely behind the ownership check above.
    cached = await job_store.get_cached_response(job_id)
    if cached and instrument is None:
        return AnalyzeResponse.model_validate_json(cached)

    song_analysis = SongAnalysisModel.model_validate(db_record)

    analysis = SongAnalysis(
        title=song_analysis.title,
        artist=song_analysis.artist,
        duration=song_analysis.duration,
        key=song_analysis.key,
        key_confidence=song_analysis.key_confidence,            # P4/P5 confidences
        tempo=song_analysis.tempo,
        tempo_confidence=song_analysis.tempo_confidence,
        time_signature=song_analysis.time_signature,
        time_signature_confidence=song_analysis.time_signature_confidence,
        chords=song_analysis.chords,
        beats=song_analysis.beats,
        sections=song_analysis.sections,
        roman=song_analysis.roman,
        vibe_palette=song_analysis.vibe_palette,
        theory=song_analysis.theory,                        # structured object (G2)
        theory_explanation=song_analysis.theory_explanation,
        similar_songs=song_analysis.similar_songs,          # online recommendations (G4)
    )

    # Pick the *requested* instrument's guide, if any. Previously this returned
    # an arbitrary first-available guide, so a piano caller could receive guitar.
    guide_obj = None
    if instrument and song_analysis.instrument_guides:
        guide_obj = song_analysis.instrument_guides.get(instrument)

    # On-demand fallback: the analysis only pre-computes the guide for the
    # instrument chosen at submit time, so switching instruments in the player
    # would otherwise get an empty guide. The chord *diagrams* are fully
    # deterministic (tools/voicings), so build them on the fly for the requested
    # instrument — fast, no LLM. (Per-instrument LLM practice tips are only
    # generated in the pipeline; the switcher just needs the voicings.)
    if guide_obj is None and instrument and song_analysis.chords:
        from backend.schemas import InstrumentGuide
        from backend.tools.voicings import get_chord_diagrams

        chord_symbols = [c.chord for c in song_analysis.chords]
        guide_obj = InstrumentGuide(
            instrument=instrument,  # type: ignore[arg-type]
            difficulty="beginner",
            chord_diagrams=get_chord_diagrams(chord_symbols, instrument),  # type: ignore[arg-type]
        )

    response = AnalyzeResponse(
        job_id=job_id,
        status="done",
        analysis=analysis,
        instrument_guide=guide_obj,
        audio_url=f"/api/v1/audio/{job_id}",
    )

    # Only cache the un-instrumented response so the per-instrument variants
    # don't pollute the shared key.
    if instrument is None:
        await job_store.cache_response(job_id, response.model_dump_json())
    return response


def _sse_frame(event: str, data: dict | str) -> str:
    """Format a tagged SSE frame (Plan 2 D6).

    Always emits an ``event:`` line so clients can switch on the event
    name rather than parsing payload shape. Multi-line ``data`` would
    need to be re-line-prefixed; we always pass JSON or a short token, so
    a single ``data:`` line suffices.

    NOTE: used by the chat/stream endpoint which uses StreamingResponse
    with raw strings.  For the progress SSE endpoint (EventSourceResponse)
    use :func:`_sse_event` (module-level, returns ServerSentEvent) instead —
    passing a pre-formatted string into EventSourceResponse would double-prefix
    every line with ``data:``.
    """
    payload = data if isinstance(data, str) else json.dumps(data)
    return f"event: {event}\ndata: {payload}\n\n"


async def _await_if_needed(value):
    """Await *value* only if it is a coroutine / awaitable; return it otherwise.

    Module-level so it can be reused across request handlers without
    redefining a closure per request.
    """
    if inspect.isawaitable(value):
        return await value
    return value


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(
    job_id: str,
    principal: Annotated[UserPrincipal | None, Depends(current_user)] = None,
    db=Depends(get_mongodb),
):
    """Cooperatively cancel an in-flight analysis job."""
    if isinstance(db, DependsParam):
        db = None
    await _enforce_owned_read(job_id, principal, db, allow_missing=True)

    job_store = get_job_store()
    await get_orchestrator().cancel_job(job_id)
    cancel_payload = {
        "status": "cancelled",
        "percent": 0,
        "stage": "Cancelled",
        "message": "Analysis cancelled by user",
    }
    await job_store.set_progress(job_id, cancel_payload)
    return {"job_id": job_id, "status": "cancelled"}


@router.get("/jobs/{job_id}/progress")
async def get_analysis_progress(
    job_id: str,
    request: Request,
    principal: Annotated[UserPrincipal | None, Depends(current_user)] = None,
    db=Depends(get_mongodb),
):
    """Server-Sent Events stream of analysis progress.

    Protocol (Plan 2 D6 — tagged events):
        event: chunk    data: {status, progress, message, ...}   (repeated)
        event: done     data: {job_id, status: "done", ...}      (terminal)
        event: error    data: {code, message}                    (terminal)
        : heartbeat                                              (keepalive every 15s)

    Reactive Redis Pub/Sub:
        Subscribes directly to ``job:progress:{job_id}``, eliminating the
        polling sleep loop and emitting milestones with sub-millisecond latency.
    """
    if isinstance(db, DependsParam):
        db = None
    await _enforce_owned_read(job_id, principal, db, allow_missing=True)
    job_store = get_job_store()

    def _sse_event(event: str, data: dict | str) -> ServerSentEvent:
        payload = data if isinstance(data, str) else json.dumps(data)
        return ServerSentEvent(event=event, data=payload)

    async def event_generator():
        # 1. Immediate initial state check
        last_emitted: str | None = None
        result_data = await _await_if_needed(job_store.get_cached_response(job_id))
        if result_data:
            try:
                parsed_res = json.loads(result_data)
                if parsed_res.get("status") == "done":
                    yield _sse_event("done", parsed_res)
                    return
            except Exception:
                pass

        get_progress = getattr(job_store, "get_progress", None)
        if get_progress is not None:
            prog = await _await_if_needed(get_progress(job_id))
            if isinstance(prog, dict):
                serialized_prog = json.dumps(prog)
                last_emitted = serialized_prog
                status = prog.get("status")
                if status == "done":
                    yield _sse_event("done", prog)
                    return
                elif status == "error":
                    yield _sse_event(
                        "error",
                        {
                            "code": prog.get("code", "ANALYSIS_FAILED"),
                            "message": prog.get("message", "Analysis failed"),
                            "job_id": job_id,
                        },
                    )
                    return
                else:
                    yield _sse_event("chunk", prog)

        # 2. Reactive Redis Pub/Sub listener with graceful fallback

        channel_name = f"job:progress:{job_id}"
        use_pubsub = False
        pubsub = None

        if cache.redis_client is not None and not cache._breaker_is_open():
            try:
                pubsub = cache.redis_client.pubsub()
                await asyncio.wait_for(pubsub.subscribe(channel_name), timeout=0.2)
                use_pubsub = True
            except Exception as conn_err:
                cache._trip_breaker(conn_err)
                logger.debug("Redis pubsub subscribe failed (%s); using polling fallback", conn_err)
                use_pubsub = False
                if pubsub is not None:
                    try:
                        if hasattr(pubsub, "aclose"):
                            await pubsub.aclose()
                        else:
                            await pubsub.close()
                    except Exception:
                        pass
                pubsub = None

        if use_pubsub and pubsub is not None:
            try:
                while True:
                    if await request.is_disconnected():
                        return

                    try:
                        msg = await asyncio.wait_for(
                            pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0),
                            timeout=15.0,
                        )
                    except TimeoutError:
                        # 15s keepalive heartbeat
                        if await request.is_disconnected():
                            return
                        stale = job_store.is_stale(job_id, timeout_s=DEFAULT_HEARTBEAT_TIMEOUT_S)
                        if await _await_if_needed(stale):
                            yield _sse_event(
                                "error",
                                {
                                    "code": "WORKER_STALE",
                                    "message": (
                                        f"Analysis worker has not reported in "
                                        f"{DEFAULT_HEARTBEAT_TIMEOUT_S}s — likely crashed."
                                    ),
                                    "job_id": job_id,
                                },
                            )
                            return
                        yield ServerSentEvent(comment="heartbeat")
                        continue

                    if msg is None:
                        await asyncio.sleep(0.05)
                        continue

                    raw_data = msg.get("data")
                    if not raw_data:
                        continue

                    try:
                        parsed = json.loads(raw_data) if isinstance(raw_data, str) else raw_data
                    except Exception:
                        yield _sse_event("chunk", raw_data)
                        continue

                    status = parsed.get("status") if isinstance(parsed, dict) else None
                    if status == "done":
                        yield _sse_event("done", parsed)
                        return
                    elif status == "error":
                        yield _sse_event(
                            "error",
                            {
                                "code": parsed.get("code", "ANALYSIS_FAILED") if isinstance(parsed, dict) else "ANALYSIS_FAILED",
                                "message": parsed.get("message", "Analysis failed") if isinstance(parsed, dict) else "Analysis failed",
                                "job_id": job_id,
                            },
                        )
                        return
                    else:
                        yield _sse_event("chunk", parsed)
            finally:
                try:
                    await pubsub.unsubscribe(channel_name)
                    if hasattr(pubsub, "aclose"):
                        await pubsub.aclose()
                    else:
                        await pubsub.close()
                except Exception:
                    pass
        else:
            # Fallback path when Redis is unavailable (e.g. memory-only test mocks)
            max_lifetime_s = 30 * 60
            elapsed = 0
            while elapsed < max_lifetime_s:
                if await request.is_disconnected():
                    return

                result_data = await _await_if_needed(job_store.get_cached_response(job_id))
                result_status = None
                if result_data:
                    try:
                        parsed_res = json.loads(result_data)
                        if isinstance(parsed_res, dict):
                            result_status = parsed_res.get("status")
                    except Exception:
                        pass

                if result_data and result_status == "done":
                    yield _sse_event("done", json.loads(result_data))
                    return

                get_progress_fn = getattr(job_store, "get_progress", None)
                progress_data = (
                    await _await_if_needed(get_progress_fn(job_id))
                    if get_progress_fn is not None
                    else None
                )
                cached_data = json.dumps(progress_data) if progress_data else None
                job_finished = bool(isinstance(progress_data, dict) and progress_data.get("status") == "error")

                if cached_data and cached_data != last_emitted:
                    last_emitted = cached_data
                    parsed = json.loads(cached_data)
                    status = parsed.get("status") if isinstance(parsed, dict) else None
                    if status == "done":
                        yield _sse_event("done", parsed)
                        return
                    if status == "error":
                        yield _sse_event(
                            "error",
                            {
                                "code": parsed.get("code", "ANALYSIS_FAILED"),
                                "message": parsed.get("message", "Analysis failed"),
                                "job_id": job_id,
                            },
                        )
                        return
                    yield _sse_event("chunk", parsed)

                if not job_finished:
                    stale = job_store.is_stale(job_id, timeout_s=DEFAULT_HEARTBEAT_TIMEOUT_S)
                    if await _await_if_needed(stale):
                        yield _sse_event(
                            "error",
                            {
                                "code": "WORKER_STALE",
                                "message": (
                                    f"Analysis worker has not reported in "
                                    f"{DEFAULT_HEARTBEAT_TIMEOUT_S}s — likely crashed."
                                ),
                                "job_id": job_id,
                            },
                        )
                        return

                await asyncio.sleep(1.0)
                elapsed += 1
                if elapsed % 15 == 0:
                    yield ServerSentEvent(comment="heartbeat")

            yield _sse_event(
                "error",
                {
                    "code": "JOB_LIFETIME_EXCEEDED",
                    "message": "Analysis exceeded maximum lifetime of 30 minutes.",
                    "job_id": job_id,
                },
            )

    return EventSourceResponse(
        event_generator(),
        ping=15,  # keepalive comment frame every 15s to defeat idle proxies
        headers={"X-Accel-Buffering": "no"},  # disable nginx response buffering
    )


def _aura_kwargs_for_fn(
    fn: Any,
    *,
    message: str,
    history: list[dict],
    analysis: dict | None,
    profile: dict | None,
    tutor_mode: bool,
    session_id: str,
    scaffolding_state: dict[str, Any] | None,
    llm_provider: str | None,
) -> dict[str, Any]:
    """Build kwargs accepted by *fn* while staying compatible with 5-arg test mocks."""
    kwargs: dict[str, Any] = {
        "message": message,
        "history": history,
        "analysis": analysis,
        "profile": profile,
        "tutor_mode": tutor_mode,
    }
    try:
        params = inspect.signature(fn).parameters
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        return kwargs

    if has_var_kw or "session_id" in params:
        kwargs["session_id"] = session_id
    if has_var_kw or "scaffolding_state" in params:
        kwargs["scaffolding_state"] = scaffolding_state
    if (has_var_kw or "llm_provider" in params) and llm_provider is not None:
        kwargs["llm_provider"] = llm_provider
    return kwargs


@router.post("/chat", response_model=ChatResponse)
@limiter.limit(lambda: get_settings().chat_rate_limit, key_func=_chat_rate_limit_key)
async def chat(
    request: Request,
    payload: ChatRequest,
    principal: UserPrincipal | None = Depends(current_user),
    db=Depends(get_mongodb),
) -> ChatResponse:
    """Grounded AURA chat (non-stream). Identity from the JWT when present;
    in anonymous mode (require_auth=False) chat works without login under a
    shared "anonymous" identity. session + history are server-owned;
    over-budget turns refuse before the model."""
    user_id = principal.user_id if principal is not None else "anonymous"
    settings = get_settings()
    tutor_mode = payload.tutor_mode or settings.chat_tutor_default

    history: list[dict] = []
    analysis: dict | None = None
    loaded_scaffolding: dict[str, Any] | None = None
    db_ok = True
    session_id = payload.session_id
    repo = get_chat_session_repo(db)
    try:
        session_id, history, _ = await _resolve_session(
            repo, session_id, user_id
        )
        if tutor_mode:
            loaded_scaffolding = await repo.get_scaffolding_state(session_id, topic="general")
        if payload.analysis_job_id:
            analysis = await get_analysis_repo(db).get_owned(
                payload.analysis_job_id, user_id
            )
    except HTTPException:
        raise
    except Exception:
        logger.warning("chat: DB unavailable; degrading to no-history", exc_info=True)
        db_ok = False
        if not session_id:
            session_id = str(uuid.uuid4())

    # 2. Per-user token budget — friendly refusal, no model call.
    if not await check_and_consume(user_id, _estimate_tokens(payload.message, history)):
        return ChatResponse(
            reply=(
                "You've reached today's chat limit. Your budget resets at "
                "midnight UTC — thanks for using AURA so much!"
            ),
            session_id=session_id,
        )

    # 3. Personalization profile (best-effort).
    profile: dict | None = None
    if db_ok:
        try:
            profile = await get_user_repo(db).get(user_id)
        except Exception:
            profile = None

    # 4. Run the grounded agent (degrades internally to the LCEL chat path on
    #    tool-capability / agent errors). Set the ownership contextvar so the
    #    analysis-reading tools enforce per-user ownership (Group B IDOR fix).
    token = current_user_id.set(user_id)
    try:
        aura_kwargs = _aura_kwargs_for_fn(
            run_aura,
            message=payload.message,
            history=history,
            analysis=analysis,
            profile=profile,
            tutor_mode=tutor_mode,
            session_id=session_id,
            scaffolding_state=loaded_scaffolding,
            llm_provider=payload.llm_provider,
        )
        reply = await run_aura(**aura_kwargs)
    finally:
        current_user_id.reset(token)

    # 5. Persist turns + updated Bloom ScaffoldingState (best-effort).
    if db_ok:
        try:
            await repo.append_turn(session_id, "user", payload.message, user_id=user_id)
            await repo.append_turn(session_id, "assistant", reply, user_id=user_id)
            if tutor_mode:
                updated_scaff = get_scaffolding_state(session_id, "general").to_dict()
                await repo.save_scaffolding_state(
                    session_id, updated_scaff, user_id=user_id, topic="general"
                )
        except Exception:
            logger.warning("chat: failed to persist turns", exc_info=True)

    return ChatResponse(reply=reply, session_id=session_id)


@router.post("/chat/stream")
@limiter.limit(lambda: get_settings().chat_rate_limit, key_func=_chat_rate_limit_key)
async def chat_stream(
    request: Request,
    payload: ChatRequest,
    principal: UserPrincipal | None = Depends(current_user),
    db=Depends(get_mongodb),
):
    """Grounded AURA chat (SSE). Same resolution as /chat (anonymous-allowed
    when require_auth=False); streams context/scaffolding/tool/chunk/done/error
    frames from stream_aura via EventSourceResponse."""
    user_id = principal.user_id if principal is not None else "anonymous"
    settings = get_settings()
    tutor_mode = payload.tutor_mode or settings.chat_tutor_default

    history: list[dict] = []
    analysis: dict | None = None
    loaded_scaffolding: dict[str, Any] | None = None
    db_ok = True
    session_id = payload.session_id
    repo = get_chat_session_repo(db)
    try:
        session_id, history, _ = await _resolve_session(
            repo, session_id, user_id
        )
        if tutor_mode:
            loaded_scaffolding = await repo.get_scaffolding_state(session_id, topic="general")
        if payload.analysis_job_id:
            analysis = await get_analysis_repo(db).get_owned(
                payload.analysis_job_id, user_id
            )
    except HTTPException:
        raise
    except Exception:
        logger.warning("chat/stream: DB unavailable; degrading", exc_info=True)
        db_ok = False
        if not session_id:
            session_id = str(uuid.uuid4())

    # Budget: emit a single error frame instead of a 200 stream of content.
    if not await check_and_consume(user_id, _estimate_tokens(payload.message, history)):
        async def _refused():
            yield ServerSentEvent(
                event="error",
                data=json.dumps(
                    {"code": "CHAT_BUDGET_EXCEEDED",
                     "message": "Daily chat limit reached; resets at midnight UTC."}
                ),
            )
        return EventSourceResponse(
            _refused(),
            headers={"X-Accel-Buffering": "no", "X-Session-Id": session_id},
        )

    profile: dict | None = None
    if db_ok:
        try:
            profile = await get_user_repo(db).get(user_id)
        except Exception:
            profile = None

    # I2: persist the user turn BEFORE streaming starts — it's known now and
    # must survive even a mid-stream error.
    if db_ok:
        try:
            await repo.append_turn(session_id, "user", payload.message, user_id=user_id)
        except Exception:
            logger.warning("chat/stream: failed to persist user turn", exc_info=True)

    async def event_generator():
        assistant_text_parts: list[str] = []
        emitted_scaffolding: dict[str, Any] | None = None
        _token = current_user_id.set(user_id)
        try:
            aura_kwargs = _aura_kwargs_for_fn(
                stream_aura,
                message=payload.message,
                history=history,
                analysis=analysis,
                profile=profile,
                tutor_mode=tutor_mode,
                session_id=session_id,
                scaffolding_state=loaded_scaffolding,
                llm_provider=payload.llm_provider,
            )
            async for frame in stream_aura(**aura_kwargs):
                if frame.event == "scaffolding":
                    try:
                        parsed_scaff = json.loads(frame.data)
                        if isinstance(parsed_scaff, dict):
                            emitted_scaffolding = parsed_scaff
                    except (json.JSONDecodeError, TypeError):
                        pass
                # Accumulate assistant text from chunk frames for persistence.
                if frame.event == "chunk":
                    try:
                        assistant_text_parts.append(json.loads(frame.data).get("text", ""))
                    except (json.JSONDecodeError, AttributeError):
                        pass
                # Inject the resolved session_id into the terminal done frame so
                # the frontend can persist it for multi-turn continuity.
                if frame.event == "done":
                    try:
                        done_data = json.loads(frame.data) if frame.data else {}
                    except (json.JSONDecodeError, AttributeError):
                        done_data = {}
                    done_data["session_id"] = session_id
                    yield ServerSentEvent(event="done", data=json.dumps(done_data))
                    continue
                yield frame
        except Exception:
            logger.exception("chat/stream: aura stream failed")
            if db_ok:
                partial = "".join(assistant_text_parts)
                try:
                    await repo.append_turn(
                        session_id, "assistant", partial, user_id=user_id
                    )
                except Exception:
                    logger.warning("chat/stream: failed to persist partial assistant turn", exc_info=True)
            yield ServerSentEvent(
                event="error",
                data=json.dumps(
                    {"code": "CHAT_STREAM_FAILED",
                     "message": "AURA hit an error mid-stream."}
                ),
            )
            return
        finally:
            current_user_id.reset(_token)
        # Persist the assistant turn + updated ScaffoldingState once drained cleanly.
        if db_ok:
            reply = "".join(assistant_text_parts)
            try:
                await repo.append_turn(session_id, "assistant", reply, user_id=user_id)
                if tutor_mode:
                    scaff_to_save = emitted_scaffolding or get_scaffolding_state(
                        session_id, "general"
                    ).to_dict()
                    await repo.save_scaffolding_state(
                        session_id, scaff_to_save, user_id=user_id, topic="general"
                    )
            except Exception:
                logger.warning("chat/stream: failed to persist assistant turn", exc_info=True)

    return EventSourceResponse(
        event_generator(),
        ping=15,
        headers={"X-Accel-Buffering": "no", "X-Session-Id": session_id},
    )


@router.get("/chat/history/{session_id}")
async def get_chat_history(
    session_id: str,
    principal: UserPrincipal = Depends(require_user),
    db=Depends(get_mongodb),
):
    """Owner-only chat history. Returns 404 (not 403) for a session the caller
    doesn't own so we don't confirm the existence of someone else's session."""
    repo = get_chat_session_repo(db)
    owned = await repo.get_owned_session(session_id, principal.user_id)
    if owned is None:
        raise HTTPException(status_code=404, detail="Session not found")
    history = await repo.recent_turns(session_id, get_settings().chat_history_turns)
    return {"history": history}


# ----------------------------------------------------------------------------
# Mount the router (Plan 2 D1, REC-ARCH-02, REC-ARCH-04)
# ----------------------------------------------------------------------------
app.include_router(router, prefix="/api/v1")
if get_settings().allow_legacy_root_routes:
    app.include_router(router)  # legacy alias gated by ALLOW_LEGACY_ROOT_ROUTES
    _LEGACY_ROUTE_PATHS.update(r.path for r in router.routes if isinstance(r, APIRoute))

for _domain_router in (
    theory_router,
    collections_router,
    auth_router,
    user_router,
    library_router,
    search_lyrics_router,
    share_router,
    media_router,
    jam_router,
    analytics_router,
):
    app.include_router(_domain_router, prefix="/api/v1")
    if get_settings().allow_legacy_root_routes:
        app.include_router(_domain_router)
        _LEGACY_ROUTE_PATHS.update(
            r.path for r in _domain_router.routes if isinstance(r, APIRoute)
        )

# Health probes are intentionally root-only (no /api/v1 variant) so
# orchestrators hit a stable, unversioned path.
app.include_router(health_router)


async def asgi_entrypoint(scope: dict[str, Any], receive: Any, send: Any) -> None:
    """ASGI 3.0 entrypoint dispatching WebTransport scopes alongside FastAPI HTTP/WS."""
    if scope.get("type") == "webtransport":
        await handle_webtransport_scope(scope, receive, send)
        return
    await app(scope, receive, send)

