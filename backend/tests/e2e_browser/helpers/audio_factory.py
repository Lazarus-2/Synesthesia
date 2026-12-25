"""Pure stdlib synthetic WAV and malformed media generators for opaque-box E2E tests."""

from __future__ import annotations

import math
import re
import struct
import wave
from pathlib import Path

_NOTE_TO_SEMITONE: dict[str, int] = {
    "C": 0,
    "C#": 1,
    "Db": 1,
    "D": 2,
    "D#": 3,
    "Eb": 3,
    "E": 4,
    "F": 5,
    "F#": 6,
    "Gb": 6,
    "G": 7,
    "G#": 8,
    "Ab": 8,
    "A": 9,
    "A#": 10,
    "Bb": 10,
    "B": 11,
}

_CHORD_RE = re.compile(r"^([A-G][#b]?)(.*?)(?:/([A-G][#b]?))?$")


def _midi_to_hz(midi: int) -> float:
    return 440.0 * (2.0 ** ((midi - 69) / 12.0))


def _chord_frequencies(chord_symbol: str) -> tuple[float, ...]:
    """Return fundamental frequencies (Hz) for a chord symbol or empty tuple for N.C."""
    sym = chord_symbol.strip()
    if not sym or sym.upper() in {"N.C.", "NC", "N", "X"}:
        return ()

    match = _CHORD_RE.match(sym)
    if not match:
        return (_midi_to_hz(60), _midi_to_hz(64), _midi_to_hz(67))

    root_name, quality, bass_name = match.groups()
    root_pc = _NOTE_TO_SEMITONE[root_name]
    root_midi = 60 + root_pc  # C4..B4 range

    q = quality.strip()
    if "dim7" in q:
        intervals = [0, 3, 6, 9]
    elif "m7b5" in q or "hdim" in q or "7(b5)" in q:
        intervals = [0, 3, 6, 10]
    elif "dim" in q:
        intervals = [0, 3, 6]
    elif "aug" in q or "+" in q:
        intervals = [0, 4, 8]
    elif "sus2" in q:
        intervals = [0, 2, 7]
    elif "sus4" in q or "sus" in q:
        intervals = [0, 5, 7]
    else:
        is_minor = q.startswith("m") and not q.startswith("maj")
        intervals = [0, 3, 7] if is_minor else [0, 4, 7]
        if "maj7" in q:
            intervals.append(11)
        elif "7" in q:
            intervals.append(10)

    freqs = [_midi_to_hz(root_midi + iv) for iv in intervals]
    if bass_name and bass_name in _NOTE_TO_SEMITONE:
        bass_pc = _NOTE_TO_SEMITONE[bass_name]
        freqs.insert(0, _midi_to_hz(48 + bass_pc))
    return tuple(freqs)


def _pack_pcm_samples(
    mono_samples: list[float],
    channels: int = 2,
) -> bytes:
    """Pack normalized float samples [-1.0, 1.0] into signed 16-bit PCM bytes."""
    buf = bytearray()
    for val in mono_samples:
        clamped = max(-1.0, min(1.0, val))
        s16 = int(clamped * 32767.0)
        packed = struct.pack("<h", s16)
        for _ in range(channels):
            buf += packed
    return bytes(buf)


