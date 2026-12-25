import { create } from 'zustand';
import type WaveSurfer from 'wavesurfer.js';

/**
 * Non-reactive WaveSurfer instance manager (REC-OPS-05).
 * Keeping the mutable DOM/audio instance out of Zustand state prevents
 * devtools/serialization errors and spurious reactive snapshots while
 * `wavesurferRevision` notifies interested effects when the instance changes.
 */
export const waveSurferRef: { current: WaveSurfer | null } = { current: null };

export function getWaveSurfer(): WaveSurfer | null {
  if (waveSurferRef.current) return waveSurferRef.current;
  // Backward-compatible fallback for tests that inject `{ wavesurfer }` via setState
  const legacy = (usePlayerStore.getState() as unknown as { wavesurfer?: WaveSurfer | null }).wavesurfer;
  return legacy ?? null;
}

export function setWaveSurferInstance(ws: WaveSurfer | null): void {
  waveSurferRef.current = ws;
}

interface PlayerState {
  wavesurferRevision: number;
  setWavesurfer: (ws: WaveSurfer | null) => void;

  isPlaying: boolean;
  setIsPlaying: (playing: boolean) => void;

  currentTime: number;
  setCurrentTime: (time: number) => void;

  duration: number;
  setDuration: (duration: number) => void;

  volume: number; // 0 to 1
  setVolume: (volume: number) => void;

  // Track currently playing audio file URL / object
  audioFileUrl: string | null;
  setAudioFileUrl: (url: string | null) => void;

  seekToSeconds: (seconds: number) => void;
}

export const usePlayerStore = create<PlayerState>((set, get) => ({
  wavesurferRevision: 0,
  setWavesurfer: (ws) => {
    waveSurferRef.current = ws;
    set((s) => ({ wavesurferRevision: s.wavesurferRevision + 1 }));
  },

  isPlaying: false,
  setIsPlaying: (playing) => {
    const ws = getWaveSurfer();
    if (ws) {
      // ws.play() returns a Promise that REJECTS if pause() interrupts it
      // (common with rapid space-bar / play-button toggles). Swallow that
      // specific rejection so it doesn't surface as an uncaught error.
      if (playing) void Promise.resolve(ws.play()).catch(() => {});
      else ws.pause();
    }
    set({ isPlaying: playing });
  },

  currentTime: 0,
  setCurrentTime: (time) => set({ currentTime: time }),

  duration: 0,
  setDuration: (duration) => set({ duration }),

  volume: 1,
  setVolume: (volume) => {
    const ws = getWaveSurfer();
    if (ws) {
      ws.setVolume(volume);
    }
    set({ volume });
  },

  audioFileUrl: null,
  setAudioFileUrl: (url) => set({ audioFileUrl: url }),

  seekToSeconds: (seconds) => {
    const dur = get().duration;
    const clamped = dur > 0 ? Math.max(0, Math.min(dur, seconds)) : Math.max(0, seconds);
    set({ currentTime: clamped });
    const ws = getWaveSurfer();
    if (ws && dur > 0 && typeof ws.seekTo === 'function') {
      ws.seekTo(Math.min(0.999, Math.max(0, clamped / dur)));
    }
  },
}));
