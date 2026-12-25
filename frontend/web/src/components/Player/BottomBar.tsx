"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  AlarmClock,
  Gauge,
  Lock,
  Pause,
  Play,
  Repeat,
  SkipBack,
  SkipForward,
  SlidersHorizontal,
  Timer,
  Unlock,
  X,
} from "lucide-react";
import { usePlayerStore, getWaveSurfer } from "../../store/usePlayerStore";
import { useAnalysisStore } from "../../store/useAnalysisStore";
import { usePracticeStore } from "../../store/usePracticeStore";
import { usePracticeLogStore } from "../../store/usePracticeLogStore";
import { useSpeedTrainerStore } from "../../store/useSpeedTrainerStore";
import { triggerAdaptiveSafetyCatch } from "../../store/usePracticeSessionStore";
import { SpeedTrainer } from "./SpeedTrainer";
import { SavedLoops } from "./SavedLoops";
import {
  acquireSharedAudioContext,
  releaseSharedAudioContext,
  getSharedAudioContext,
  getMasterGainNode,
  ensureAudioContextResumed,
} from "../../lib/audioGraph";

/** Schedule a single metronome click at ``time`` (ctx clock) routed through the
 *  unified master gain bus -> master analyser -> destination. */
function scheduleClick(ctx: AudioContext, time: number, accent: boolean): void {
  const osc = ctx.createOscillator();
  const gain = ctx.createGain();
  osc.frequency.value = accent ? 1600 : 1000;
  gain.gain.setValueAtTime(0.0001, time);
  gain.gain.exponentialRampToValueAtTime(accent ? 0.5 : 0.3, time + 0.001);
  gain.gain.exponentialRampToValueAtTime(0.0001, time + 0.05);
  const dest = getMasterGainNode() ?? ctx.destination;
  osc.connect(gain).connect(dest);
  osc.start(time);
  osc.stop(time + 0.06);
}

