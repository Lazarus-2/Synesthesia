import { create } from 'zustand';
import { getWaveSurfer } from './usePlayerStore';

/**
 * Practice-mode state (Plan 3 A3 + B1 + B6 + M5 micro-looping).
 *
 * Holds the looping region, playback rate, pitch-lock, transpose, and metronome toggle.
 */
export interface PracticeState {
  practiceMode: boolean;
  togglePracticeMode: () => void;
  setPracticeMode: (on: boolean) => void;

  // Loop region, in seconds. ``null`` means "no loop set yet."
  loopStart: number | null;
  loopEnd: number | null;
  setLoopStart: (t: number | null) => void;
  setLoopEnd: (t: number | null) => void;
  setLoopRegion: (start: number, end: number, enablePractice?: boolean) => void;
  clearLoop: () => void;

  // Playback speed. When ``pitchLock`` is on, the rate change is routed
  // through SignalsmithStretch so pitch stays at original;
  // otherwise WaveSurfer's native ``setPlaybackRate`` is used.
  playbackRate: number;
  setPlaybackRate: (rate: number) => void;

  pitchLock: boolean;
  togglePitchLock: () => void;
  setPitchLock: (on: boolean) => void;

  // Transpose offset in semitones. Range [-5, +5].
  transpose: number;
  setTranspose: (semitones: number) => void;
  bumpTranspose: (delta: number) => void;

  // Metronome (Plan 3 B6).
  metronomeOn: boolean;
  toggleMetronome: () => void;
  tapTempoBPM: number | null;
  recordTap: () => void;
}

let tapTimestamps: number[] = [];

export const usePracticeStore = create<PracticeState>((set, get) => ({
  practiceMode: false,
  togglePracticeMode: () => set((s) => ({ practiceMode: !s.practiceMode })),
  setPracticeMode: (on) => set({ practiceMode: on }),

  loopStart: null,
  loopEnd: null,
  setLoopStart: (t) => set({ loopStart: t }),
  setLoopEnd: (t) => set({ loopEnd: t }),
  setLoopRegion: (start, end, enablePractice = true) => {
    if (!(end > start)) return;
    set({
      loopStart: start,
      loopEnd: end,
      practiceMode: enablePractice ? true : get().practiceMode,
    });
    const ws = getWaveSurfer();
    if (ws) {
      const dur = ws.getDuration?.() ?? 0;
      if (dur > 0 && typeof ws.seekTo === 'function') {
        ws.seekTo(Math.min(0.999, Math.max(0, start / dur)));
      }
    }
  },
  clearLoop: () => set({ loopStart: null, loopEnd: null }),

  playbackRate: 1.0,
  setPlaybackRate: (rate) => set({ playbackRate: rate }),

  pitchLock: false,
  togglePitchLock: () => set((s) => ({ pitchLock: !s.pitchLock })),
  setPitchLock: (on) => set({ pitchLock: on }),

  transpose: 0,
  setTranspose: (semitones) =>
    set({ transpose: Math.max(-5, Math.min(5, Math.trunc(semitones))) }),
  bumpTranspose: (delta) =>
    set((s) => ({
      transpose: Math.max(-5, Math.min(5, s.transpose + delta)),
    })),

  metronomeOn: false,
  toggleMetronome: () => set((s) => ({ metronomeOn: !s.metronomeOn })),
  tapTempoBPM: null,
  recordTap: () => {
    const now = performance.now();
    // Drop taps older than 3s (the user almost certainly started over).
    tapTimestamps = [...tapTimestamps, now].filter((t) => now - t <= 3000);
    if (tapTimestamps.length < 2) {
      set({ tapTempoBPM: null });
      return;
    }
    const intervals: number[] = [];
    for (let i = 1; i < tapTimestamps.length; i++) {
      intervals.push(tapTimestamps[i] - tapTimestamps[i - 1]);
    }
    const meanMs = intervals.reduce((a, b) => a + b, 0) / intervals.length;
    if (meanMs <= 0) return;
    const bpm = Math.round(60000 / meanMs);
    set({ tapTempoBPM: bpm });
    void get();
  },
}));
