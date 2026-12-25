"""Clean-Room Commercial BTC Chord Transformer Training & ONNX Export.

Trains a Bi-directional Transformer for Chord Recognition (BTC, Park et al.,
ISMIR 2019, MIT architecture) completely from scratch using deterministic
clean-room multi-timbre audio synthesis—zero CC-BY-NC-SA 4.0 weights.

Exports the trained model to ONNX Opset 17 (``backend/ml/models/btc_chord.onnx``)
so production inference via ``BtcOnnxEngine`` is 100% PyTorch-free.

Usage:
    python -m backend.ml.btc_cleanroom --output backend/ml/models/btc_chord.onnx
"""

from __future__ import annotations

import argparse
import logging
import math
import time
from pathlib import Path
from typing import Any, cast

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, TensorDataset

from backend.ml.btc_onnx import (
    CHORD_SPECS_170,
    CHORD_VOCABULARY_170,
    HOP_LENGTH,
    N_BINS,
    QUALITIES_DEF,
    ROOTS,
    SAMPLE_RATE,
    TIMESTEP,
    compute_log_cqt,
    normalize_cqt_features,
)

logger = logging.getLogger(__name__)

NUM_CLASSES = len(CHORD_VOCABULARY_170)  # 170
DEFAULT_OUTPUT_PATH = Path(__file__).parent / "models" / "btc_chord.onnx"


def _midi_to_hz(midi_note: float) -> float:
    return float(440.0 * (2.0 ** ((midi_note - 69.0) / 12.0)))