def _write_wav_frames(
    path: Path,
    frames: bytes,
    sample_rate: int = 22050,
    channels: int = 2,
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(frames)
    return path


def write_chord_progression_wav(
    path: str | Path,
    chords: list[str],
    chord_dur_s: float = 1.5,
    sample_rate: int = 22050,
    detune_hz: float = 0.0,
    channels: int = 2,
) -> Path:
    """Synthesize a multi-chord WAV with optional detune salt to avoid SHA-256 dedup."""
    if channels not in (1, 2):
        raise ValueError(f"channels must be 1 or 2, got {channels}")
    n_per_chord = max(1, int(chord_dur_s * sample_rate))
    amp = 0.24
    all_samples: list[float] = []

    for chord_idx, chord_name in enumerate(chords):
        freqs = _chord_frequencies(chord_name)
        chord_detune = detune_hz + (0.03 * chord_idx if detune_hz else 0.0)
        for i in range(n_per_chord):
            if not freqs:
                all_samples.append(0.0)
                continue
            t = i / sample_rate
            # Smooth Hann-like fade at edges to prevent clicks while keeping steady sustain
            fade = min(1.0, i / max(1, int(0.02 * sample_rate)), (n_per_chord - 1 - i) / max(1, int(0.02 * sample_rate)))
            val = 0.0
            for f in freqs:
                f_salted = f + chord_detune
                val += 0.85 * math.sin(2.0 * math.pi * f_salted * t)
                val += 0.15 * math.sin(2.0 * math.pi * (2.0 * f_salted) * t)
            all_samples.append(amp * fade * (val / len(freqs)))

    frames = _pack_pcm_samples(all_samples, channels=channels)
    return _write_wav_frames(Path(path), frames, sample_rate=sample_rate, channels=channels)


def write_click_track_wav(
    path: str | Path,
    bpm: float = 120.0,
    beats_per_bar: int = 4,
    bars: int = 4,
    sample_rate: int = 22050,
) -> Path:
    """Synthesize a click track WAV with accented downbeats for beat/meter detection."""
    beat_dur_s = 60.0 / bpm
    total_beats = beats_per_bar * bars
    total_samples = max(1, int(total_beats * beat_dur_s * sample_rate))
    samples = [0.0] * total_samples
    click_len = max(1, int(0.045 * sample_rate))

    for beat_idx in range(total_beats):
        start_sample = int(beat_idx * beat_dur_s * sample_rate)
        is_downbeat = (beat_idx % beats_per_bar) == 0
        freq = 1600.0 if is_downbeat else 950.0
        amp = 0.85 if is_downbeat else 0.40
        for j in range(click_len):
            pos = start_sample + j
            if pos >= total_samples:
                break
            t = j / sample_rate
            decay = math.exp(-j / (0.01 * sample_rate))
            samples[pos] = amp * decay * math.sin(2.0 * math.pi * freq * t)

    frames = _pack_pcm_samples(samples, channels=1)
    return _write_wav_frames(Path(path), frames, sample_rate=sample_rate, channels=1)


def write_silence_wav(
    path: str | Path,
    duration_s: float = 2.0,
    sample_rate: int = 22050,
) -> Path:
    """Write a pure digital silence mono WAV."""
    n_samples = max(1, int(duration_s * sample_rate))
    frames = b"\x00\x00" * n_samples
    return _write_wav_frames(Path(path), frames, sample_rate=sample_rate, channels=1)


def write_clipped_wav(
    path: str | Path,
    duration_s: float = 2.0,
    sample_rate: int = 22050,
) -> Path:
    """Write a hard-clipped full-scale square-wave WAV."""
    n_samples = max(1, int(duration_s * sample_rate))
    half_period = max(1, int(sample_rate / (2.0 * 261.63)))
    buf = bytearray()
    for i in range(n_samples):
        s16 = 32767 if (i // half_period) % 2 == 0 else -32768
        buf += struct.pack("<h", s16)
    return _write_wav_frames(Path(path), bytes(buf), sample_rate=sample_rate, channels=1)


def write_short_wav(
    path: str | Path,
    num_samples: int = 128,
    sample_rate: int = 22050,
) -> Path:
    """Write an ultra-short WAV (< 512 samples) for boundary testing."""
    samples = [0.2 * math.sin(2.0 * math.pi * 440.0 * (i / sample_rate)) for i in range(num_samples)]
    frames = _pack_pcm_samples(samples, channels=1)
    return _write_wav_frames(Path(path), frames, sample_rate=sample_rate, channels=1)


def write_spoofed_wav_bytes(path: str | Path) -> Path:
    """Write non-audio HTML bytes under a .wav filename for magic-byte rejection tests."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"<!DOCTYPE html><html><body>spoofed audio</body></html>")
    return p


def write_corrupt_wav(path: str | Path) -> Path:
    """Write a valid RIFF/WAVE header claiming a large data payload, truncated mid-stream."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    claimed_data_bytes = 44100 * 4
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + claimed_data_bytes,
        b"WAVE",
        b"fmt ",
        16,
        1,  # PCM
        1,  # mono
        22050,
        44100,
        2,
        16,
        b"data",
        claimed_data_bytes,
    )
    p.write_bytes(header + b"\x12\x34\x56")
    return p
