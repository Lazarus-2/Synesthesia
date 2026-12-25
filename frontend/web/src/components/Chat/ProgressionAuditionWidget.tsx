"use client";

import React, { useState } from "react";
import { ArrowLeftRight, PlayCircle, Repeat, Volume2 } from "lucide-react";
import { getChordColor, ensureBorderContrast } from "../../lib/music";
import { auditionProgression } from "./audioWidgets";

interface ProgressionAuditionWidgetProps {
  original: string;
  reharm: string;
}

export const ProgressionAuditionWidget: React.FC<ProgressionAuditionWidgetProps> = ({
  original,
  reharm,
}) => {
  const chordsA = original.split(",").map((c) => c.trim()).filter(Boolean);
  const chordsB = reharm.split(",").map((c) => c.trim()).filter(Boolean);

  const [activeTab, setActiveTab] = useState<"A" | "B">("A");
  const [playingProgression, setPlayingProgression] = useState<"A" | "B" | "compare" | null>(null);
  const [activeStep, setActiveStep] = useState<number>(-1);

  const handlePlayA = async () => {
    if (playingProgression) return;
    setPlayingProgression("A");
    setActiveTab("A");
    await auditionProgression(chordsA, 0.75, (idx) => setActiveStep(idx));
    setPlayingProgression(null);
    setActiveStep(-1);
  };

  const handlePlayB = async () => {
    if (playingProgression) return;
    setPlayingProgression("B");
    setActiveTab("B");
    await auditionProgression(chordsB, 0.75, (idx) => setActiveStep(idx));
    setPlayingProgression(null);
    setActiveStep(-1);
  };

  const handleCompareLoop = async () => {
    if (playingProgression) return;
    setPlayingProgression("compare");
    setActiveTab("A");
    // Play A
    await auditionProgression(chordsA, 0.7, (idx) => setActiveStep(idx));
    // Brief pause between comparisons
    await new Promise((r) => setTimeout(r, 400));
    setActiveTab("B");
    // Play B
    await auditionProgression(chordsB, 0.7, (idx) => setActiveStep(idx));
    setPlayingProgression(null);
    setActiveStep(-1);
  };

  const renderProgressionStrip = (chords: string[], isCurrent: boolean) => (
    <div className="flex flex-wrap items-center gap-1.5 py-1">
      {chords.map((chord, idx) => {
        const chordColor = getChordColor(chord);
        const borderColor = ensureBorderContrast(chordColor);
        const isSounding = isCurrent && activeStep === idx;
        return (
          <React.Fragment key={`${chord}-${idx}`}>
            <span
              className={`px-2.5 py-1 rounded-md text-xs font-mono font-bold transition-all duration-150 border ${
                isSounding
                  ? "scale-110 shadow-md ring-2 ring-primary brightness-125"
                  : "bg-surface-container/80"
              }`}
              style={{
                borderColor,
                color: chordColor,
              }}
            >
              {chord}
            </span>
            {idx < chords.length - 1 && (
              <span className="text-on-surface-variant/40 text-xs font-bold">→</span>
            )}
          </React.Fragment>
        );
      })}
    </div>
  );

  return (
    <div className="glass-panel border border-white/10 rounded-xl p-3.5 my-2.5 space-y-3 bg-surface-container/40">
      {/* Header and Toggle Controls */}
      <div className="flex items-center justify-between gap-2 border-b border-white/5 pb-2">
        <div className="flex items-center gap-1.5">
          <ArrowLeftRight className="w-4 h-4 text-secondary" aria-hidden="true" />
          <span className="text-xs font-semibold text-on-surface tracking-wide uppercase">
            A/B Progression Audition
          </span>
        </div>

        {/* Tab switch */}
        <div className="inline-flex rounded-full bg-white/5 p-0.5 border border-white/10 text-[11px]">
          <button
            type="button"
            onClick={() => setActiveTab("A")}
            className={`px-2.5 py-0.5 rounded-full font-semibold transition-colors ${
              activeTab === "A"
                ? "bg-secondary-container/40 text-on-secondary-container"
                : "text-on-surface-variant hover:text-on-surface"
            }`}
          >
            A: Original
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("B")}
            className={`px-2.5 py-0.5 rounded-full font-semibold transition-colors ${
              activeTab === "B"
                ? "bg-secondary-container/40 text-on-secondary-container"
                : "text-on-surface-variant hover:text-on-surface"
            }`}
          >
            B: Reharm
          </button>
        </div>
      </div>

      {/* Progression Views */}
      <div className="space-y-2">
        <div
          className={`p-2 rounded-lg border transition-all ${
            activeTab === "A"
              ? "bg-white/5 border-secondary-container/30"
              : "opacity-60 border-transparent hover:opacity-80"
          }`}
          onClick={() => setActiveTab("A")}
        >
          <div className="flex items-center justify-between text-[11px] text-on-surface-variant mb-1 font-medium">
            <span>Original (A):</span>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                void handlePlayA();
              }}
              disabled={!!playingProgression}
              aria-label="Play original progression A"
              className="inline-flex items-center gap-1 text-[11px] text-secondary hover:underline disabled:opacity-50"
            >
              {playingProgression === "A" ? (
                <Volume2 className="w-3.5 h-3.5" aria-hidden="true" />
              ) : (
                <PlayCircle className="w-3.5 h-3.5" aria-hidden="true" />
              )}
              Audition A
            </button>
          </div>
          {renderProgressionStrip(chordsA, playingProgression === "A" || (playingProgression === "compare" && activeTab === "A"))}
        </div>

        <div
          className={`p-2 rounded-lg border transition-all ${
            activeTab === "B"
              ? "bg-white/5 border-secondary-container/30"
              : "opacity-60 border-transparent hover:opacity-80"
          }`}
          onClick={() => setActiveTab("B")}
        >
          <div className="flex items-center justify-between text-[11px] text-on-surface-variant mb-1 font-medium">
            <span>Reharm (B):</span>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                void handlePlayB();
              }}
              disabled={!!playingProgression}
              aria-label="Play reharmonized progression B"
              className="inline-flex items-center gap-1 text-[11px] text-secondary hover:underline disabled:opacity-50"
            >
              {playingProgression === "B" ? (
                <Volume2 className="w-3.5 h-3.5" aria-hidden="true" />
              ) : (
                <PlayCircle className="w-3.5 h-3.5" aria-hidden="true" />
              )}
              Audition B
            </button>
          </div>
          {renderProgressionStrip(chordsB, playingProgression === "B" || (playingProgression === "compare" && activeTab === "B"))}
        </div>
      </div>

      {/* Ear-training A/B Compare Button */}
      <div className="pt-1 flex items-center justify-end gap-2">
        <button
          type="button"
          onClick={handleCompareLoop}
          disabled={!!playingProgression}
          aria-label="Compare original and reharmonized progressions back to back"
          className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-semibold bg-white/10 hover:bg-white/15 text-on-surface border border-white/10 transition-colors disabled:opacity-50"
        >
          <Repeat className="w-3.5 h-3.5 text-secondary" aria-hidden="true" />
          {playingProgression === "compare" ? "Comparing A vs B…" : "A/B Compare (Ear Training)"}
        </button>
      </div>
    </div>
  );
};
