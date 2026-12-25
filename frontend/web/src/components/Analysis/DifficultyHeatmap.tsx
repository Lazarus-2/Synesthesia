"use client";

import React, { useMemo } from "react";
import { Flame } from "lucide-react";
import { useAnalysisStore } from "../../store/useAnalysisStore";
import { usePracticeStore } from "../../store/usePracticeStore";
import { usePlayerStore } from "../../store/usePlayerStore";
import { NOTES, FLAT_TO_SHARP, parseChordSymbol } from "../../lib/music";
import type { ChordEvent } from "../../types";

export type DifficultyTier = "emerald" | "amber" | "ruby";

export interface MeasureDifficulty {
  measure: number;
  start: number;
  end: number;
  score: number;
  tier: DifficultyTier;
  chords: string[];
}

const MAJOR_SCALE_OFFSETS = new Set([0, 2, 4, 5, 7, 9, 11]);
const MINOR_SCALE_OFFSETS = new Set([0, 2, 3, 5, 7, 8, 10]);

function keyScalePitchClasses(keyStr: string | undefined): Set<string> {
  if (!keyStr) return new Set(["C", "D", "E", "F", "G", "A", "B"]);
  const m = keyStr.trim().match(/^([A-G][b#]?)\s*(minor|min|m|major|maj)?/i);
  if (!m) return new Set(["C", "D", "E", "F", "G", "A", "B"]);
  const rawRoot = m[1];
  const root = FLAT_TO_SHARP[rawRoot] ?? rawRoot;
  const rootIdx = NOTES.indexOf(root.toUpperCase());
  if (rootIdx === -1) return new Set(["C", "D", "E", "F", "G", "A", "B"]);
  const isMinor = Boolean(m[2] && m[2].toLowerCase().startsWith("m") && !m[2].toLowerCase().startsWith("maj"));
  const offsets = isMinor ? MINOR_SCALE_OFFSETS : MAJOR_SCALE_OFFSETS;
  const pcs = new Set<string>();
  for (const off of offsets) {
    pcs.add(NOTES[(rootIdx + off) % 12]);
  }
  return pcs;
}

export function computeMeasureDifficulties(
  chords: ChordEvent[],
  duration: number,
  tempo: number,
  timeSignature?: string,
  keyStr?: string
): MeasureDifficulty[] {
  if (!chords || chords.length === 0) return [];
  const beatsPerBar = Math.max(1, parseInt((timeSignature || "4/4").split("/")[0], 10) || 4);
  const safeTempo = tempo > 0 ? tempo : 120;
  const barSec = (beatsPerBar * 60) / safeTempo;
  const totalDur = Math.max(duration || 0, chords[chords.length - 1]?.end || barSec);
  const measureCount = Math.max(1, Math.min(256, Math.ceil(totalDur / barSec)));
  const diatonic = keyScalePitchClasses(keyStr);

  const results: MeasureDifficulty[] = [];
  let prevRootIdx: number | null = null;

  for (let mIdx = 0; mIdx < measureCount; mIdx++) {
    const mStart = mIdx * barSec;
    const mEnd = Math.min(totalDur, (mIdx + 1) * barSec);
    const overlapping = chords.filter((c) => c.end > mStart + 0.02 && c.start < mEnd - 0.02);
    const active = overlapping.length > 0 ? overlapping : [chords[Math.min(chords.length - 1, mIdx)]];

    // 1. Harmonic change rate H_rate
    const hRate = Math.min(1, overlapping.length / 2.5);

    // 2. Non-diatonic chromaticity + extended/altered complexity C_chroma
    let nonDiatonicCount = 0;
    let alteredBonus = 0;
    let totalSpan = 0;
    let leapAccum = 0;
    let leapCount = 0;

    for (const c of active) {
      const parsed = parseChordSymbol(c.chord);
      for (const pc of parsed.pitchClasses) {
        if (!diatonic.has(pc)) nonDiatonicCount += 1;
      }
      if (parsed.quality === "dim" || parsed.quality === "dim7" || parsed.quality === "m7b5" || parsed.quality === "aug") {
        alteredBonus += 0.35;
      } else if (parsed.quality === "7" || parsed.quality === "maj7" || parsed.quality === "min7" || parsed.isSlash) {
        alteredBonus += 0.15;
      }
      totalSpan += parsed.pitchClasses.length >= 4 ? 0.65 : 0.3;

      const rootIdx = NOTES.indexOf(parsed.root);
      if (rootIdx !== -1 && prevRootIdx !== null) {
        const diff = Math.abs(rootIdx - prevRootIdx);
        const minDist = Math.min(diff, 12 - diff);
        leapAccum += minDist / 6;
        leapCount += 1;
      }
      if (rootIdx !== -1) prevRootIdx = rootIdx;
    }

    const cChroma = Math.min(1, nonDiatonicCount / 4 + alteredBonus / Math.max(1, active.length));
    const fSpan = Math.min(1, totalSpan / Math.max(1, active.length));
    const vDist = leapCount > 0 ? Math.min(1, leapAccum / leapCount) : 0.15;

    const rawScore = 100 * (0.3 * hRate + 0.35 * cChroma + 0.15 * fSpan + 0.2 * vDist);
    const score = Math.max(5, Math.min(100, Math.round(rawScore)));
    const tier: DifficultyTier = score >= 71 ? "ruby" : score >= 36 ? "amber" : "emerald";

    results.push({
      measure: mIdx + 1,
      start: mStart,
      end: mEnd,
      score,
      tier,
      chords: active.map((c) => c.chord),
    });
  }

  return results;
}

const TIER_CLASSES: Record<DifficultyTier, string> = {
  emerald: "bg-emerald-500/35 hover:bg-emerald-500/60 border-emerald-400/50 text-emerald-100",
  amber: "bg-amber-500/40 hover:bg-amber-500/65 border-amber-400/60 text-amber-100",
  ruby: "bg-rose-500/45 hover:bg-rose-500/75 border-rose-400/70 text-rose-100",
};

export const DifficultyHeatmap: React.FC = () => {
  const analysis = useAnalysisStore((s) => s.analysis);
  const duration = usePlayerStore((s) => s.duration);
  const loopStart = usePracticeStore((s) => s.loopStart);
  const loopEnd = usePracticeStore((s) => s.loopEnd);
  const setLoopRegion = usePracticeStore((s) => s.setLoopRegion);

  const measures = useMemo(() => {
    if (!analysis?.chords || analysis.chords.length === 0) return [];
    const totalDur = duration > 0 ? duration : analysis.duration;
    return computeMeasureDifficulties(
      analysis.chords,
      totalDur,
      analysis.tempo,
      analysis.time_signature,
      analysis.key
    );
  }, [analysis, duration]);

  if (measures.length === 0) return null;

  const totalDur = duration > 0 ? duration : analysis?.duration || measures[measures.length - 1].end;

  const handleMeasureClick = (idx: number) => {
    const m = measures[idx];
    const nextM = measures[idx + 1];
    const twoBarEnd = Math.min(totalDur, nextM ? nextM.end : m.end);
    setLoopRegion(m.start, Math.max(m.end, twoBarEnd), true);
  };

  return (
    <div
      role="region"
      aria-label="Difficulty Heatmap"
      className="mt-3 pt-3 border-t border-white/10"
    >
      <div className="flex items-center justify-between gap-2 mb-2 text-[11px] text-on-surface-variant">
        <span className="inline-flex items-center gap-1.5 font-semibold uppercase tracking-wider text-on-surface">
          <Flame className="w-3.5 h-3.5 text-primary-container" aria-hidden="true" />
          Harmonic Difficulty Heatmap
        </span>
        <span className="hidden sm:inline text-[10px] text-on-surface-variant">
          Click any measure for a 2-bar practice loop
        </span>
      </div>

      <div className="flex items-stretch gap-1 overflow-x-auto hide-scrollbar pb-1">
        {measures.map((m, idx) => {
          const isInLoop =
            loopStart !== null &&
            loopEnd !== null &&
            m.end > loopStart + 0.05 &&
            m.start < loopEnd - 0.05;

          return (
            <button
              key={m.measure}
              type="button"
              data-heatmap-measure={m.measure}
              data-tier={m.tier}
              onClick={() => handleMeasureClick(idx)}
              aria-label={`Measure ${m.measure} difficulty ${m.score} (${m.tier}) — loop 2 bars`}
              title={`Measure ${m.measure} · ${m.chords.join(" → ")} · Difficulty ${m.score}/100 (${m.tier})`}
              className={`min-w-[28px] flex-1 h-6 rounded border text-[10px] font-mono font-bold transition-all flex items-center justify-center focus:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
                TIER_CLASSES[m.tier]
              } ${isInLoop ? "ring-2 ring-primary scale-y-110" : ""}`}
            >
              {m.measure}
            </button>
          );
        })}
      </div>
    </div>
  );
};

export default DifficultyHeatmap;
