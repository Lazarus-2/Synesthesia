"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { SignalsmithStretchNode } from "signalsmith-stretch";
import { Disc, Mic, Music2, Speaker, VolumeX, type LucideIcon } from "lucide-react";
import { useAnalysisStore } from "../../store/useAnalysisStore";
import { API_V1 } from "../../lib/apiClient";
import { usePlayAlongStore } from "../../store/usePlayAlongStore";
import { usePlayerStore, getWaveSurfer } from "../../store/usePlayerStore";
import { usePracticeStore } from "../../store/usePracticeStore";
import { PlayAlongPresets } from "./PlayAlongPresets";
import {
  acquireSharedAudioContext,
  releaseSharedAudioContext,
  getMasterGainNode,
  ensureAudioContextResumed,
  getJamSlewRate,
  subscribeJamSlewRate,
} from "../../lib/audioGraph";
import { loadCachedStemArrayBuffer } from "../../lib/audioCache";

interface Stem {
  id: "vocals" | "drums" | "bass" | "other";
  label: string;
  Icon: LucideIcon;
  color: string;
}

const STEMS: Stem[] = [
  { id: "vocals", label: "Vocals", Icon: Mic, color: "#c4abff" },
  { id: "drums", label: "Drums", Icon: Disc, color: "#ffb547" },
  { id: "bass", label: "Bass", Icon: Speaker, color: "#ffafac" },
  { id: "other", label: "Melodics", Icon: Music2, color: "#ffd9ab" },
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
  const [loadedStemsState, setLoadedStemsState] = useState<{
    jobId: string | null;
    count: number;
  }>({ jobId: null, count: 0 });
  const stemsLoadedCount = loadedStemsState.jobId === jobId ? loadedStemsState.count : 0;

  const playAlongMuted = usePlayAlongStore((s) => (s.engaged ? s.mutedStem : null));
  const playAlongEngaged = usePlayAlongStore((s) => s.engaged);
  const transpose = usePracticeStore((s) => s.transpose);
  const pitchLock = usePracticeStore((s) => s.pitchLock);
  const playbackRate = usePracticeStore((s) => s.playbackRate);
  const [jamSlewRate, setJamSlewState] = useState<number>(() => getJamSlewRate());

  // Unified phase-locked WebAudio graph references (zero HTMLAudioElements)
  const ctxRef = useRef<AudioContext | null>(null);
  const stemBuffersRef = useRef<Record<string, AudioBuffer | null>>({});
  const activeSourcesRef = useRef<Record<string, AudioBufferSourceNode | null>>({});
  const gainNodesRef = useRef<Record<string, GainNode | null>>({});
  const pannerNodesRef = useRef<Record<string, StereoPannerNode | null>>({});
  const stemBusRef = useRef<GainNode | null>(null);
  const stretchNodeRef = useRef<SignalsmithStretchNode | null>(null);
  const playbackAnchorRef = useRef<{
    isPlaying: boolean;
    offsetSeconds: number;
    ctxStartTime: number;
    rate: number;
  }>({ isPlaying: false, offsetSeconds: 0, ctxStartTime: 0, rate: 1.0 });

  const availableStems = useMemo(
    () => STEMS.filter((s) => Boolean(stems[s.id])),
    [stems],
  );

  useEffect(() => {
    return subscribeJamSlewRate((rate) => {
      setJamSlewState(rate);
    });
  }, []);

  const effectiveRate = useMemo(
    () => Math.max(0.25, Math.min(2.0, playbackRate * jamSlewRate)),
    [playbackRate, jamSlewRate],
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
        targetGain = 0;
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

  // Apply live time-stretch & pitch-shift parameters across all 4 active stem buffers + SignalsmithStretch
  useEffect(() => {
    const ctx = ctxRef.current;
    const now = ctx ? ctx.currentTime : 0;

    // Update playback anchor offset before changing rate
    const anchor = playbackAnchorRef.current;
    if (anchor.isPlaying && ctx) {
      const elapsed = Math.max(0, ctx.currentTime - anchor.ctxStartTime);
      anchor.offsetSeconds += elapsed * anchor.rate;
      anchor.ctxStartTime = ctx.currentTime;
      anchor.rate = effectiveRate;
    }

    for (const src of Object.values(activeSourcesRef.current)) {
      if (!src) continue;
      try {
        src.playbackRate.setValueAtTime(effectiveRate, now);
      } catch {
        src.playbackRate.value = effectiveRate;
      }
    }

    const stretchNode = stretchNodeRef.current;
    if (stretchNode) {
      // AudioBufferSourceNode shifts pitch by 12*log2(rate); compensate when pitchLock is enabled
      const pitchCompensation = pitchLock ? -12 * Math.log2(effectiveRate) : 0;
      void stretchNode
        .schedule({
          active: true,
          semitones: transpose + pitchCompensation,
          formantCompensation: true,
        })
        .catch(() => undefined);
    }
  }, [effectiveRate, pitchLock, transpose]);

  const stopActiveSources = useCallback(() => {
    for (const [id, src] of Object.entries(activeSourcesRef.current)) {
      if (src) {
        try {
          src.stop();
        } catch {
          /* already stopped */
        }
        try {
          src.disconnect();
        } catch {
          /* ignore */
        }
        activeSourcesRef.current[id] = null;
      }
    }
    playbackAnchorRef.current.isPlaying = false;
  }, []);

  const startStemsAt = useCallback(
    (offsetSeconds: number) => {
      const ctx = ctxRef.current;
      if (!ctx) return;

      void ensureAudioContextResumed();
      stopActiveSources();

      const startAt = ctx.currentTime + 0.015; // sample-accurate shared start timestamp
      const safeOffset = Math.max(0, offsetSeconds);
      let startedAny = false;

      for (const s of availableStems) {
        const buffer = stemBuffersRef.current[s.id];
        const stemGain = gainNodesRef.current[s.id];
        if (!buffer || !stemGain) continue;
        if (safeOffset >= buffer.duration) continue;

        const src = ctx.createBufferSource();
        src.buffer = buffer;
        src.playbackRate.value = effectiveRate;
        src.connect(stemGain);
        src.start(startAt, safeOffset);
        activeSourcesRef.current[s.id] = src;
        startedAny = true;
      }

      if (startedAny) {
        playbackAnchorRef.current = {
          isPlaying: true,
          offsetSeconds: safeOffset,
          ctxStartTime: startAt,
          rate: effectiveRate,
        };
      }
    },
    [availableStems, effectiveRate, stopActiveSources],
  );

  // Build unified single-context 4-stem WebAudio graph + decode OPFS-cached /opus stems
  useEffect(() => {
    if (availableStems.length === 0 || !jobId) return;

    const ctx = acquireSharedAudioContext();
    if (!ctx) return;
    ctxRef.current = ctx;

    const abortController = new AbortController();
    let cancelled = false;

    const stemBus = ctx.createGain();
    stemBus.gain.value = 1.0;
    stemBusRef.current = stemBus;

    const masterGain = getMasterGainNode() ?? ctx.destination;

    // Wire stemBus -> SignalsmithStretch -> masterGain -> masterAnalyser -> ctx.destination
    let wiredDirect = false;
    (async () => {
      try {
        const SignalsmithStretch = (await import("signalsmith-stretch")).default;
        if (cancelled) return;
        const stretchNode = await SignalsmithStretch(ctx, {
          numberOfInputs: 1,
          numberOfOutputs: 1,
          outputChannelCount: [2],
        });
        if (cancelled) {
          try {
            stretchNode.disconnect();
          } catch {
            /* ignore */
          }
          return;
        }
        stretchNodeRef.current = stretchNode;
        stemBus.connect(stretchNode);
        stretchNode.connect(masterGain);

        const pitchCompensation = pitchLock ? -12 * Math.log2(effectiveRate) : 0;
        await stretchNode.schedule({
          active: true,
          semitones: transpose + pitchCompensation,
          formantCompensation: true,
        });
      } catch {
        if (!cancelled && !wiredDirect) {
          wiredDirect = true;
          try {
            stemBus.connect(masterGain);
          } catch {
            /* ignore */
          }
        }
      }
    })();

    // Initialize per-stem GainNode (5ms ramp) + StereoPannerNode
    for (const s of availableStems) {
      if (!gainNodesRef.current[s.id]) {
        const stemGain = ctx.createGain();
        stemGain.gain.value = muted[s.id] ? 0 : volumes[s.id] / 100;

        let panner: StereoPannerNode | null = null;
        if (typeof ctx.createStereoPanner === "function") {
          panner = ctx.createStereoPanner();
          panner.pan.value = (pans[s.id] || 0) / 100;
          stemGain.connect(panner);
          panner.connect(stemBus);
        } else {
          stemGain.connect(stemBus);
        }

        gainNodesRef.current[s.id] = stemGain;
        pannerNodesRef.current[s.id] = panner;
      }
    }

    // Fetch & decode all 4 stems via OPFS cache (/opus with WAV fallback)
    const metaHint = {
      title: analysis?.title,
      artist: analysis?.artist,
      key: analysis?.key,
      tempo: analysis?.tempo,
      duration: analysis?.duration,
    };

    void Promise.all(
      availableStems.map(async (s) => {
        try {
          const opusUrl = `${API_V1}/stems/${encodeURIComponent(jobId)}/${s.id}/opus`;
          const wavUrl = `${API_V1}/stems/${encodeURIComponent(jobId)}/${s.id}`;
          const { buffer: rawBytes } = await loadCachedStemArrayBuffer(
            jobId,
            s.id,
            opusUrl,
            wavUrl,
            { signal: abortController.signal, metadata: metaHint },
          );
          if (cancelled) return;
          const decoded = await ctx.decodeAudioData(rawBytes);
          if (cancelled) return;
          stemBuffersRef.current[s.id] = decoded;
          setLoadedStemsState((prev) => ({
            jobId,
            count: prev.jobId === jobId ? prev.count + 1 : 1,
          }));
        } catch (err) {
          if (!(err instanceof DOMException && err.name === "AbortError")) {
            console.warn(`StemMixer: failed to load stem ${s.id}:`, err);
          }
        }
      }),
    );

    const gainsSnapshot = gainNodesRef.current;
    const pannersSnapshot = pannerNodesRef.current;

    return () => {
      cancelled = true;
      abortController.abort();
      stopActiveSources();

      for (const id of Object.keys(gainsSnapshot)) {
        try {
          gainsSnapshot[id]?.disconnect();
        } catch {
          /* ignore */
        }
      }
      for (const id of Object.keys(pannersSnapshot)) {
        try {
          pannersSnapshot[id]?.disconnect();
        } catch {
          /* ignore */
        }
      }
      try {
        stemBusRef.current?.disconnect();
      } catch {
        /* ignore */
      }
      try {
        stretchNodeRef.current?.disconnect();
      } catch {
        /* ignore */
      }

      stemBuffersRef.current = {};
      activeSourcesRef.current = {};
      gainNodesRef.current = {};
      pannerNodesRef.current = {};
      stemBusRef.current = null;
      stretchNodeRef.current = null;
      ctxRef.current = null;
      void releaseSharedAudioContext();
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

  // Synchronize with main player's master clock
  const mainTime = useCallback((): number => {
    const ws = getWaveSurfer() as unknown as
      | { getCurrentTime?: () => number }
      | null;
    const t = ws?.getCurrentTime?.();
    return typeof t === "number" && Number.isFinite(t)
      ? t
      : usePlayerStore.getState().currentTime;
  }, []);

  const allPlay = useCallback(() => {
    startStemsAt(mainTime());
  }, [mainTime, startStemsAt]);

  const allPause = useCallback(() => {
    stopActiveSources();
  }, [stopActiveSources]);

  // Mute main media element when Play-Along is engaged
  useEffect(() => {
    if (!playAlongEngaged || availableStems.length === 0) return;
    const ws = getWaveSurfer() as unknown as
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

  // Sample-accurate phase-lock to main playback state (plus re-trigger when stems finish decoding)
  useEffect(() => {
    if (!playAlongEngaged || availableStems.length === 0) return;
    const apply = (playing: boolean) => {
      if (playing) {
        startStemsAt(mainTime());
      } else {
        stopActiveSources();
      }
    };
    apply(usePlayerStore.getState().isPlaying);
    const unsub = usePlayerStore.subscribe((state, prev) => {
      if (state.isPlaying !== prev.isPlaying) apply(state.isPlaying);
    });
    return () => {
      unsub();
      stopActiveSources();
    };
  }, [playAlongEngaged, availableStems.length, stemsLoadedCount, startStemsAt, stopActiveSources, mainTime]);

  // Phase-lock stems immediately on discrete seeks (no 0.3s polling)
  useEffect(() => {
    if (!playAlongEngaged || availableStems.length === 0) return;
    const ws = getWaveSurfer();
    const onSeek = () => {
      if (usePlayerStore.getState().isPlaying) {
        startStemsAt(mainTime());
      }
    };
    let unsubWs: (() => void) | undefined;
    if (ws && typeof ws.on === "function") {
      unsubWs = ws.on("seeking", onSeek) as unknown as (() => void) | undefined;
    }

    const unsubStore = usePlayerStore.subscribe((state, prev) => {
      if (!state.isPlaying || state.currentTime === prev.currentTime) return;
      const anchor = playbackAnchorRef.current;
      const ctx = ctxRef.current;
      if (!anchor.isPlaying || !ctx) return;
      const expected = anchor.offsetSeconds + Math.max(0, ctx.currentTime - anchor.ctxStartTime) * anchor.rate;
      if (Math.abs(state.currentTime - expected) > 0.25) {
        startStemsAt(state.currentTime);
      }
    });

    return () => {
      try {
        unsubWs?.();
      } catch {
        /* ignore */
      }
      unsubStore();
    };
  }, [playAlongEngaged, availableStems.length, mainTime, startStemsAt]);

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
          ? "No isolated stems for this track. Run analysis with stem separation enabled to isolate vocals, drums, bass, and melodics."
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
                  className={`w-10 h-10 rounded-lg flex items-center justify-center shrink-0 transition-all focus:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
                    muted[stem.id] || !isAvailable ? "bg-white/5" : "bg-white/10"
                  }`}
                  onClick={() => isAvailable && toggleMute(stem.id)}
                  disabled={!isAvailable}
                  aria-label={!isAvailable ? `${stem.label} unavailable` : muted[stem.id] ? `Unmute ${stem.label}` : `Mute ${stem.label}`}
                  title={!isAvailable ? "Not separated yet" : muted[stem.id] ? "Unmute" : "Mute"}
                >
                  {muted[stem.id] || !isAvailable ? (
                    <VolumeX className="w-5 h-5 text-outline" aria-hidden="true" />
                  ) : (
                    <stem.Icon className="w-5 h-5" style={{ color: stem.color }} aria-hidden="true" />
                  )}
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

      <p className="text-xs text-outline text-center mt-4 italic">
        Phase-locked 4-stem mixing graph powered by WebAudio &amp; Signalsmith Stretch.
      </p>
    </div>
  );
};

export default StemMixer;
