"""Comprehensive tests for HTDemucs v4 ONNX Stem Separation (DEC-02).

Covers:
- Integrity floor rejection (< 10 MB dummy/stub graphs never pass is_available()).
- Clean fallback to PyTorch demucs or DSP separation when ONNX weights are absent.
- Real StemSplitio/htdemucs-onnx (htdemucs_fp16weights.onnx) stereo inference
  producing 4 distinct non-identical stems (vocals, drums, bass, other).
- Raw (1, 2, 343980) mix tensor forwarding without external (wav - mean) / std
  normalization.
- RealSTFT and DecomposedMHA ONNX export patches.
- CUDA/CPU device selection and tensor cleanup in stem_separation.separate_stems.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
import soundfile as sf

from backend.ml.demucs_onnx import (
    DEFAULT_CHUNK_SAMPLES,
    DEFAULT_MODEL_FILENAME,
    MIN_MODEL_BYTES,
    SAMPLE_RATE,
    STEM_NAMES,
    DemucsOnnxEngine,
)


class TestIntegrityFloorAndFallback:
    """Reject <10 MB dummy ONNX graphs and fall back cleanly when weights are absent."""

    def test_missing_model_disables_onnx_and_falls_back_to_dsp(self, tmp_path: Path):
        missing = tmp_path / "nonexistent_htdemucs.onnx"
        engine = DemucsOnnxEngine(model_path=missing)
        assert engine.is_available() is False
        assert engine.session is None
        assert not missing.exists()  # Never synthesizes dummy fallback graph

        # Separate stereo audio cleanly via DSP fallback
        t = np.linspace(0, 1.0, SAMPLE_RATE, endpoint=False, dtype=np.float32)
        stereo = np.stack(
            [
                0.4 * np.sin(2 * np.pi * 100.0 * t) + 0.3 * np.sin(2 * np.pi * 1000.0 * t),
                0.4 * np.sin(2 * np.pi * 100.0 * t) + 0.3 * np.sin(2 * np.pi * 4500.0 * t),
            ],
            axis=0,
        )
        stems = engine.separate(stereo)
        assert set(stems.keys()) == set(STEM_NAMES)
        for name, arr in stems.items():
            assert arr.shape == (2, SAMPLE_RATE), name
            assert arr.dtype == np.float32
            assert not np.isnan(arr).any()

    def test_rejects_dummy_model_below_10mb_integrity_floor(self, tmp_path: Path):
        import onnx
        from onnx import TensorProto, helper

        dummy_path = tmp_path / "dummy_389b.onnx"
        inp = helper.make_tensor_value_info("mix", TensorProto.FLOAT, [1, 2, 44100])
        out = helper.make_tensor_value_info("stems", TensorProto.FLOAT, [1, 4, 2, 44100])
        const = helper.make_node(
            "Constant",
            inputs=[],
            outputs=["stems"],
            value=helper.make_tensor("z", TensorProto.FLOAT, [1, 4, 2, 44100], [0.0] * (4 * 2 * 44100)),
        )
        model = helper.make_model(helper.make_graph([const], "stub", [inp], [out]))
        onnx.save(model, str(dummy_path))
        assert dummy_path.stat().st_size < MIN_MODEL_BYTES

        engine = DemucsOnnxEngine(model_path=dummy_path)
        assert engine.is_available() is False
        assert engine.session is None

    def test_resolve_model_path_prefers_htdemucs_fp16weights(self):
        engine = DemucsOnnxEngine()
        assert engine.model_path.name == DEFAULT_MODEL_FILENAME
        assert DEFAULT_MODEL_FILENAME == "htdemucs_fp16weights.onnx"

    def test_stem_separation_falls_through_when_onnx_unavailable(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        from backend.ml import stem_separation

        audio_file = tmp_path / "mix.wav"
        out_dir = tmp_path / "stems"
        t = np.linspace(0, 0.5, SAMPLE_RATE // 2, endpoint=False, dtype=np.float32)
        stereo = np.stack([0.3 * np.sin(2 * np.pi * 220.0 * t)] * 2, axis=1)
        sf.write(str(audio_file), stereo, SAMPLE_RATE)

        monkeypatch.setenv("DEMUCS_ONNX_PATH", str(tmp_path / "absent.onnx"))
        monkeypatch.setattr(
            "backend.ml.registry.get",
            lambda _name: (_ for _ in ()).throw(ImportError("no pytorch demucs")),
        )

        stems = stem_separation.separate_stems(audio_file, out_dir)
        assert set(stems.keys()) == set(STEM_NAMES)
        for p in stems.values():
            assert p.exists() and p.stat().st_size > 100


class TestRawMixAndExportPatches:
    """Verify raw (1, 2, 343980) mix tensor handling and RealSTFT/DecomposedMHA patches."""

    def test_separate_onnx_passes_raw_unnormalized_mix(self, tmp_path: Path):
        engine = DemucsOnnxEngine(model_path=tmp_path / "absent.onnx")
        captured_inputs: list[np.ndarray] = []

        class _FakeSession:
            def run(self, _out_names, feed_dict):
                arr = feed_dict["mix"]
                captured_inputs.append(arr.copy())
                bsz, _ch, length = arr.shape
                out = np.zeros((bsz, 4, 2, length), dtype=np.float32)
                for idx in range(4):
                    out[:, idx] = arr * (0.1 * (idx + 1))
                return [out]

        engine.session = _FakeSession()  # type: ignore[assignment]
        engine.is_onnx_ready = True
        engine._static_chunk_len = DEFAULT_CHUNK_SAMPLES

        # Asymmetric non-zero mean signal: external (wav - mean) / std would alter values
        t = np.linspace(0, 1.0, 44100, endpoint=False, dtype=np.float32)
        raw_wav = np.stack(
            [0.5 + 0.25 * np.sin(2 * np.pi * 440.0 * t), 0.25 + 0.15 * np.cos(2 * np.pi * 220.0 * t)],
            axis=0,
        ).astype(np.float32)

        stems = engine._separate_onnx(raw_wav)
        assert len(captured_inputs) == 1
        sent = captured_inputs[0]
        assert sent.shape == (1, 2, DEFAULT_CHUNK_SAMPLES)
        np.testing.assert_allclose(sent[0, :, :44100], raw_wav, atol=1e-6)
        np.testing.assert_allclose(sent[0, :, 44100:], 0.0, atol=1e-6)

        # Verify [drums, bass, other, vocals] source ordering
        np.testing.assert_allclose(stems["drums"], raw_wav * 0.1, atol=1e-5)
        np.testing.assert_allclose(stems["bass"], raw_wav * 0.2, atol=1e-5)
        np.testing.assert_allclose(stems["other"], raw_wav * 0.3, atol=1e-5)
        np.testing.assert_allclose(stems["vocals"], raw_wav * 0.4, atol=1e-5)

    def test_apply_onnx_export_patches_replaces_mha_and_adds_real_stft(self):
        torch = pytest.importorskip("torch")
        import torch.nn as nn

        class _ToyHTDemucs(nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.nfft = 256
                self.hop_length = 64
                self.mha = nn.MultiheadAttention(embed_dim=32, num_heads=4, batch_first=True)

            def _spec(self, x):  # pragma: no cover - patched
                return x

            def _ispec(self, z, length=None, scale=0):  # pragma: no cover - patched
                return z

            def forward(self, x: torch.Tensor) -> torch.Tensor:
                out, _ = self.mha(x, x, x)
                return out

        toy = _ToyHTDemucs()
        patched = DemucsOnnxEngine._apply_onnx_export_patches(toy)

        # Verify MHA was replaced by DecomposedMHA (no nn.MultiheadAttention remains)
        assert not isinstance(patched.mha, nn.MultiheadAttention)
        x_seq = torch.randn(2, 10, 32)
        y_seq = patched(x_seq)
        assert y_seq.shape == (2, 10, 32)

        # Verify RealSTFT forward & inverse work with real tensors only
        wav = torch.randn(2, 1024)
        real, imag = patched._real_stft.stft(wav)
        assert not real.is_complex() and not imag.is_complex()
        recon = patched._real_stft.istft(real, imag, length=1024)
        assert recon.shape == (2, 1024)

    def test_exported_patched_module_ort_numerical_parity(self, tmp_path: Path):
        """R-01: Verify ORT execution matches PyTorch reference within TOL <= 1e-4."""
        torch = pytest.importorskip("torch")
        import onnxruntime as ort
        import torch.nn as nn

        class _ToyDemucsBlock(nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.nfft = 256
                self.hop_length = 64
                self.mha = nn.MultiheadAttention(embed_dim=129, num_heads=3, batch_first=True)
                self.proj = nn.Linear(129, 129)

            def _spec(self, x):  # pragma: no cover - patched
                return x

            def _ispec(self, z, length=None, scale=0):  # pragma: no cover - patched
                return z

            def forward(self, mix: torch.Tensor) -> torch.Tensor:
                bsz, ch, length = mix.shape
                real, imag = self._real_stft.stft(mix.reshape(bsz * ch, length))  # type: ignore[attr-defined]
                seq = real.transpose(1, 2)
                attn_out, _ = self.mha(seq, seq, seq)
                out_real = self.proj(attn_out).transpose(1, 2)
                wav = self._real_stft.istft(out_real, imag, length=length)  # type: ignore[attr-defined]
                return wav.view(bsz, ch, length)

        torch.manual_seed(0)
        model = DemucsOnnxEngine._apply_onnx_export_patches(_ToyDemucsBlock()).eval()
        sample_in = torch.randn(1, 2, 1024, dtype=torch.float32)

        with torch.no_grad():
            pt_out = model(sample_in).cpu().numpy()

        onnx_path = tmp_path / "toy_demucs_parity.onnx"
        torch.onnx.export(
            model,
            (sample_in,),
            str(onnx_path),
            input_names=["mix"],
            output_names=["stems"],
            opset_version=17,
            do_constant_folding=True,
            dynamo=False,
        )

        sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
        ort_out = np.asarray(sess.run(None, {"mix": sample_in.numpy()})[0], dtype=np.float32)
        max_abs_diff = float(np.max(np.abs(ort_out - pt_out)))
        assert max_abs_diff <= 1e-4, f"ORT vs PyTorch drift {max_abs_diff} exceeded 1e-4"

    def test_download_model_uses_huggingface_url_and_enforces_floor(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        from backend.ml.demucs_onnx import DEFAULT_MODEL_URL, DemucsInferenceError

        captured_urls: list[str] = []

        def _fake_urlretrieve(url: str, filename: str):
            captured_urls.append(url)
            Path(filename).write_bytes(b"too_small_stub")
            return filename, None

        monkeypatch.delenv("DEMUCS_ONNX_URL", raising=False)
        monkeypatch.setattr("urllib.request.urlretrieve", _fake_urlretrieve)

        with pytest.raises(DemucsInferenceError, match="failed integrity check"):
            DemucsOnnxEngine.download_model(tmp_path / "dl.onnx")
        assert captured_urls == [DEFAULT_MODEL_URL]
        assert "StemSplitio/htdemucs-onnx" in DEFAULT_MODEL_URL


class TestCudaCpuCleanup:
    """Verify stem_separation.separate_stems CUDA/CPU selection and tensor cleanup."""

    @pytest.mark.parametrize("cuda_available,expected_device", [(True, "cuda"), (False, "cpu")])
    def test_separate_stems_selects_device_and_cleans_tensors(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        cuda_available: bool,
        expected_device: str,
    ):
        from backend.ml import stem_separation

        audio_file = tmp_path / "input.wav"
        out_dir = tmp_path / "stems_out"
        t = np.linspace(0, 0.25, SAMPLE_RATE // 4, endpoint=False, dtype=np.float32)
        stereo = np.stack([0.2 * np.sin(2 * np.pi * 220.0 * t)] * 2, axis=1)
        sf.write(str(audio_file), stereo, SAMPLE_RATE)

        # Force ONNX engine unavailable so PyTorch path executes
        monkeypatch.setenv("DEMUCS_ONNX_PATH", str(tmp_path / "missing.onnx"))

        captured: dict[str, object] = {"empty_cache_calls": 0, "gc_calls": 0}

        class _FakeTensor:
            def __init__(self, arr: np.ndarray) -> None:
                self._arr = arr

            @property
            def shape(self):
                return self._arr.shape

            def __getitem__(self, item):
                return _FakeTensor(self._arr[item])

            def repeat(self, *reps):
                return _FakeTensor(np.tile(self._arr, reps))

            def mean(self, dim=None):
                res = self._arr.mean(axis=dim)
                return float(res) if dim is None else _FakeTensor(np.asarray(res, dtype=np.float32))

            def std(self):
                return float(self._arr.std())

            def __sub__(self, other):
                val = other._arr if isinstance(other, _FakeTensor) else other
                return _FakeTensor(self._arr - val)

            def __truediv__(self, other):
                val = other._arr if isinstance(other, _FakeTensor) else other
                return _FakeTensor(self._arr / val)

            def __mul__(self, other):
                val = other._arr if isinstance(other, _FakeTensor) else other
                return _FakeTensor(self._arr * val)

            def __add__(self, other):
                val = other._arr if isinstance(other, _FakeTensor) else other
                return _FakeTensor(self._arr + val)

            def detach(self):
                return self

            def cpu(self):
                return self

            def numpy(self):
                return self._arr

        class _NoGrad:
            def __enter__(self):
                return None

            def __exit__(self, *_args):
                return False

        fake_torch = types.ModuleType("torch")
        fake_torch.cuda = types.SimpleNamespace(  # type: ignore[attr-defined]
            is_available=lambda: cuda_available,
            empty_cache=lambda: captured.__setitem__(
                "empty_cache_calls", int(captured["empty_cache_calls"]) + 1
            ),
        )
        fake_torch.from_numpy = lambda arr: _FakeTensor(np.asarray(arr, dtype=np.float32))  # type: ignore[attr-defined]
        fake_torch.no_grad = lambda: _NoGrad()  # type: ignore[attr-defined]

        fake_demucs = types.ModuleType("demucs")
        fake_demucs_apply = types.ModuleType("demucs.apply")

        def _fake_apply_model(_model, x, device="cpu", progress=False):
            captured["device"] = device
            n_samp = x.shape[-1]
            return _FakeTensor(np.ones((1, 4, 2, n_samp), dtype=np.float32) * 0.1)

        fake_demucs_apply.apply_model = _fake_apply_model  # type: ignore[attr-defined]

        fake_model = MagicMock()
        fake_model.samplerate = SAMPLE_RATE
        fake_model.audio_channels = 2
        fake_model.sources = ["drums", "bass", "other", "vocals"]
        fake_model.to.return_value = fake_model

        monkeypatch.setitem(sys.modules, "torch", fake_torch)
        monkeypatch.setitem(sys.modules, "demucs", fake_demucs)
        monkeypatch.setitem(sys.modules, "demucs.apply", fake_demucs_apply)
        monkeypatch.setattr("backend.ml.registry.get", lambda _name: fake_model)
        monkeypatch.setattr(
            stem_separation.gc,
            "collect",
            lambda: captured.__setitem__("gc_calls", int(captured["gc_calls"]) + 1) or 0,
        )

        stems = stem_separation.separate_stems(audio_file, out_dir)
        assert set(stems.keys()) == set(STEM_NAMES)
        assert captured["device"] == expected_device
        fake_model.to.assert_called_once_with(expected_device)
        assert int(captured["gc_calls"]) >= 1
        if cuda_available:
            assert int(captured["empty_cache_calls"]) >= 1
        else:
            assert int(captured["empty_cache_calls"]) == 0


class TestRealHTDemucsOnnxInference:
    """Real StemSplitio/htdemucs-onnx inference when >=10MB weights exist."""

    def test_real_htdemucs_fp16weights_produces_4_distinct_stems(self, tmp_path: Path):
        model_path = Path(__file__).resolve().parents[1] / "ml" / "models" / "htdemucs_fp16weights.onnx"
        if not model_path.exists() or model_path.stat().st_size < MIN_MODEL_BYTES:
            pytest.skip("Real htdemucs_fp16weights.onnx weights not downloaded")

        engine = DemucsOnnxEngine(model_path=model_path)
        assert engine.is_available() is True
        assert engine.model_path == model_path
        assert engine.model_path.stat().st_size >= MIN_MODEL_BYTES

        # Construct 2-second stereo audio with bass (80Hz), harmonic mid (440Hz+554Hz),
        # and high percussive transients (6000Hz bursts)
        n_samples = 2 * SAMPLE_RATE
        t = np.arange(n_samples, dtype=np.float32) / SAMPLE_RATE
        transients = np.where((np.arange(n_samples) % (SAMPLE_RATE // 4)) < 400, 1.0, 0.0).astype(np.float32)
        left = (
            0.35 * np.sin(2 * np.pi * 80.0 * t)
            + 0.30 * np.sin(2 * np.pi * 440.0 * t)
            + 0.25 * transients * np.sin(2 * np.pi * 6000.0 * t)
        ).astype(np.float32)
        right = (
            0.35 * np.sin(2 * np.pi * 80.0 * t)
            + 0.30 * np.sin(2 * np.pi * 554.37 * t)
            + 0.25 * transients * np.sin(2 * np.pi * 6200.0 * t)
        ).astype(np.float32)
        stereo = np.stack([left, right], axis=0)

        out_dir = tmp_path / "real_stems"
        stem_paths = engine.separate_to_files(
            self._write_wav(tmp_path / "mix.wav", stereo), out_dir
        )
        assert set(stem_paths.keys()) == set(STEM_NAMES)

        loaded: dict[str, np.ndarray] = {}
        for name in STEM_NAMES:
            assert stem_paths[name].exists()
            arr, sr = sf.read(str(stem_paths[name]), dtype="float32")
            assert sr == SAMPLE_RATE
            assert arr.shape == (n_samples, 2)
            assert not np.isnan(arr).any()
            assert not np.isinf(arr).any()
            loaded[name] = arr

        # Verify all 4 stems are genuinely distinct (not tiled copies of mix)
        stem_list = list(loaded.keys())
        for i in range(len(stem_list)):
            for j in range(i + 1, len(stem_list)):
                diff = float(np.mean(np.abs(loaded[stem_list[i]] - loaded[stem_list[j]])))
                assert diff > 1e-4, f"{stem_list[i]} and {stem_list[j]} are nearly identical!"

    @staticmethod
    def _write_wav(path: Path, stereo: np.ndarray) -> Path:
        sf.write(str(path), stereo.T, SAMPLE_RATE)
        return path
