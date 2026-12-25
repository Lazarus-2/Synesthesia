"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  Brain,
  CheckCircle2,
  Cloud,
  HardDrive,
  Monitor,
  Palette,
  RefreshCw,
  Sparkles,
  Trash2,
  Volume2,
} from "lucide-react";
import { useAppStore, type AnnouncerLevel, type LlmProvider, type VisualizerMode } from "../../store/useAppStore";
import { API_BASE_URL } from "../../lib/apiClient";
import { clearAllOfflineCache, evictSongFromCache } from "../../lib/audioCache";
import { offlineDb, type OfflineSongMetadata } from "../../lib/storage/db";
import { getStorageStats, type StorageStats } from "../../lib/storage/quotaManager";
import type { PaletteMode } from "../../lib/music";

const LLM_PROVIDERS: {
  id: LlmProvider;
  label: string;
  Icon: React.ComponentType<{ className?: string }>;
  desc: string;
}[] = [
  { id: "local", label: "Local (Ollama)", Icon: Monitor, desc: "Runs on your machine — fast, private" },
  { id: "openai", label: "OpenAI", Icon: Cloud, desc: "GPT-4.1 / GPT-4.1 mini" },
  { id: "anthropic", label: "Anthropic", Icon: Brain, desc: "Claude Sonnet 4 / Claude Opus 4" },
];

const PALETTES: { id: PaletteMode; label: string; desc: string; swatches: string[] }[] = [
  {
    id: "scriabin",
    label: "Scriabin (Classic)",
    desc: "1910 Prometheus synesthetic chromatic scale",
    swatches: ["#FF0000", "#FF7F00", "#FFFF00", "#00FF00", "#00BFFF"],
  },
  {
    id: "okabe_ito",
    label: "Okabe-Ito (CVD Safe)",
    desc: "Color Universal Design categorical palette",
    swatches: ["#E69F00", "#56B4E9", "#009E73", "#0072B2", "#D55E00"],
  },
  {
    id: "viridis",
    label: "Viridis (Dark-Clamped)",
    desc: "Perceptually uniform L* ≥ 40 contrast scale",
    swatches: ["#31688e", "#21918c", "#2fb47c", "#6ece58", "#fde725"],
  },
];

interface HealthCheckEntry {
  ok?: boolean;
  latency_ms?: number;
  mode?: string;
  error?: string;
  msg?: string;
}

