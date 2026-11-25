"use client";

import React, { useMemo, useState } from "react";
import { useAnalysisStore } from "../../store/useAnalysisStore";
import { usePlayerStore } from "../../store/usePlayerStore";
import { usePracticeStore } from "../../store/usePracticeStore";
import { ChordDiagram } from "../../types";
import {
  NOTES,
  FLAT_TO_SHARP,
  transposeChord,
  GUITAR_TUNINGS,
  CAGED_BOXES,
  getGuitarPitch,
  calculateFretWidth,
} from "../../lib/music";
import { CapoWhisperer } from "./CapoWhisperer";
import { MIDIDownloadMenu } from "./MIDIDownloadMenu";
import { ChordSheetButton } from "./ChordSheetButton";
import { TransposePresets } from "./TransposePresets";
import { PianoDiagram } from "./PianoDiagram";

/** Legacy chord diagram box visualizer */
const FretboardVisual: React.FC<{ diagram?: ChordDiagram }> = ({ diagram }) => {
  if (!diagram || diagram.no_voicing || !diagram.frets) {
    return (
      <div className="w-full aspect-[3/4] bg-surface-container-highest rounded-xl border border-white/10 p-4 flex items-center justify-center text-on-surface-variant text-sm text-center">
        {diagram?.no_voicing ? "No voicing available for this chord" : "No diagram available"}
      </div>
    );
  }

  const { frets, fingers } = diagram;
  const stringCount = frets.length;
  const denom = Math.max(1, stringCount - 1);
  const leftPct = (i: number) => `calc(12.5% + (75% * ${i / denom}))`;

  const playedFrets = frets.filter((f) => f > 0);
  const minFret = playedFrets.length > 0 ? Math.min(...playedFrets) : 1;
  const showNut = minFret <= 1;
  const startFret = showNut ? 1 : minFret;

  return (
    <div className="w-full aspect-[3/4] bg-surface-container-highest rounded-xl border border-white/10 p-4 relative flex justify-center overflow-hidden">
      {!showNut && (
        <div className="absolute top-2 left-2 text-xs font-bold text-on-surface-variant">
          {startFret}fr
        </div>
      )}

      {showNut && (
        <div className="absolute top-4 w-3/4 h-2 bg-surface-bright rounded-sm z-10" />
      )}

      <div className="absolute top-6 bottom-4 w-3/4 flex justify-between z-0">
        {Array.from({ length: stringCount }).map((_, s) => (
          <div key={s} className="w-px bg-white/20 h-full" />
        ))}
      </div>

      <div className="absolute top-6 bottom-4 w-3/4 flex flex-col justify-evenly z-0">
        {[0, 1, 2, 3].map((f) => (
          <div key={f} className="w-full h-px bg-white/10" />
        ))}
      </div>

      {frets.map((fret, stringIdx) => {
        if (fret === -1) {
          return (
            <div
              key={`mute-${stringIdx}`}
              className="absolute top-1 text-xs text-error font-bold z-20"
              style={{ left: leftPct(stringIdx), transform: "translateX(-50%)" }}
            >
              X
            </div>
          );
        }

        if (fret === 0) {
          return (
            <div
              key={`open-${stringIdx}`}
              className="absolute top-1 text-xs text-primary-container font-bold z-20"
              style={{ left: leftPct(stringIdx), transform: "translateX(-50%)" }}
            >
              O
            </div>
          );
        }

        const relativeFret = fret - startFret + 1;
        const topPct = 6 + (relativeFret - 0.5) * ((100 - 10) / 4);
        const finger = fingers ? fingers[stringIdx] : null;

        return (
          <div
            key={`dot-${stringIdx}`}
            className="absolute w-5 h-5 rounded-full bg-secondary-container shadow-[0_0_8px_#571bc1] z-20 flex items-center justify-center text-[10px] font-bold text-white transition-all duration-300 -translate-x-1/2 -translate-y-1/2"
            style={{ top: `${topPct}%`, left: leftPct(stringIdx) }}
          >
            {finger && finger > 0 ? finger : ""}
          </div>
        );
      })}
    </div>
  );
};

