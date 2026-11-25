"""Audio-to-MIDI using native Python 3.12 Basic Pitch ONNX.

Vault ref: 06-Projects/05-Project-SoundBreak.md (Phase 2 & Milestone 1)

Runs Spotify Basic Pitch in-process via ONNX Runtime, eliminating the need for
subprocesses, secondary virtual environments, and TensorFlow version pinning.
"""

from __future__ import annotations

import logging
from pathlib import Path

from backend.ml.basic_pitch_onnx import (
    ModelInferenceError,
    get_basic_pitch_engine,
)

logger = logging.getLogger(__name__)


def transcribe_to_midi(audio_path: str | Path, out_midi: str | Path) -> Path | None:
    """Convert a monophonic/polyphonic audio stem to MIDI using Basic Pitch ONNX."""
    audio_path = Path(audio_path)
    out_midi = Path(out_midi)

    if out_midi.exists():
        return out_midi

    out_dir = out_midi.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    logger.info("Transcribing %s to MIDI at %s using BasicPitchOnnxEngine", audio_path, out_midi)
    try:
        engine = get_basic_pitch_engine()
        result = engine.transcribe(audio_path, out_midi_path=out_midi)
        if result.midi_path and result.midi_path.exists():
            return result.midi_path
        if out_midi.exists():
            return out_midi
        logger.warning("MIDI transcription produced no output file for %s", audio_path)
        return None
    except ModelInferenceError as e:
        logger.error("Basic Pitch ONNX inference error for %s: %s", audio_path, e)
        return None
    except Exception as e:
        logger.exception("Unexpected error transcribing %s to MIDI: %s", audio_path, e)
        return None