def synthesize_chord_waveform(
    root_pc: int,
    intervals: tuple[int, ...],
    duration_s: float,
    rng: np.random.Generator,
    sr: int = SAMPLE_RATE,
    timbre: str | None = None,
    allow_inversion: bool = True,
    inversion_idx: int | None = None,
    bass_octave_midi: int | None = None,
    upper_base_octave: int | None = None,
    include_bass: bool = True,
    hann_envelope: bool = False,
) -> np.ndarray:
    """Synthesize a realistic multi-timbre chord waveform with natural harmonics.

    Includes randomized inversions, octave registers, bass doubling, subtle
    detuning, ADSR/Hann envelopes, and realistic overtone spectra (piano, guitar,
    organ, brass/saw, warm sine, sparse 3-harmonic, pure sine) so the trained
    BTC model generalizes across both rich instruments and clean sine synths.
    """
    n_samples = int(round(duration_s * sr))
    if n_samples <= 0:
        return np.zeros(0, dtype=np.float32)

    t = np.arange(n_samples, dtype=np.float32) / float(sr)
    if timbre is None:
        timbre = str(
            rng.choice(["piano", "guitar", "organ", "brass", "sine", "rich", "sparse", "pure_sine"])
        )

    # Choose harmonic decay profile (k = 1..max_h)
    if timbre == "piano":
        harmonics = [1.0, 0.55, 0.30, 0.18, 0.10, 0.06, 0.03]
        env = np.exp(-1.2 * t) * (1.0 - np.exp(-60.0 * t))
    elif timbre == "guitar":
        harmonics = [1.0, 0.72, 0.45, 0.28, 0.16, 0.10, 0.05]
        env = np.exp(-1.8 * t) * (1.0 - np.exp(-90.0 * t))
    elif timbre == "organ":
        harmonics = [1.0, 0.70, 0.45, 0.25, 0.12, 0.18]
        env = np.minimum(1.0, t / 0.03) * np.minimum(1.0, (duration_s - t) / 0.03)
    elif timbre == "brass":
        harmonics = [1.0, 0.80, 0.60, 0.45, 0.32, 0.20, 0.12]
        env = np.minimum(1.0, t / 0.06) * np.minimum(1.0, (duration_s - t) / 0.04)
    elif timbre == "rich":
        harmonics = [1.0, 1.0 / (2.0**1.25), 1.0 / (3.0**1.25), 1.0 / (4.0**1.25)]
        env = np.minimum(1.0, t / 0.02) * np.minimum(1.0, (duration_s - t) / 0.02)
    elif timbre == "sparse":
        harmonics = [1.0, 1.0 / (2.0**1.25), 1.0 / (3.0**1.25)]
        env = np.minimum(1.0, t / 0.02) * np.minimum(1.0, (duration_s - t) / 0.02)
    elif timbre == "pure_sine":
        harmonics = [1.0]
        env = np.minimum(1.0, t / 0.02) * np.minimum(1.0, (duration_s - t) / 0.02)
    else:  # warm sine / electric piano
        harmonics = [1.0, 0.25, 0.08]
        env = np.minimum(1.0, t / 0.02) * np.minimum(1.0, (duration_s - t) / 0.02)

    if hann_envelope:
        idx = np.arange(n_samples, dtype=np.float32)
        env = 0.5 * (1.0 - np.cos(2.0 * math.pi * idx / float(max(n_samples - 1, 1))))
    else:
        # Smooth boundary fade to avoid spectral clicks
        fade_n = min(n_samples // 10, int(0.015 * sr))
        if fade_n > 1:
            ramp = np.linspace(0.0, 1.0, fade_n, dtype=np.float32)
            env[:fade_n] *= ramp
            env[-fade_n:] *= ramp[::-1]

    # Pick voicing octave (C3=48 or C4=60) and sub-bass octave (C1=24 or C2=36)
    if upper_base_octave is not None:
        base_midi = upper_base_octave + root_pc
    else:
        base_midi = 48 + root_pc if rng.random() < 0.45 else 60 + root_pc
    bass_base = bass_octave_midi if bass_octave_midi is not None else (24 if rng.random() < 0.45 else 36)
    notes_midi: list[float] = []

    # Bass note on root or inversion (inversions use C1-B2 register)
    if include_bass:
        if inversion_idx is not None:
            if inversion_idx == 0 or len(intervals) < 2:
                notes_midi.append(float(bass_base + root_pc))
            else:
                inv_iv = int(intervals[inversion_idx % len(intervals)])
                bass_pc = (root_pc + inv_iv) % 12
                notes_midi.append(float(bass_base + bass_pc))
                if upper_base_octave is None and base_midi == 48 + root_pc and rng.random() < 0.35:
                    base_midi = 60 + root_pc
        else:
            inv_prob = 0.40 if (allow_inversion and len(intervals) >= 2) else 0.10
            roll = rng.random()
            if roll < (1.0 - inv_prob - 0.15):
                notes_midi.append(float(bass_base + root_pc))
            elif roll < (1.0 - 0.15) and len(intervals) >= 2:
                inv_iv = int(intervals[int(rng.integers(1, min(3, len(intervals))))])
                bass_pc = (root_pc + inv_iv) % 12
                notes_midi.append(float(bass_base + bass_pc))
                if upper_base_octave is None and base_midi == 48 + root_pc and rng.random() < 0.35:
                    base_midi = 60 + root_pc
            # else 15% upper-register only (no low bass)

    # Chord tones with optional octave shift (skip random shift when upper_base_octave is pinned)
    for iv in intervals:
        oct_shift = 12 if (upper_base_octave is None and rng.random() < 0.20) else 0
        detune_semis = float(rng.uniform(-0.12, 0.12)) if timbre != "pure_sine" else 0.0
        notes_midi.append(float(base_midi + iv + oct_shift) + detune_semis)

    # Render additive partials
    wave = np.zeros(n_samples, dtype=np.float32)
    for n_i, midi in enumerate(notes_midi):
        f0 = _midi_to_hz(midi)
        if include_bass and n_i == 0:
            vel = float(rng.uniform(0.75, 1.20))
        else:
            vel = float(rng.uniform(0.70, 1.15))
        phase = float(rng.uniform(0.0, 2.0 * math.pi))
        for k_idx, h_amp in enumerate(harmonics, start=1):
            fk = f0 * k_idx
            if fk >= (sr * 0.45):
                break
            wave += (vel * h_amp) * np.sin(2.0 * math.pi * fk * t + phase)

    wave *= env.astype(np.float32)
    peak = float(np.max(np.abs(wave)))
    if peak > 1e-6:
        gain = float(rng.uniform(0.20, 0.75))
        wave = (wave / peak) * gain

    # Subtle ambient noise floor
    noise_std = float(rng.uniform(0.0, 0.006))
    if noise_std > 0:
        wave += rng.normal(0.0, noise_std, size=n_samples).astype(np.float32)

    return wave.astype(np.float32)


def synthesize_oov_cluster_waveform(
    duration_s: float,
    rng: np.random.Generator,
    sr: int = SAMPLE_RATE,
    include_bass: bool = False,
) -> np.ndarray:
    """Synthesize dense chromatic/atonal cluster waveform for 'X' (OOV) class."""
    n_samples = int(round(duration_s * sr))
    t = np.arange(n_samples, dtype=np.float32) / float(sr)
    start_midi = int(rng.integers(48, 66))
    wave = np.zeros(n_samples, dtype=np.float32)
    if include_bass:
        bass_f0 = _midi_to_hz(float(rng.integers(24, 44)))
        wave += np.sin(2.0 * math.pi * bass_f0 * t + float(rng.uniform(0, 6.28)))
    for offset in range(7):
        f0 = _midi_to_hz(start_midi + offset + float(rng.uniform(-0.2, 0.2)))
        wave += np.sin(2.0 * math.pi * f0 * t + float(rng.uniform(0, 6.28)))
    wave += rng.normal(0.0, 0.15, size=n_samples).astype(np.float32)
    peak = float(np.max(np.abs(wave)))
    if peak > 1e-6:
        wave = (wave / peak) * float(rng.uniform(0.2, 0.5))
    return wave.astype(np.float32)


def build_cleanroom_dataset(
    n_sequences: int = 2400,
    seed: int = 42,
) -> tuple[np.ndarray, np.ndarray]:
    """Generate clean-room multi-timbre training sequences ``(X, y)``.

    1. Renders a rich bank of single-chord multi-timbre audio clips via
       ``compute_log_cqt(..., hop_length=2048)`` across all 168 chord classes
       (covering root position, 1st/2nd inversions in C1-B2 with both C3 and C4
       upper voicings, upper-register-only triads/tetrads without sub-bass, and
       pure-sine/sparse/rich timbres), plus ``N`` (silence/noise) and ``X``
       (chromatic cluster) classes.
    2. Composes ``n_sequences`` progression chunks of length ``TIMESTEP=108``
       with varied segment durations and applies BTC global z-score normalization
       per sequence.

    Returns:
        X: Float32 array of shape ``(n_sequences, TIMESTEP, 144)``.
        y: Int64 array of shape ``(n_sequences, TIMESTEP)`` with indices in ``0..169``.
    """
    rng = np.random.default_rng(seed)
    clip_dur_s = 1.4  # ~15 frames at hop=2048, sr=22050
    timbres = ("piano", "guitar", "organ", "brass", "sine", "rich", "sparse", "pure_sine")

    # Pre-render 16 multi-timbre CQT templates per chord class (168 * 16 = 2688 clips)
    # covering:
    # - v_idx 0..5: root position with C1/C2 sub-bass and C3/C4 upper voicing
    # - v_idx 6..9: upper-register-only (no sub-bass; includes pure_sine + Hann swells)
    # - v_idx 10..15: 1st/2nd inversions across C1/C2 bass + C3/C4 upper (non-aliasing qualities)
    #                 or additional root/upper voicings for alias-sensitive qualities
    cqt_bank: dict[int, list[np.ndarray]] = {cls_idx: [] for cls_idx in range(NUM_CLASSES)}

    # Qualities whose pitch-class sets alias other chords if inverted or rotated
    alias_sensitive_intervals = {
        (0, 4, 8),       # aug (3-fold symmetric)
        (0, 3, 7, 9),    # min6 == hdim7
        (0, 4, 7, 9),    # maj6 == min7
        (0, 3, 7, 10),   # min7 == maj6
        (0, 3, 6, 9),    # dim7 (4-fold symmetric)
        (0, 3, 6, 10),   # hdim7 == min6
        (0, 2, 7),       # sus2 == sus4
        (0, 5, 7),       # sus4 == sus2
    }

    for cls_idx in range(1, 169):
        root_pc, intervals, _ = CHORD_SPECS_170[cls_idx]
        allow_inv = intervals not in alias_sensitive_intervals
        for v_idx in range(16):
            timbre = timbres[(cls_idx + v_idx) % len(timbres)]
            bass_oct = 24 if (v_idx % 2 == 1) else 36
            hann_env = False

            if v_idx < 6:
                include_bass = True
                inv_idx = 0
                upper_oct = 48 if (v_idx % 2 == 0) else 60
                if v_idx == 5:
                    timbre = "sparse"
            elif v_idx < 10:
                # Upper-register only (no sub-bass): pure sine, sparse, piano, organ
                include_bass = False
                inv_idx = 0
                upper_oct = 48 if (v_idx == 6) else 60
                if v_idx in (7, 9):
                    timbre = "pure_sine"
                    hann_env = v_idx == 7
                elif v_idx == 8:
                    timbre = "sparse"
                    hann_env = True
            else:
                include_bass = True
                if allow_inv:
                    # Cover 1st & 2nd inversions across BOTH C3 (48) and C4 (60) upper registers
                    inv_idx = 1 if v_idx < 14 else 2
                    upper_oct = 48 if (v_idx in (10, 11, 14)) else 60
                    if v_idx in (10, 12, 14):
                        timbre = "sparse"
                else:
                    inv_idx = 0
                    upper_oct = 48 if (v_idx % 2 == 0) else 60
                    if v_idx == 13:
                        timbre = "pure_sine"
                        include_bass = False

            wav = synthesize_chord_waveform(
                root_pc=root_pc,
                intervals=intervals,
                duration_s=clip_dur_s,
                rng=rng,
                timbre=timbre,
                allow_inversion=allow_inv,
                inversion_idx=inv_idx,
                bass_octave_midi=bass_oct,
                upper_base_octave=upper_oct,
                include_bass=include_bass,
                hann_envelope=hann_env,
            )
            cqt = compute_log_cqt(wav, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
            # Keep interior frames (trim only extreme edge frame)
            interior = cqt[:, 1:-1] if cqt.shape[1] > 4 else cqt
            cqt_bank[cls_idx].append(interior.T.astype(np.float32))  # (T_clip, 144)

    # Class 0 ('N'): silence and low-level non-pitched noise
    n_samples_clip = int(round(clip_dur_s * SAMPLE_RATE))
    for noise_amp in (0.0, 1e-4, 5e-4, 2e-3):
        wav_n = rng.normal(0.0, noise_amp, size=n_samples_clip).astype(np.float32)
        cqt_n = compute_log_cqt(wav_n, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
        interior_n = cqt_n[:, 1:-1] if cqt_n.shape[1] > 4 else cqt_n
        cqt_bank[0].append(interior_n.T.astype(np.float32))

    # Class 169 ('X'): dense chromatic clusters (both with and without sub-bass)
    for x_i in range(12):
        wav_x = synthesize_oov_cluster_waveform(
            clip_dur_s, rng=rng, include_bass=(x_i % 2 == 0)
        )
        cqt_x = compute_log_cqt(wav_x, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
        interior_x = cqt_x[:, 1:-1] if cqt_x.shape[1] > 4 else cqt_x
        cqt_bank[169].append(interior_x.T.astype(np.float32))

    # Compose progression sequences of length TIMESTEP=108
    features_all = np.zeros((n_sequences, TIMESTEP, N_BINS), dtype=np.float32)
    labels_all = np.zeros((n_sequences, TIMESTEP), dtype=np.int64)

    for seq_i in range(n_sequences):
        seq_feat = np.zeros((TIMESTEP, N_BINS), dtype=np.float32)
        seq_lbl = np.zeros(TIMESTEP, dtype=np.int64)

        pos = 0
        while pos < TIMESTEP:
            seg_len = int(rng.integers(8, 30))
            end = min(TIMESTEP, pos + seg_len)
            actual_len = end - pos

            r = rng.random()
            if r < 0.05:
                cls_idx = 0
            elif r < 0.08:
                cls_idx = 169
            else:
                # Cycle evenly across all 168 chords with random permutation
                cls_idx = int(rng.integers(1, 169))

            bank_list = cqt_bank[cls_idx]
            clip = bank_list[int(rng.integers(0, len(bank_list)))]

            # Tile/slice clip to cover actual_len frames with small spectral jitter
            reps = (actual_len // max(1, clip.shape[0])) + 1
            tiled = np.tile(clip, (reps, 1))[:actual_len, :].copy()
            if cls_idx != 0:
                scale = float(rng.uniform(0.85, 1.15))
                jitter = rng.normal(0.0, 0.08, size=tiled.shape).astype(np.float32)
                tiled = np.maximum(0.0, tiled * scale + jitter)

            seq_feat[pos:end] = tiled
            seq_lbl[pos:end] = cls_idx
            pos = end

        # Crossfade 1 boundary frame between adjacent chords to mimic real CQT smearing
        for t_idx in range(1, TIMESTEP - 1):
            if seq_lbl[t_idx] != seq_lbl[t_idx - 1]:
                seq_feat[t_idx] = 0.7 * seq_feat[t_idx] + 0.3 * seq_feat[t_idx - 1]

        # 35% of sequences simulate short clips / tail chunks with trailing 0.0 padding
        # matching _predict_onnx() chunk padding at inference time.
        if rng.random() < 0.35:
            valid_len = int(rng.integers(12, 96))
            norm_prefix = normalize_cqt_features(seq_feat[:valid_len].T)
            features_all[seq_i, :valid_len] = norm_prefix
            labels_all[seq_i, :valid_len] = seq_lbl[:valid_len]
            labels_all[seq_i, valid_len:] = -100
        else:
            # Global BTC z-score normalization matching inference exactly
            features_all[seq_i] = normalize_cqt_features(seq_feat.T)
            labels_all[seq_i] = seq_lbl

    return features_all, labels_all


class DecomposedAttentionBlock(nn.Module):
    """ONNX-safe Bi-directional Transformer Encoder block (zero fused MHA)."""

    def __init__(
        self,
        d_model: int = 128,
        n_heads: int = 4,
        d_ff: int = 256,
        dropout: float = 0.1,
    ) -> None:
        super().__init__()
        self.d_model = d_model
        self.n_heads = n_heads
        self.head_dim = d_model // n_heads
        self.scale = 1.0 / math.sqrt(self.head_dim)

        self.norm1 = nn.LayerNorm(d_model)
        self.q_proj = nn.Linear(d_model, d_model)
        self.k_proj = nn.Linear(d_model, d_model)
        self.v_proj = nn.Linear(d_model, d_model)
        self.out_proj = nn.Linear(d_model, d_model)
        self.attn_drop = nn.Dropout(dropout)

        self.norm2 = nn.LayerNorm(d_model)
        self.ff1 = nn.Linear(d_model, d_ff)
        self.ff2 = nn.Linear(d_ff, d_model)
        self.ff_drop = nn.Dropout(dropout)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        bsz, seq_len, _ = x.shape
        h = self.norm1(x)
        q = self.q_proj(h).view(bsz, seq_len, self.n_heads, self.head_dim).transpose(1, 2)
        k = self.k_proj(h).view(bsz, seq_len, self.n_heads, self.head_dim).transpose(1, 2)
        v = self.v_proj(h).view(bsz, seq_len, self.n_heads, self.head_dim).transpose(1, 2)

        scores = torch.matmul(q, k.transpose(-2, -1)) * self.scale
        attn = self.attn_drop(F.softmax(scores, dim=-1))
        ctx = torch.matmul(attn, v).transpose(1, 2).contiguous().view(bsz, seq_len, self.d_model)
        x = x + self.out_proj(ctx)

        h2 = self.norm2(x)
        ff = self.ff2(self.ff_drop(F.gelu(self.ff1(h2))))
        return cast(torch.Tensor, x + self.ff_drop(ff))


class CleanRoomBTC(nn.Module):
    """MIT-licensed Bi-directional Transformer for 170-class chord recognition."""

    def __init__(
        self,
        n_bins: int = N_BINS,
        d_model: int = 128,
        n_heads: int = 4,
        d_ff: int = 256,
        num_layers: int = 4,
        num_classes: int = NUM_CLASSES,
        dropout: float = 0.1,
        max_len: int = 1024,
    ) -> None:
        super().__init__()
        self.input_proj = nn.Linear(n_bins, d_model)
        self.chroma_proj = nn.Linear(24, d_model)
        self.input_norm = nn.LayerNorm(d_model)
        self.in_drop = nn.Dropout(dropout)

        pe = torch.zeros(1, max_len, d_model, dtype=torch.float32)
        pos = torch.arange(0, max_len, dtype=torch.float32).unsqueeze(1)
        div_term = torch.exp(
            torch.arange(0, d_model, 2, dtype=torch.float32) * (-math.log(10000.0) / d_model)
        )
        pe[0, :, 0::2] = torch.sin(pos * div_term)
        pe[0, :, 1::2] = torch.cos(pos * div_term)
        self.register_buffer("pe", pe)

        self.blocks = nn.ModuleList(
            [
                DecomposedAttentionBlock(
                    d_model=d_model, n_heads=n_heads, d_ff=d_ff, dropout=dropout
                )
                for _ in range(num_layers)
            ]
        )
        self.out_norm = nn.LayerNorm(d_model)
        self.classifier = nn.Linear(d_model, num_classes)

    def forward(self, cqt: torch.Tensor) -> torch.Tensor:
        # cqt: (batch, time, 144)
        bsz, seq_len, _ = cqt.shape
        chroma_24 = cqt.view(bsz, seq_len, 6, 24).mean(dim=2)
        x = self.input_norm(self.input_proj(cqt) + self.chroma_proj(chroma_24))
        pe = cast(torch.Tensor, self.pe)
        x = self.in_drop(x + pe[:, :seq_len, :])
        for block in self.blocks:
            x = block(x)
        return cast(torch.Tensor, self.classifier(self.out_norm(x)))


def train_and_export_btc(
    output_path: str | Path = DEFAULT_OUTPUT_PATH,
    *,
    n_sequences: int = 2400,
    epochs: int = 28,
    batch_size: int = 64,
    lr: float = 2.5e-3,
    seed: int = 42,
) -> dict[str, Any]:
    """Train clean-room BTC Transformer on synthetic multi-timbre audio & export ONNX."""
    t0 = time.perf_counter()
    torch.manual_seed(seed)
    np.random.seed(seed)

    out_p = Path(output_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    logger.info("Generating %d clean-room multi-timbre BTC sequences...", n_sequences)
    x_np, y_np = build_cleanroom_dataset(n_sequences=n_sequences, seed=seed)

    split = int(0.9 * len(x_np))
    train_ds = TensorDataset(torch.from_numpy(x_np[:split]), torch.from_numpy(y_np[:split]))
    val_x = torch.from_numpy(x_np[split:])
    val_y = torch.from_numpy(y_np[split:])

    train_loader = DataLoader(train_ds, batch_size=batch_size, shuffle=True)

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = CleanRoomBTC(d_model=128, n_heads=4, d_ff=256, num_layers=3, dropout=0.1).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-2)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=epochs)
    criterion = nn.CrossEntropyLoss(label_smoothing=0.05, ignore_index=-100)

    best_val_acc = 0.0
    best_state: dict[str, torch.Tensor] | None = None

    for epoch in range(1, epochs + 1):
        model.train()
        total_loss = 0.0
        for bx, by in train_loader:
            bx = bx.to(device)
            by = by.to(device)
            optimizer.zero_grad()
            logits = model(bx)
            loss = criterion(logits.reshape(-1, NUM_CLASSES), by.reshape(-1))
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            total_loss += float(loss.item())
        scheduler.step()

        model.eval()
        with torch.no_grad():
            val_logits = model(val_x.to(device))
            preds = val_logits.argmax(dim=-1).cpu()
            valid_mask = val_y != -100
            val_acc = float((preds[valid_mask] == val_y[valid_mask]).float().mean().item())

        if val_acc >= best_val_acc:
            best_val_acc = val_acc
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}

        if epoch in (1, epochs // 2, epochs):
            logger.info(
                "Epoch %d/%d — train_loss=%.4f, val_acc=%.4f",
                epoch,
                epochs,
                total_loss / max(1, len(train_loader)),
                val_acc,
            )

    if best_state is not None:
        model.load_state_dict(best_state)
    model = model.cpu().eval()

    dummy_input = torch.randn(1, TIMESTEP, N_BINS, dtype=torch.float32)
    torch.onnx.export(
        model,
        (dummy_input,),
        str(out_p),
        input_names=["cqt"],
        output_names=["logits"],
        dynamic_axes={
            "cqt": {0: "batch", 1: "time"},
            "logits": {0: "batch", 1: "time"},
        },
        opset_version=17,
        do_constant_folding=True,
        dynamo=False,
    )

    elapsed = time.perf_counter() - t0
    size_bytes = out_p.stat().st_size
    logger.info(
        "Exported clean-room BTC ONNX model to %s (%d bytes, val_acc=%.4f, elapsed=%.1fs)",
        out_p,
        size_bytes,
        best_val_acc,
        elapsed,
    )
    return {
        "output_path": str(out_p),
        "size_bytes": size_bytes,
        "val_accuracy": round(best_val_acc, 4),
        "elapsed_s": round(elapsed, 2),
    }


def evaluate_onnx_chord_qualities(model_path: str | Path = DEFAULT_OUTPUT_PATH) -> dict[str, float]:
    """Evaluate PyTorch-free ONNX Runtime accuracy across all 14 BTC chord qualities."""
    from backend.ml.btc_onnx import BtcOnnxEngine

    engine = BtcOnnxEngine(model_path=model_path)
    if not engine.is_available():
        raise RuntimeError(f"BTC ONNX model at {model_path} failed to initialize.")

    rng = np.random.default_rng(123)
    per_quality: dict[str, float] = {}
    total_correct = 0
    total_count = 0

    for q_key, suffix, intervals in QUALITIES_DEF:
        q_correct = 0
        q_total = 0
        for r_idx in (0, 2, 5, 7, 9):  # C, D, F, G, A
            expected = f"{ROOTS[r_idx]}{suffix}"
            wav = synthesize_chord_waveform(
                root_pc=r_idx,
                intervals=intervals,
                duration_s=2.0,
                rng=rng,
                timbre="piano",
                allow_inversion=False,
                inversion_idx=0,
            )
            segments = engine.predict_chords(wav)
            labels = [s.chord for s in segments if s.chord != "N.C."]
            q_total += 1
            total_count += 1
            if labels and labels[0] == expected:
                q_correct += 1
                total_correct += 1
        per_quality[q_key] = q_correct / max(1, q_total)

    per_quality["overall"] = total_correct / max(1, total_count)
    return per_quality


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Train & export clean-room BTC ONNX model.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument("--sequences", type=int, default=2400)
    parser.add_argument("--epochs", type=int, default=28)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    stats = train_and_export_btc(
        output_path=args.output,
        n_sequences=args.sequences,
        epochs=args.epochs,
        seed=args.seed,
    )
    eval_scores = evaluate_onnx_chord_qualities(args.output)
    print(f"Training stats: {stats}")
    print(f"ONNX evaluation across chord qualities: {eval_scores}")


if __name__ == "__main__":
    main()
