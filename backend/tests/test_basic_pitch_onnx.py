"""Tests for Python 3.12 Basic Pitch native ONNX engine."""

from __future__ import annotations

from pathlib import Path

import mido
import music21
import numpy as np
import pytest

from backend.ml.basic_pitch_onnx import (
    MIN_MODEL_BYTES,
    BasicPitchOnnxEngine,
    MidiTranscriptionResult,
    ModelInferenceError,
    NoteEvent,
    get_basic_pitch_engine,
)
from backend.ml.midi_transcription import transcribe_to_midi


@pytest.fixture
def a4_sine_wave() -> np.ndarray:
    """Generate 2 seconds of 440 Hz (A4, MIDI pitch 69) sine wave at 22050 Hz."""
    sr = 22050
    t = np.arange(sr * 2) / sr
    return (0.7 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)


class TestBasicPitchOnnxEngine:
    def test_engine_initialization(self):
        engine = get_basic_pitch_engine()
        assert engine.session is not None
        assert engine.model_path.exists()

    def test_predict_raw_shapes(self, a4_sine_wave: np.ndarray):
        engine = get_basic_pitch_engine()
        raw = engine.predict_raw(a4_sine_wave)
        assert "note" in raw
        assert "onset" in raw
        assert "contour" in raw
        assert raw["note"].ndim == 2
        assert raw["note"].shape[1] == 88
        assert raw["onset"].shape[1] == 88
        assert raw["contour"].shape[1] == 264

    def test_transcribe_detects_a4_pitch(self, a4_sine_wave: np.ndarray):
        engine = get_basic_pitch_engine()
        res = engine.transcribe(a4_sine_wave)
        assert isinstance(res, MidiTranscriptionResult)
        assert res.duration_s == pytest.approx(2.0, rel=0.05)
        assert len(res.notes) > 0
        pitches = [n.pitch for n in res.notes]
        # MIDI note 69 is A4 (440 Hz)
        assert 69 in pitches
        for note in res.notes:
            assert isinstance(note, NoteEvent)
            assert 0 <= note.start_time < note.end_time
            assert 21 <= note.pitch <= 108
            assert 1 <= note.velocity <= 127

    def test_transcribe_writes_valid_midi_file(self, a4_sine_wave: np.ndarray, tmp_path: Path):
        engine = get_basic_pitch_engine()
        out_midi = tmp_path / "transcription_test.mid"
        res = engine.transcribe(a4_sine_wave, out_midi_path=out_midi)
        assert res.midi_path == out_midi
        assert out_midi.exists()
        assert out_midi.stat().st_size > 0

        # Verify parsed with mido
        parsed_mido = mido.MidiFile(str(out_midi))
        assert len(parsed_mido.tracks) > 0
        track_notes = [msg.note for msg in parsed_mido.tracks[0] if msg.type == "note_on"]
        assert 69 in track_notes

        # Verify parsed with music21
        score = music21.converter.parse(str(out_midi))
        assert len(score.flatten().notes) > 0

    def test_transcribe_empty_audio_returns_empty_result(self):
        engine = get_basic_pitch_engine()
        empty = np.array([], dtype=np.float32)
        res = engine.transcribe(empty)
        assert res.notes == []
        assert res.duration_s == 0.0

    def test_transcribe_invalid_audio_path_raises_error(self):
        engine = get_basic_pitch_engine()
        with pytest.raises(ModelInferenceError):
            engine.transcribe(Path("/tmp/definitely_not_existing_audio.wav"))

    def test_rejects_stub_or_missing_model_without_dummy_fallback(self, tmp_path: Path, monkeypatch):
        """REC-TECH-01: Never synthesize zero-constant dummy ONNX models."""
        stub_path = tmp_path / "stub_model.onnx"
        stub_path.write_bytes(b"tiny_stub")
        with pytest.raises(ModelInferenceError, match="invalid/truncated"):
            BasicPitchOnnxEngine(model_path=stub_path)

        missing_path = tmp_path / "missing_model.onnx"
        with pytest.raises(ModelInferenceError, match="not found"):
            BasicPitchOnnxEngine(model_path=missing_path)

        # Even default _ensure_model fails cleanly without creating a dummy file when offline
        engine = get_basic_pitch_engine()
        assert engine.model_path.stat().st_size >= MIN_MODEL_BYTES
        monkeypatch.setattr(
            "urllib.request.urlretrieve",
            lambda *_a, **_kw: (_ for _ in ()).throw(OSError("offline")),
        )
        with pytest.raises(ModelInferenceError, match="download failed"):
            engine._ensure_model(tmp_path / "offline_missing.onnx")
        assert not (tmp_path / "offline_missing.onnx").exists()

    def test_transcribe_multichannel_audio_reduction(self):
        engine = get_basic_pitch_engine()
        # Test shape (n_samples, n_channels) - standard soundfile/scipy format
        stereo_channels_last = np.ones((44100, 2), dtype=np.float32)
        res1 = engine.transcribe(stereo_channels_last)
        assert abs(res1.duration_s - 2.0) < 0.05, f"Expected ~2.0s, got {res1.duration_s}"

        # Test shape (n_channels, n_samples) - librosa format
        stereo_channels_first = np.ones((2, 44100), dtype=np.float32)
        res2 = engine.transcribe(stereo_channels_first)
        assert abs(res2.duration_s - 2.0) < 0.05, f"Expected ~2.0s, got {res2.duration_s}"

    def test_zero_byte_model_path_rejected(self, tmp_path: Path):
        zero_byte_model = tmp_path / "zero_byte_model.onnx"
        zero_byte_model.write_bytes(b"")
        assert zero_byte_model.stat().st_size == 0

        with pytest.raises(ModelInferenceError, match="invalid/truncated"):
            BasicPitchOnnxEngine(model_path=zero_byte_model)
        assert zero_byte_model.stat().st_size == 0


class TestMidiTranscriptionWrapper:
    def test_transcribe_to_midi_success(self, a4_sine_wave: np.ndarray, tmp_path: Path):
        import soundfile as sf

        audio_file = tmp_path / "test_a4.wav"
        out_midi = tmp_path / "test_a4.mid"
        sf.write(str(audio_file), a4_sine_wave, 22050)

        result_path = transcribe_to_midi(audio_file, out_midi)
        assert result_path == out_midi
        assert out_midi.exists()

        # Calling again should be idempotent
        idempotent_path = transcribe_to_midi(audio_file, out_midi)
        assert idempotent_path == out_midi

    def test_transcribe_to_midi_missing_file_returns_none(self, tmp_path: Path):
        out_midi = tmp_path / "missing.mid"
        result = transcribe_to_midi(tmp_path / "missing.wav", out_midi)
        assert result is None
