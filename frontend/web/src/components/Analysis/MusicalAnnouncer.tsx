"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { useAnalysisStore } from "../../store/useAnalysisStore";
import { usePlayerStore } from "../../store/usePlayerStore";
import { usePracticeStore } from "../../store/usePracticeStore";
import { useAppStore } from "../../store/useAppStore";
import { getMasterGainNode, getSharedAudioContext } from "../../lib/audioGraph";
import { transposeChord } from "../../lib/music";
import { formatTime } from "../../lib/format";

export function computeLevel2ThrottleBars(tempo: number): number {
  if (!Number.isFinite(tempo) || tempo <= 0) return 1;
  if (tempo <= 90) return 1;
  if (tempo <= 140) return 2;
  return 4;
}

export function computeDuckHoldSeconds(text: string): number {
  const words = text.trim().split(/\s+/).filter(Boolean);
  // Estimate ~1.8 syllables per musical word/token, clamp [0.5s, 1.8s] at 4 syl/s
  const syllables = Math.max(1, Math.round(words.length * 1.8));
  return Math.min(1.8, Math.max(0.5, syllables / 4.0));
}

export function triggerWebAudioDuck(text: string): number {
  const tHold = computeDuckHoldSeconds(text);
  const gainNode = getMasterGainNode();
  const audioCtx = getSharedAudioContext() ?? gainNode?.context;
  if (gainNode && audioCtx) {
    const now = audioCtx.currentTime;
    try {
      gainNode.gain.cancelScheduledValues(now);
      gainNode.gain.setTargetAtTime(0.251, now, 0.05); // -12 dB
      gainNode.gain.setTargetAtTime(1.0, now + tHold, 0.15); // restore to 0 dB
    } catch {
      /* ignore mocked AudioParam edge cases */
    }
  }
  return tHold;
}

export const MusicalAnnouncer: React.FC = () => {
  const analysis = useAnalysisStore((s) => s.analysis);
  const currentTime = usePlayerStore((s) => s.currentTime);
  const isPlaying = usePlayerStore((s) => s.isPlaying);
  const transpose = usePracticeStore((s) => s.transpose);
  const announcerLevel = useAppStore((s) => s.announcerLevel);

  const [politeMessage, setPoliteMessage] = useState("");
  const [assertiveMessage, setAssertiveMessage] = useState("");

  const lastSectionRef = useRef<string | null>(null);
  const lastBarRef = useRef<number>(-1);

  const buildSnapshotText = useCallback((): string => {
    const latestAnalysis = useAnalysisStore.getState().analysis;
    const latestTime = usePlayerStore.getState().currentTime;
    const latestTranspose = usePracticeStore.getState().transpose;

    if (!latestAnalysis || !latestAnalysis.chords || latestAnalysis.chords.length === 0) {
      return "No chord data available";
    }
    const tempo = Number(latestAnalysis.tempo) > 0 ? latestAnalysis.tempo : 0;
    const beatsPerBar = Math.max(
      1,
      parseInt((latestAnalysis.time_signature || "4/4").split("/")[0], 10) || 4
    );
    const beatSec = tempo > 0 ? 60 / tempo : 0;
    const barSec = beatSec > 0 ? beatSec * beatsPerBar : 0;
    const barNum = barSec > 0 ? Math.floor(latestTime / barSec) + 1 : 1;
    const beatInBar = beatSec > 0 ? (Math.floor(latestTime / beatSec) % beatsPerBar) + 1 : 1;

    const activeChord =
      latestAnalysis.chords.find((c) => latestTime >= c.start && latestTime < c.end) ??
      latestAnalysis.chords[0];
    const displayChord =
      latestTranspose !== 0
        ? transposeChord(activeChord.chord, latestTranspose)
        : activeChord.chord;

    const romanEntry = latestAnalysis.roman?.entries?.find(
      (e) => Math.abs(e.start - activeChord.start) < 0.15
    );
    const romanPart = romanEntry?.numeral ? `, Roman ${romanEntry.numeral}` : "";
    const section = latestAnalysis.sections?.find(
      (s) => latestTime >= s.start && latestTime < s.end
    );
    const sectionPart = section ? `${section.name}, ` : "";

    return `${sectionPart}Bar ${barNum}, Beat ${beatInBar}: ${displayChord}${romanPart}, ${formatTime(
      latestTime
    )}`;
  }, []);

  // Level 1 (Landmarks & Cadences) + Level 2 (Tempo-Throttled Downbeats, NO ducking)
  useEffect(() => {
    if (announcerLevel === 0 || !isPlaying || !analysis) return;

    const activeSection = analysis.sections?.find(
      (s) => currentTime >= s.start && currentTime < s.end
    );
    const activeChord = analysis.chords?.find(
      (c) => currentTime >= c.start && currentTime < c.end
    );
    const displayChord = activeChord
      ? transpose !== 0
        ? transposeChord(activeChord.chord, transpose)
        : activeChord.chord
      : null;

    if (announcerLevel === 1) {
      if (activeSection && activeSection.name !== lastSectionRef.current) {
        lastSectionRef.current = activeSection.name;
        const romanEntry = activeChord
          ? analysis.roman?.entries?.find((e) => Math.abs(e.start - activeChord.start) < 0.15)
          : undefined;
        const cadenceText = romanEntry?.cadence ? `, ${romanEntry.cadence} cadence` : "";
        const chordText = displayChord ? `, ${displayChord}` : "";
        const nextText = `${activeSection.name}${chordText}${cadenceText}`;
        queueMicrotask(() => setPoliteMessage(nextText));
      }
      return;
    }

    if (announcerLevel >= 2 && analysis.chords && analysis.chords.length > 0) {
      const tempo = Number(analysis.tempo) > 0 ? analysis.tempo : 120;
      const beatsPerBar = Math.max(1, parseInt((analysis.time_signature || "4/4").split("/")[0], 10) || 4);
      const barSec = (beatsPerBar * 60) / tempo;
      const currentBar = barSec > 0 ? Math.floor(currentTime / barSec) + 1 : 1;
      const intervalBars = computeLevel2ThrottleBars(tempo);

      if (
        currentBar !== lastBarRef.current &&
        (currentBar === 1 || (currentBar - 1) % intervalBars === 0)
      ) {
        lastBarRef.current = currentBar;
        const nextText = displayChord ? `Bar ${currentBar}: ${displayChord}` : `Bar ${currentBar}`;
        // Level 2 intentionally NEVER ducks master audio
        queueMicrotask(() => setPoliteMessage(nextText));
      }
    }
  }, [announcerLevel, isPlaying, analysis, currentTime, transpose]);

  // Level 3 On-Demand Inquiry Hotkey ('?' or 'I') with -12 dB WebAudio ducking
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target?.isContentEditable) {
        return;
      }
      if (e.key === "?" || e.key.toLowerCase() === "i") {
        e.preventDefault();
        const snapshot = buildSnapshotText();
        setAssertiveMessage(snapshot);
        triggerWebAudioDuck(snapshot);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [buildSnapshotText]);

  return (
    <>
      <div
        role="region"
        aria-label="Musical Announcer"
        aria-live="polite"
        className="sr-only"
      >
        {announcerLevel === 0 ? "" : politeMessage}
      </div>
      <div
        role="status"
        aria-live="assertive"
        className={
          assertiveMessage
            ? "fixed bottom-20 left-4 z-40 px-3 py-1.5 rounded-full glass-panel border border-primary/40 text-xs text-primary shadow-lg pointer-events-none max-w-sm truncate"
            : "sr-only"
        }
      >
        {assertiveMessage}
      </div>
    </>
  );
};

export default MusicalAnnouncer;
