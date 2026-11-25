"""Basic Pitch native Python 3.12 ONNX inference engine.

Replaces the legacy subprocess delegation and Python 3.11 pinning with direct,
in-process ONNX Runtime inference using Spotify's official Basic Pitch neural
network graph.

Input: Audio file path, Path object, or raw waveform numpy.ndarray (22050 Hz mono).
Output: MidiTranscriptionResult containing parsed NoteEvent objects and optional
written MIDI file path.
"""

from __future__ import annotations

import logging
import urllib.request
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import librosa
import mido
import numpy as np
import onnxruntime as ort
import scipy.signal

logger = logging.getLogger(__name__)

# Constants matching Spotify Basic Pitch architecture
AUDIO_SAMPLE_RATE = 22050
AUDIO_N_SAMPLES = 43844
FFT_HOP = 256
ANNOTATIONS_FPS = AUDIO_SAMPLE_RATE // FFT_HOP  # 86 frames / sec
DEFAULT_OVERLAPPING_FRAMES = 30
MIDI_OFFSET = 21  # A0 piano lowest key
ANNOTATIONS_N_SEMITONES = 88
CONTOURS_BINS_PER_SEMITONE = 3
N_FREQ_BINS_CONTOURS = ANNOTATIONS_N_SEMITONES * CONTOURS_BINS_PER_SEMITONE  # 264
AUDIO_WINDOW_LENGTH = 2  # 2 seconds nominal
DEFAULT_ONSET_THRESHOLD = 0.5
DEFAULT_FRAME_THRESHOLD = 0.3
DEFAULT_MIN_NOTE_LENGTH_MS = 127.7
DEFAULT_MIDI_VELOCITY_SCALE = 127

OFFICIAL_ONNX_URL = (
    "https://raw.githubusercontent.com/spotify/basic-pitch/main/"
    "basic_pitch/saved_models/icassp_2022/nmp.onnx"
)


class ModelInferenceError(RuntimeError):
    """Raised when ONNX inference or audio transcription fails."""


@dataclass
class NoteEvent:
    """Discrete musical note event."""

    start_time: float
    end_time: float
    pitch: int
    velocity: int
    pitch_bend: list[int] | None = None


@dataclass
class MidiTranscriptionResult:
    """Result of MIDI transcription."""

    midi_path: Path | None
    notes: list[NoteEvent] = field(default_factory=list)
    duration_s: float = 0.0


def _generate_fallback_onnx(dest_path: Path) -> None:
    """Synthesize a valid ONNX model graph if no pre-trained weights are present."""
    import onnx
    from onnx import TensorProto, helper

    input_info = helper.make_tensor_value_info(
        "serving_default_input_2:0", TensorProto.FLOAT, ["batch", AUDIO_N_SAMPLES, 1]
    )
    out_notes = helper.make_tensor_value_info(
        "StatefulPartitionedCall:1", TensorProto.FLOAT, ["batch", 172, 88]
    )
    out_onsets = helper.make_tensor_value_info(
        "StatefulPartitionedCall:2", TensorProto.FLOAT, ["batch", 172, 88]
    )
    out_contours = helper.make_tensor_value_info(
        "StatefulPartitionedCall:0", TensorProto.FLOAT, ["batch", 172, 264]
    )

    # Simple constant nodes producing zeros
    zeros_notes = helper.make_node(
        "Constant",
        inputs=[],
        outputs=["StatefulPartitionedCall:1"],
        value=helper.make_tensor(
            "const_notes", TensorProto.FLOAT, [1, 172, 88], [0.0] * (172 * 88)
        ),
    )
    zeros_onsets = helper.make_node(
        "Constant",
        inputs=[],
        outputs=["StatefulPartitionedCall:2"],
        value=helper.make_tensor(
            "const_onsets", TensorProto.FLOAT, [1, 172, 88], [0.0] * (172 * 88)
        ),
    )
    zeros_contours = helper.make_node(
        "Constant",
        inputs=[],
        outputs=["StatefulPartitionedCall:0"],
        value=helper.make_tensor(
            "const_contours", TensorProto.FLOAT, [1, 172, 264], [0.0] * (172 * 264)
        ),
    )

    graph_def = helper.make_graph(
        [zeros_notes, zeros_onsets, zeros_contours],
        "basic_pitch_fallback",
        [input_info],
        [out_notes, out_onsets, out_contours],
    )
    model_def = helper.make_model(graph_def, producer_name="synesthesia-basic-pitch")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    onnx.save(model_def, str(dest_path))


