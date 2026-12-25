/**
 * Unified AudioContext & Phase-Locked Graph Manager
 *
 * Ensures master playback, all 4 stems (vocals, drums, bass, other), and
 * metronome/count-in clicks share a single reference-counted hardware clock
 * and AudioContext to eliminate phase drift and hardware channel leaks.
 */

import { isModeASupported, createModeARingBuffer, createModeBTransport, RingBufferState } from "./ringBuffer";

let sharedAudioContext: AudioContext | null = null;
let masterGainNode: GainNode | null = null;
let masterAnalyserNode: AnalyserNode | null = null;
let contextRefCount = 0;

// Lightweight jam slew coordination channel ([-0.5%, +0.5%] clamp)
let currentJamSlewRate = 1.0;
const jamSlewListeners = new Set<(rate: number) => void>();

declare global {
  interface Window {
    __synesthesiaMasterGain?: GainNode | null;
    __synesthesiaAudioContext?: AudioContext | null;
  }
}

function ensureGraphNodes(): AudioContext | null {
  if (typeof window === "undefined") return null;

  if (!sharedAudioContext || sharedAudioContext.state === "closed") {
    const AudioContextClass =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (AudioContextClass) {
      sharedAudioContext = new AudioContextClass();
    }
  }

  if (sharedAudioContext && (!masterGainNode || masterGainNode.context !== sharedAudioContext)) {
    masterGainNode = sharedAudioContext.createGain();
    masterGainNode.gain.value = 1.0;

    masterAnalyserNode = sharedAudioContext.createAnalyser();
    masterAnalyserNode.fftSize = 2048;
    masterAnalyserNode.smoothingTimeConstant = 0.8;

    masterGainNode.connect(masterAnalyserNode);
    masterAnalyserNode.connect(sharedAudioContext.destination);

    window.__synesthesiaMasterGain = masterGainNode;
    window.__synesthesiaAudioContext = sharedAudioContext;
  }

  return sharedAudioContext;
}

/**
 * Acquire a reference-counted handle to the single shared AudioContext.
 * Always pair with `releaseSharedAudioContext()` on unmount/teardown.
 */
export function acquireSharedAudioContext(): AudioContext | null {
  const ctx = ensureGraphNodes();
  if (ctx) {
    contextRefCount += 1;
  }
  return ctx;
}

/**
 * Decrement the shared AudioContext reference count. When it reaches 0,
 * disconnects master bus nodes and closes the underlying AudioContext cleanly.
 */
export async function releaseSharedAudioContext(): Promise<void> {
  if (contextRefCount > 0) {
    contextRefCount -= 1;
  }
  if (contextRefCount > 0) {
    return;
  }

  const ctx = sharedAudioContext;
  const gain = masterGainNode;
  const analyser = masterAnalyserNode;

  sharedAudioContext = null;
  masterGainNode = null;
  masterAnalyserNode = null;

  if (typeof window !== "undefined") {
    window.__synesthesiaMasterGain = null;
    window.__synesthesiaAudioContext = null;
  }

  try {
    gain?.disconnect();
  } catch {
    /* ignore */
  }
  try {
    analyser?.disconnect();
  } catch {
    /* ignore */
  }
  if (ctx && ctx.state !== "closed") {
    try {
      await ctx.close();
    } catch {
      /* ignore */
    }
  }
}

export function getAudioContextRefCount(): number {
  return contextRefCount;
}

export function getSharedAudioContext(): AudioContext | null {
  return ensureGraphNodes();
}

export function getMasterGainNode(): GainNode | null {
  ensureGraphNodes();
  return masterGainNode;
}

export function getMasterAnalyserNode(): AnalyserNode | null {
  ensureGraphNodes();
  return masterAnalyserNode;
}

/** Ensure AudioContext is resumed after user gesture or play state */
export async function ensureAudioContextResumed(): Promise<void> {
  const ctx = ensureGraphNodes();
  if (ctx && ctx.state === "suspended") {
    try {
      await ctx.resume();
    } catch (err) {
      console.warn("Failed to resume shared AudioContext:", err);
    }
  }
}

/** Create Dual-Mode transport ring buffer state */
export function initDualModeTransport(): RingBufferState {
  if (isModeASupported()) {
    return createModeARingBuffer(8192);
  }
  return createModeBTransport(8192);
}

/** Set active Jam Room playback slew multiplier (clamped to [0.995, 1.005]). */
export function setJamSlewRate(rate: number): number {
  const safe = Number.isFinite(rate) ? Math.max(0.995, Math.min(1.005, rate)) : 1.0;
  currentJamSlewRate = safe;
  for (const listener of jamSlewListeners) {
    listener(safe);
  }
  return safe;
}

export function getJamSlewRate(): number {
  return currentJamSlewRate;
}

export function subscribeJamSlewRate(listener: (rate: number) => void): () => void {
  jamSlewListeners.add(listener);
  return () => {
    jamSlewListeners.delete(listener);
  };
}
