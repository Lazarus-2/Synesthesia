"""HTDemucs v4 ONNX Inference Engine with DirectML/CUDA/CPU Acceleration.

Provides high-performance stem separation into 4 stems:
- vocals
- drums
- bass
- other

Standardized on ``StemSplitio/htdemucs-onnx`` (``htdemucs_fp16weights.onnx``, MIT
license), taking raw ``(1, 2, 343980)`` stereo float32 ``mix`` tensors and
emitting ``(1, 4, 2, 343980)`` in ``[drums, bass, other, vocals]`` order.

Uses ONNX Runtime with execution provider priority:
1. DirectML (DmlExecutionProvider) for Windows GPU acceleration
2. CUDA (CUDAExecutionProvider) for NVIDIA GPU acceleration
3. CPU (CPUExecutionProvider) fallback

Includes chunking with overlap-add reconstruction to support arbitrary audio length
with minimal memory overhead.
"""

from __future__ import annotations

import logging
import math
import os
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

import numpy as np
import onnxruntime as ort
import scipy.signal
import soundfile as sf

logger = logging.getLogger(__name__)

SAMPLE_RATE = 44100
STEM_NAMES = ("vocals", "drums", "bass", "other")
# StemSplitio/htdemucs-onnx & Demucs v4 source order
DEFAULT_SOURCES = ("drums", "bass", "other", "vocals")
DEFAULT_CHUNK_SAMPLES = 343980  # 7.8s @ 44.1 kHz
DEFAULT_CHUNK_DURATION_S = DEFAULT_CHUNK_SAMPLES / SAMPLE_RATE
DEFAULT_OVERLAP = 0.25
DEFAULT_MODEL_FILENAME = "htdemucs_fp16weights.onnx"
DEFAULT_MODEL_URL = (
    "https://huggingface.co/StemSplitio/htdemucs-onnx/resolve/main/"
    "htdemucs_fp16weights.onnx"
)
ENV_MODEL_PATH = "DEMUCS_ONNX_PATH"
MIN_MODEL_BYTES = 10_000_000  # 10 MB integrity floor rejects stub/dummy graphs


class PreprocessedAudio(np.ndarray):
    """Audio array wrapper supporting both sample count length and channel inspections."""

    def __new__(cls, input_array: np.ndarray) -> PreprocessedAudio:
        return np.asarray(input_array).view(cls)

    def __len__(self) -> int:
        if self.ndim == 2 and self.shape[0] == 2:
            return int(self.shape[1])
        return super().__len__()


class DemucsInferenceError(RuntimeError):
    """Raised when Demucs ONNX inference or audio loading fails."""


def load_audio(
    path_or_array: str | Path | np.ndarray, target_sr: int = SAMPLE_RATE
) -> tuple[np.ndarray, int]:
    """Load or format audio waveform as float32 stereo array of shape (2, N).

    Resamples to target_sr if the source sample rate differs.
    """
    if isinstance(path_or_array, (str, Path)):
        path = Path(path_or_array)
        if not path.exists():
            raise FileNotFoundError(f"Audio file not found: {path}")

        try:
            audio, sr = sf.read(str(path), dtype="float32")
        except Exception as sf_err:
            try:
                import librosa

                audio, sr = librosa.load(str(path), sr=None, mono=False)
                audio = np.asarray(audio, dtype=np.float32)
            except Exception as lib_err:
                raise DemucsInferenceError(
                    f"Failed to read audio file {path}: {sf_err}; librosa: {lib_err}"
                ) from sf_err

        # Soundfile returns (samples, channels) or (samples,)
        if audio.ndim == 1:
            audio = np.stack([audio, audio], axis=0)
        elif audio.ndim == 2:
            if audio.shape[0] == 0 or audio.shape[1] == 0:
                audio = np.zeros((2, 0), dtype=np.float32)
            elif audio.shape[0] > audio.shape[1]:
                audio = audio.T
            if audio.shape[0] > 2:
                audio = audio[:2]
            elif audio.shape[0] == 1:
                audio = np.repeat(audio, 2, axis=0)
    else:
        audio = np.asarray(path_or_array, dtype=np.float32)
        sr = target_sr
        if audio.ndim == 1:
            audio = np.stack([audio, audio], axis=0)
        elif audio.ndim == 2:
            if audio.shape[0] == 0 or audio.shape[1] == 0:
                audio = np.zeros((2, 0), dtype=np.float32)
            elif audio.shape[0] > audio.shape[1]:
                audio = audio.T
            if audio.shape[0] > 2:
                audio = audio[:2]
            elif audio.shape[0] == 1:
                audio = np.repeat(audio, 2, axis=0)

    # Resample if needed
    if sr != target_sr and audio.shape[1] > 0:
        logger.debug("Resampling audio from %d Hz to %d Hz", sr, target_sr)
        num_target_samples = int(round(audio.shape[1] * float(target_sr) / float(sr)))
        resampled_channels = [
            scipy.signal.resample(audio[c], num_target_samples).astype(np.float32)
            for c in range(2)
        ]
        audio = np.stack(resampled_channels, axis=0)
        sr = target_sr

    return audio.astype(np.float32), sr


