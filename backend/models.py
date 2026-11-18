from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.schemas import (
    BeatEvent,
    ChordEvent,
    InstrumentGuide,
    RomanAnalysis,
    SongSection,
    TheoryExplanation,
)


class User(BaseModel):
    """User profile mapping metadata, instruments, and skill levels."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(alias="_id")
    username: str
    instrument: str = "guitar"
    difficulty: str = "beginner"
    # Persistent personalization (Plan 3 A8) — used to pre-fill the analyze
    # form and bias the instrument guide. Sparse fields so older records
    # keep validating; UI falls back to ``instrument``/``difficulty`` above.
    default_instrument: str | None = None
    default_difficulty: str | None = None
    default_capo: int | None = None
    # Hashed password — set only when the user signs up through the
    # JWT-backed auth flow (Plan 3 A9). Anonymous chat users have None here.
    password_hash: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime | None = None


class ChatMessage(BaseModel):
    """Individual conversation message block within a session."""

    role: str  # "user" or "assistant"
    content: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ChatSession(BaseModel):
    """Chat session header grouping conversational transcripts."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(alias="_id")
    user_id: str
    messages: list[ChatMessage] = []
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class Collection(BaseModel):
    """A user-owned collection or ordered setlist of analyzed songs."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(alias="_id")
    user_id: str
    name: str
    kind: Literal["collection", "setlist"] = "collection"
    description: str | None = None
    song_ids: list[str] = []
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime | None = None


class SongAnalysisModel(BaseModel):
    """Song analyzer cache document in MongoDB."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(alias="_id")  # Unique hash or YouTube ID
    file_hash: str | None = None  # For deduplication
    # Owner of this analysis. None for anonymous/unauthenticated uploads.
    # Indexed in database._create_indexes for per-user library filtering (ID-01).
    user_id: str | None = None
    title: str | None = None
    artist: str | None = None
    duration: float
    key: str
    tempo: float
    time_signature: str = "4/4"
    # Phase 4/5: estimator confidences; None on documents from before each existed.
    key_confidence: float | None = None
    tempo_confidence: float | None = None
    time_signature_confidence: float | None = None
    # Pipeline version that produced this document (None = pre-Phase-4).
    # Part of the file-hash dedup key — see backend.config.ANALYZER_VERSION.
    analyzer_version: str | None = None

    # Native MongoDB queryable sub-documents
    chords: list[ChordEvent] = []
    beats: list[BeatEvent] = []
    sections: list[SongSection] = []
    roman: RomanAnalysis | None = None
    vibe_palette: list[str] = []

    theory_explanation: str | None = None
    theory: TheoryExplanation | None = None    # structured theory object (G2)
    instrument_guides: dict[str, InstrumentGuide] = {}
    stems: dict[str, str] = {}
    # Online similar-song recommendations (G4). List of {title,artist,url,image,source,match}.
    similar_songs: list[dict[str, Any]] = []
    # Default "ok" backfills pre-existing Mongo documents that were written
    # before the status field existed and therefore lack the key entirely.
    status: Literal["ok", "degraded", "failed"] = "ok"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
