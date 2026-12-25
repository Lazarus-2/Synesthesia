"""Opaque-box E2E test helpers (zero internal backend/frontend imports)."""

from helpers.api_client import E2EApiClient
from helpers.audio_factory import (
    write_chord_progression_wav,
    write_click_track_wav,
    write_clipped_wav,
    write_corrupt_wav,
    write_short_wav,
    write_silence_wav,
    write_spoofed_wav_bytes,
)
from helpers.sse_scripts import (
    build_aura_chat_sse,
    build_progress_sse,
    build_sse_body,
)

__all__ = [
    "E2EApiClient",
    "build_aura_chat_sse",
    "build_progress_sse",
    "build_sse_body",
    "write_chord_progression_wav",
    "write_click_track_wav",
    "write_clipped_wav",
    "write_corrupt_wav",
    "write_short_wav",
    "write_silence_wav",
    "write_spoofed_wav_bytes",
]