// ============================================================================
// Dynamic 15/24-Fret CAGED Guitar Fretboard Visualizer (Feature 11)
// ============================================================================

interface CagedFretboardProps {
  chordName?: string;
  onFretClick?: (stringIdx: number, fret: number) => void;
}

const CagedFretboard: React.FC<CagedFretboardProps> = ({ chordName = "C", onFretClick }) => {
  const [fretCount, setFretCount] = useState<15 | 24>(15);
  const [activeTuningKey, setActiveTuningKey] = useState<string>("standard");
  const [selectedCagedBox, setSelectedCagedBox] = useState<string>("all");
  const [selectedFretCoord, setSelectedFretCoord] = useState<{ s: number; f: number } | null>(null);

  const tuning = GUITAR_TUNINGS[activeTuningKey]?.notes ?? GUITAR_TUNINGS.standard.notes;

  // Extract root and pitch classes of current chord
  const chordPcs = useMemo(() => {
    const match = chordName.match(/^([A-G][#b]?)(.*)$/);
    if (!match) return { root: "C", pcs: ["C", "E", "G"] };
    let root = match[1];
    if (root.endsWith("b") && FLAT_TO_SHARP[root]) root = FLAT_TO_SHARP[root];

    const rootIdx = NOTES.indexOf(root);
    if (rootIdx === -1) return { root: "C", pcs: ["C", "E", "G"] };

    const suffix = match[2] || "";
    const isMinor = suffix.includes("m") && !suffix.includes("maj");
    const has7 = suffix.includes("7");
    const isMaj7 = suffix.includes("maj7");

    const third = isMinor ? (rootIdx + 3) % 12 : (rootIdx + 4) % 12;
    const fifth = (rootIdx + 7) % 12;
    const seventh = isMaj7 ? (rootIdx + 11) % 12 : has7 ? (rootIdx + 10) % 12 : null;

    const pcs = [NOTES[rootIdx], NOTES[third], NOTES[fifth]];
    if (seventh !== null) pcs.push(NOTES[seventh]);
    return { root, pcs };
  }, [chordName]);

  // Active CAGED fret range
  const boxRange = useMemo(() => {
    if (selectedCagedBox === "all") return { minFret: 0, maxFret: fretCount };
    return CAGED_BOXES[selectedCagedBox] ?? { minFret: 0, maxFret: fretCount };
  }, [selectedCagedBox, fretCount]);

  const handleFretClick = (stringIdx: number, fret: number) => {
    setSelectedFretCoord({ s: stringIdx, f: fret });
    if (onFretClick) {
      onFretClick(stringIdx, fret);
    }
  };

  // 6 Strings: string 0 (high E) down to string 5 (low E)
  const strings = [0, 1, 2, 3, 4, 5];
  const frets = Array.from({ length: fretCount + 1 }, (_, i) => i);

  // Inlay markers
  const singleDotFrets = [3, 5, 7, 9, 15, 17, 19, 21];
  const doubleDotFrets = [12, 24];

  return (
    <div
      role="region"
      aria-label="Interactive Fretboard"
      className="w-full bg-surface-container-highest rounded-xl border border-white/10 p-4 flex flex-col gap-4 overflow-hidden"
    >
      {/* Controls Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
        {/* Tuning Selector */}
        <div className="flex items-center gap-2">
          <span className="text-on-surface-variant font-medium">Tuning:</span>
          <select
            value={activeTuningKey}
            onChange={(e) => setActiveTuningKey(e.target.value)}
            className="bg-white/10 text-on-surface rounded-lg px-2 py-1 border border-white/10 focus:outline-none focus:border-primary text-xs"
            aria-label="Guitar Tuning"
          >
            {Object.entries(GUITAR_TUNINGS).map(([key, item]) => (
              <option key={key} value={key} className="bg-surface-container text-on-surface">
                {item.name}
              </option>
            ))}
          </select>
        </div>

        {/* Fret Count Toggle */}
        <div className="flex items-center gap-1 bg-white/5 p-0.5 rounded-lg border border-white/10">
          <button
            type="button"
            onClick={() => setFretCount(15)}
            className={`px-2.5 py-1 rounded text-[11px] font-semibold transition-all ${
              fretCount === 15
                ? "bg-primary-container text-on-primary-container shadow"
                : "text-on-surface-variant hover:text-white"
            }`}
          >
            15 Frets
          </button>
          <button
            type="button"
            onClick={() => setFretCount(24)}
            className={`px-2.5 py-1 rounded text-[11px] font-semibold transition-all ${
              fretCount === 24
                ? "bg-primary-container text-on-primary-container shadow"
                : "text-on-surface-variant hover:text-white"
            }`}
          >
            24 Frets
          </button>
        </div>

        {/* CAGED Box Filter */}
        <div className="flex items-center gap-1">
          <span className="text-on-surface-variant font-medium mr-1">CAGED:</span>
          {["all", "C", "A", "G", "E", "D"].map((shape) => {
            const active = selectedCagedBox === shape;
            return (
              <button
                key={shape}
                type="button"
                onClick={() => setSelectedCagedBox(shape)}
                className={`w-6 h-6 rounded-md font-bold text-xs flex items-center justify-center transition-all ${
                  active
                    ? "bg-amber-500 text-slate-950 shadow-[0_0_8px_rgba(245,158,11,0.5)]"
                    : "bg-white/5 text-on-surface-variant hover:bg-white/10"
                }`}
                title={shape === "all" ? "All Frets" : `${shape} Box Form`}
              >
                {shape === "all" ? "∞" : shape}
              </button>
            );
          })}
        </div>
      </div>

      {/* Neck Viewport */}
      <div className="w-full overflow-x-auto hide-scrollbar pb-2">
        <div className="min-w-[720px] relative bg-[#1c1815] border border-amber-900/30 rounded-lg p-3 select-none">
          {/* Fret number indicators */}
          <div className="flex justify-between text-[10px] text-amber-200/50 font-mono mb-2 px-6">
            {frets.map((f) => (
              <div key={`fn-${f}`} className="w-7 text-center">
                {f === 0 ? "Nut" : f}
              </div>
            ))}
          </div>

          {/* Fretboard Strings & Frets Grid */}
          <div className="relative flex flex-col gap-3 py-1">
            {strings.map((stringIdx) => (
              <div
                key={`string-${stringIdx}`}
                className="relative flex items-center justify-between h-6 z-10"
              >
                {/* Horizontal String Line */}
                <div
                  className="absolute left-6 right-2 bg-gradient-to-r from-amber-200/40 via-white/50 to-amber-100/40 pointer-events-none"
                  style={{
                    height: `${Math.max(1, (stringIdx + 1) * 0.55)}px`,
                    top: "50%",
                    transform: "translateY(-50%)",
                  }}
                />

                {/* Nut String Name */}
                <span className="w-5 text-center text-[10px] font-bold text-amber-300 font-mono">
                  {NOTES[tuning[stringIdx] % 12]}
                </span>

                {/* Fret Nodes */}
                {frets.map((fret) => {
                  const pitch = getGuitarPitch(stringIdx, fret, tuning);
                  const pc = NOTES[pitch % 12];
                  const isRoot = pc === chordPcs.root;
                  const isChordTone = chordPcs.pcs.includes(pc);
                  const inBox = fret >= boxRange.minFret && fret <= boxRange.maxFret;
                  const isSelected = selectedFretCoord?.s === stringIdx && selectedFretCoord?.f === fret;

                  let nodeClass = "opacity-25 hover:opacity-100";
                  let bgClass = "bg-white/10 text-on-surface-variant";

                  if (isChordTone && inBox) {
                    if (isRoot) {
                      nodeClass = "opacity-100 ring-2 ring-amber-400 shadow-[0_0_10px_#f59e0b]";
                      bgClass = "bg-amber-400 text-slate-950 font-black";
                    } else {
                      nodeClass = "opacity-95 shadow-[0_0_8px_#8b5cf6]";
                      bgClass = "bg-violet-600 text-white font-bold";
                    }
                  } else if (isChordTone && !inBox) {
                    nodeClass = "opacity-45";
                    bgClass = isRoot ? "bg-amber-400/40 text-amber-200" : "bg-violet-600/40 text-violet-200";
                  }

                  return (
                    <button
                      key={`s${stringIdx}-f${fret}`}
                      type="button"
                      role="button"
                      aria-label={`Fret string ${stringIdx} fret ${fret}`}
                      onClick={() => handleFretClick(stringIdx, fret)}
                      className={`w-6 h-6 rounded-full flex items-center justify-center text-[10px] transition-all cursor-pointer z-20 ${bgClass} ${nodeClass} ${
                        isSelected ? "scale-125 ring-2 ring-white" : ""
                      }`}
                    >
                      {pc}
                    </button>
                  );
                })}
              </div>
            ))}

            {/* Vertical Fret Wire Separators */}
            <div className="absolute inset-y-0 left-6 right-2 flex justify-between pointer-events-none">
              {frets.map((f) => (
                <div
                  key={`wire-${f}`}
                  className={`h-full ${
                    f === 0 ? "w-1.5 bg-amber-100/80 rounded" : "w-0.5 bg-white/15"
                  }`}
                />
              ))}
            </div>

            {/* Fretboard Inlay Dots */}
            <div className="absolute inset-y-0 left-6 right-2 flex justify-between pointer-events-none items-center">
              {frets.map((f) => {
                const isSingle = singleDotFrets.includes(f);
                const isDouble = doubleDotFrets.includes(f);
                if (!isSingle && !isDouble) return <div key={`inlay-${f}`} className="w-6" />;
                return (
                  <div key={`inlay-${f}`} className="w-6 flex flex-col items-center justify-center gap-4">
                    {isSingle && <div className="w-2 h-2 rounded-full bg-white/20" />}
                    {isDouble && (
                      <>
                        <div className="w-1.5 h-1.5 rounded-full bg-white/20" />
                        <div className="w-1.5 h-1.5 rounded-full bg-white/20" />
                      </>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </div>

      {/* Legend & Selected Fret Feedback */}
      <div className="flex flex-wrap items-center justify-between text-xs text-on-surface-variant gap-2">
        <div className="flex items-center gap-3">
          <div className="flex items-center gap-1.5">
            <span className="w-3.5 h-3.5 rounded-full bg-amber-400 inline-block" />
            <span>Root ({chordPcs.root})</span>
          </div>
          <div className="flex items-center gap-1.5">
            <span className="w-3.5 h-3.5 rounded-full bg-violet-600 inline-block" />
            <span>Chord Tones</span>
          </div>
          <div className="flex items-center gap-1.5">
            <span className="w-3.5 h-3.5 rounded-full bg-white/10 border border-white/20 inline-block" />
            <span>Other Notes</span>
          </div>
        </div>

        {selectedFretCoord && (
          <div className="text-amber-300 font-mono">
            String {selectedFretCoord.s + 1}, Fret {selectedFretCoord.f}:{" "}
            <strong>
              {NOTES[getGuitarPitch(selectedFretCoord.s, selectedFretCoord.f, tuning) % 12]}
            </strong>
          </div>
        )}
      </div>
    </div>
  );
};

/** Pick the right diagram renderer for the active instrument */
const ChordVisual: React.FC<{
  diagram?: ChordDiagram;
  instrument: string;
  chordName: string;
}> = ({ diagram, instrument, chordName }) => {
  if (instrument === "piano") return <PianoDiagram diagram={diagram} />;
  return (
    <div className="flex flex-col gap-4 w-full">
      <FretboardVisual diagram={diagram} />
      {instrument === "guitar" && <CagedFretboard chordName={chordName} />}
    </div>
  );
};

const INSTRUMENTS: { id: string; icon: string; label: string }[] = [
  { id: "guitar", icon: "music_note", label: "Guitar" },
  { id: "piano", icon: "piano", label: "Piano" },
  { id: "ukulele", icon: "graphic_eq", label: "Ukulele" },
  { id: "bass", icon: "speaker", label: "Bass" },
];

/** In-player instrument switcher */
const InstrumentSwitcher: React.FC = () => {
  const instrument = useAnalysisStore((s) => s.instrument);
  const loading = useAnalysisStore((s) => s.instrumentLoading);
  const switchInstrument = useAnalysisStore((s) => s.switchInstrument);
  return (
    <div className="flex items-center gap-1 p-1 rounded-full bg-white/5 border border-white/10">
      {INSTRUMENTS.map((inst) => {
        const active = inst.id === instrument;
        return (
          <button
            key={inst.id}
            type="button"
            disabled={loading}
            onClick={() => switchInstrument(inst.id)}
            title={inst.label}
            aria-label={`Show ${inst.label} voicings`}
            aria-pressed={active}
            className={`flex items-center justify-center w-8 h-8 rounded-full transition-all disabled:opacity-50 ${
              active
                ? "bg-primary-container text-on-primary-container shadow-[0_0_12px_rgba(255,181,71,0.35)]"
                : "text-on-surface-variant hover:bg-white/10"
            }`}
          >
            <span
              className="material-symbols-outlined text-lg"
              style={active ? { fontVariationSettings: "'FILL' 1" } : undefined}
            >
              {inst.icon}
            </span>
          </button>
        );
      })}
    </div>
  );
};

export const PlayPanel: React.FC = () => {
  const { analysis, instrumentGuide, instrument } = useAnalysisStore();
  const { currentTime } = usePlayerStore();
  const transpose = usePracticeStore((s) => s.transpose);

  const currentChordEvent = useMemo(() => {
    if (!analysis?.chords) return null;
    return analysis.chords.find(
      (c) => currentTime >= c.start && currentTime <= c.end
    );
  }, [analysis, currentTime]);

  if (!analysis) {
    return (
      <div className="flex-grow p-6 flex items-center justify-center text-on-surface-variant text-sm">
        Upload a song to see the play view
      </div>
    );
  }

  const rawChordName = currentChordEvent?.chord || analysis.chords?.[0]?.chord || "Waiting...";
  const chordName = transpose !== 0 ? transposeChord(rawChordName, transpose) : rawChordName;
  const diagram = instrumentGuide?.chord_diagrams?.find((d: ChordDiagram) => d.chord === rawChordName);

  const isFretted = instrument === "guitar" || instrument === "ukulele";
  const strumPattern = instrumentGuide?.strum_pattern || "D . D U . U D U";
  const strums = strumPattern.split(" ");

  return (
    <div className="flex flex-col gap-6 p-6 overflow-y-auto hide-scrollbar flex-grow w-full">
      <div className="flex justify-between items-start w-full gap-3">
        <h2 className="font-headline text-3xl font-medium text-white tracking-wide">
          {chordName}
        </h2>
        <div className="flex items-center gap-2 flex-wrap justify-end">
          {instrumentGuide?.capo !== undefined && (
            <div className="px-3 py-1 rounded-full bg-white/10 text-xs font-semibold tracking-wider text-on-surface border border-white/20">
              Capo {instrumentGuide.capo}
            </div>
          )}
          <TransposePresets />
          <ChordSheetButton />
          <MIDIDownloadMenu />
        </div>
      </div>

      <InstrumentSwitcher />

      <ChordVisual diagram={diagram} instrument={instrument} chordName={chordName} />

      {isFretted && <CapoWhisperer />}

      {/* Strumming Pattern */}
      {isFretted && (
        <div className="bg-surface-variant/30 rounded-lg p-4 border border-white/5 w-full mt-2">
          <h3 className="text-xs font-semibold text-on-surface-variant uppercase tracking-widest mb-4">
            Strum Pattern
          </h3>
          <div className="flex justify-between items-center px-2 w-full">
            {strums.map((s, i) => {
              if (s === "D") {
                return (
                  <span
                    key={i}
                    className="material-symbols-outlined text-primary-container text-xl"
                    style={{ fontVariationSettings: "'FILL' 1" }}
                  >
                    south
                  </span>
                );
              }
              if (s === "U") {
                return (
                  <span
                    key={i}
                    className="material-symbols-outlined text-on-surface text-xl"
                    style={{ fontVariationSettings: "'FILL' 1" }}
                  >
                    north
                  </span>
                );
              }
              return <span key={i} className="w-2 h-2 rounded-full bg-white/20" />;
            })}
          </div>
        </div>
      )}
    </div>
  );
};

export default PlayPanel;
