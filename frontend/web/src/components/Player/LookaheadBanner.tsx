"use client";

import React, { useMemo } from "react";
import { ArrowRight } from "lucide-react";
import { useAnalysisStore } from "../../store/useAnalysisStore";
import { usePlayerStore } from "../../store/usePlayerStore";
import { usePracticeStore } from "../../store/usePracticeStore";
import { useAppStore } from "../../store/useAppStore";
import { ensureBorderContrast, getChordColor, getChordGlyph, transposeChord } from "../../lib/music";

export interface LookaheadState {
  currentChord: string | null;
  nextChord: string | null;
  nextRoman: string | null;
  tauRemain: number;
  tauLookahead: number;
  progress: number; // 0..1 within 3-beat lookahead window
  activeSegments: number; // 0..4 segments lit
  peripheralBleed: number; // 0..1 in final beat before change
}

export function computeLookaheadState(
  chords: { chord: string; start: number; end: number }[],
  currentTime: number,
  tempo: number,
  romanEntries?: { start: number; numeral: string }[]
): LookaheadState {
  const safeTempo = tempo > 0 ? tempo : 120;
  const beatSec = 60 / safeTempo;
  const tauLookahead = 3.0 * beatSec;

  if (!chords || chords.length === 0) {
    return {
      currentChord: null,
      nextChord: null,
      nextRoman: null,
      tauRemain: 0,
      tauLookahead,
      progress: 0,
      activeSegments: 0,
      peripheralBleed: 0,
    };
  }

  const activeIdx = chords.findIndex((c) => currentTime >= c.start && currentTime < c.end);
  const current = activeIdx >= 0 ? chords[activeIdx] : null;
  const next =
    activeIdx >= 0
      ? chords[activeIdx + 1] ?? null
      : chords.find((c) => c.start > currentTime) ?? null;

  if (!next) {
    return {
      currentChord: current?.chord ?? chords[chords.length - 1].chord,
      nextChord: null,
      nextRoman: null,
      tauRemain: 0,
      tauLookahead,
      progress: 0,
      activeSegments: 0,
      peripheralBleed: 0,
    };
  }

  const tauRemain = Math.max(0, next.start - currentTime);
  const inWindow = tauRemain <= tauLookahead;
  const progress = inWindow ? Math.max(0, Math.min(1, 1 - tauRemain / tauLookahead)) : 0;
  const activeSegments = inWindow ? Math.min(4, Math.max(1, Math.ceil(progress * 4))) : 0;
  const peripheralBleed =
    tauRemain <= beatSec ? Math.max(0, Math.min(1, 1 - tauRemain / Math.max(0.05, beatSec))) : 0;

  const matchedRoman = romanEntries?.find((e) => Math.abs(e.start - next.start) < 0.15)?.numeral ?? null;

  return {
    currentChord: current?.chord ?? null,
    nextChord: next.chord,
    nextRoman: matchedRoman,
    tauRemain,
    tauLookahead,
    progress,
    activeSegments,
    peripheralBleed,
  };
}

export const LookaheadBanner: React.FC = () => {
  const analysis = useAnalysisStore((s) => s.analysis);
  const currentTime = usePlayerStore((s) => s.currentTime);
  const transpose = usePracticeStore((s) => s.transpose);
  const paletteMode = useAppStore((s) => s.paletteMode);

  const state = useMemo(() => {
    if (!analysis?.chords || analysis.chords.length === 0) return null;
    return computeLookaheadState(
      analysis.chords,
      currentTime,
      analysis.tempo,
      analysis.roman?.entries
    );
  }, [analysis, currentTime]);

  if (!state) return null;

  const displayCurrent = state.currentChord
    ? transpose !== 0
      ? transposeChord(state.currentChord, transpose)
      : state.currentChord
    : "—";
  const displayNext = state.nextChord
    ? transpose !== 0
      ? transposeChord(state.nextChord, transpose)
      : state.nextChord
    : null;

  const nextColor = state.nextChord ? getChordColor(state.nextChord, paletteMode) : "#64748b";
  const borderColor = ensureBorderContrast(nextColor);
  const nextGlyph = state.nextChord ? getChordGlyph(state.nextChord) : "•";

  return (
    <div
      role="region"
      aria-label="Chord Lookahead"
      className="mt-3 glass-panel rounded-xl px-4 py-2.5 flex items-center justify-between gap-4 border transition-all duration-150"
      style={{
        borderColor: state.peripheralBleed > 0.1 ? borderColor : "rgba(255, 255, 255, 0.1)",
        boxShadow:
          state.peripheralBleed > 0.1
            ? `inset 0 0 ${Math.round(18 * state.peripheralBleed)}px ${borderColor}44, 0 0 ${Math.round(
                14 * state.peripheralBleed
              )}px ${borderColor}33`
            : undefined,
      }}
    >
      <div className="flex items-center gap-3 min-w-0">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-on-surface-variant shrink-0">
          Now
        </span>
        <span className="font-headline text-lg font-bold text-primary truncate">
          {displayCurrent}
        </span>

        <ArrowRight className="w-4 h-4 text-on-surface-variant shrink-0" aria-hidden="true" />

        <span className="text-[11px] font-semibold uppercase tracking-wider text-on-surface-variant shrink-0">
          Next
        </span>
        {displayNext ? (
          <div className="flex items-center gap-2 min-w-0">
            <span
              className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-md border text-sm font-headline font-bold text-on-surface bg-surface-elevated"
              style={{ borderColor }}
            >
              <span
                className="w-2 h-2 rounded-full shrink-0"
                style={{ backgroundColor: nextColor }}
                aria-hidden="true"
              />
              <span aria-hidden="true" className="text-[10px]">
                {nextGlyph}
              </span>
              <span>{displayNext}</span>
            </span>
            {state.nextRoman && (
              <span className="text-xs font-headline text-secondary">
                {state.nextRoman}
              </span>
            )}
          </div>
        ) : (
          <span className="text-xs text-on-surface-variant italic">End of progression</span>
        )}
      </div>

      {/* 4-segment tactile 3-beat countdown bar */}
      <div className="flex items-center gap-2 shrink-0">
        {displayNext && (
          <span className="text-[11px] font-mono tabular-nums text-on-surface-variant hidden sm:inline">
            {state.tauRemain.toFixed(1)}s
          </span>
        )}
        <div
          className="flex items-center gap-1"
          aria-label={
            state.activeSegments > 0
              ? `Countdown ${5 - state.activeSegments} beats`
              : "Waiting for lookahead window"
          }
        >
          {[1, 2, 3, 4].map((seg) => {
            const lit = seg <= state.activeSegments;
            return (
              <span
                key={seg}
                className={`w-4 h-2 rounded-sm transition-all duration-100 ${
                  lit ? "bg-primary-container shadow-[0_0_8px_rgba(255,181,71,0.5)]" : "bg-white/10"
                }`}
              />
            );
          })}
        </div>
      </div>
    </div>
  );
};

export default LookaheadBanner;