interface HealthReadyState {
  status: "loading" | "ok" | "degraded" | "unreachable";
  checks: Record<string, HealthCheckEntry>;
}

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return "0 B";
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export const SettingsPanel: React.FC = () => {
  const {
    llmProvider,
    setLlmProvider,
    colorStorm,
    toggleColorStorm,
    paletteMode,
    setPaletteMode,
    announcerLevel,
    setAnnouncerLevel,
    visualizerMode,
    setVisualizerMode,
  } = useAppStore();

  const [health, setHealth] = useState<HealthReadyState>({ status: "loading", checks: {} });
  const [storageStats, setStorageStats] = useState<StorageStats>({
    usage: 0,
    quota: 0,
    percentUsed: 0,
    isPersisted: false,
  });
  const [cachedSongs, setCachedSongs] = useState<OfflineSongMetadata[]>([]);
  const [clearingCache, setClearingCache] = useState(false);

  const applyHealthResponse = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const res = await fetch(`${API_BASE_URL}/health/ready`, {
          headers: { Accept: "application/json" },
          signal,
        });
        const body = (await res.json().catch(() => ({}))) as {
          status?: string;
          checks?: Record<string, HealthCheckEntry>;
        };
        if (signal?.aborted) return;
        setHealth({
          status: res.ok && body.status === "ok" ? "ok" : "degraded",
          checks: body.checks ?? {},
        });
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setHealth({ status: "unreachable", checks: {} });
      }
    },
    []
  );

  const refreshStorage = useCallback(async () => {
    const stats = await getStorageStats();
    let songs: OfflineSongMetadata[] = [];
    try {
      songs = await offlineDb.songs.toArray();
    } catch {
      songs = [];
    }
    return { stats, songs };
  }, []);

  const handleRefreshHealth = useCallback(async () => {
    await applyHealthResponse();
  }, [applyHealthResponse]);

  useEffect(() => {
    const ctl = new AbortController();
    let cancelled = false;
    fetch(`${API_BASE_URL}/health/ready`, {
      headers: { Accept: "application/json" },
      signal: ctl.signal,
    })
      .then(async (res) => {
        const body = (await res.json().catch(() => ({}))) as {
          status?: string;
          checks?: Record<string, HealthCheckEntry>;
        };
        if (cancelled || ctl.signal.aborted) return;
        setHealth({
          status: res.ok && body.status === "ok" ? "ok" : "degraded",
          checks: body.checks ?? {},
        });
      })
      .catch((err) => {
        if (cancelled || (err instanceof DOMException && err.name === "AbortError")) return;
        setHealth({ status: "unreachable", checks: {} });
      });

    getStorageStats()
      .then(async (stats) => {
        if (cancelled) return;
        setStorageStats(stats);
        try {
          const songs = await offlineDb.songs.toArray();
          if (!cancelled) setCachedSongs(songs);
        } catch {
          if (!cancelled) setCachedSongs([]);
        }
      })
      .catch(() => undefined);

    return () => {
      cancelled = true;
      ctl.abort();
    };
  }, []);

  const handleClearCache = async () => {
    setClearingCache(true);
    try {
      await clearAllOfflineCache();
      const { stats, songs } = await refreshStorage();
      setStorageStats(stats);
      setCachedSongs(songs);
    } finally {
      setClearingCache(false);
    }
  };

  const handleEvictSong = async (songId: string) => {
    await evictSongFromCache(songId);
    const { stats, songs } = await refreshStorage();
    setStorageStats(stats);
    setCachedSongs(songs);
  };

  return (
    <div className="flex flex-col gap-6 p-6 overflow-y-auto hide-scrollbar flex-grow">
      <h2 className="font-headline text-2xl font-medium text-white">Settings</h2>

      {/* Synesthesia Visuals */}
      <div>
        <h3 className="text-xs font-semibold text-on-surface-variant uppercase tracking-widest mb-4">
          Visuals &amp; Renderer
        </h3>
        <div className="flex flex-col gap-3">
          <button
            type="button"
            onClick={toggleColorStorm}
            aria-pressed={colorStorm}
            className={`w-full flex items-center gap-4 p-4 rounded-xl border transition-all text-left focus:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
              colorStorm
                ? "bg-primary-container/15 border-primary-container/40 glow-amber"
                : "glass-panel hover:border-primary/30"
            }`}
          >
            <div
              className={`w-10 h-10 rounded-lg flex items-center justify-center ${
                colorStorm ? "bg-primary-container/20" : "bg-white/5"
              }`}
            >
              <Sparkles
                className={`w-5 h-5 ${colorStorm ? "text-primary-container" : "text-on-surface-variant"}`}
                aria-hidden="true"
              />
            </div>
            <div className="flex-1">
              <p className="text-sm font-semibold text-on-surface">Color Storm</p>
              <p className="text-xs text-on-surface-variant mt-0.5">
                Crank the Scriabin aura — saturated, swirling, unmissable
              </p>
            </div>
            <div
              className={`relative w-10 h-6 rounded-full transition-colors ${
                colorStorm ? "bg-primary-container" : "bg-white/15"
              }`}
            >
              <div
                className={`absolute top-0.5 w-5 h-5 rounded-full bg-white shadow transition-transform ${
                  colorStorm ? "translate-x-[18px]" : "translate-x-0.5"
                }`}
              />
            </div>
          </button>

          {/* 3D Torus vs 2D Aura Mode */}
          <div className="glass-panel rounded-xl p-3 flex items-center justify-between gap-2">
            <span className="text-xs font-medium text-on-surface">Visualizer Engine</span>
            <div className="inline-flex rounded-full bg-white/5 p-0.5 border border-white/10">
              {(["torus", "aura"] as VisualizerMode[]).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => setVisualizerMode(mode)}
                  aria-pressed={visualizerMode === mode}
                  className={`px-3 py-1 rounded-full text-xs font-semibold transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
                    visualizerMode === mode
                      ? "bg-primary-container text-on-primary-container"
                      : "text-on-surface-variant hover:text-on-surface"
                  }`}
                >
                  {mode === "torus" ? "3D WebGPU Torus" : "2D Aura Ring"}
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>

      {/* Color Vision Deficiency (CVD) Safe Palette Switcher */}
      <div>
        <h3 className="text-xs font-semibold text-on-surface-variant uppercase tracking-widest mb-3 flex items-center gap-1.5">
          <Palette className="w-3.5 h-3.5" aria-hidden="true" />
          Harmonic Color Palette
        </h3>
        <div className="flex flex-col gap-2">
          {PALETTES.map((pal) => {
            const active = paletteMode === pal.id;
            return (
              <button
                key={pal.id}
                type="button"
                aria-pressed={active}
                onClick={() => setPaletteMode(pal.id)}
                className={`w-full flex items-center gap-3 p-3 rounded-xl border transition-all text-left focus:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
                  active
                    ? "bg-secondary-container/20 border-secondary/50"
                    : "glass-panel hover:border-primary/30"
                }`}
              >
                <div className="flex -space-x-1 shrink-0" aria-hidden="true">
                  {pal.swatches.map((hex) => (
                    <span
                      key={hex}
                      className="w-4 h-4 rounded-full border border-black/40"
                      style={{ backgroundColor: hex }}
                    />
                  ))}
                </div>
                <div className="flex-1 min-w-0">
                  <p className="text-xs font-semibold text-on-surface">{pal.label}</p>
                  <p className="text-[11px] text-on-surface-variant truncate">{pal.desc}</p>
                </div>
                {active && <CheckCircle2 className="w-4 h-4 text-secondary shrink-0" aria-hidden="true" />}
              </button>
            );
          })}
        </div>
      </div>

      {/* Adaptive Musical Announcer (WCAG 2.2) */}
      <div>
        <label
          htmlFor="announcer-level-select"
          className="text-xs font-semibold text-on-surface-variant uppercase tracking-widest mb-3 flex items-center gap-1.5"
        >
          <Volume2 className="w-3.5 h-3.5" aria-hidden="true" />
          Musical Announcer
        </label>
        <select
          id="announcer-level-select"
          aria-label="Musical Announcer"
          value={String(announcerLevel)}
          onChange={(e) => setAnnouncerLevel(Number(e.target.value) as AnnouncerLevel)}
          className="w-full bg-surface-container-high text-on-surface text-xs rounded-xl px-3 py-2.5 border border-white/10 focus:outline-none focus:border-primary focus-visible:ring-2 focus-visible:ring-primary"
        >
          <option value="0">Level 0 — Silent (Music Only)</option>
          <option value="1">Level 1 — Structural Landmarks &amp; Cadences</option>
          <option value="2">Level 2 — Downbeat Barlines (Tempo Throttled)</option>
          <option value="3">Level 3 — Full Snapshots (? / I Hotkey + Ducking)</option>
        </select>
        <p className="text-[11px] text-on-surface-variant mt-1.5">
          Press <kbd className="px-1.5 py-0.5 rounded bg-white/10 font-mono text-on-surface">?</kbd> or{" "}
          <kbd className="px-1.5 py-0.5 rounded bg-white/10 font-mono text-on-surface">I</kbd> anytime for an
          on-demand chord &amp; measure readout (-12 dB audio ducking).
        </p>
      </div>

      {/* LLM Provider Selection */}
      <div>
        <h3 className="text-xs font-semibold text-on-surface-variant uppercase tracking-widest mb-4">
          AI Engine
        </h3>
        <div className="flex flex-col gap-3">
          {LLM_PROVIDERS.map((prov) => {
            const Icon = prov.Icon;
            const active = llmProvider === prov.id;
            return (
              <button
                key={prov.id}
                type="button"
                aria-pressed={active}
                className={`w-full flex items-center gap-4 p-4 rounded-xl border transition-all text-left focus:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
                  active
                    ? "bg-secondary-container/20 border-secondary/50 glow-violet"
                    : "glass-panel hover:border-primary/30"
                }`}
                onClick={() => setLlmProvider(prov.id)}
              >
                <div
                  className={`w-10 h-10 rounded-lg flex items-center justify-center ${
                    active ? "bg-secondary-container/30" : "bg-white/5"
                  }`}
                >
                  <Icon
                    className={`w-5 h-5 ${active ? "text-on-secondary-container" : "text-on-surface-variant"}`}
                  />
                </div>
                <div className="flex-1 min-w-0">
                  <p className="text-sm font-semibold text-on-surface">{prov.label}</p>
                  <p className="text-xs text-on-surface-variant mt-0.5">{prov.desc}</p>
                </div>
                {active && (
                  <CheckCircle2 className="w-5 h-5 text-secondary ml-auto shrink-0" aria-hidden="true" />
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* OPFS Offline Cache Controls */}
      <div className="glass-panel rounded-xl p-4 flex flex-col gap-3">
        <div className="flex items-center justify-between">
          <h3 className="text-xs font-semibold text-on-surface-variant uppercase tracking-widest flex items-center gap-1.5">
            <HardDrive className="w-3.5 h-3.5" aria-hidden="true" />
            Offline Media Cache (OPFS)
          </h3>
          <button
            type="button"
            onClick={handleClearCache}
            disabled={clearingCache}
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-semibold bg-error/15 text-error border border-error/30 hover:bg-error/25 transition-colors disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary"
          >
            <Trash2 className="w-3 h-3" aria-hidden="true" />
            {clearingCache ? "Clearing…" : "Clear Cache"}
          </button>
        </div>

        <div className="text-xs text-on-surface-variant flex items-center justify-between tabular-nums">
          <span>
            {formatBytes(storageStats.usage)} used
            {storageStats.quota > 0 ? ` / ${formatBytes(storageStats.quota)}` : ""}
          </span>
          <span>
            {cachedSongs.length} song{cachedSongs.length === 1 ? "" : "s"}
            {storageStats.isPersisted ? " · Persistent" : ""}
          </span>
        </div>

        {cachedSongs.length > 0 && (
          <ul className="divide-y divide-white/5 max-h-36 overflow-y-auto">
            {cachedSongs.map((s) => (
              <li key={s.id} className="py-1.5 flex items-center justify-between gap-2 text-xs">
                <span className="truncate text-on-surface">{s.title || s.id}</span>
                <button
                  type="button"
                  onClick={() => handleEvictSong(s.id)}
                  aria-label={`Evict ${s.title || s.id} from offline cache`}
                  className="text-[11px] text-on-surface-variant hover:text-error shrink-0 px-2 py-0.5 rounded hover:bg-error/10"
                >
                  Evict
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* Live System Status (/health/ready) */}
      <div className="glass-panel rounded-xl p-4">
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-xs font-semibold text-on-surface-variant uppercase tracking-widest">
            System Status
          </h3>
          <button
            type="button"
            onClick={() => void handleRefreshHealth()}
            aria-label="Refresh system status"
            className="text-on-surface-variant hover:text-primary p-1 rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-primary"
          >
            <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
          </button>
        </div>
        <div className="flex items-center gap-3">
          <div
            className={`w-2.5 h-2.5 rounded-full ${
              health.status === "ok"
                ? "bg-emerald-400 animate-pulse"
                : health.status === "loading"
                ? "bg-amber-400 animate-pulse"
                : "bg-error"
            }`}
          />
          <span className="text-sm text-on-surface">
            {health.status === "ok"
              ? "All Systems Normal"
              : health.status === "loading"
              ? "Checking backend readiness…"
              : health.status === "degraded"
              ? "Degraded — Dependency Issue"
              : "Backend Unreachable"}
          </span>
        </div>
        {Object.keys(health.checks).length > 0 && (
          <div className="mt-3 grid grid-cols-2 gap-2 text-[11px]">
            {Object.entries(health.checks).map(([name, info]) => (
              <div
                key={name}
                className="px-2.5 py-1.5 rounded-lg bg-white/5 border border-white/5 flex items-center justify-between"
              >
                <span className="capitalize text-on-surface-variant">{name}</span>
                <span className={info.ok ? "text-emerald-400 font-medium" : "text-error font-medium"}>
                  {info.ok
                    ? info.latency_ms != null
                      ? `${info.latency_ms}ms`
                      : info.mode ?? "ok"
                    : info.error ?? "down"}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
