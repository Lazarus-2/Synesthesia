"use client";

import React, { useState } from "react";
import { Music, Volume2 } from "lucide-react";
import { getChordColor, ensureBorderContrast } from "../../lib/music";
import { auditionArpeggio } from "./audioWidgets";

interface ChordPillWidgetProps {
  name: string;
  voicing?: string;
  caged?: string;
}

export const ChordPillWidget: React.FC<ChordPillWidgetProps> = ({
  name,
  voicing,
  caged,
}) => {
  const [isPlaying, setIsPlaying] = useState(false);
  const chordColor = getChordColor(name);
  const borderColor = ensureBorderContrast(chordColor);

  const handleAudition = async (e: React.MouseEvent | React.KeyboardEvent) => {
    e.stopPropagation();
    if (isPlaying) return;
    setIsPlaying(true);
    await auditionArpeggio(name);
    setTimeout(() => setIsPlaying(false), 800);
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      void handleAudition(e);
    }
  };

  return (
    <span
      role="button"
      tabIndex={0}
      aria-label={`Audition ${name} chord${caged ? `, CAGED ${caged} shape` : ""}${voicing ? `, ${voicing} voicing` : ""}`}
      onClick={handleAudition}
      onKeyDown={handleKeyDown}
      className={`inline-flex items-center gap-1.5 px-3 py-1 my-1 rounded-full text-xs font-semibold cursor-pointer select-none transition-all duration-200 border ${
        isPlaying
          ? "scale-105 shadow-md shadow-primary/20 brightness-110"
          : "hover:scale-[1.02] hover:brightness-105"
      } bg-surface-container/60`}
      style={{
        borderColor,
      }}
    >
      {isPlaying ? (
        <Volume2
          className="w-3.5 h-3.5 text-primary animate-pulse scale-110 transition-transform"
          style={{ color: chordColor }}
          aria-hidden="true"
        />
      ) : (
        <Music className="w-3.5 h-3.5 text-on-surface-variant transition-transform" aria-hidden="true" />
      )}

      <span
        className="font-headline font-bold text-on-surface"
        style={{ color: chordColor }}
      >
        {name}
      </span>

      {caged && (
        <span className="text-[10px] font-mono font-bold uppercase tracking-wider px-1.5 py-0.2 bg-white/10 text-on-surface-variant rounded">
          CAGED: {caged}
        </span>
      )}

      {voicing && (
        <span className="text-[10px] text-on-surface-variant/70 italic">
          {voicing}
        </span>
      )}
    </span>
  );
};