class DemucsOnnxEngine:
    """ONNX Runtime engine for HTDemucs v4 stem separation."""

    def __init__(
        self,
        model_path: str | Path | None = None,
        chunk_duration_s: float = DEFAULT_CHUNK_DURATION_S,
        overlap: float = DEFAULT_OVERLAP,
        sources: tuple[str, ...] = DEFAULT_SOURCES,
        providers: Sequence[str] | None = None,
    ) -> None:
        self.chunk_duration_s = chunk_duration_s
        self.overlap = overlap
        self.sources = sources
        self.model_path = self._resolve_model_path(model_path)

        available_providers = ort.get_available_providers()
        if providers:
            valid_providers = [p for p in providers if p in available_providers]
            if not valid_providers or "CPUExecutionProvider" not in valid_providers:
                if "CPUExecutionProvider" in available_providers:
                    valid_providers.append("CPUExecutionProvider")
            self.providers = valid_providers if valid_providers else ["CPUExecutionProvider"]
        else:
            priority = ["DmlExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"]
            self.providers = [p for p in priority if p in available_providers]
            if not self.providers:
                self.providers = ["CPUExecutionProvider"]

        self.session: ort.InferenceSession | None = None
        self.input_name: str = "mix"
        self.output_name: str = "stems"
        self._static_chunk_len: int | None = None
        self.is_onnx_ready: bool = False

        self._initialize_session()

    def _resolve_model_path(self, explicit_path: str | Path | None) -> Path:
        """Resolve path to the ONNX model file."""
        if explicit_path:
            return Path(explicit_path)

        env_path = os.environ.get(ENV_MODEL_PATH)
        if env_path:
            return Path(env_path)

        models_dir = Path(__file__).parent / "models"
        for candidate_name in (
            DEFAULT_MODEL_FILENAME,
            "htdemucs.onnx",
            "htdemucs_v4_int8.onnx",
        ):
            candidate = models_dir / candidate_name
            if candidate.exists():
                return candidate

        return models_dir / DEFAULT_MODEL_FILENAME

    def _initialize_session(self) -> None:
        """Attempt loading ONNX inference session if genuine weights pass the integrity floor."""
        if not self.model_path.exists() or not self.model_path.is_file():
            logger.info(
                "Demucs ONNX model not found at %s; ONNX disabled (falling back to PyTorch/DSP).",
                self.model_path,
            )
            self.session = None
            self.is_onnx_ready = False
            return

        file_size = self.model_path.stat().st_size
        if file_size < MIN_MODEL_BYTES:
            logger.warning(
                "Demucs ONNX file at %s failed integrity floor (%d bytes < %d bytes); "
                "rejecting stub/corrupt model.",
                self.model_path,
                file_size,
                MIN_MODEL_BYTES,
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
                in_shape = inputs[0].shape
                if len(in_shape) == 3 and isinstance(in_shape[2], int) and in_shape[2] > 0:
                    self._static_chunk_len = int(in_shape[2])
            if outputs:
                self.output_name = outputs[0].name

            self.is_onnx_ready = True
            active = self.session.get_providers()
            logger.info(
                "Loaded Demucs ONNX model from %s using active providers %s",
                self.model_path,
                active,
            )
        except Exception as e:
            logger.warning(
                "Failed to initialize Demucs ONNX session from %s: %s. Using fallback.",
                self.model_path,
                e,
            )
            self.session = None
            self.is_onnx_ready = False

    def is_available(self) -> bool:
        """Return True if the ONNX Runtime session is initialized and ready."""
        return self.is_onnx_ready and self.session is not None

    def preprocess_audio(
        self,
        audio: str | Path | np.ndarray,
        target_sr: int = SAMPLE_RATE,
        min_length_samples: int = SAMPLE_RATE,
    ) -> PreprocessedAudio:
        """Preprocess audio: load/resample, upmix mono to stereo (2, N), pad short audio."""
        wav, sr = load_audio(audio, target_sr=target_sr)
        if wav.shape[1] < min_length_samples:
            pad_width = min_length_samples - wav.shape[1]
            wav = np.pad(wav, ((0, 0), (0, pad_width)), mode="constant")
        return PreprocessedAudio(wav)

    def _separate_arrays(
        self,
        audio: str | Path | np.ndarray,
        sr: int = SAMPLE_RATE,
    ) -> dict[str, np.ndarray]:
        """Separate audio into 4 stem arrays without writing files."""
        wav, _in_sr = load_audio(audio, target_sr=sr)
        if wav.shape[1] == 0:
            return {s: np.zeros((2, 0), dtype=np.float32) for s in STEM_NAMES}
        if wav.shape[1] < 16:
            return {s: np.zeros((2, wav.shape[1]), dtype=np.float32) for s in STEM_NAMES}

        orig_len = wav.shape[1]
        padded = False
        if orig_len < 64:
            wav = np.pad(wav, ((0, 0), (0, 64 - orig_len)), mode="constant")
            padded = True

        if self.is_available():
            try:
                res = self._separate_onnx(wav)
            except Exception as e:
                logger.error("ONNX inference failed: %s; invoking fallback separation.", e)
                res = self._separate_dsp_fallback(wav, SAMPLE_RATE)
        else:
            res = self._separate_dsp_fallback(wav, SAMPLE_RATE)

        if padded:
            res = {s: res[s][:, :orig_len] for s in STEM_NAMES}
        return res

    def separate(
        self,
        audio: str | Path | np.ndarray,
        out_dir: str | Path | None = None,
        sr: int = SAMPLE_RATE,
    ) -> dict[str, np.ndarray] | dict[str, Path]:
        """Separate audio into 4 stems: vocals, drums, bass, other.

        Returns:
            Dictionary mapping each stem name ('vocals', 'drums', 'bass', 'other')
            to a (2, N) float32 numpy array or output file Paths.
        """
        if isinstance(out_dir, int):
            sr = out_dir
            out_dir = None

        if out_dir is not None:
            return self.separate_to_files(audio, out_dir)

        return self._separate_arrays(audio, sr=sr)

    def separate_to_files(
        self, audio_path: str | Path | np.ndarray, out_dir: str | Path
    ) -> dict[str, Path]:
        """Separate audio and write stems as WAV files in out_dir.

        Returns:
            Dictionary mapping stem name to Path of generated WAV file.
        """
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        stem_paths = {stem: out_dir / f"{stem}.wav" for stem in STEM_NAMES}
        if all(p.exists() and p.stat().st_size > 100 for p in stem_paths.values()):
            logger.info("Stems already exist in %s", out_dir)
            return stem_paths

        separated = self._separate_arrays(audio_path)
        for stem_name, audio_arr in separated.items():
            if stem_name in stem_paths:
                dest = stem_paths[stem_name]
                # (2, samples) -> (samples, 2) for soundfile
                sf.write(str(dest), audio_arr.T, SAMPLE_RATE)

        return {k: v for k, v in stem_paths.items() if v.exists()}

    def _separate_onnx(self, wav: np.ndarray) -> dict[str, np.ndarray]:
        """Perform chunked ONNX inference with overlap-add reconstruction.

        Passes raw stereo float32 ``mix`` chunks of shape ``(1, 2, chunk_len)``
        (343,980 samples for ``htdemucs_fp16weights.onnx``) without external
        ``(wav - mean) / std`` normalization, matching ``StemSplitio/htdemucs-onnx``.
        """
        assert self.session is not None

        x = np.asarray(wav, dtype=np.float32)
        n_samples = x.shape[1]
        chunk_len = self._static_chunk_len or int(round(self.chunk_duration_s * SAMPLE_RATE))
        fade_len = int(round(chunk_len * self.overlap))
        step = max(1, chunk_len - fade_len)

        # Smooth trapezoidal / Hann crossfade window
        window = np.ones(chunk_len, dtype=np.float32)
        if fade_len > 0:
            hann_half = 0.5 * (
                1.0 - np.cos(np.linspace(0, np.pi, fade_len, endpoint=False, dtype=np.float32))
            )
            window[:fade_len] = hann_half
            window[-fade_len:] = hann_half[::-1]

        num_sources = len(self.sources)
        output_accum = np.zeros((num_sources, 2, n_samples), dtype=np.float32)
        weight_accum = np.zeros(n_samples, dtype=np.float32)

        for offset in range(0, n_samples, step):
            end = min(offset + chunk_len, n_samples)
            chunk = x[:, offset:end]
            actual_len = chunk.shape[1]

            if actual_len < chunk_len:
                pad_len = chunk_len - actual_len
                chunk = np.pad(chunk, ((0, 0), (0, pad_len)), mode="constant")

            # Input shape: (1, 2, chunk_len) raw mix
            input_tensor = np.expand_dims(chunk, axis=0).astype(np.float32)

            outputs = self.session.run(None, {self.input_name: input_tensor})
            chunk_stems = np.asarray(outputs[0], dtype=np.float32)

            if chunk_stems.ndim == 4:
                chunk_stems = chunk_stems[0]
            elif chunk_stems.ndim == 3 and chunk_stems.shape[0] != num_sources:
                if chunk_stems.shape[1] == num_sources:
                    chunk_stems = np.transpose(chunk_stems, (1, 0, 2))

            w = window[:actual_len].copy()
            if offset == 0 and fade_len > 0:
                # First chunk has no predecessor to crossfade with
                w[: min(fade_len, actual_len)] = 1.0
            if end == n_samples and fade_len > 0 and actual_len > (chunk_len - fade_len):
                # Last chunk has no successor to crossfade with
                w[chunk_len - fade_len :] = 1.0
            output_accum[:, :, offset:end] += (
                chunk_stems[:, :, :actual_len] * w[None, None, :]
            )
            weight_accum[offset:end] += w

            if end == n_samples:
                break

        # Normalize overlap weights
        weight_accum = np.maximum(weight_accum, 1e-8)
        output_accum /= weight_accum[None, None, :]

        stems_dict: dict[str, np.ndarray] = {}
        for idx, source_name in enumerate(self.sources):
            if source_name in STEM_NAMES:
                stems_dict[source_name] = output_accum[idx]

        # Ensure all standard stems exist
        for stem in STEM_NAMES:
            if stem not in stems_dict:
                stems_dict[stem] = np.zeros_like(x)

        return stems_dict

    def _separate_dsp_fallback(
        self, wav: np.ndarray, sr: int = SAMPLE_RATE
    ) -> dict[str, np.ndarray]:
        """Clean-room high-fidelity DSP separation fallback.

        Uses linear-phase filterbanks, mid-side harmonic separation,
        and spectral residual distribution when neural weights are unavailable.
        """
        orig_len = wav.shape[1]
        padded = False
        if orig_len < 64:
            wav = np.pad(wav, ((0, 0), (0, 64 - orig_len)), mode="constant")
            padded = True

        mid = 0.5 * (wav[0] + wav[1])

        # 1. Bass stem: Low-pass filter below 220 Hz
        sos_bass = scipy.signal.butter(4, 220.0, btype="lowpass", fs=sr, output="sos")
        bass_left = scipy.signal.sosfiltfilt(sos_bass, wav[0])
        bass_right = scipy.signal.sosfiltfilt(sos_bass, wav[1])
        bass = np.stack([bass_left, bass_right], axis=0).astype(np.float32)

        # 2. Vocals stem: Centered harmonic formant band (250 Hz - 3800 Hz) on mid channel
        sos_vocals = scipy.signal.butter(
            4, [250.0, 3800.0], btype="bandpass", fs=sr, output="sos"
        )
        mid_vocals = scipy.signal.sosfiltfilt(sos_vocals, mid)
        # Pan centered vocals evenly to left and right
        vocals = np.stack([mid_vocals, mid_vocals], axis=0).astype(np.float32)

        # 3. Drums stem: High transient energy (> 3500 Hz) + low-end kick transient (50 - 130 Hz)
        sos_hi = scipy.signal.butter(4, 3800.0, btype="highpass", fs=sr, output="sos")
        sos_kick = scipy.signal.butter(
            4, [50.0, 130.0], btype="bandpass", fs=sr, output="sos"
        )
        hi_transient = np.stack(
            [
                scipy.signal.sosfiltfilt(sos_hi, wav[0]),
                scipy.signal.sosfiltfilt(sos_hi, wav[1]),
            ],
            axis=0,
        )
        kick_transient = np.stack(
            [
                scipy.signal.sosfiltfilt(sos_kick, wav[0]),
                scipy.signal.sosfiltfilt(sos_kick, wav[1]),
            ],
            axis=0,
        )
        drums = (0.7 * hi_transient + 0.6 * kick_transient).astype(np.float32)

        # 4. Other stem: Remaining harmonic and ambient content
        combined_primary = bass + vocals + drums
        other = (wav - 0.8 * combined_primary).astype(np.float32)

        result = {
            "vocals": vocals,
            "drums": drums,
            "bass": bass,
            "other": other,
        }
        if padded:
            result = {s: result[s][:, :orig_len] for s in result}
        return result

    @staticmethod
    def _apply_onnx_export_patches(model: Any) -> Any:
        """Patch HTDemucs PyTorch modules for ONNX opset 17+ export.

        1. Replaces complex ``torch.stft`` / ``torch.istft`` calls with a
           real-valued Conv1d/ConvTranspose1d ``RealSTFT`` DFT basis so ONNX
           export avoids unsupported ``Complex`` tensor ops.
        2. Replaces ``nn.MultiheadAttention`` modules with decomposed explicit
           ``MatMul`` + ``Softmax`` projections without fused attention ops.
        """
        import torch
        import torch.nn as nn
        import torch.nn.functional as F

        class RealSTFT(nn.Module):
            """ONNX-safe real-valued STFT/iSTFT via Conv1d/ConvTranspose1d DFT basis."""

            def __init__(self, n_fft: int = 4096, hop_length: int = 1024) -> None:
                super().__init__()
                self.n_fft = n_fft
                self.hop_length = hop_length
                n_freqs = n_fft // 2 + 1
                win = torch.hann_window(n_fft)
                n = torch.arange(n_fft, dtype=torch.float32)
                k = torch.arange(n_freqs, dtype=torch.float32).unsqueeze(1)
                angles = 2.0 * math.pi * k * n / float(n_fft)
                cos_basis = torch.cos(angles) * win.unsqueeze(0)
                sin_basis = -torch.sin(angles) * win.unsqueeze(0)
                self.register_buffer("forward_basis", torch.cat([cos_basis, sin_basis], dim=0).unsqueeze(1))
                # Inverse scaling for overlap-add reconstruction
                scale = 1.0 / (float(n_fft) * 0.5)
                inv_cos = torch.cos(angles) * win.unsqueeze(0) * scale
                inv_sin = -torch.sin(angles) * win.unsqueeze(0) * scale
                self.register_buffer("inverse_basis", torch.cat([inv_cos, inv_sin], dim=0).unsqueeze(1))

            def stft(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
                # x: (B, L) -> returns (real, imag) each (B, n_freqs, T)
                pad = self.n_fft // 2
                x_pad = F.pad(x.unsqueeze(1), (pad, pad), mode="reflect")
                spec = F.conv1d(x_pad, cast(torch.Tensor, self.forward_basis), stride=self.hop_length)
                n_freqs = self.n_fft // 2 + 1
                return spec[:, :n_freqs, :], spec[:, n_freqs:, :]

            def istft(self, real: torch.Tensor, imag: torch.Tensor, length: int) -> torch.Tensor:
                spec = torch.cat([real, imag], dim=1)
                pad = self.n_fft // 2
                out = F.conv_transpose1d(spec, cast(torch.Tensor, self.inverse_basis), stride=self.hop_length)
                return out[:, 0, pad : pad + length]

        class DecomposedMHA(nn.Module):
            """ONNX-safe decomposed Multi-Head Self/Cross Attention."""

            def __init__(self, mha: nn.MultiheadAttention) -> None:
                super().__init__()
                self.embed_dim = mha.embed_dim
                self.num_heads = mha.num_heads
                self.head_dim = mha.embed_dim // mha.num_heads
                self.scale = 1.0 / math.sqrt(self.head_dim)
                self.batch_first = getattr(mha, "batch_first", False)
                self.in_proj_weight = mha.in_proj_weight
                self.in_proj_bias = mha.in_proj_bias
                self.out_proj = mha.out_proj

            def forward(
                self,
                query: torch.Tensor,
                key: torch.Tensor,
                value: torch.Tensor,
                **_kwargs: Any,
            ) -> tuple[torch.Tensor, None]:
                if not self.batch_first:
                    query = query.transpose(0, 1)
                    key = key.transpose(0, 1)
                    value = value.transpose(0, 1)
                bsz, q_len, _ = query.shape
                k_len = key.shape[1]
                w_q, w_k, w_v = self.in_proj_weight.chunk(3, dim=0)
                if self.in_proj_bias is not None:
                    b_q, b_k, b_v = self.in_proj_bias.chunk(3, dim=0)
                else:
                    b_q = b_k = b_v = None
                q = F.linear(query, w_q, b_q).view(bsz, q_len, self.num_heads, self.head_dim).transpose(1, 2)
                k = F.linear(key, w_k, b_k).view(bsz, k_len, self.num_heads, self.head_dim).transpose(1, 2)
                v = F.linear(value, w_v, b_v).view(bsz, k_len, self.num_heads, self.head_dim).transpose(1, 2)
                attn = F.softmax(torch.matmul(q, k.transpose(-2, -1)) * self.scale, dim=-1)
                ctx = torch.matmul(attn, v).transpose(1, 2).contiguous().view(bsz, q_len, self.embed_dim)
                out = self.out_proj(ctx)
                if not self.batch_first:
                    out = out.transpose(0, 1)
                return out, None

        for parent in model.modules():
            for child_name, child in list(parent.named_children()):
                if isinstance(child, nn.MultiheadAttention) and getattr(child, "in_proj_weight", None) is not None:
                    setattr(parent, child_name, DecomposedMHA(child))

        n_fft = getattr(model, "nfft", 4096)
        hop_length = getattr(model, "hop_length", 1024)
        real_stft = RealSTFT(n_fft=n_fft, hop_length=hop_length)
        model._real_stft = real_stft

        if hasattr(model, "_spec"):
            def _patched_spec(x: torch.Tensor) -> torch.Tensor:
                hl = hop_length
                le = int(math.ceil(x.shape[-1] / hl))
                pad = hl // 2 * 3
                x_pad = F.pad(x, (pad, pad + le * hl - x.shape[-1]), mode="reflect")
                bsz, ch, length = x_pad.shape
                real, imag = real_stft.stft(x_pad.reshape(bsz * ch, length))
                real = real.view(bsz, ch, real.shape[1], real.shape[2])[..., :-1, :]
                imag = imag.view(bsz, ch, imag.shape[1], imag.shape[2])[..., :-1, :]
                return torch.stack([real, imag], dim=-1)

            model._spec = _patched_spec

        if hasattr(model, "_ispec"):
            def _patched_ispec(z: torch.Tensor, length: int | None = None, scale: int = 0) -> torch.Tensor:
                hl = hop_length // (4**scale)
                z_pad = F.pad(z, (0, 0, 0, 0, 0, 1))
                bsz, sources, ch, freqs, frames, _ = z_pad.shape
                real = z_pad[..., 0].reshape(bsz * sources * ch, freqs, frames)
                imag = z_pad[..., 1].reshape(bsz * sources * ch, freqs, frames)
                pad = hl // 2 * 3
                target_len = (length or DEFAULT_CHUNK_SAMPLES) + 2 * pad
                wav = real_stft.istft(real, imag, length=target_len)
                wav = wav.view(bsz, sources, ch, -1)
                return wav[..., pad : pad + (length or DEFAULT_CHUNK_SAMPLES)]

            model._ispec = _patched_ispec

        return model

    @staticmethod
    def export_htdemucs_to_onnx(
        output_path: str | Path,
        model_name: str = "htdemucs",
        quantize_int8: bool = False,
    ) -> Path:
        """Export a PyTorch Demucs model to ONNX with RealSTFT & decomposed MHA patches."""
        out_p = Path(output_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)

        try:
            import demucs.pretrained
            import torch

            logger.info("Loading PyTorch Demucs model %s...", model_name)
            model = demucs.pretrained.get_model(model_name)
            model.eval()
            model = DemucsOnnxEngine._apply_onnx_export_patches(model)

            dummy_input = torch.randn(1, 2, DEFAULT_CHUNK_SAMPLES, dtype=torch.float32)

            temp_fp32 = out_p.with_suffix(".fp32.onnx") if quantize_int8 else out_p

            logger.info("Exporting to ONNX graph at %s...", temp_fp32)
            torch.onnx.export(
                model,
                (dummy_input,),
                str(temp_fp32),
                input_names=["mix"],
                output_names=["stems"],
                dynamic_axes={
                    "mix": {0: "batch", 2: "samples"},
                    "stems": {0: "batch", 3: "samples"},
                },
                opset_version=17,
                do_constant_folding=True,
                dynamo=False,
            )

            if quantize_int8:
                import onnxruntime.quantization as ort_quant

                logger.info("Quantizing to INT8 at %s...", out_p)
                ort_quant.quantize_dynamic(
                    str(temp_fp32),
                    str(out_p),
                    weight_type=ort_quant.QuantType.QInt8,
                )
                if temp_fp32.exists():
                    temp_fp32.unlink()

            logger.info("Successfully created Demucs ONNX model at %s", out_p)
            return out_p
        except Exception as e:
            raise DemucsInferenceError(f"Failed to export Demucs model to ONNX: {e}") from e

    @staticmethod
    def download_model(
        output_path: str | Path,
        url: str | None = None,
    ) -> Path:
        """Download pre-built MIT-licensed HTDemucs ONNX weights."""
        out_p = Path(output_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)

        model_url = (
            url
            or os.environ.get("DEMUCS_ONNX_URL")
            or DEFAULT_MODEL_URL
        )
        logger.info("Downloading Demucs ONNX model from %s to %s...", model_url, out_p)
        urllib.request.urlretrieve(model_url, str(out_p))
        if not out_p.exists() or out_p.stat().st_size < MIN_MODEL_BYTES:
            raise DemucsInferenceError(
                f"Downloaded Demucs ONNX file at {out_p} failed integrity check (< {MIN_MODEL_BYTES} bytes)."
            )
        return out_p
