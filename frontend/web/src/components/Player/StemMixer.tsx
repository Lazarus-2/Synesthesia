"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useAnalysisStore } from "../../store/useAnalysisStore";
import { API_V1 } from "../../lib/apiClient";
import { usePlayAlongStore } from "../../store/usePlayAlongStore";
import { usePlayerStore } from "../../store/usePlayerStore";
import { PlayAlongPresets } from "./PlayAlongPresets";
import { getSharedAudioContext, ensureAudioContextResumed } from "../../lib/audioGraph";

interface Stem {
  id: "vocals" | "drums" | "bass" | "other";
  label: string;
  icon: string;
  color: string;
}

const STEMS: Stem[] = [
  { id: "vocals", label: "Vocals", icon: "mic", color: "#c4abff" },
  { id: "drums", label: "Drums", icon: "album", color: "#ffb547" },
  { id: "bass", label: "Bass", icon: "speaker", color: "#ffafac" },
  { id: "other", label: "Melodics", icon: "piano", color: "#ffd9ab" },
];

export const StemMixer: React.FC = () => {
  const { analysis, jobId } = useAnalysisStore();
  const stems = useMemo(
    () => (analysis as { stems?: Record<string, string> } | null)?.stems ?? {},
    [analysis],
  );

  const [volumes, setVolumes] = useState<Record<string, number>>({
    vocals: 80, drums: 100, bass: 70, other: 90,
  });
  const [pans, setPans] = useState<Record<string, number>>({
    vocals: 0, drums: 0, bass: 0, other: 0,
  });
  const [muted, setMuted] = useState<Record<string, boolean>>({});
  const [soloed, setSoloed] = useState<Record<string, boolean>>({});

  const playAlongMuted = usePlayAlongStore((s) => (s.engaged ? s.mutedStem : null));
  const playAlongEngaged = usePlayAlongStore((s) => s.engaged);

  // Unified phase-locked WebAudio graph references
  const audioElementsRef = useRef<Record<string, HTMLAudioElement | null>>({});
  const gainNodesRef = useRef<Record<string, GainNode | null>>({});
  const pannerNodesRef = useRef<Record<string, StereoPannerNode | null>>({});
  const masterGainRef = useRef<GainNode | null>(null);
  const ctxRef = useRef<AudioContext | null>(null);

  const availableStems = useMemo(
    () => STEMS.filter((s) => Boolean(stems[s.id])),
    [stems],
  );

  // Sync volume & mute/solo state using 5ms click-free linear micro-ramps
  useEffect(() => {
    const anySolo = Object.values(soloed).some(Boolean);
    const ctx = ctxRef.current;
    const now = ctx ? ctx.currentTime : 0;

    for (const s of availableStems) {
      const gainNode = gainNodesRef.current[s.id];
      if (!gainNode || !ctx) continue;

      let targetGain = 0;
      if (playAlongMuted === s.id) {
        targetGain = 0; // Play-Along muted
      } else {
        const audible = anySolo ? Boolean(soloed[s.id]) : !muted[s.id];
        targetGain = audible ? volumes[s.id] / 100 : 0;
      }

      // Smooth 5ms micro-ramp to eliminate switching clicks
      try {
        const currentGain = gainNode.gain.value;
        gainNode.gain.setValueAtTime(currentGain, now);
        gainNode.gain.linearRampToValueAtTime(targetGain, now + 0.005);
      } catch {
        gainNode.gain.value = targetGain;
      }
    }
  }, [volumes, muted, soloed, availableStems, playAlongMuted]);

  // Sync stem pan positions
  useEffect(() => {
    const ctx = ctxRef.current;
    const now = ctx ? ctx.currentTime : 0;

    for (const s of availableStems) {
      const panner = pannerNodesRef.current[s.id];
      if (!panner || !ctx) continue;
      const targetPan = Math.max(-1.0, Math.min(1.0, (pans[s.id] || 0) / 100));
      try {
        panner.pan.setValueAtTime(targetPan, now);
      } catch {
        panner.pan.value = targetPan;
      }
    }
  }, [pans, availableStems]);

  // Build the unified 4-stem phase-locked audio graph
  useEffect(() => {
    if (availableStems.length === 0 || !jobId) return;

    // Use single shared AudioContext
    if (!ctxRef.current) {
      ctxRef.current = getSharedAudioContext();
    }
    const ctx = ctxRef.current;
    if (!ctx) return;

    // Create unified master gain if not yet created
    if (!masterGainRef.current) {
      const master = ctx.createGain();
      master.gain.value = 1.0;
      master.connect(ctx.destination);
      masterGainRef.current = master;
    }
    const masterGain = masterGainRef.current;

    for (const s of availableStems) {
      if (audioElementsRef.current[s.id]) continue;

      const el = new Audio(`${API_V1}/stems/${encodeURIComponent(jobId)}/${s.id}`);
      el.crossOrigin = "anonymous";
      el.preload = "auto";

      let source: MediaElementAudioSourceNode;
      try {
        source = ctx.createMediaElementSource(el);
      } catch {
        // Source already attached
        continue;
      }

      const stemGain = ctx.createGain();
      stemGain.gain.value = muted[s.id] ? 0 : volumes[s.id] / 100;

      let panner: StereoPannerNode | null = null;
      if (typeof ctx.createStereoPanner === "function") {
        panner = ctx.createStereoPanner();
        panner.pan.value = (pans[s.id] || 0) / 100;
        source.connect(stemGain);
        stemGain.connect(panner);
        panner.connect(masterGain);
      } else {
        source.connect(stemGain);
        stemGain.connect(masterGain);
      }

      audioElementsRef.current[s.id] = el;
      gainNodesRef.current[s.id] = stemGain;
      pannerNodesRef.current[s.id] = panner;
    }

    const elementsSnapshot = audioElementsRef.current;
    const gainsSnapshot = gainNodesRef.current;
    const pannersSnapshot = pannerNodesRef.current;
    const masterSnapshot = masterGainRef.current;

    return () => {
      for (const id of Object.keys(elementsSnapshot)) {
        const el = elementsSnapshot[id];
        if (el) {
          try { el.pause(); el.src = ""; el.load(); } catch { /* ignore */ }
        }
      }
      for (const id of Object.keys(gainsSnapshot)) {
        try { gainsSnapshot[id]?.disconnect(); } catch { /* ignore */ }
      }
      for (const id of Object.keys(pannersSnapshot)) {
        try { pannersSnapshot[id]?.disconnect(); } catch { /* ignore */ }
      }
      try { masterSnapshot?.disconnect(); } catch { /* ignore */ }

      audioElementsRef.current = {};
      gainNodesRef.current = {};
      pannerNodesRef.current = {};
      masterGainRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [availableStems, jobId]);

  const setVolume = (id: string, vol: number) =>
    setVolumes((prev) => ({ ...prev, [id]: vol }));
  const setPan = (id: string, pan: number) =>
    setPans((prev) => ({ ...prev, [id]: pan }));
  const toggleMute = (id: string) =>
    setMuted((prev) => ({ ...prev, [id]: !prev[id] }));
  const toggleSolo = (id: string) =>
    setSoloed((prev) => ({ ...prev, [id]: !prev[id] }));

  const allPlay = useCallback(() => {
    void ensureAudioContextResumed();
    for (const el of Object.values(audioElementsRef.current)) {
      el?.play().catch(() => undefined);
    }
  }, []);

  const allPause = useCallback(() => {
    for (const el of Object.values(audioElementsRef.current)) el?.pause();
  }, []);

  // Synchronize with main player's master clock
  const mainTime = useCallback((): number => {
    const ws = usePlayerStore.getState().wavesurfer as unknown as
      | { getCurrentTime?: () => number }
      | null;
    const t = ws?.getCurrentTime?.();
    return typeof t === "number" && Number.isFinite(t)
      ? t
      : usePlayerStore.getState().currentTime;
  }, []);

  // Mute main media element when Play-Along is engaged
  useEffect(() => {
    if (!playAlongEngaged || availableStems.length === 0) return;
    const ws = usePlayerStore.getState().wavesurfer as unknown as
      | { getMediaElement?: () => HTMLMediaElement; setMuted?: (m: boolean) => void }
      | null;
    const media = ws?.getMediaElement?.();
    if (media) {
      const prevMuted = media.muted;
      media.muted = true;
      return () => {
        media.muted = prevMuted;
      };
    }
    const prevVolume = usePlayerStore.getState().volume;
    if (ws?.setMuted) {
      ws.setMuted(true);
      return () => {
        ws.setMuted?.(false);
        usePlayerStore.getState().setVolume(prevVolume);
      };
    }
    usePlayerStore.getState().setVolume(0);
    return () => {
      usePlayerStore.getState().setVolume(prevVolume);
    };
  }, [playAlongEngaged, availableStems.length]);

  // Phase-lock stems to main playback state
  useEffect(() => {
    if (!playAlongEngaged || availableStems.length === 0) return;
    const apply = (playing: boolean) => {
      if (playing) {
        const t = mainTime();
        for (const el of Object.values(audioElementsRef.current)) {
          if (el && Number.isFinite(t)) {
            try { el.currentTime = t; } catch { /* not seekable yet */ }
          }
        }
        allPlay();
      } else {
        allPause();
      }
    };
    apply(usePlayerStore.getState().isPlaying);
    const unsub = usePlayerStore.subscribe((state, prev) => {
      if (state.isPlaying !== prev.isPlaying) apply(state.isPlaying);
    });
    return () => {
      unsub();
      allPause();
    };
  }, [playAlongEngaged, availableStems.length, allPlay, allPause, mainTime]);

  // Phase-lock stems to seeks
  useEffect(() => {
    if (!playAlongEngaged || availableStems.length === 0) return;
    const realign = () => {
      const t = mainTime();
      if (!Number.isFinite(t)) return;
      for (const el of Object.values(audioElementsRef.current)) {
        if (el && Math.abs(el.currentTime - t) > 0.3) {
          try { el.currentTime = t; } catch { /* not seekable yet */ }
        }
      }
    };
    realign();
    const unsub = usePlayerStore.subscribe((state, prev) => {
      if (state.currentTime !== prev.currentTime) realign();
    });
    return unsub;
  }, [playAlongEngaged, availableStems.length, mainTime]);

  return (
    <div className="flex flex-col gap-6 p-6 overflow-y-auto hide-scrollbar flex-grow">
      <div className="flex justify-between items-baseline">
        <h2 className="font-headline text-2xl font-medium text-white">Stems</h2>
        {availableStems.length > 0 && (
          <div className="flex gap-2">
            <button
              onClick={allPlay}
              className="px-3 py-1 text-xs rounded-full glass-panel hover:border-primary/30"
            >
              Play
            </button>
            <button
              onClick={allPause}
              className="px-3 py-1 text-xs rounded-full glass-panel hover:border-primary/30"
            >
              Pause
            </button>
          </div>
        )}
      </div>

      <PlayAlongPresets availableStems={availableStems.map((s) => s.id)} />

      <p className="text-sm text-on-surface-variant -mt-2">
        {availableStems.length === 0
          ? "No isolated stems for this track. Stem separation runs the Demucs model on the backend — it isn't installed in this deployment, so vocals/drums/bass/other couldn't be split out."
          : "Adjust individual instrument levels and pan positions. Stems are phase-locked through a unified WebAudio graph."}
      </p>

      <div className="flex flex-col gap-4">
        {STEMS.map((stem) => {
          const isAvailable = Boolean(stems[stem.id]);
          const anySolo = Object.values(soloed).some(Boolean);
          const silencedBySolo = anySolo && !soloed[stem.id];
          const vol = muted[stem.id] || silencedBySolo ? 0 : volumes[stem.id];
          const pan = pans[stem.id] || 0;
          return (
            <div
              key={stem.id}
              className={`glass-panel rounded-xl p-4 flex flex-col gap-3 ${
                isAvailable ? "" : "opacity-40"
              } ${silencedBySolo ? "opacity-50" : ""}`}
            >
              <div className="flex items-center gap-4">
                <button
                  className={`w-10 h-10 rounded-lg flex items-center justify-center shrink-0 transition-all ${
                    muted[stem.id] || !isAvailable ? "bg-white/5" : "bg-white/10"
                  }`}
                  onClick={() => isAvailable && toggleMute(stem.id)}
                  disabled={!isAvailable}
                  title={!isAvailable ? "Not separated yet" : muted[stem.id] ? "Unmute" : "Mute"}
                >
                  <span
                    className="material-symbols-outlined text-xl"
                    style={{ color: muted[stem.id] || !isAvailable ? "#9e8e7c" : stem.color }}
                  >
                    {muted[stem.id] || !isAvailable ? "volume_off" : stem.icon}
                  </span>
                </button>

                <div className="flex-grow">
                  <div className="flex justify-between items-center mb-1.5">
                    <span className="text-sm font-medium text-on-surface">{stem.label}</span>
                    <span className="text-xs text-on-surface-variant tabular-nums">{vol}%</span>
                  </div>
                  <input
                    type="range"
                    min={0}
                    max={100}
                    value={vol}
                    onChange={(e) => setVolume(stem.id, Number(e.target.value))}
                    className="stem-slider w-full focus:outline-none focus-visible:ring-2 focus-visible:ring-primary rounded-full"
                    disabled={muted[stem.id] || !isAvailable}
                    aria-label={`${stem.label} volume`}
                    aria-valuetext={`${vol}%`}
                  />
                </div>

                {/* Solo toggle */}
                <button
                  onClick={() => isAvailable && toggleSolo(stem.id)}
                  disabled={!isAvailable}
                  aria-pressed={Boolean(soloed[stem.id])}
                  title={soloed[stem.id] ? "Unsolo" : "Solo"}
                  className={`w-9 h-9 rounded-lg text-xs font-bold shrink-0 transition-all ${
                    soloed[stem.id]
                      ? "bg-primary-container text-on-primary-container shadow-[0_0_10px_rgba(255,181,71,0.35)]"
                      : "bg-white/5 text-on-surface-variant hover:bg-white/10"
                  } disabled:opacity-40`}
                >
                  S
                </button>
              </div>

              {/* Pan Slider */}
              {isAvailable && (
                <div className="flex items-center gap-3 pl-14 pr-2 text-xs text-on-surface-variant">
                  <span className="w-4 text-center">L</span>
                  <input
                    type="range"
                    min={-100}
                    max={100}
                    value={pan}
                    onChange={(e) => setPan(stem.id, Number(e.target.value))}
                    className="w-full h-1 bg-white/10 rounded-lg appearance-none cursor-pointer accent-primary"
                    aria-label={`${stem.label} pan`}
                    aria-valuetext={pan === 0 ? "Center" : pan < 0 ? `${Math.abs(pan)}% Left` : `${pan}% Right`}
                  />
                  <span className="w-4 text-center">R</span>
                  <span className="w-12 text-right tabular-nums text-[10px]">
                    {pan === 0 ? "C" : pan < 0 ? `L${Math.abs(pan)}` : `R${pan}`}
                  </span>
                </div>
              )}
            </div>
          );
        })}
      </div>

      <p className="text-xs text-outline-variant text-center mt-4 italic">
        Phase-locked 4-stem mixing graph powered by WebAudio.
      </p>
    </div>
  );
};

export default StemMixer;
