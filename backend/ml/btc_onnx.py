"""Clean-Room Commercial BTC (Bi-directional Transformer for Chord Recognition) ONNX Engine.

Provides high-accuracy chord recognition supporting a 170-class chord vocabulary:
- 12 chromatic roots: C, C#, D, D#, E, F, F#, G, G#, A, A#, B
- 14 chord qualities/types per root (168 chords):
    * Major triad (root:maj)
    * Minor triad (root:min)
    * Diminished triad (root:dim)
    * Augmented triad (root:aug)
    * Dominant 7th (root:7)
    * Major 7th (root:maj7)
    * Minor 7th (root:min7)
    * Dominant 7th flat 5 (root:7(b5))
    * Fully-diminished 7th (root:dim7)
    * Half-diminished 7th (root:hdim7 / m7b5)
    * Suspended 2nd (root:sus2)
    * Suspended 4th (root:sus4)
    * Major first inversion (root:maj/3, e.g. C/E)
    * Minor second inversion (root:min/5, e.g. Cm/G)
- 'N' (No chord / silence) at index 0
- 'X' (Out of vocabulary / unknown) at index 169

Input representation:
- 144-bin log-CQT frequency representation:
  * 24 bins per octave (quarter-tone / half-semitone resolution)
  * 6 octaves from C1 (32.703 Hz) to C7 (~2093 Hz)
  * Standard hop length: 512 samples at 22050 Hz (~43.1 fps)

Includes rule-based CQT template inference fallback when neural weights are absent,
and DirectML GPU execution provider priority on Windows.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import onnxruntime as ort
import scipy.signal
import soundfile as sf

if TYPE_CHECKING:
    from backend.schemas import ChordEvent

logger = logging.getLogger(__name__)

# Constants
SAMPLE_RATE = 22050
N_BINS = 144
BINS_PER_OCTAVE = 24
FMIN = 32.703  # C1 in Hz
HOP_LENGTH = 512
DEFAULT_MODEL_FILENAME = "btc_chord.onnx"
ENV_MODEL_PATH = "BTC_ONNX_PATH"
NO_CHORD_LABEL = "N.C."

ROOTS = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")

# Quality definitions: (quality_key, name_suffix, intervals, bass_interval)
QUALITIES_DEF = (
    ("maj", "", (0, 4, 7), 0),
    ("min", "m", (0, 3, 7), 0),
    ("dim", "dim", (0, 3, 6), 0),
    ("aug", "aug", (0, 4, 8), 0),
    ("7", "7", (0, 4, 7, 10), 0),
    ("maj7", "maj7", (0, 4, 7, 11), 0),
    ("min7", "m7", (0, 3, 7, 10), 0),
    ("7(b5)", "7(b5)", (0, 4, 6, 10), 0),
    ("dim7", "dim7", (0, 3, 6, 9), 0),
    ("hdim7", "hdim7", (0, 3, 6, 10), 0),
    ("sus2", "sus2", (0, 2, 7), 0),
    ("sus4", "sus4", (0, 5, 7), 0),
    ("maj/3", "/3", (0, 4, 7), 4),  # 1st inversion (3rd in bass)
    ("min/5", "m/5", (0, 3, 7), 7),  # 2nd inversion (5th in bass)
)


def _build_170_vocabulary() -> tuple[list[str], dict[str, int], list[tuple[int, tuple[int, ...], int]]]:
    """Build canonical 170-class chord vocabulary.

    Returns:
        vocab: List of 170 class names.
        name_to_idx: Mapping from name / alias to index.
        chord_specs: List of (root_idx, intervals, bass_pc) for each chord class.
    """
    vocab: list[str] = ["N"]
    name_to_idx: dict[str, int] = {"N": 0, "N.C.": 0, "n": 0}
    chord_specs: list[tuple[int, tuple[int, ...], int]] = [(0, (), 0)]  # index 0 is N

    for r_idx, root in enumerate(ROOTS):
        for q_key, suffix, intervals, bass_int in QUALITIES_DEF:
            bass_pc = (r_idx + bass_int) % 12
            if bass_int != 0:
                bass_note = ROOTS[bass_pc]
                if q_key == "maj/3":
                    label = f"{root}/{bass_note}"
                else:
                    label = f"{root}m/{bass_note}"
            else:
                label = f"{root}{suffix}"

            idx = len(vocab)
            vocab.append(label)
            chord_specs.append((r_idx, intervals, bass_pc))

            # Store aliases
            name_to_idx[label] = idx
            name_to_idx[f"{root}:{q_key}"] = idx
            if q_key == "min":
                name_to_idx[f"{root}min"] = idx
            elif q_key == "maj":
                name_to_idx[f"{root}maj"] = idx
            elif q_key == "hdim7":
                name_to_idx[f"{root}m7b5"] = idx

    # Class 169 is Out of Vocabulary / Unknown
    vocab.append("X")
    name_to_idx["X"] = 169
    chord_specs.append((0, (), 0))

    return vocab, name_to_idx, chord_specs


CHORD_VOCABULARY_170, CHORD_TO_INDEX_170, CHORD_SPECS_170 = _build_170_vocabulary()


@dataclass
class ChordSegment:
    """Discrete chord detection segment with start and end times."""

    start: float
    end: float
    chord: str
    confidence: float

    def to_chord_event(self) -> ChordEvent:
        """Convert to Synesthesia ChordEvent schema with synesthetic color mapping."""
        from backend.schemas import ChordEvent
        from backend.tools.synesthesia_colors import get_chord_color

        chord_str = NO_CHORD_LABEL if self.chord in ("N", "X") else self.chord
        return ChordEvent(
            start=round(float(self.start), 3),
            end=round(float(self.end), 3),
            chord=chord_str,
            confidence=round(float(self.confidence), 3),
            color=get_chord_color(chord_str),
        )


def compute_log_cqt(
    y: np.ndarray,
    sr: int = SAMPLE_RATE,
    hop_length: int = HOP_LENGTH,
    n_bins: int = N_BINS,
    bins_per_octave: int = BINS_PER_OCTAVE,
    fmin: float = FMIN,
) -> np.ndarray:
    """Compute 144-bin log-CQT frequency representation.

    If librosa is available, uses librosa.cqt.
    Otherwise, computes log-CQT via analytic log-frequency filterbank on STFT.

    Returns:
        log_cqt: Float32 array of shape (n_bins, n_frames).
    """
    if len(y) == 0:
        return np.zeros((n_bins, 0), dtype=np.float32)

    n_fft = 4096
    if len(y) < n_fft:
        y = np.pad(y, (0, n_fft - len(y)), mode="constant")
    # Try librosa if installed
    try:
        import librosa

        cqt_complex = librosa.cqt(
            y=y,
            sr=sr,
            hop_length=hop_length,
            fmin=fmin,
            n_bins=n_bins,
            bins_per_octave=bins_per_octave,
        )
        cqt_mag = np.abs(cqt_complex)
        log_cqt = np.log1p(1000.0 * cqt_mag).astype(np.float32)
        return log_cqt
    except (ImportError, Exception):
        pass

    # Pure NumPy / SciPy analytic CQT filterbank from STFT
    n_fft = 4096
    freqs = fmin * (2.0 ** (np.arange(n_bins) / float(bins_per_octave)))
    q = 1.0 / (2.0 ** (1.0 / bins_per_octave) - 1.0)

    # Compute short-time Fourier transform
    f, t, stft_matrix = scipy.signal.stft(
        y,
        fs=sr,
        nperseg=n_fft,
        noverlap=n_fft - hop_length,
        boundary="zeros",
        padded=True,
    )
    stft_mag = np.abs(stft_matrix)  # shape: (n_fft // 2 + 1, n_frames)

    # Frequency-domain Gaussian filterbank mapping STFT bins -> CQT bins
    fft_freqs = f
    filterbank = np.zeros((n_bins, len(fft_freqs)), dtype=np.float32)

    for k in range(n_bins):
        fk = freqs[k]
        bw = fk / q
        sigma = bw / 2.355  # FWHM to Gaussian standard deviation
        # Gaussian weights
        dist = fft_freqs - fk
        w = np.exp(-0.5 * (dist / max(sigma, 1.0)) ** 2)
        sum_w = float(np.sum(w))
        if sum_w > 1e-9:
            filterbank[k] = (w / sum_w).astype(np.float32)

    cqt_mag = filterbank @ stft_mag  # shape: (n_bins, n_frames)
    log_cqt = np.log1p(1000.0 * cqt_mag).astype(np.float32)
    return log_cqt


def build_cqt_templates_170() -> tuple[list[str], np.ndarray]:
    """Construct 170-class normalized multi-octave CQT templates.

    Constructs 144-dimensional templates incorporating harmonic overtone decays,
    symmetric tuning bins, and dedicated bass-register weightings for slash-chord inversions.
    """
    templates = np.zeros((170, N_BINS), dtype=np.float32)

    # Octave weights: fundamental registers (octaves 1, 2, 3) carry highest chord energy
    octave_weights = np.array([0.7, 1.0, 1.0, 0.9, 0.6, 0.4], dtype=np.float32)

    # Interval weights: root and defining chord intervals (3rd, 5th, 7th)
    interval_weights = {
        0: 1.0,  # Root
        2: 0.85,  # 9th / 2nd
        3: 0.95,  # minor 3rd
        4: 0.95,  # major 3rd
        5: 0.85,  # 4th / 11th
        6: 0.90,  # dim 5th / b5
        7: 0.80,  # perfect 5th
        8: 0.90,  # aug 5th / b6
        9: 0.90,  # dim 7th / 6th
        10: 0.85,  # minor 7th
        11: 0.85,  # major 7th
    }

    for idx in range(1, 169):
        root_idx, intervals, bass_pc = CHORD_SPECS_170[idx]
        vec = np.zeros(N_BINS, dtype=np.float32)

        # Populate chord tones across all 6 octaves
        for oct_idx in range(6):
            oct_w = octave_weights[oct_idx]
            for iv in intervals:
                pitch_class = (root_idx + iv) % 12
                # In 24 bins per octave, 2 bins per semitone
                base_bin = oct_idx * 24 + pitch_class * 2
                w = interval_weights.get(iv, 0.8) * oct_w
                if 0 <= base_bin < N_BINS:
                    vec[base_bin] += w * 0.6
                if 0 <= base_bin - 1 < N_BINS:
                    vec[base_bin - 1] += w * 0.2
                if 0 <= base_bin + 1 < N_BINS:
                    vec[base_bin + 1] += w * 0.2

        # For slash chords (inversions), boost bass note in lowest octaves (octaves 0 and 1)
        if bass_pc != root_idx:
            for oct_idx in (0, 1):
                base_bin = oct_idx * 24 + bass_pc * 2
                if 0 <= base_bin < N_BINS:
                    vec[base_bin] += 1.5
                if 0 <= base_bin - 1 < N_BINS:
                    vec[base_bin - 1] += 0.5
                if 0 <= base_bin + 1 < N_BINS:
                    vec[base_bin + 1] += 0.5

        norm = float(np.linalg.norm(vec))
        if norm > 1e-9:
            templates[idx] = vec / norm

    # Template 0 (N) and 169 (X) remain zero
    return CHORD_VOCABULARY_170, templates


class BtcOnnxEngine:
    """Bi-directional Transformer for Chord Recognition (BTC) ONNX Inference Engine."""

    def __init__(self, model_path: str | Path | None = None) -> None:
        self.model_path = self._resolve_model_path(model_path)

        available_providers = ort.get_available_providers()
        priority = ["DmlExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"]
        self.providers = [p for p in priority if p in available_providers]
        if not self.providers:
            self.providers = ["CPUExecutionProvider"]

        self.session: ort.InferenceSession | None = None
        self.input_name: str = "cqt"
        self.output_name: str = "logits"
        self.is_onnx_ready: bool = False

        # Precompute rule-based templates for fallback
        self.vocab, self.templates = build_cqt_templates_170()

        self._initialize_session()

    def _resolve_model_path(self, explicit_path: str | Path | None) -> Path:
        """Resolve path to the BTC ONNX model file."""
        if explicit_path:
            return Path(explicit_path)

        env_path = os.environ.get(ENV_MODEL_PATH)
        if env_path:
            return Path(env_path)

        default_model = Path(__file__).parent / "models" / DEFAULT_MODEL_FILENAME
        if default_model.exists():
            return default_model

        v1_model = Path(__file__).parent / "models" / "btc_v1.onnx"
        if v1_model.exists():
            return v1_model

        return default_model

    def _initialize_session(self) -> None:
        """Attempt loading ONNX inference session."""
        if not self.model_path.exists() or self.model_path.stat().st_size < 1000:
            logger.info(
                "BTC ONNX model not found at %s. Engine will use rule-based CQT template inference.",
                self.model_path,
            )
            self.session = None
            self.is_onnx_ready = False
            return

        try:
            opts = ort.SessionOptions()
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            self.session = ort.InferenceSession(
                str(self.model_path), sess_options=opts, providers=self.providers
            )
            inputs = self.session.get_inputs()
            outputs = self.session.get_outputs()
            if inputs:
                self.input_name = inputs[0].name
            if outputs:
                self.output_name = outputs[0].name

            self.is_onnx_ready = True
            active = self.session.get_providers()
            logger.info(
                "Loaded BTC ONNX model from %s using active providers %s",
                self.model_path,
                active,
            )
        except Exception as e:
            logger.warning(
                "Failed to initialize BTC ONNX session from %s: %s. Using rule-based fallback.",
                self.model_path,
                e,
            )
            self.session = None
            self.is_onnx_ready = False

    def is_available(self) -> bool:
        """Return True if ONNX neural session is initialized and ready."""
        return self.is_onnx_ready and self.session is not None

    def predict(self, features: np.ndarray) -> np.ndarray:
        """Run chord prediction directly on feature representation.

        Args:
            features: Feature array of shape (batch, time, bins) or (time, bins) or (bins, time).

        Returns:
            np.ndarray: Predicted chord logits or probabilities.
        """
        arr = np.asarray(features)
        if arr.ndim == 3:
            # Expected (batch, time, 144) or (batch, 144, time)
            if arr.shape[2] != N_BINS and arr.shape[1] != N_BINS:
                raise ValueError(f"Expected {N_BINS} frequency bins, got {arr.shape[-1]}")
        elif arr.ndim == 2:
            if arr.shape[0] != N_BINS and arr.shape[1] != N_BINS:
                raise ValueError(f"Expected {N_BINS} frequency bins, got {arr.shape}")
        else:
            raise ValueError(f"Expected 2D or 3D feature array, got ndim={arr.ndim}")

        if self.is_available() and self.session is not None:
            if arr.ndim == 2:
                arr = np.expand_dims(arr, axis=0)
            outs = self.session.run(None, {self.input_name: arr.astype(np.float32)})
            return outs[0]

        # Rule-based template fallback
        if arr.ndim == 3:
            batch_size, time_steps, _ = arr.shape
            outputs = np.zeros((batch_size, time_steps, len(self.vocab)), dtype=np.float32)
            for b in range(batch_size):
                feat = arr[b] if arr.shape[-1] == N_BINS else arr[b].T
                norms = np.linalg.norm(feat, axis=-1, keepdims=True) + 1e-9
                unit = feat / norms
                outputs[b] = unit @ self.templates.T
            return outputs
        else:
            feat = arr if arr.shape[-1] == N_BINS else arr.T
            norms = np.linalg.norm(feat, axis=-1, keepdims=True) + 1e-9
            unit = feat / norms
            return unit @ self.templates.T

    def predict_chords(
        self,
        audio_path_or_array: str | Path | np.ndarray,
        sr: int = SAMPLE_RATE,
        beats: list[float] | None = None,
    ) -> list[ChordSegment]:
        """Predict chord sequence from audio file path or numpy array.

        Args:
            audio_path_or_array: Path to audio file or 1D/2D numpy array.
            sr: Audio sample rate (defaults to 22050 Hz).
            beats: Optional list of beat timestamps in seconds for beat-synchronous decoding.

        Returns:
            list[ChordSegment]: Consecutive chord segments.
        """
        # Load audio as 1D mono float32 at 22050 Hz
        y = self._load_mono_audio(audio_path_or_array, target_sr=SAMPLE_RATE)
        if len(y) < 512:
            return []

        # 144-bin log-CQT calculation
        log_cqt = compute_log_cqt(y, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
        n_frames = log_cqt.shape[1]
        time_per_frame = HOP_LENGTH / float(SAMPLE_RATE)

        # Compute per-frame RMS for silence detection
        rms = np.sqrt(np.mean(log_cqt**2, axis=0))

        if self.is_available():
            try:
                frame_predictions = self._predict_onnx(log_cqt, rms)
            except Exception as e:
                logger.warning("BTC ONNX model run failed: %s; falling back to CQT template matching.", e)
                frame_predictions = self._predict_cqt_templates(log_cqt, rms)
        else:
            frame_predictions = self._predict_cqt_templates(log_cqt, rms)

        # Post-processing: beat-sync pooling or temporal smoothing
        if beats and len(beats) >= 4:
            duration = n_frames * time_per_frame
            segments = self._decode_beat_sync(frame_predictions, beats, time_per_frame, duration)
        else:
            smoothed = self._smooth_predictions(frame_predictions, window_size=9)
            boundaries = [i * time_per_frame for i in range(n_frames + 1)]
            segments = self._predictions_to_segments(smoothed, boundaries)

        return segments

    def _load_mono_audio(
        self, audio: str | Path | np.ndarray, target_sr: int = SAMPLE_RATE
    ) -> np.ndarray:
        """Load and convert audio to 1D mono float32 at target_sr."""
        if isinstance(audio, (str, Path)):
            p = Path(audio)
            try:
                data, in_sr = sf.read(str(p), dtype="float32")
            except Exception as e:
                try:
                    import librosa

                    data, in_sr = librosa.load(str(p), sr=target_sr, mono=True)
                    return np.asarray(data, dtype=np.float32)
                except Exception as lib_err:
                    logger.error("Failed to load audio from %s: %s / %s", p, e, lib_err)
                    return np.zeros(0, dtype=np.float32)

            if data.ndim > 1:
                data = np.mean(data, axis=1)
        else:
            data = np.asarray(audio, dtype=np.float32)
            in_sr = target_sr
            if data.ndim > 1:
                # Average channels
                if data.shape[0] < data.shape[1]:
                    data = np.mean(data, axis=0)
                else:
                    data = np.mean(data, axis=1)

        if in_sr != target_sr and len(data) > 0:
            target_len = int(round(len(data) * float(target_sr) / float(in_sr)))
            data = scipy.signal.resample(data, target_len).astype(np.float32)

        return data.astype(np.float32)

    def _predict_onnx(
        self, log_cqt: np.ndarray, rms: np.ndarray
    ) -> list[tuple[str, float]]:
        """Run ONNX model inference on 144-bin log-CQT."""
        assert self.session is not None
        # log_cqt is (144, n_frames). BTC models typically expect (batch, time, 144)
        n_bins, n_frames = log_cqt.shape

        inputs = self.session.get_inputs()
        in_shape = inputs[0].shape

        if len(in_shape) == 3 and in_shape[1] == 144:
            inp = np.expand_dims(log_cqt, axis=0).astype(np.float32)  # (1, 144, time)
        else:
            inp = np.expand_dims(log_cqt.T, axis=0).astype(np.float32)  # (1, time, 144)

        ort_outs = self.session.run(None, {self.input_name: inp})
        logits = ort_outs[0]
        if logits.ndim == 3:
            logits = logits[0]  # (time, 170)

        # Softmax probabilities
        exp_logits = np.exp(logits - np.max(logits, axis=-1, keepdims=True))
        probs = exp_logits / np.sum(exp_logits, axis=-1, keepdims=True)

        best_idx = np.argmax(probs, axis=-1)
        confidences = np.max(probs, axis=-1)

        # Silence guard: force N.C. for silent frames
        nc_mask = rms < 1e-3

        predictions: list[tuple[str, float]] = []
        for t in range(n_frames):
            if nc_mask[t] or best_idx[t] == 0 or best_idx[t] == 169:
                predictions.append((NO_CHORD_LABEL, 0.0))
            else:
                label = self.vocab[best_idx[t]]
                predictions.append((label, float(confidences[t])))

        return predictions

    def _predict_cqt_templates(
        self, log_cqt: np.ndarray, rms: np.ndarray
    ) -> list[tuple[str, float]]:
        """High-precision rule-based CQT template matching fallback."""
        n_bins, n_frames = log_cqt.shape
        norms = np.linalg.norm(log_cqt, axis=0)
        valid = norms > 1e-9

        unit_cqt = np.zeros_like(log_cqt)
        unit_cqt[:, valid] = log_cqt[:, valid] / norms[valid]

        # Dot product with (170, 144) template bank
        scores = self.templates @ unit_cqt  # shape (170, n_frames)
        best_idx = np.argmax(scores, axis=0)

        # Fold 144-bin CQT center bins into 12-pitch-class profile for 7th guard
        chroma_12 = np.zeros((12, n_frames), dtype=np.float32)
        for oct_i in range(6):
            for pc in range(12):
                b = oct_i * 24 + pc * 2
                chroma_12[pc] += log_cqt[b]

        # 7th guard: only allow 7th pick if 7th note center energy has sufficient evidence vs root
        for t in range(n_frames):
            idx = best_idx[t]
            if 1 <= idx <= 168:
                root_idx, intervals, bass_pc = CHORD_SPECS_170[idx]
                has_7th = any(iv in (9, 10, 11) for iv in intervals)
                if has_7th:
                    seventh_iv = [iv for iv in intervals if iv in (9, 10, 11)][0]
                    seventh_pc = (root_idx + seventh_iv) % 12
                    root_energy = chroma_12[root_idx, t]
                    seventh_energy = chroma_12[seventh_pc, t]
                    if seventh_energy < 0.60 * root_energy:
                        label = self.vocab[idx]
                        if "maj7" in label:
                            triad_name = label.replace("maj7", "")
                        elif "m7" in label:
                            triad_name = label.replace("m7", "m")
                        elif "7" in label:
                            triad_name = label.replace("7", "")
                        else:
                            triad_name = label
                        if triad_name in CHORD_TO_INDEX_170:
                            best_idx[t] = CHORD_TO_INDEX_170[triad_name]

        best_scores = scores[best_idx, np.arange(n_frames)]

        # Silence / low match score thresholding
        nc_mask = (~valid) | (best_scores < 0.20) | (rms < 1e-3)

        predictions: list[tuple[str, float]] = []
        for t in range(n_frames):
            if nc_mask[t] or best_idx[t] == 0 or best_idx[t] == 169:
                predictions.append((NO_CHORD_LABEL, 0.0))
            else:
                label = self.vocab[best_idx[t]]
                conf = float(np.clip(best_scores[t], 0.0, 1.0))
                predictions.append((label, conf))

        return predictions

    def _smooth_predictions(
        self, frame_preds: list[tuple[str, float]], window_size: int = 9
    ) -> list[tuple[str, float]]:
        """Majority-vote temporal smoothing on frame labels."""
        n = len(frame_preds)
        half_w = window_size // 2
        smoothed: list[tuple[str, float]] = []

        for i in range(n):
            window = frame_preds[max(0, i - half_w) : min(n, i + half_w + 1)]
            counts: dict[str, int] = {}
            for label, _ in window:
                counts[label] = counts.get(label, 0) + 1

            most_common = max(counts, key=counts.get)
            matching_confs = [c for lbl, c in window if lbl == most_common]
            avg_conf = sum(matching_confs) / max(len(matching_confs), 1)
            smoothed.append((most_common, avg_conf))

        return smoothed

    def _decode_beat_sync(
        self,
        frame_preds: list[tuple[str, float]],
        beat_times: list[float],
        time_per_frame: float,
        duration: float,
    ) -> list[ChordSegment]:
        """Align chord predictions to beat boundaries."""
        n_frames = len(frame_preds)
        cuts = {int(round(t / time_per_frame)) for t in beat_times if 0.0 < t < duration}
        frame_bounds = sorted({0, n_frames} | {c for c in cuts if 0 < c < n_frames})

        segments: list[ChordSegment] = []
        for a, b in zip(frame_bounds, frame_bounds[1:]):
            if a >= b:
                continue
            window = frame_preds[a:b]
            counts: dict[str, int] = {}
            for label, _ in window:
                counts[label] = counts.get(label, 0) + 1

            most_common = max(counts, key=counts.get)
            matching_confs = [c for lbl, c in window if lbl == most_common]
            avg_conf = sum(matching_confs) / max(len(matching_confs), 1)

            start_t = a * time_per_frame
            end_t = b * time_per_frame

            # Merge with previous if label matches
            if segments and segments[-1].chord == most_common:
                prev = segments[-1]
                segments[-1] = ChordSegment(
                    start=prev.start,
                    end=end_t,
                    chord=most_common,
                    confidence=round((prev.confidence + avg_conf) / 2.0, 3),
                )
            else:
                segments.append(
                    ChordSegment(
                        start=round(start_t, 3),
                        end=round(end_t, 3),
                        chord=most_common,
                        confidence=round(avg_conf, 3),
                    )
                )

        return segments

    def _predictions_to_segments(
        self, frame_preds: list[tuple[str, float]], boundaries: list[float]
    ) -> list[ChordSegment]:
        """Merge consecutive identical frame labels into ChordSegments."""
        if not frame_preds:
            return []

        segments: list[ChordSegment] = []
        curr_label, curr_conf = frame_preds[0]
        start_t = boundaries[0]
        conf_acc = [curr_conf]

        for i in range(1, len(frame_preds)):
            label, conf = frame_preds[i]
            if label != curr_label:
                segments.append(
                    ChordSegment(
                        start=round(float(start_t), 3),
                        end=round(float(boundaries[i]), 3),
                        chord=curr_label,
                        confidence=round(sum(conf_acc) / len(conf_acc), 3),
                    )
                )
                curr_label = label
                start_t = boundaries[i]
                conf_acc = [conf]
            else:
                conf_acc.append(conf)

        segments.append(
            ChordSegment(
                start=round(float(start_t), 3),
                end=round(float(boundaries[-1]), 3),
                chord=curr_label,
                confidence=round(sum(conf_acc) / len(conf_acc), 3),
            )
        )

        # Merge spurious short boundary artifacts (< 0.15s) into adjacent segment
        if len(segments) > 1:
            pruned: list[ChordSegment] = []
            for seg in segments:
                if (seg.end - seg.start) < 0.15 and pruned:
                    prev = pruned[-1]
                    pruned[-1] = ChordSegment(
                        start=prev.start,
                        end=seg.end,
                        chord=prev.chord,
                        confidence=prev.confidence,
                    )
                else:
                    pruned.append(seg)
            if len(pruned) > 1 and (pruned[0].end - pruned[0].start) < 0.15:
                first = pruned.pop(0)
                second = pruned[0]
                pruned[0] = ChordSegment(
                    start=first.start,
                    end=second.end,
                    chord=second.chord,
                    confidence=second.confidence,
                )
            segments = pruned

        return segments
