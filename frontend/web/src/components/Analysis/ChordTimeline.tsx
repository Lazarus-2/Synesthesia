"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { useAnalysisStore } from "../../store/useAnalysisStore";
import { usePlayerStore, getWaveSurfer } from "../../store/usePlayerStore";
import { usePracticeStore } from "../../store/usePracticeStore";
import { useReharmStore } from "../../store/useReharmStore";
import { useAppStore } from "../../store/useAppStore";
import { transposeChord, getChordColor, getChordGlyph, ensureBorderContrast } from "../../lib/music";
import type { RomanEntry, RomanModulation } from "../../types";
import { formatTime } from "../../lib/format";
import { DifficultyHeatmap } from "./DifficultyHeatmap";

// ---------- small presentational sub-components ----------

const FunctionPill: React.FC<{ fn: string }> = ({ fn }) => {
  // Values match harmonic_function() in backend/theory/roman.py exactly.
  const colorMap: Record<string, string> = {
    tonic:             "bg-primary/20 text-primary",
    supertonic:        "bg-secondary/20 text-on-surface-variant",
    mediant:           "bg-tertiary/20 text-on-surface-variant",
    subdominant:       "bg-secondary-container/30 text-on-secondary-container",
    dominant:          "bg-error/20 text-error",
    submediant:        "bg-tertiary/20 text-on-surface-variant",
    leading_tone:      "bg-surface-container-highest/60 text-on-surface-variant",
    secondary_dominant:"bg-yellow-400/20 text-yellow-300",
    chromatic:         "bg-blue-400/20 text-blue-300",
  };
  const glyphMap: Record<string, string> = {
    tonic: "●",
    supertonic: "■",
    mediant: "◆",
    subdominant: "■",
    dominant: "▲",
    submediant: "◆",
    leading_tone: "▲",
    secondary_dominant: "★",
    chromatic: "✦",
  };
  const cls = colorMap[fn] ?? "bg-white/10 text-on-surface-variant";
  const glyph = glyphMap[fn] ?? "•";
  return (
    <span className={`inline-flex items-center gap-1 text-[9px] font-semibold uppercase tracking-wide px-1.5 py-0.5 rounded-full ${cls}`}>
      <span aria-hidden="true" className="text-[8px] opacity-80">{glyph}</span>
      <span>{fn.replace("_", " ")}</span>
    </span>
  );
};

const CadenceBadge: React.FC<{ type: string }> = ({ type }) => {
  const label: Record<string, string> = {
    PAC: "PAC",
    IAC: "IAC",
    half: "HC",
    deceptive: "DC",
    plagal: "PC",
  };
  return (
    <span
      className="inline-flex items-center px-1.5 py-0.5 rounded text-[9px] font-bold bg-secondary-container/40 text-on-secondary-container border border-secondary-container/60"
      title={`${type} cadence`}
    >
      {label[type] ?? type}
    </span>
  );
};

const ModulationChip: React.FC<{ mod: RomanModulation }> = ({ mod }) => (
  <div className="flex-shrink-0 flex flex-col items-center justify-center w-16 self-stretch gap-1">
    <span className="text-[8px] font-semibold text-tertiary uppercase tracking-widest">mod</span>
    <span className="text-[10px] font-bold text-on-surface border border-tertiary/40 bg-tertiary/10 px-1.5 py-0.5 rounded">
      {mod.to_key}
    </span>
  </div>
);

// ---------- main component ----------

