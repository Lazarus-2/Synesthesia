"""
Stem separation using Demucs.
Vault ref: 06-Projects/05-Project-SoundBreak.md (Phase 2)
"""

from __future__ import annotations

import gc
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

STEM_NAMES = ("vocals", "drums", "bass", "other")


def separate_stems(audio_path: str | Path, out_dir: str | Path) -> dict[str, Path]:
    """Returns {'vocals': Path, 'drums': Path, 'bass': Path, 'other': Path} using Demucs.

    Routes through DemucsOnnxEngine (DirectML/CUDA/CPU) as primary, with seamless
    fallback to PyTorch demucs or high-fidelity DSP separation.
    """
    audio_path = Path(audio_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    stem_paths = {stem: out_dir / f"{stem}.wav" for stem in STEM_NAMES}

    # Check if already processed
    if all(p.exists() and p.stat().st_size > 100 for p in stem_paths.values()):
        logger.info(f"Stems already exist in {out_dir}")
        return stem_paths

    # Primary: HTDemucs v4 ONNX Engine with DirectML/CUDA/CPU priority
    try:
        from backend.ml.demucs_onnx import DemucsOnnxEngine

        onnx_engine = DemucsOnnxEngine()
        if onnx_engine.is_available():
            logger.info("Running Demucs ONNX engine on %s (providers=%s)", audio_path, onnx_engine.providers)
            stems = onnx_engine.separate_to_files(audio_path, out_dir)
            if stems and all(p.exists() for p in stems.values()):
                return stems
    except Exception as onnx_err:
        logger.warning(
            "Demucs ONNX engine failed or unavailable: %s. Falling back to PyTorch demucs.",
            onnx_err,
        )

    # Fallback 1: PyTorch demucs lazy-loaded via the registry
    try:
        from backend.ml import registry as ml_registry

        model = ml_registry.get("demucs")
        logger.info(f"Running PyTorch demucs on {audio_path}")

        import librosa
        import numpy as np
        import soundfile as sf
        import torch
        from demucs.apply import apply_model

        # IMPORTANT: load/save WITHOUT demucs.audio — its AudioFile shells out
        # to ``ffprobe``, which isn't installed here.
        y, _sr = librosa.load(str(audio_path), sr=model.samplerate, mono=False)
        arr = np.asarray(y, dtype="float32")
        if arr.ndim == 1:
            arr = np.stack([arr, arr])  # mono -> stereo
        wav = torch.from_numpy(arr)
        if wav.shape[0] == 1:
            wav = wav.repeat(model.audio_channels, 1)
        elif wav.shape[0] > model.audio_channels:
            wav = wav[: model.audio_channels]

        ref = wav.mean(0)
        wav = (wav - ref.mean()) / (ref.std() + 1e-8)

        device = "cuda" if torch.cuda.is_available() else "cpu"
        est = None
        try:
            model = model.to(device)
            with torch.no_grad():
                est = apply_model(model, wav[None], device=device, progress=False)[0]
            est = est * ref.std() + ref.mean()

            for name, source in zip(model.sources, est):
                if name in stem_paths:
                    sf.write(str(stem_paths[name]), source.detach().cpu().numpy().T, model.samplerate)
        finally:
            del wav
            if est is not None:
                del est
            if device == "cuda" and torch.cuda.is_available():
                torch.cuda.empty_cache()
            gc.collect()

        valid_stems = {k: v for k, v in stem_paths.items() if v.exists()}
        if valid_stems:
            return valid_stems
    except (ImportError, ModuleNotFoundError, KeyError) as reg_err:
        logger.info("PyTorch demucs not available (%s); trying fallback engine.", reg_err)
    except Exception as e:
        logger.warning(f"PyTorch demucs failed: {e}. Trying fallback engine.")

    # Fallback 2: DemucsOnnxEngine DSP fallback
    try:
        from backend.ml.demucs_onnx import DemucsOnnxEngine

        fallback_engine = DemucsOnnxEngine()
        logger.info(f"Running Demucs fallback separation on {audio_path}")
        return fallback_engine.separate_to_files(audio_path, out_dir)
    except Exception as fb_err:
        logger.error(f"All stem separation attempts failed: {fb_err}", exc_info=True)
        return {k: v for k, v in stem_paths.items() if v.exists()}
