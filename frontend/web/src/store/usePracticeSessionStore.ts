"use client";

import { usePracticeStore } from "./usePracticeStore";
import { useSpeedTrainerStore } from "./useSpeedTrainerStore";
import { useSavedLoopsStore } from "./useSavedLoopsStore";
import { usePlayAlongStore } from "./usePlayAlongStore";
import { useRehearseStore } from "./useRehearseStore";
import { usePracticeLogStore } from "./usePracticeLogStore";
import { usePlayerStore, getWaveSurfer } from "./usePlayerStore";

/**
 * Unified Practice & Player Coordination Facade (REC-OPS-05).
 * Consolidates cross-slice practice workflows (micro-looping, safety-catch
 * deceleration sync, and full session teardown) without breaking existing
 * fine-grained Zustand slice exports.
 */
export function applyMicroLoopAndSeek(start: number, end: number): void {
  usePracticeStore.getState().setLoopRegion(start, end, true);
  useSpeedTrainerStore.getState().dismissSafetyCatch();
  usePlayerStore.getState().seekToSeconds(start);
}

export function triggerAdaptiveSafetyCatch(): number | null {
  const nextRate = useSpeedTrainerStore.getState().triggerSafetyCatch();
  if (nextRate !== null) {
    if (!usePracticeStore.getState().pitchLock) {
      usePracticeStore.getState().setPitchLock(true);
    }
    usePracticeStore.getState().setPlaybackRate(nextRate);
    const ws = getWaveSurfer();
    if (ws && typeof ws.setPlaybackRate === "function") {
      try {
        ws.setPlaybackRate(nextRate, true);
      } catch {
        /* ignore if media not ready */
      }
    }
  }
  return nextRate;
}

export function resetPracticeSession(): void {
  usePracticeStore.getState().clearLoop();
  usePracticeStore.getState().setPracticeMode(false);
  usePracticeStore.getState().setPlaybackRate(1.0);
  usePracticeStore.getState().setTranspose(0);
  if (useSpeedTrainerStore.getState().enabled) {
    useSpeedTrainerStore.getState().toggle();
  }
  useSpeedTrainerStore.getState().dismissSafetyCatch();
  usePlayAlongStore.getState().disengage();
  useRehearseStore.getState().stop();
}

export {
  usePracticeStore,
  useSpeedTrainerStore,
  useSavedLoopsStore,
  usePlayAlongStore,
  useRehearseStore,
  usePracticeLogStore,
};