export const ChordTimeline: React.FC = () => {
  const { analysis } = useAnalysisStore();
  const currentTime = usePlayerStore((s) => s.currentTime);
  const transpose = usePracticeStore((s) => s.transpose);
  const paletteMode = useAppStore((s) => s.paletteMode);
  const openReharm = useReharmStore((s) => s.openFor);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const activeRef = useRef<HTMLButtonElement | null>(null);
  const cardRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const activeIdx = (analysis?.chords ?? []).findIndex(
    (c) => currentTime >= c.start && currentTime < c.end
  );

  // Roving tabindex state conforming to W3C APG Toolbar pattern:
  // Exactly one chord card has tabIndex=0, while all other chord cards have tabIndex=-1.
  const [rovingIdx, setRovingIdx] = useState<number>(0);
  const [prevActiveIdx, setPrevActiveIdx] = useState<number>(activeIdx);
  if (activeIdx !== prevActiveIdx) {
    setPrevActiveIdx(activeIdx);
    if (activeIdx >= 0) {
      setRovingIdx(activeIdx);
    }
  }

  useEffect(() => {
    const c = containerRef.current;
    const a = activeRef.current;
    if (!c || !a) return;
    const target = a.offsetLeft - c.clientWidth / 2 + a.clientWidth / 2;
    if (typeof c.scrollTo === "function") {
      c.scrollTo({ left: Math.max(0, target), behavior: "smooth" });
    } else {
      c.scrollLeft = Math.max(0, target);
    }
  }, [activeIdx]);

  const { entryByChordIdx, modulationBeforeIdx } = useMemo(() => {
    const chords = analysis?.chords ?? [];
    const entries: RomanEntry[] = analysis?.roman?.entries ?? [];
    const modulations: RomanModulation[] = analysis?.roman?.modulations ?? [];
    const ebci = new Map<number, RomanEntry>();
    for (const entry of entries) {
      const idx = chords.findIndex((c) => Math.abs(c.start - entry.start) < 0.15);
      if (idx !== -1) ebci.set(idx, entry);
    }
    const mbi = new Map<number, RomanModulation>();
    for (const mod of modulations) {
      const entry = entries[mod.at_index];
      if (!entry) continue;
      const chordIdx = chords.findIndex((c) => Math.abs(c.start - entry.start) < 0.15);
      if (chordIdx !== -1) mbi.set(chordIdx, mod);
    }
    return { entryByChordIdx: ebci, modulationBeforeIdx: mbi };
  }, [analysis]);

  if (!analysis?.chords || analysis.chords.length === 0) {
    return (
      <section className="glass-panel rounded-xl p-4">
        <div className="flex items-center justify-center h-24 text-on-surface-variant text-sm">
          No chord data available
        </div>
      </section>
    );
  }

  const handleChordClick = (startTime: number, idx: number, e: React.MouseEvent | React.KeyboardEvent) => {
    if (e.shiftKey && analysis?.chords) {
      openReharm(idx, analysis.chords[idx]);
      return;
    }
    const ws = getWaveSurfer();
    const dur = ws?.getDuration?.() ?? usePlayerStore.getState().duration;
    usePlayerStore.getState().setCurrentTime(startTime);
    if (ws && dur > 0) {
      ws.seekTo(Math.min(0.999, Math.max(0, startTime / dur)));
    }
  };

  return (
    <section className="glass-panel rounded-xl p-4">
      <div ref={containerRef} className="flex items-end gap-4 overflow-x-auto hide-scrollbar pb-2 scroll-smooth">
        {analysis.chords.map((chord, i) => {
          const isActive = i === activeIdx;
          const isPast = i < activeIdx;
          const isFuture = i > activeIdx;
          const entry = entryByChordIdx.get(i);
          const cadenceType = entry?.cadence ?? null;
          const modBefore = modulationBeforeIdx.get(i);

          const isRovingActive = i === rovingIdx;
          const displayChord = transpose !== 0 ? transposeChord(chord.chord, transpose) : chord.chord;
          const chordColor = getChordColor(displayChord, paletteMode);
          const accessibleBorderColor = ensureBorderContrast(chordColor);
          const fallbackGlyph = getChordGlyph(displayChord);

          const ariaParts = [
            `Chord ${chord.chord} at ${formatTime(chord.start)}`,
            transpose !== 0 ? `transposed ${displayChord}` : "",
            entry ? `${entry.numeral} ${entry.function.replace("_", " ")}` : "",
            isActive ? "current" : "",
          ].filter(Boolean);

          return (
            <React.Fragment key={i}>
              {modBefore && <ModulationChip mod={modBefore} />}

              <button
                type="button"
                ref={(el) => {
                  cardRefs.current[i] = el;
                  if (isActive) {
                    activeRef.current = el;
                  }
                }}
                tabIndex={isRovingActive ? 0 : -1}
                aria-label={ariaParts.join(", ")}
                aria-current={isActive ? "time" : undefined}
                className={`flex-shrink-0 rounded-lg flex flex-col items-center justify-center cursor-pointer transition-all duration-200 outline-none focus-visible:ring-2 focus-visible:ring-primary ${
                  isActive
                    ? "w-32 bg-surface-container-high border-2 transform scale-105 z-10"
                    : "w-24 bg-surface-container-high border border-white/15 hover:border-white/30"
                } ${isPast ? "opacity-60 hover:opacity-100" : ""} ${
                  isFuture ? "opacity-80 hover:opacity-100" : ""
                } p-2 gap-1`}
                style={
                  isActive
                    ? {
                        borderColor: accessibleBorderColor,
                        boxShadow: `0 0 26px ${accessibleBorderColor}59, inset 0 0 14px ${accessibleBorderColor}26`,
                      }
                    : undefined
                }
                onClick={(e) => {
                  setRovingIdx(i);
                  handleChordClick(chord.start, i, e);
                }}
                onFocus={() => {
                  setRovingIdx(i);
                }}
                onKeyDown={(e) => {
                  let nextIdx = -1;
                  const totalChords = analysis?.chords?.length ?? 1;
                  if (e.key === "ArrowRight") {
                    e.preventDefault();
                    nextIdx = Math.min(totalChords - 1, i + 1);
                  } else if (e.key === "ArrowLeft") {
                    e.preventDefault();
                    nextIdx = Math.max(0, i - 1);
                  } else if (e.key === "Home") {
                    e.preventDefault();
                    nextIdx = 0;
                  } else if (e.key === "End") {
                    e.preventDefault();
                    nextIdx = totalChords - 1;
                  } else if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    handleChordClick(chord.start, i, e);
                    return;
                  }

                  if (nextIdx !== -1) {
                    setRovingIdx(nextIdx);
                    cardRefs.current[nextIdx]?.focus();
                  }
                }}
                title="Click to seek · Shift-click to reharm"
              >
                {/* CVD Palette Color Anchor */}
                <span
                  className="w-2.5 h-1 rounded-full shrink-0"
                  style={{ backgroundColor: chordColor }}
                  aria-hidden="true"
                />

                <span
                  className={`font-headline ${
                    isActive
                      ? "text-4xl font-semibold text-primary"
                      : "text-2xl font-medium text-on-surface"
                  }`}
                >
                  {displayChord}
                </span>

                {/* Roman numeral */}
                {entry && (
                  <span
                    className={`font-headline ${
                      isActive ? "text-lg font-semibold text-secondary" : "text-sm text-on-surface-variant"
                    }`}
                    title={entry.is_secondary ? "Secondary dominant" : entry.is_borrowed ? "Borrowed chord" : entry.function}
                  >
                    {entry.numeral}
                    {entry.is_secondary && (
                      <span className="ml-0.5 text-[9px] text-yellow-400 font-bold">2°</span>
                    )}
                    {entry.is_borrowed && (
                      <span className="ml-0.5 text-[9px] text-blue-400 font-bold">b</span>
                    )}
                  </span>
                )}

                {/* Dual-encoding geometric glyph: FunctionPill when Roman entry exists, quality glyph otherwise */}
                {entry ? (
                  <FunctionPill fn={entry.function} />
                ) : (
                  <span className="inline-flex items-center gap-1 text-[9px] font-semibold px-1.5 py-0.5 rounded-full bg-white/10 text-on-surface-variant">
                    <span aria-hidden="true" className="text-[8px] opacity-80">{fallbackGlyph}</span>
                    <span>{chord.chord === "N.C." ? "rest" : "chord"}</span>
                  </span>
                )}

                {/* Cadence badge */}
                {cadenceType && <CadenceBadge type={cadenceType} />}

                {/* Timestamp */}
                <span
                  className={`text-xs font-medium ${
                    isActive ? "text-primary-container" : "text-on-surface-variant"
                  }`}
                >
                  {formatTime(chord.start)}
                </span>
              </button>
            </React.Fragment>
          );
        })}
      </div>

      {/* Harmonic Difficulty Heatmap & 2-bar micro-looping */}
      <DifficultyHeatmap />
    </section>
  );
};
