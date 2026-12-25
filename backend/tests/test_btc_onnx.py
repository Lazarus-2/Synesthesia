"""Comprehensive tests for Clean-Room BTC Chord Transformer ONNX & (y, sr) ML extractors.

Covers (DEC-03 & REC-ARCH-03):
- Canonical 170-class BTC vocabulary (12 roots x 14 qualities + N + X) & framing
  (HOP_LENGTH=2048, TIMESTEP=108, z-score normalization).
- 100% PyTorch-free ONNX Runtime inference on clean-room btc_chord.onnx across
  chord qualities (maj, min, 7, maj7, min7, dim, aug, sus2, sus4, hdim7, etc.).
- Deterministic sub-bass (C1-C3, lower 48 bins) slash-chord inversion detection
  (C/E, G/B, D/F#) without false positives on root-position or high-register chords.
- Single-pass preloaded (y, sr) signatures for track_beats, detect_chords,
  estimate_key_and_tempo, and detect_sections without redundant librosa.load calls.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from backend.ml.btc_onnx import (
    CHORD_TO_INDEX_170,
    CHORD_VOCABULARY_170,
    HOP_LENGTH,
    MIN_MODEL_BYTES,
    N_BINS,
    QUALITIES_DEF,
    ROOTS,
    SAMPLE_RATE,
    SUB_BASS_BINS,
    TIMESTEP,
    BtcOnnxEngine,
    compute_log_cqt,
    estimate_sub_bass_pitch_class,
    normalize_cqt_features,
)

MODEL_PATH = Path(__file__).resolve().parents[1] / "ml" / "models" / "btc_chord.onnx"


def _synth_rich_chord(
    freqs_hz: tuple[float, ...],
    duration_s: float = 2.0,
    sr: int = SAMPLE_RATE,
    n_harmonics: int = 4,
) -> np.ndarray:
    """Render a multi-harmonic chord waveform with smooth Hann boundary fades."""
    n_samples = int(round(duration_s * sr))
    t = np.arange(n_samples, dtype=np.float32) / float(sr)
    wave = np.zeros(n_samples, dtype=np.float32)
    for f0 in freqs_hz:
        for k in range(1, n_harmonics + 1):
            fk = f0 * k
            if fk < sr * 0.45:
                wave += (1.0 / (k**1.25)) * np.sin(2.0 * math.pi * fk * t)
    env = np.minimum(1.0, t / 0.02) * np.minimum(1.0, (duration_s - t) / 0.02)
    wave *= env.astype(np.float32)
    peak = float(np.max(np.abs(wave)))
    return ((wave / peak) * 0.5).astype(np.float32) if peak > 1e-6 else wave


def _midi_hz(midi: int) -> float:
    return 440.0 * (2.0 ** ((midi - 69) / 12.0))


class TestBtcFramingAndVocabulary:
    def test_btc_standard_framing_constants(self):
        assert SAMPLE_RATE == 22050
        assert N_BINS == 144
        assert SUB_BASS_BINS == 48
        assert HOP_LENGTH == 2048
        assert TIMESTEP == 108

    def test_canonical_170_vocabulary_has_all_14_qualities(self):
        assert len(CHORD_VOCABULARY_170) == 170
        assert CHORD_VOCABULARY_170[0] == "N"
        assert CHORD_VOCABULARY_170[169] == "X"
        expected_qualities = {
            "maj",
            "min",
            "dim",
            "aug",
            "min6",
            "maj6",
            "min7",
            "minmaj7",
            "maj7",
            "7",
            "dim7",
            "hdim7",
            "sus2",
            "sus4",
        }
        assert {q[0] for q in QUALITIES_DEF} == expected_qualities
        for root in ROOTS:
            for q_key, _suffix, _ivs in QUALITIES_DEF:
                assert f"{root}:{q_key}" in CHORD_TO_INDEX_170

    def test_zscore_normalization_zero_mean_unit_std(self):
        rng = np.random.default_rng(0)
        raw = rng.uniform(1.0, 5.0, size=(N_BINS, 64)).astype(np.float32)
        norm = normalize_cqt_features(raw)
        assert norm.shape == (64, N_BINS)
        assert abs(float(norm.mean())) < 1e-5
        assert abs(float(norm.std()) - 1.0) < 1e-4

        zeros = np.zeros((N_BINS, 32), dtype=np.float32)
        assert np.all(normalize_cqt_features(zeros) == 0.0)


class TestBtcCleanRoomOnnxInference:
    """Verify clean-room btc_chord.onnx runs 100% PyTorch-free across chord qualities."""

    def test_onnx_model_present_above_integrity_floor(self):
        assert MODEL_PATH.exists(), f"Missing clean-room model at {MODEL_PATH}"
        assert MODEL_PATH.stat().st_size >= MIN_MODEL_BYTES

    def test_pytorch_free_onnx_inference_on_chord_qualities(self, monkeypatch: pytest.MonkeyPatch):
        # Block torch import to prove runtime inference is 100% PyTorch-free
        monkeypatch.setitem(sys.modules, "torch", None)  # type: ignore[arg-type]

        engine = BtcOnnxEngine(model_path=MODEL_PATH)
        assert engine.is_available() is True

        # Verify predict() accepts arbitrary time lengths and guards wrong bin count
        logits = engine.predict(np.zeros((1, 50, N_BINS), dtype=np.float32))
        assert logits.shape == (1, 50, 170)
        with pytest.raises(ValueError, match="Expected 144 frequency bins"):
            engine.predict(np.zeros((1, 50, 84), dtype=np.float32))

        # Test all required chord qualities with clean C3 bass + C4 triad/tetrad voicings
        # (root in bass so sub-bass inversion detector does not append a slash)
        quality_cases = [
            ("C", (36, 60, 64, 67)),           # maj
            ("Cm", (36, 60, 63, 67)),          # min
            ("C7", (36, 60, 64, 67, 70)),      # 7
            ("Cmaj7", (36, 60, 64, 67, 71)),   # maj7
            ("Cm7", (36, 60, 63, 67, 70)),     # min7
            ("Cdim", (36, 60, 63, 66)),        # dim
            ("Caug", (36, 60, 64, 68)),        # aug
            ("Csus2", (36, 60, 62, 67)),       # sus2
            ("Csus4", (36, 60, 65, 67)),       # sus4
            ("Cm7b5", (36, 60, 63, 66, 70)),   # hdim7
        ]

        matched = 0
        for expected_chord, midi_notes in quality_cases:
            wav = _synth_rich_chord(tuple(_midi_hz(m) for m in midi_notes), duration_s=2.0)
            segments = engine.predict_chords(wav)
            non_nc = [s for s in segments if s.chord != "N.C."]
            assert non_nc, f"Expected non-N.C. prediction for {expected_chord}"
            predicted = max(non_nc, key=lambda s: s.end - s.start).chord
            if predicted == expected_chord:
                matched += 1

        # Require strong multi-quality accuracy across the 10 core qualities
        assert matched >= 8, f"Expected >= 8/10 chord qualities accurate, got {matched}/10"

    def test_detect_chords_uses_btc_onnx_as_primary(self, tmp_path: Path):
        import soundfile as sf

        from backend.ml.chord_detection import detect_chords

        # C major -> G major -> A minor -> F major
        prog = [
            (36, 60, 64, 67),
            (43, 55, 59, 62),
            (45, 57, 60, 64),
            (41, 53, 57, 60),
        ]
        parts = [_synth_rich_chord(tuple(_midi_hz(m) for m in chord), duration_s=1.8) for chord in prog]
        wav = np.concatenate(parts)
        wav_path = tmp_path / "prog.wav"
        sf.write(str(wav_path), wav, SAMPLE_RATE)

        events = detect_chords(wav_path)
        assert len(events) >= 3
        labels = [e.chord for e in events if e.chord != "N.C."]
        assert "C" in labels
        assert "Am" in labels


class TestSubBassSlashChordInversions:
    """Verify deterministic C1-C3 sub-bass slash-chord inversion detection."""

    @pytest.mark.parametrize(
        "expected_slash,bass_midi,upper_midis",
        [
            ("C/E", 40, (60, 64, 67)),     # E2 bass + C4-E4-G4
            ("G/B", 35, (55, 59, 62)),     # B1 bass + G3-B3-D4
            ("D/F#", 42, (62, 66, 69)),    # F#2 bass + D4-F#4-A4
        ],
    )
    def test_detects_slash_inversions_from_sub_bass_register(
        self,
        expected_slash: str,
        bass_midi: int,
        upper_midis: tuple[int, ...],
    ):
        wav = _synth_rich_chord(
            (_midi_hz(bass_midi),) + tuple(_midi_hz(m) for m in upper_midis),
            duration_s=2.0,
            n_harmonics=3,
        )
        log_cqt = compute_log_cqt(wav, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
        root_token = expected_slash.split("/")[0]
        root_pc = ROOTS.index(root_token)
        detected_pc = estimate_sub_bass_pitch_class(log_cqt, root_pc=root_pc)
        assert detected_pc is not None
        assert f"{root_token}/{ROOTS[detected_pc]}" == expected_slash

        # Also verify end-to-end through BtcOnnxEngine
        engine = BtcOnnxEngine(model_path=MODEL_PATH)
        segments = engine.predict_chords(wav)
        assert any(s.chord == expected_slash for s in segments), (
            f"Expected {expected_slash} in {[s.chord for s in segments]}"
        )

    def test_root_position_and_high_register_do_not_emit_slash(self):
        # Root position C2 + C4-E4-G4
        wav_root = _synth_rich_chord((_midi_hz(36), _midi_hz(60), _midi_hz(64), _midi_hz(67)), duration_s=2.0)
        cqt_root = compute_log_cqt(wav_root, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
        assert estimate_sub_bass_pitch_class(cqt_root, root_pc=0) is None

        # High register only C4-E4-G4 (no sub-bass energy in C1-B2)
        wav_high = _synth_rich_chord((_midi_hz(60), _midi_hz(64), _midi_hz(67)), duration_s=2.0)
        cqt_high = compute_log_cqt(wav_high, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
        assert estimate_sub_bass_pitch_class(cqt_high, root_pc=0) is None


class TestPreloadedAudioSignatures:
    """REC-ARCH-03: ML extractors accept (y, sr) and avoid redundant librosa.load calls."""

    def test_extractors_skip_librosa_load_when_y_and_sr_provided(self):
        from backend.ml.beat_tracking import track_beats
        from backend.ml.chord_detection import detect_chords
        from backend.ml.key_estimation import estimate_key_and_tempo
        from backend.ml.structure_detection import detect_sections

        sr = 22050
        wav = np.concatenate(
            [
                _synth_rich_chord((_midi_hz(36), _midi_hz(60), _midi_hz(64), _midi_hz(67)), duration_s=2.0),
                _synth_rich_chord((_midi_hz(43), _midi_hz(55), _midi_hz(59), _midi_hz(62)), duration_s=2.0),
            ]
        )

        with patch("librosa.load") as mock_load:
            key_res = estimate_key_and_tempo(y=wav, sr=sr)
            beat_res = track_beats(y=wav, sr=sr)
            chord_res = detect_chords(y=wav, sr=sr)
            sec_res = detect_sections(y=wav, sr=sr)
            assert mock_load.call_count == 0

        assert key_res.key
        assert isinstance(beat_res.beats, list)
        assert len(chord_res) > 0
        assert isinstance(sec_res, list)