export const BottomBar: React.FC = () => {
  const isPlaying = usePlayerStore((s) => s.isPlaying);
  const setIsPlaying = usePlayerStore((s) => s.setIsPlaying);
  const wavesurferRevision = usePlayerStore((s) => s.wavesurferRevision);
  const analysis = useAnalysisStore((s) => s.analysis);
  const {
    practiceMode, togglePracticeMode,
    loopStart, loopEnd, setLoopStart, setLoopEnd, clearLoop,
    playbackRate, setPlaybackRate,
    pitchLock, togglePitchLock,
    transpose, setTranspose, bumpTranspose,
    metronomeOn, toggleMetronome, tapTempoBPM, recordTap,
  } = usePracticeStore();

  const [mobileDrawerOpen, setMobileDrawerOpen] = useState(false);

  // Reference-count the shared AudioContext while BottomBar is mounted
  useEffect(() => {
    const ctx = acquireSharedAudioContext();
    return () => {
      if (ctx) {
        void releaseSharedAudioContext();
      }
    };
  }, []);

  // Accurate A/B loop enforcement on WaveSurfer's audioprocess
  useEffect(() => {
    const ws = getWaveSurfer();
    if (!ws || !practiceMode || loopStart === null || loopEnd === null || loopEnd <= loopStart) {
      return;
    }
    const onProcess = () => {
      const t = ws.getCurrentTime();
      if (t >= loopEnd) {
        const duration = ws.getDuration();
        if (duration > 0) ws.seekTo(loopStart / duration);
        const rate = useSpeedTrainerStore.getState().registerLoopWrap();
        if (rate !== null) {
          if (!usePracticeStore.getState().pitchLock) usePracticeStore.getState().setPitchLock(true);
          setPlaybackRate(rate);
          ws.setPlaybackRate(rate, true);
        }
      }
    };
    const unsub = ws.on("audioprocess", onProcess);
    return () => {
      try {
        (unsub as unknown as () => void)?.();
      } catch {
        /* older builds: no-op */
      }
    };
  }, [wavesurferRevision, practiceMode, loopStart, loopEnd, setPlaybackRate]);

  // Accrue practice time: +5s every 5s while playing in practice mode.
  useEffect(() => {
    if (!isPlaying || !practiceMode) return;
    const jobId = useAnalysisStore.getState().jobId;
    if (!jobId) return;
    const today = new Date().toISOString().slice(0, 10);
    const t = window.setInterval(() => {
      usePracticeLogStore.getState().addTime(jobId, 5, today);
    }, 5000);
    return () => window.clearInterval(t);
  }, [isPlaying, practiceMode]);

  useEffect(() => {
    if (!metronomeOn) return;
    const ctx = getSharedAudioContext();
    if (!ctx) return;
    void ensureAudioContextResumed();

    const bpm = tapTempoBPM ?? Math.round(analysis?.tempo ?? 120);
    const secondsPerBeat = 60 / bpm / playbackRate;
    const beatsPerBar = parseInt((analysis?.time_signature || "4/4").split("/")[0], 10) || 4;
    const lookahead = 0.1;

    let nextNoteTime = ctx.currentTime + 0.08;
    let beatInBar = 0;

    const timer = window.setInterval(() => {
      while (nextNoteTime < ctx.currentTime + lookahead) {
        scheduleClick(ctx, nextNoteTime, beatInBar === 0);
        nextNoteTime += secondsPerBeat;
        beatInBar = (beatInBar + 1) % beatsPerBar;
      }
    }, 25);
    return () => window.clearInterval(timer);
  }, [metronomeOn, tapTempoBPM, analysis?.tempo, analysis?.time_signature, playbackRate]);

  // Count-in: schedule one bar of clicks on the unified shared AudioContext
  const countInAndPlay = useCallback(() => {
    const ctx = getSharedAudioContext();
    if (!ctx || !analysis) {
      setIsPlaying(true);
      return;
    }
    void ensureAudioContextResumed();
    const bpm = tapTempoBPM ?? Math.round(analysis.tempo ?? 120);
    const secondsPerBeat = 60 / bpm / playbackRate;
    const beatsPerBar = parseInt((analysis.time_signature || "4/4").split("/")[0], 10) || 4;
    let t = ctx.currentTime + 0.06;
    for (let i = 0; i < beatsPerBar; i++) {
      scheduleClick(ctx, t, i === 0);
      t += secondsPerBeat;
    }
    window.setTimeout(() => setIsPlaying(true), Math.round(beatsPerBar * secondsPerBeat * 1000));
  }, [analysis, tapTempoBPM, playbackRate, setIsPlaying]);

  const handleTogglePlay = useCallback(() => {
    if (isPlaying && practiceMode && useSpeedTrainerStore.getState().enabled) {
      triggerAdaptiveSafetyCatch();
    }
    setIsPlaying(!isPlaying);
  }, [isPlaying, practiceMode, setIsPlaying]);

  const handleSpeed = () => {
    const speeds = [0.5, 0.75, 1.0, 1.25, 1.5];
    const idx = speeds.indexOf(playbackRate);
    const next = speeds[(idx + 1) % speeds.length];
    setPlaybackRate(next);
    const ws = getWaveSurfer();
    if (ws) {
      ws.setPlaybackRate(next, pitchLock);
    }
  };

  const handleSkipBack = () => {
    const ws = getWaveSurfer();
    if (ws) {
      const t = Math.max(0, ws.getCurrentTime() - 5);
      const dur = ws.getDuration();
      if (dur > 0) ws.seekTo(t / dur);
    }
  };

  const handleSkipForward = () => {
    const ws = getWaveSurfer();
    if (ws) {
      const dur = ws.getDuration();
      const t = Math.min(dur, ws.getCurrentTime() + 5);
      if (dur > 0) ws.seekTo(t / dur);
    }
  };

  const setMarkerA = () => setLoopStart(getWaveSurfer()?.getCurrentTime() ?? null);
  const setMarkerB = () => setLoopEnd(getWaveSurfer()?.getCurrentTime() ?? null);

  const jumpToNextSection = () => {
    const ws = getWaveSurfer();
    if (!ws || !analysis?.sections?.length) return;
    const dur = ws.getDuration();
    if (dur <= 0) return;
    const t = ws.getCurrentTime();
    const next = analysis.sections.find((s) => s.start > t + 0.25) ?? analysis.sections[0];
    ws.seekTo(Math.min(0.999, Math.max(0, next.start / dur)));
  };

  // Keyboard shortcuts
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target?.isContentEditable) return;
      if (e.key === " ") {
        e.preventDefault();
        handleTogglePlay();
        return;
      }
      if (e.key === "ArrowLeft") { handleSkipBack(); return; }
      if (e.key === "ArrowRight") { handleSkipForward(); return; }
      if (e.key.toLowerCase() === "c") { e.preventDefault(); countInAndPlay(); return; }
      if (e.key.toLowerCase() === "m") { toggleMetronome(); return; }
      if (e.key.toLowerCase() === "l") { togglePracticeMode(); return; }
      if (e.key.toLowerCase() === "s") { jumpToNextSection(); return; }
      if (practiceMode && e.key === "[") { setMarkerA(); return; }
      if (practiceMode && e.key === "]") { setMarkerB(); return; }
      if (e.key === "+" || e.key === "=") { bumpTranspose(1); return; }
      if (e.key === "-" || e.key === "_") { bumpTranspose(-1); return; }
      if (e.key === ",") {
        const next = Math.max(0.5, Number((playbackRate - 0.05).toFixed(2)));
        setPlaybackRate(next);
        const ws = getWaveSurfer();
        if (ws) ws.setPlaybackRate(next, pitchLock);
        return;
      }
      if (e.key === ".") {
        const next = Math.min(1.5, Number((playbackRate + 0.05).toFixed(2)));
        setPlaybackRate(next);
        const ws = getWaveSurfer();
        if (ws) ws.setPlaybackRate(next, pitchLock);
        return;
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isPlaying, practiceMode, playbackRate, pitchLock, transpose, countInAndPlay, handleTogglePlay]);

  if (!analysis) return null;

  return (
    <footer className="fixed bottom-0 left-0 right-0 z-50 h-16 bg-surface-container-lowest border-t border-white/10 backdrop-blur-xl flex items-center justify-between gap-1 px-2 sm:px-4 lg:px-16">
      {/* Left Controls */}
      <div className="flex items-center gap-1.5 sm:gap-3 lg:gap-6">
        <button
          type="button"
          className="flex items-center gap-2 hover:text-primary transition-colors"
          onClick={handleSpeed}
          title="Cycle playback speed (enable Pitch lock to keep pitch)"
        >
          <Gauge className="w-4 h-4 text-on-surface-variant" aria-hidden="true" />
          <span className="text-sm font-semibold text-on-surface tabular-nums">{playbackRate}x</span>
        </button>

        {/* Pitch-lock toggle */}
        <button
          type="button"
          className={`flex items-center gap-1 px-2 py-1 rounded text-xs font-medium transition-colors ${
            pitchLock
              ? "bg-secondary-container/20 text-on-secondary-container border border-secondary-container/40"
              : "text-on-surface-variant hover:text-primary"
          }`}
          onClick={togglePitchLock}
          title={pitchLock ? "Pitch lock ON — rate change preserves pitch" : "Pitch lock OFF — rate change shifts pitch"}
        >
          {pitchLock ? (
            <Lock className="w-3.5 h-3.5" aria-hidden="true" />
          ) : (
            <Unlock className="w-3.5 h-3.5" aria-hidden="true" />
          )}
          <span className="hidden sm:inline">PITCH</span>
        </button>

        {/* Transpose ± stepper */}
        <div className="flex items-center gap-0.5 px-1 py-0.5 rounded-md glass-panel">
          <button
            type="button"
            className="px-1.5 py-0.5 text-on-surface-variant hover:text-primary text-sm font-semibold"
            onClick={() => bumpTranspose(-1)}
            disabled={transpose <= -5}
            title="Transpose down 1 semitone"
          >
            −
          </button>
          <button
            type="button"
            className="text-xs font-semibold text-on-surface tabular-nums px-1 hover:text-primary"
            onClick={() => setTranspose(0)}
            title="Reset transpose to 0"
          >
            {transpose >= 0 ? `+${transpose}` : transpose} st
          </button>
          <button
            type="button"
            className="px-1.5 py-0.5 text-on-surface-variant hover:text-primary text-sm font-semibold"
            onClick={() => bumpTranspose(1)}
            disabled={transpose >= 5}
            title="Transpose up 1 semitone"
          >
            +
          </button>
        </div>

        {/* Practice-mode loop markers (sm+) */}
        {practiceMode && (
          <div className="hidden sm:flex items-center gap-1.5 px-2 py-1 rounded-md bg-primary-container/10 border border-primary-container/30">
            <button
              type="button"
              onClick={setMarkerA}
              className="text-xs font-semibold text-primary hover:text-on-surface"
              title="Set loop start at current time"
            >
              {loopStart !== null ? `A ${loopStart.toFixed(1)}s` : "Set A"}
            </button>
            <span className="text-xs text-on-surface-variant">→</span>
            <button
              type="button"
              onClick={setMarkerB}
              className="text-xs font-semibold text-primary hover:text-on-surface"
              title="Set loop end at current time"
            >
              {loopEnd !== null ? `B ${loopEnd.toFixed(1)}s` : "Set B"}
            </button>
            {(loopStart !== null || loopEnd !== null) && (
              <button
                type="button"
                onClick={clearLoop}
                className="text-xs text-on-surface-variant hover:text-error ml-1"
                title="Clear loop region"
              >
                ✕
              </button>
            )}
          </div>
        )}

        {/* Desktop Practice Tray (lg+) */}
        {practiceMode && (
          <div className="hidden lg:flex flex-col gap-2 absolute bottom-16 left-2 w-64">
            <SpeedTrainer />
            <SavedLoops />
          </div>
        )}
      </div>

      {/* Center Controls */}
      <div className="flex items-center gap-4">
        <button
          type="button"
          className="hover:text-primary transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary rounded-full"
          onClick={handleSkipBack}
          aria-label="Skip back 5 seconds"
        >
          <SkipBack className="w-5 h-5 text-on-surface-variant" aria-hidden="true" />
        </button>

        <button
          type="button"
          aria-label={isPlaying ? "Pause" : "Play"}
          className="w-12 h-12 rounded-full bg-gradient-to-br from-primary-container to-tertiary-container flex items-center justify-center shadow-[0_2px_12px_rgba(255,181,71,0.3)] hover:scale-105 active:scale-95 transition-transform focus:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2 focus-visible:ring-offset-surface-container-lowest"
          onClick={handleTogglePlay}
        >
          {isPlaying ? (
            <Pause className="w-5 h-5 text-on-primary-container fill-current" aria-hidden="true" />
          ) : (
            <Play className="w-5 h-5 text-on-primary-container fill-current ml-0.5" aria-hidden="true" />
          )}
        </button>

        <button
          type="button"
          className="hover:text-primary transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary rounded-full"
          onClick={handleSkipForward}
          aria-label="Skip forward 5 seconds"
        >
          <SkipForward className="w-5 h-5 text-on-surface-variant" aria-hidden="true" />
        </button>
      </div>

      {/* Right Controls */}
      <div className="flex items-center gap-1.5 sm:gap-3 lg:gap-4">
        <button
          type="button"
          className={`flex items-center gap-1.5 px-2 sm:px-3 py-2 rounded-full border transition-all text-xs sm:text-sm font-medium ${
            metronomeOn
              ? "border-secondary-container bg-secondary-container/10 text-on-secondary-container"
              : "border-white/10 text-on-surface-variant hover:text-primary"
          }`}
          onClick={toggleMetronome}
          title={metronomeOn ? "Stop metronome (M)" : "Start metronome (M)"}
          aria-pressed={metronomeOn}
        >
          <Timer className="w-4 h-4" aria-hidden="true" />
          <span className="tabular-nums">{tapTempoBPM ?? Math.round(analysis.tempo)}</span>
          <span className="hidden sm:inline"> BPM</span>
        </button>
        <button
          type="button"
          className="hidden sm:block px-2 py-2 rounded-full glass-panel text-xs hover:border-primary/30"
          onClick={recordTap}
          title="Tap tempo — tap 2+ times to detect BPM"
        >
          Tap
        </button>
        <button
          type="button"
          className="flex items-center gap-1.5 px-2 sm:px-3 py-2 rounded-full glass-panel text-xs text-on-surface-variant hover:text-primary hover:border-primary/30"
          onClick={countInAndPlay}
          title="Count in one bar, then play (shortcut: C)"
          aria-label="Count in one bar then play"
        >
          <AlarmClock className="w-4 h-4" aria-hidden="true" />
          <span className="hidden sm:inline">Count-in</span>
        </button>

        {/* Mobile/Tablet Practice Drawer Trigger (<lg) */}
        <button
          type="button"
          onClick={() => setMobileDrawerOpen((v) => !v)}
          aria-label="Practice drawer"
          aria-expanded={mobileDrawerOpen}
          title="Open mobile practice controls"
          className={`lg:hidden flex items-center gap-1 px-2 py-2 rounded-full border text-xs transition-all ${
            mobileDrawerOpen
              ? "border-primary bg-primary/15 text-primary"
              : "border-white/10 text-on-surface-variant hover:text-primary"
          }`}
        >
          <SlidersHorizontal className="w-4 h-4" aria-hidden="true" />
        </button>

        <button
          type="button"
          className={`flex items-center gap-2 px-2.5 sm:px-4 py-2 rounded-full border transition-all text-xs sm:text-sm font-medium ${
            practiceMode
              ? "border-primary-container bg-primary-container/10 text-primary"
              : "border-white/10 text-on-surface-variant hover:text-primary"
          }`}
          onClick={togglePracticeMode}
          title="Toggle practice mode (L)"
          aria-pressed={practiceMode}
        >
          <Repeat className="w-4 h-4" aria-hidden="true" />
          <span className="hidden md:inline">Practice Mode</span>
        </button>
      </div>

      {/* Responsive Mobile Practice Drawer/Sheet (conditionally mounted ONLY when opened so desktop never duplicates Speed Trainer DOM) */}
      {mobileDrawerOpen && (
        <div
          role="region"
          aria-label="Mobile Practice Controls"
          className="lg:hidden fixed bottom-16 left-2 right-2 z-50 glass-panel rounded-xl border border-white/15 bg-surface-container/95 p-3 shadow-2xl max-h-[65vh] overflow-y-auto flex flex-col gap-3"
        >
          <div className="flex items-center justify-between border-b border-white/10 pb-2">
            <span className="text-xs font-semibold uppercase tracking-wider text-primary">
              Practice Controls
            </span>
            <button
              type="button"
              onClick={() => setMobileDrawerOpen(false)}
              aria-label="Close practice drawer"
              className="text-on-surface-variant hover:text-on-surface p-1 rounded"
            >
              <X className="w-4 h-4" aria-hidden="true" />
            </button>
          </div>

          {/* A/B Markers & Tap Tempo for <sm phones */}
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-primary-container/10 border border-primary-container/30">
              <button
                type="button"
                onClick={setMarkerA}
                className="font-semibold text-primary hover:text-on-surface"
              >
                {loopStart !== null ? `A ${loopStart.toFixed(1)}s` : "Set A"}
              </button>
              <span className="text-on-surface-variant">→</span>
              <button
                type="button"
                onClick={setMarkerB}
                className="font-semibold text-primary hover:text-on-surface"
              >
                {loopEnd !== null ? `B ${loopEnd.toFixed(1)}s` : "Set B"}
              </button>
              {(loopStart !== null || loopEnd !== null) && (
                <button
                  type="button"
                  onClick={clearLoop}
                  className="text-on-surface-variant hover:text-error ml-1"
                  aria-label="Clear loop region"
                >
                  ✕
                </button>
              )}
            </div>

            <button
              type="button"
              onClick={recordTap}
              className="px-3 py-1.5 rounded-full glass-panel text-xs font-semibold text-on-surface hover:border-primary/40"
            >
              Tap Tempo ({tapTempoBPM ?? Math.round(analysis.tempo)} BPM)
            </button>
          </div>

          <SpeedTrainer />
          <SavedLoops />
        </div>
      )}
    </footer>
  );
};
