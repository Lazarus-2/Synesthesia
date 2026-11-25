/**
 * Unified AudioContext & Phase-Locked Graph Manager
 *
 * Ensures master playback and all 4 stems (vocals, drums, bass, other) share a
 * single hardware clock and sample-accurate AudioContext to completely eliminate
 * phase drift and double-buffering.
 */

import { isModeASupported, createModeARingBuffer, createModeBTransport, RingBufferState } from "./ringBuffer";

let sharedAudioContext: AudioContext | null = null;
let masterGainNode: GainNode | null = null;
let masterAnalyserNode: AnalyserNode | null = null;

export function getSharedAudioContext(): AudioContext | null {
  if (typeof window === "undefined") return null;

  if (!sharedAudioContext || sharedAudioContext.state === "closed") {
    const AudioContextClass =
      window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    if (AudioContextClass) {
      sharedAudioContext = new AudioContextClass();
    }
  }

  // Ensure master bus is created
  if (sharedAudioContext && (!masterGainNode || masterGainNode.context !== sharedAudioContext)) {
    masterGainNode = sharedAudioContext.createGain();
    masterGainNode.gain.value = 1.0;

    masterAnalyserNode = sharedAudioContext.createAnalyser();
    masterAnalyserNode.fftSize = 2048;
    masterAnalyserNode.smoothingTimeConstant = 0.8;

    masterGainNode.connect(masterAnalyserNode);
    masterAnalyserNode.connect(sharedAudioContext.destination);
  }

  return sharedAudioContext;
}

export function getMasterGainNode(): GainNode | null {
  getSharedAudioContext();
  return masterGainNode;
}

export function getMasterAnalyserNode(): AnalyserNode | null {
  getSharedAudioContext();
  return masterAnalyserNode;
}

/** Ensure AudioContext is resumed after user gesture or play state */
export async function ensureAudioContextResumed(): Promise<void> {
  const ctx = getSharedAudioContext();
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