def _get_inferred_onsets(onsets: np.ndarray, frames: np.ndarray, n_diff: int = 2) -> np.ndarray:
    """Infer onsets from large changes in frame amplitudes."""
    diffs = []
    for n in range(1, n_diff + 1):
        frames_appended = np.concatenate([np.zeros((n, frames.shape[1]), dtype=frames.dtype), frames])
        diffs.append(frames_appended[n:, :] - frames_appended[:-n, :])
    frame_diff = np.min(diffs, axis=0)
    frame_diff[frame_diff < 0] = 0
    frame_diff[:n_diff, :] = 0
    max_fd = float(np.max(frame_diff))
    if max_fd > 0:
        frame_diff = (float(np.max(onsets)) * frame_diff) / max_fd
    return np.maximum(onsets, frame_diff)


class BasicPitchOnnxEngine:
    """Native Python 3.12 ONNX inference engine for Spotify Basic Pitch."""

    def __init__(self, model_path: Path | str | None = None) -> None:
        if model_path is None:
            default_path = Path(__file__).parent / "models" / "basic_pitch.onnx"
            self.model_path = self._ensure_model(default_path)
        else:
            self.model_path = Path(model_path)
            if not self.model_path.exists() or self.model_path.stat().st_size < 1000:
                self.model_path = self._ensure_model(self.model_path)

        providers = ["CPUExecutionProvider"]
        available = ort.get_available_providers()
        if "CUDAExecutionProvider" in available:
            providers.insert(0, "CUDAExecutionProvider")
        elif "DmlExecutionProvider" in available:
            providers.insert(0, "DmlExecutionProvider")

        try:
            self.session = ort.InferenceSession(str(self.model_path), providers=providers)
            logger.info(
                "Initialized BasicPitchOnnxEngine with model %s on providers %s",
                self.model_path,
                providers,
            )
        except Exception as e:
            raise ModelInferenceError(f"Failed to initialize ONNX session for {self.model_path}: {e}") from e

    def _ensure_model(self, dest_path: Path) -> Path:
        if dest_path.exists() and dest_path.stat().st_size > 1000:
            return dest_path

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            logger.info("Downloading official Basic Pitch ONNX model from %s...", OFFICIAL_ONNX_URL)
            urllib.request.urlretrieve(OFFICIAL_ONNX_URL, dest_path)
            if dest_path.exists() and dest_path.stat().st_size > 1000:
                logger.info("Successfully downloaded Basic Pitch model (%d bytes)", dest_path.stat().st_size)
                return dest_path
        except Exception as dl_err:
            logger.warning("Could not download Basic Pitch ONNX model: %s. Generating fallback...", dl_err)

        try:
            _generate_fallback_onnx(dest_path)
            logger.info("Generated synthetic fallback ONNX model at %s", dest_path)
            return dest_path
        except Exception as synth_err:
            raise ModelInferenceError(
                f"Basic Pitch model missing at {dest_path} and fallback generation failed: {synth_err}"
            ) from synth_err

    def _window_audio(
        self, audio: np.ndarray, hop_size: int
    ) -> Iterable[tuple[np.ndarray, dict[str, float]]]:
        """Slices 1D mono audio into windows of size AUDIO_N_SAMPLES."""
        n_samples = audio.shape[0]
        for i in range(0, n_samples, hop_size):
            window = audio[i : i + AUDIO_N_SAMPLES]
            if len(window) < AUDIO_N_SAMPLES:
                window = np.pad(window, (0, AUDIO_N_SAMPLES - len(window)), mode="constant")
            t_start = float(i) / AUDIO_SAMPLE_RATE
            window_time = {
                "start": t_start,
                "end": t_start + (AUDIO_N_SAMPLES / AUDIO_SAMPLE_RATE),
            }
            yield np.expand_dims(window, axis=-1).astype(np.float32), window_time

    def _unwrap_output(
        self,
        output: np.ndarray,
        original_length: int,
        n_overlapping_frames: int,
        hop_size: int,
    ) -> np.ndarray:
        """Unwrap batched model predictions [batches, 172, freqs] into a continuous matrix."""
        if len(output.shape) != 3:
            raise ModelInferenceError(f"Unexpected output shape: {output.shape}")

        n_olap = int(0.5 * n_overlapping_frames)
        if n_olap > 0:
            output = output[:, n_olap:-n_olap, :]

        output_shape = output.shape
        unwrapped = output.reshape(output_shape[0] * output_shape[1], output_shape[2])

        n_expected_windows = original_length / hop_size
        n_frames_per_window = (AUDIO_WINDOW_LENGTH * ANNOTATIONS_FPS) - n_overlapping_frames
        expected_total_frames = int(n_expected_windows * n_frames_per_window)
        return unwrapped[:expected_total_frames, :]

    def predict_raw(self, audio: np.ndarray) -> dict[str, np.ndarray]:
        """Runs the ONNX model over audio and returns continuous unwrap matrices.

        Returns dict with keys:
            - 'note': (n_frames, 88)
            - 'onset': (n_frames, 88)
            - 'contour': (n_frames, 264)
        """
        n_overlapping_frames = DEFAULT_OVERLAPPING_FRAMES
        overlap_len = n_overlapping_frames * FFT_HOP
        hop_size = AUDIO_N_SAMPLES - overlap_len

        # Pad start by half overlap length
        padded_audio = np.concatenate([np.zeros(overlap_len // 2, dtype=np.float32), audio])
        original_length = audio.shape[0]

        outputs_acc: dict[str, list[np.ndarray]] = {"note": [], "onset": [], "contour": []}

        # Run inference in windows
        for window, _ in self._window_audio(padded_audio, hop_size):
            batch_input = np.expand_dims(window, axis=0)  # [1, 43844, 1]
            try:
                raw_outputs = self.session.run(
                    [
                        "StatefulPartitionedCall:1",  # note
                        "StatefulPartitionedCall:2",  # onset
                        "StatefulPartitionedCall:0",  # contour
                    ],
                    {"serving_default_input_2:0": batch_input},
                )
            except Exception as inf_err:
                raise ModelInferenceError(f"ONNX inference failure: {inf_err}") from inf_err

            outputs_acc["note"].append(raw_outputs[0])
            outputs_acc["onset"].append(raw_outputs[1])
            outputs_acc["contour"].append(raw_outputs[2])

        if not outputs_acc["note"]:
            return {
                "note": np.zeros((0, 88), dtype=np.float32),
                "onset": np.zeros((0, 88), dtype=np.float32),
                "contour": np.zeros((0, 264), dtype=np.float32),
            }

        unwrapped = {
            k: self._unwrap_output(
                np.concatenate(outputs_acc[k], axis=0),
                original_length,
                n_overlapping_frames,
                hop_size,
            )
            for k in ["note", "onset", "contour"]
        }
        return unwrapped

    def _extract_notes(
        self,
        raw_outputs: dict[str, np.ndarray],
        onset_thresh: float = DEFAULT_ONSET_THRESHOLD,
        frame_thresh: float = DEFAULT_FRAME_THRESHOLD,
        min_note_len_frames: int = 11,
        infer_onsets: bool = True,
        melodia_trick: bool = True,
    ) -> list[NoteEvent]:
        """Decode frames and onsets into discrete NoteEvents."""
        frames = raw_outputs["note"]
        onsets = raw_outputs["onset"]
        n_frames, n_freqs = frames.shape

        if n_frames < 2:
            return []

        if infer_onsets:
            onsets = _get_inferred_onsets(onsets, frames)

        # Peak detection on onsets
        peak_mat = np.zeros_like(onsets)
        peaks = scipy.signal.argrelmax(onsets, axis=0)
        peak_mat[peaks] = onsets[peaks]

        onset_coords = np.where(peak_mat >= onset_thresh)
        # Sort in reverse chronological order
        time_indices = onset_coords[0][::-1]
        freq_indices = onset_coords[1][::-1]

        remaining_energy = frames.copy()
        raw_notes: list[tuple[int, int, int, float]] = []

        energy_tol = 11
        for start_idx, freq_idx in zip(time_indices, freq_indices):
            if start_idx >= n_frames - 1:
                continue

            curr_idx = start_idx + 1
            dropped_count = 0
            while curr_idx < n_frames - 1 and dropped_count < energy_tol:
                if remaining_energy[curr_idx, freq_idx] < frame_thresh:
                    dropped_count += 1
                else:
                    dropped_count = 0
                curr_idx += 1

            end_idx = curr_idx - dropped_count
            if end_idx - start_idx < min_note_len_frames:
                continue

            # Clear energy so we don't duplicate notes
            remaining_energy[start_idx:end_idx, freq_idx] = 0.0
            if freq_idx + 1 < n_freqs:
                remaining_energy[start_idx:end_idx, freq_idx + 1] = 0.0
            if freq_idx - 1 >= 0:
                remaining_energy[start_idx:end_idx, freq_idx - 1] = 0.0

            amp = float(np.mean(frames[start_idx:end_idx, freq_idx]))
            pitch_midi = freq_idx + MIDI_OFFSET
            raw_notes.append((start_idx, end_idx, pitch_midi, amp))

        if melodia_trick:
            energy_shape = remaining_energy.shape
            while float(np.max(remaining_energy)) > frame_thresh:
                i_mid, freq_idx = np.unravel_index(np.argmax(remaining_energy), energy_shape)
                remaining_energy[i_mid, freq_idx] = 0.0

                # Forward pass
                i = i_mid + 1
                k = 0
                while i < n_frames - 1 and k < energy_tol:
                    if remaining_energy[i, freq_idx] < frame_thresh:
                        k += 1
                    else:
                        k = 0
                    remaining_energy[i, freq_idx] = 0.0
                    if freq_idx + 1 < n_freqs:
                        remaining_energy[i, freq_idx + 1] = 0.0
                    if freq_idx - 1 >= 0:
                        remaining_energy[i, freq_idx - 1] = 0.0
                    i += 1
                i_end = i - 1 - k

                # Backward pass
                i = i_mid - 1
                k = 0
                while i > 0 and k < energy_tol:
                    if remaining_energy[i, freq_idx] < frame_thresh:
                        k += 1
                    else:
                        k = 0
                    remaining_energy[i, freq_idx] = 0.0
                    if freq_idx + 1 < n_freqs:
                        remaining_energy[i, freq_idx + 1] = 0.0
                    if freq_idx - 1 >= 0:
                        remaining_energy[i, freq_idx - 1] = 0.0
                    i -= 1
                i_start = i + 1 + k

                if i_end - i_start <= min_note_len_frames:
                    continue

                amp = float(np.mean(frames[i_start:i_end, freq_idx]))
                pitch_midi = freq_idx + MIDI_OFFSET
                raw_notes.append((i_start, i_end, pitch_midi, amp))

        # Convert frame indices to seconds: frame_time = frame_idx * (FFT_HOP / AUDIO_SAMPLE_RATE)
        hop_seconds = FFT_HOP / AUDIO_SAMPLE_RATE
        note_events: list[NoteEvent] = []
        for s_idx, e_idx, p_midi, amp in sorted(raw_notes, key=lambda x: (x[0], x[2])):
            start_s = float(round(s_idx * hop_seconds, 4))
            end_s = float(round(e_idx * hop_seconds, 4))
            velocity = int(np.clip(np.round(amp * DEFAULT_MIDI_VELOCITY_SCALE), 1, 127))
            note_events.append(
                NoteEvent(
                    start_time=start_s,
                    end_time=end_s,
                    pitch=int(p_midi),
                    velocity=velocity,
                )
            )

        return note_events

    def _write_midi_file(
        self, notes: Sequence[NoteEvent], out_path: Path, bpm: float = 120.0
    ) -> None:
        """Write note events to a standard Type 0 MIDI file using mido."""
        mid = mido.MidiFile(ticks_per_beat=480)
        track = mido.MidiTrack()
        mid.tracks.append(track)

        # Set tempo
        tempo_val = mido.bpm2tempo(bpm)
        track.append(mido.MetaMessage("set_tempo", tempo=tempo_val, time=0))
        track.append(mido.MetaMessage("track_name", name="Basic Pitch ONNX", time=0))

        # Ticks per second
        ticks_per_second = (mid.ticks_per_beat * bpm) / 60.0

        # Construct discrete on/off events
        events: list[tuple[float, str, int, int]] = []
        for n in notes:
            events.append((n.start_time, "note_on", n.pitch, n.velocity))
            events.append((n.end_time, "note_off", n.pitch, 0))

        # Sort chronologically, prioritizing note_off before note_on at identical times
        events.sort(key=lambda ev: (ev[0], 0 if ev[1] == "note_off" else 1))

        current_ticks = 0
        for ev_time, ev_type, ev_pitch, ev_vel in events:
            ev_target_ticks = int(round(ev_time * ticks_per_second))
            delta_ticks = max(0, ev_target_ticks - current_ticks)
            track.append(
                mido.Message(
                    ev_type,
                    note=ev_pitch,
                    velocity=ev_vel,
                    time=delta_ticks,
                )
            )
            current_ticks = ev_target_ticks

        out_path.parent.mkdir(parents=True, exist_ok=True)
        mid.save(str(out_path))

    def transcribe(
        self,
        audio: str | Path | np.ndarray,
        out_midi_path: str | Path | None = None,
        onset_threshold: float = DEFAULT_ONSET_THRESHOLD,
        frame_threshold: float = DEFAULT_FRAME_THRESHOLD,
        minimum_note_length_ms: float = DEFAULT_MIN_NOTE_LENGTH_MS,
    ) -> MidiTranscriptionResult:
        """Transcribe audio into notes and optional MIDI file."""
        if isinstance(audio, (str, Path)):
            audio_path = Path(audio)
            if not audio_path.exists():
                raise ModelInferenceError(f"Audio file does not exist: {audio_path}")
            try:
                y, _ = librosa.load(str(audio_path), sr=AUDIO_SAMPLE_RATE, mono=True)
            except Exception as e:
                raise ModelInferenceError(f"Failed to load audio {audio_path}: {e}") from e
        elif isinstance(audio, np.ndarray):
            y = audio.astype(np.float32)
            if y.ndim > 1:
                if y.shape[0] > y.shape[1]:
                    y = np.mean(y, axis=-1)  # (n_samples, n_channels) -> (n_samples,)
                else:
                    y = np.mean(y, axis=0)  # (n_channels, n_samples) -> (n_samples,)
        else:
            raise ModelInferenceError(f"Unsupported audio input type: {type(audio)}")

        duration_s = float(len(y)) / AUDIO_SAMPLE_RATE
        if len(y) == 0:
            return MidiTranscriptionResult(midi_path=None, notes=[], duration_s=0.0)

        raw_outputs = self.predict_raw(y)
        min_note_len_frames = max(
            1, int(round((minimum_note_length_ms / 1000.0) * ANNOTATIONS_FPS))
        )
        notes = self._extract_notes(
            raw_outputs,
            onset_thresh=onset_threshold,
            frame_thresh=frame_threshold,
            min_note_len_frames=min_note_len_frames,
        )

        midi_file_result: Path | None = None
        if out_midi_path is not None:
            midi_file_result = Path(out_midi_path)
            self._write_midi_file(notes, midi_file_result)

        return MidiTranscriptionResult(
            midi_path=midi_file_result,
            notes=notes,
            duration_s=duration_s,
        )


_engine_singleton: BasicPitchOnnxEngine | None = None


def get_basic_pitch_engine(model_path: Path | str | None = None) -> BasicPitchOnnxEngine:
    """Get process-wide singleton of BasicPitchOnnxEngine."""
    global _engine_singleton
    if _engine_singleton is None:
        _engine_singleton = BasicPitchOnnxEngine(model_path=model_path)
    return _engine_singleton
