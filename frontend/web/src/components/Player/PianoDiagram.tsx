"use client";

import React, { useMemo, useEffect, useState } from "react";
import { ChordDiagram } from "../../types";
import { NOTES, FLAT_TO_SHARP, solveVoiceLeadingArrows } from "../../lib/music";

interface PianoDiagramProps {
  diagram?: ChordDiagram;
  previousDiagram?: ChordDiagram;
  showAll88Keys?: boolean;
}

interface ParsedNote {
  pc: string; // Pitch class normalized to sharps (e.g. "D#")
  octave: number;
  midi: number;
  key: string; // e.g. "D#4"
}

function parseNote(raw: string): ParsedNote | null {
  if (!raw || typeof raw !== "string") return null;
  const m = raw.trim().match(/^([A-Ga-g])([#b]?)(-?\d+)?$/);
  if (!m) return null;
  let pc = m[1].toUpperCase() + (m[2] || "");
  if (pc.endsWith("b") && FLAT_TO_SHARP[pc]) pc = FLAT_TO_SHARP[pc];
  const pcIdx = NOTES.indexOf(pc);
  if (pcIdx === -1) return null;
  const octave = m[3] !== undefined ? parseInt(m[3], 10) : 4;
  const midi = (octave + 1) * 12 + pcIdx;
  return { pc, octave, midi, key: `${pc}${octave}` };
}

const WHITE_PCS = ["C", "D", "E", "F", "G", "A", "B"];
const BLACK_AFTER: Record<number, string> = { 0: "C#", 1: "D#", 3: "F#", 4: "G#", 5: "A#" };

const WHITE_W = 26;
const WHITE_H = 104;
const BLACK_W = 15;
const BLACK_H = 64;

export const PianoDiagram: React.FC<PianoDiagramProps> = ({
  diagram,
  previousDiagram,
  showAll88Keys = false,
}) => {
  const [view88, setView88] = useState(showAll88Keys);
  const [prevNotes, setPrevNotes] = useState<number[]>([]);

  // Parse current chord notes
  const model = useMemo(() => {
    if (!diagram || diagram.no_voicing) return null;
    const right = (diagram.right_hand ?? []).map(parseNote).filter(Boolean) as ParsedNote[];
    const left = (diagram.left_hand ?? []).map(parseNote).filter(Boolean) as ParsedNote[];
    const all = [...right, ...left];
    if (all.length === 0) return null;

    const rightKeys = new Set(right.map((n) => n.key));
    const leftKeys = new Set(left.map((n) => n.key));

    let minOct = Math.min(...all.map((n) => n.octave));
    let maxOct = Math.max(...all.map((n) => n.octave));
    if (view88) {
      minOct = 0;
      maxOct = 8;
    } else {
      if (maxOct - minOct < 1) maxOct = minOct + 1;
    }

    const octaves: number[] = [];
    for (let o = minOct; o <= maxOct; o++) octaves.push(o);

    return { right, left, all, rightKeys, leftKeys, octaves, minOct, maxOct };
  }, [diagram, view88]);

  // Voice leading Hungarian bipartite matching & smoothness calculation
  const voiceLeading = useMemo(() => {
    if (!model) return null;
    const currentMidis = model.all.map((n) => n.midi);

    let prevMidis: number[] = [];
    if (previousDiagram?.right_hand || previousDiagram?.left_hand) {
      const pRight = (previousDiagram.right_hand ?? []).map(parseNote).filter(Boolean) as ParsedNote[];
      const pLeft = (previousDiagram.left_hand ?? []).map(parseNote).filter(Boolean) as ParsedNote[];
      prevMidis = [...pRight, ...pLeft].map((n) => n.midi);
    } else if (prevNotes.length > 0) {
      prevMidis = prevNotes;
    }

    if (prevMidis.length === 0) {
      return { score: 100, arrows: [], displacements: [], commonTones: [], prevMidis: [] };
    }

    const result = solveVoiceLeadingArrows(prevMidis, currentMidis);
    return { ...result, prevMidis };
  }, [model, previousDiagram, prevNotes]);

  // Track previous chord notes across transitions
  useEffect(() => {
    if (model) {
      return () => {
        setPrevNotes(model.all.map((n) => n.midi));
      };
    }
  }, [model]);

  if (!diagram || diagram.no_voicing || !model) {
    return (
      <div className="w-full aspect-[3/2] bg-surface-container-highest rounded-xl border border-white/10 p-4 flex items-center justify-center text-on-surface-variant text-sm text-center">
        {diagram?.no_voicing ? "No voicing available for this chord" : "No diagram available"}
      </div>
    );
  }

  const { rightKeys, leftKeys, octaves, minOct } = model;
  const whiteCount = octaves.length * 7;
  const vbW = whiteCount * WHITE_W;
  const vbH = WHITE_H + 36;

  const colourFor = (key: string): "right" | "left" | null =>
    rightKeys.has(key) ? "right" : leftKeys.has(key) ? "left" : null;

  const getPitchCoord = (midi: number): { x: number; y: number; isBlack: boolean } => {
    const pcIdx = ((midi % 12) + 12) % 12;
    const oct = Math.floor(midi / 12) - 1;
    const octOffset = (oct - minOct) * 7;

    const whiteIdxMap = [0, 0, 1, 1, 2, 3, 3, 4, 4, 5, 5, 6];
    const isBlack = [false, true, false, true, false, false, true, false, true, false, true, false][pcIdx];

    if (!isBlack) {
      const wIdx = octOffset + whiteIdxMap[pcIdx];
      return { x: wIdx * WHITE_W + WHITE_W / 2, y: WHITE_H - 12 + 28, isBlack: false };
    } else {
      const wIdx = octOffset + whiteIdxMap[pcIdx];
      return { x: (wIdx + 1) * WHITE_W, y: BLACK_H - 10 + 28, isBlack: true };
    }
  };

  const smoothnessScore = voiceLeading?.score ?? 100;
  const commonTonesList = voiceLeading?.commonTones ?? [];
  const prevChordLabel = previousDiagram?.chord || "previous chord";
  const hasStepwise = Boolean(voiceLeading?.arrows.some((a) => a.isStepwise));
  const ariaLabelText =
    voiceLeading && voiceLeading.prevMidis.length > 0
      ? `Transition from ${prevChordLabel} to ${diagram.chord}: Smoothness ${smoothnessScore}%, ${
          hasStepwise ? "Stepwise" : "Leaping"
        } voice leading`
      : `Piano voicing for ${diagram.chord}`;

  return (
    <div className="w-full bg-surface-container-highest rounded-xl border border-white/10 p-4 flex flex-col items-center justify-center overflow-hidden gap-3">
      {/* Top Bar: Smoothness Score & 88-Key Toggle */}
      <div className="w-full flex justify-between items-center text-xs">
        <div className="flex items-center gap-2">
          <span className="font-semibold text-on-surface">Voice Leading:</span>
          <span
            className={`px-2 py-0.5 rounded-full font-bold tabular-nums ${
              smoothnessScore >= 85
                ? "bg-emerald-500/20 text-emerald-400 border border-emerald-500/30"
                : smoothnessScore >= 60
                ? "bg-amber-500/20 text-amber-400 border border-amber-500/30"
                : "bg-rose-500/20 text-rose-400 border border-rose-500/30"
            }`}
          >
            Smoothness {smoothnessScore}%
          </span>
        </div>

        <button
          type="button"
          onClick={() => setView88(!view88)}
          className="text-[11px] text-primary hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-primary rounded px-1"
        >
          {view88 ? "Compact View" : "88-Key View"}
        </button>
      </div>

      {/* Scrollable Piano Viewport (88-key horizontally scrollable) */}
      <div
        className={`w-full ${
          view88 ? "overflow-x-auto pb-2" : "aspect-[3/2] flex items-center justify-center overflow-hidden"
        }`}
      >
        <svg
          viewBox={`0 0 ${vbW} ${vbH}`}
          className={view88 ? "min-w-[1100px] h-40 block" : "w-full h-full"}
          preserveAspectRatio="xMidYMid meet"
          role="img"
          aria-label={ariaLabelText}
        >
          <defs>
            <marker id="vl-arrow-up" markerWidth="6" markerHeight="6" refX="4" refY="3" orient="auto">
              <path d="M0,0 L6,3 L0,6 Z" fill="#10b981" />
            </marker>
            <marker id="vl-arrow-down" markerWidth="6" markerHeight="6" refX="4" refY="3" orient="auto">
              <path d="M0,0 L6,3 L0,6 Z" fill="#38bdf8" />
            </marker>
            <marker id="vl-arrow-leap" markerWidth="6" markerHeight="6" refX="4" refY="3" orient="auto">
              <path d="M0,0 L6,3 L0,6 Z" fill="#a855f7" />
            </marker>
          </defs>

          {/* Voice-Leading Hungarian Bezier Curves */}
          <g className="voice-leading-curves" opacity={0.9}>
            {voiceLeading &&
              voiceLeading.arrows.map((arrow, i) => {
                if (arrow.direction === "common" || arrow.fromMidi === arrow.toMidi) return null;

                const start = getPitchCoord(arrow.fromMidi);
                const end = getPitchCoord(arrow.toMidi);
                const midX = (start.x + end.x) / 2;
                const curveY = arrow.direction === "leap" ? 4 : 12;

                const stroke =
                  arrow.direction === "step_up"
                    ? "#10b981"
                    : arrow.direction === "step_down"
                    ? "#38bdf8"
                    : "#a855f7";
                const markerEnd =
                  arrow.direction === "step_up"
                    ? "url(#vl-arrow-up)"
                    : arrow.direction === "step_down"
                    ? "url(#vl-arrow-down)"
                    : "url(#vl-arrow-leap)";

                return (
                  <path
                    key={`vl-${arrow.fromMidi}-${arrow.toMidi}-${i}`}
                    data-direction={arrow.direction}
                    data-semitones={arrow.semitones}
                    d={`M ${start.x} ${start.y} Q ${midX} ${curveY} ${end.x} ${end.y}`}
                    fill="none"
                    stroke={stroke}
                    strokeWidth="2.5"
                    strokeDasharray={arrow.direction === "leap" ? "4 3" : undefined}
                    markerEnd={markerEnd}
                    className="transition-all duration-500"
                  />
                );
              })}
          </g>

          {/* White keys */}
          <g transform="translate(0, 28)">
            {octaves.map((oct, oi) =>
              WHITE_PCS.map((pc, wi) => {
                const idx = oi * 7 + wi;
                const x = idx * WHITE_W;
                const tone = colourFor(`${pc}${oct}`);
                const fill = tone === "right" ? "#ffb547" : tone === "left" ? "#8b6fd6" : "#e9ecf5";
                const midi = (oct + 1) * 12 + NOTES.indexOf(pc);
                const isCommonTone = commonTonesList.includes(midi);

                return (
                  <g key={`w-${pc}-${oct}`}>
                    <rect
                      x={x + 0.5}
                      y={0.5}
                      width={WHITE_W - 1}
                      height={WHITE_H}
                      rx={3}
                      fill={fill}
                      stroke="#0a0e19"
                      strokeWidth={1}
                    />
                    {tone && (
                      <text
                        x={x + WHITE_W / 2}
                        y={WHITE_H - 10}
                        textAnchor="middle"
                        fontSize={11}
                        fontWeight={700}
                        fill="#452b00"
                      >
                        {pc}
                      </text>
                    )}
                    {isCommonTone && (
                      <g transform={`translate(${x + WHITE_W / 2}, ${WHITE_H - 26})`}>
                        <circle r={4.5} fill="#fbbf24" stroke="#0f131e" strokeWidth={1} />
                        <title>Common Tone Retention Anchor</title>
                      </g>
                    )}
                  </g>
                );
              })
            )}

            {/* Black keys */}
            {octaves.map((oct, oi) =>
              Object.entries(BLACK_AFTER).map(([afterIdxStr, pc]) => {
                const afterIdx = Number(afterIdxStr);
                const idx = oi * 7 + afterIdx;
                const x = (idx + 1) * WHITE_W - BLACK_W / 2;
                const tone = colourFor(`${pc}${oct}`);
                const fill = tone === "right" ? "#c77f00" : tone === "left" ? "#571bc1" : "#14181f";
                const midi = (oct + 1) * 12 + NOTES.indexOf(pc);
                const isCommonTone = commonTonesList.includes(midi);

                return (
                  <g key={`b-${pc}-${oct}`}>
                    <rect
                      x={x}
                      y={0}
                      width={BLACK_W}
                      height={BLACK_H}
                      rx={2.5}
                      fill={fill}
                      stroke="#0a0e19"
                      strokeWidth={1}
                    />
                    {tone && (
                      <text
                        x={x + BLACK_W / 2}
                        y={BLACK_H - 6}
                        textAnchor="middle"
                        fontSize={8}
                        fontWeight={700}
                        fill={tone === "right" ? "#452b00" : "#ffffff"}
                      >
                        {pc.replace("#", "♯")}
                      </text>
                    )}
                    {isCommonTone && (
                      <g transform={`translate(${x + BLACK_W / 2}, ${BLACK_H - 18})`}>
                        <circle r={3.5} fill="#fbbf24" stroke="#0f131e" strokeWidth={1} />
                        <title>Common Tone Retention Anchor</title>
                      </g>
                    )}
                  </g>
                );
              })
            )}
          </g>
        </svg>
      </div>

      {/* Common Tones & Legend */}
      {commonTonesList.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-[11px] text-on-surface-variant">
          <span>Anchors:</span>
          {commonTonesList.map((m) => {
            const pc = NOTES[((m % 12) + 12) % 12];
            return (
              <span
                key={m}
                className="px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-300 font-bold border border-emerald-500/30"
              >
                {pc} Anchor
              </span>
            );
          })}
        </div>
      )}
    </div>
  );
};

export default PianoDiagram;
