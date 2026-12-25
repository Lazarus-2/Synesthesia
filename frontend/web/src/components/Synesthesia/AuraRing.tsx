"use client";

// AuraRing — full-screen Scriabin-color radial glow that "breathes" with
// the currently sounding chord. Sits behind everything in the player view.
//
// Zero-churn CSS animation (REC-DES-03):
//   Uses `.aura-breathe` CSS keyframes + CSS custom properties instead of a
//   60fps React `useState` RAF loop, respecting `prefers-reduced-motion`.

import React from "react";
import { useAnalysisStore } from "../../store/useAnalysisStore";
import { usePlayerStore } from "../../store/usePlayerStore";
import { useAppStore } from "../../store/useAppStore";
import { getChordColor } from "../../lib/music";

export const AuraRing: React.FC = () => {
  const { analysis } = useAnalysisStore();
  const { currentTime } = usePlayerStore();
  const colorStorm = useAppStore((s) => s.colorStorm);
  const paletteMode = useAppStore((s) => s.paletteMode);

  const activeChord = analysis?.chords?.find(
    (c) => currentTime >= c.start && currentTime < c.end
  );
  const fallbackColor = analysis?.chords?.[0]
    ? getChordColor(analysis.chords[0].chord, paletteMode)
    : "#571bc1";
  const color = activeChord
    ? paletteMode === "scriabin" && activeChord.color
      ? activeChord.color
      : getChordColor(activeChord.chord, paletteMode)
    : fallbackColor;

  const minOpacity = colorStorm ? 0.45 : 0.12;
  const maxOpacity = colorStorm ? 0.7 : 0.2;
  const maxScale = colorStorm ? 1.08 : 1.03;

  const breatheVars = {
    "--aura-min-opacity": String(minOpacity),
    "--aura-max-opacity": String(maxOpacity),
    "--aura-max-scale": String(maxScale),
  } as React.CSSProperties;

  return (
    <div
      aria-hidden="true"
      className="fixed inset-0 pointer-events-none z-0 overflow-hidden"
      style={{
        transition: "background 600ms ease-out",
      }}
    >
      {/* Primary chord-colored radial */}
      <div
        className="absolute inset-0 aura-breathe"
        style={{
          ...breatheVars,
          background: `radial-gradient(ellipse at 50% 40%, ${color} 0%, transparent 65%)`,
          transformOrigin: "center",
          transition: "background 400ms ease-out",
          mixBlendMode: colorStorm ? "screen" : "soft-light",
        }}
      />
      {/* Color Storm accent — secondary off-axis radials for richness. */}
      {colorStorm && (
        <>
          <div
            className="absolute inset-0 aura-breathe"
            style={{
              "--aura-min-opacity": String(minOpacity * 0.7),
              "--aura-max-opacity": String(maxOpacity * 0.7),
              "--aura-max-scale": String(maxScale),
              background: `radial-gradient(circle at 15% 80%, ${color} 0%, transparent 55%)`,
              mixBlendMode: "screen",
            } as React.CSSProperties}
          />
          <div
            className="absolute inset-0 aura-breathe"
            style={{
              "--aura-min-opacity": String(minOpacity * 0.6),
              "--aura-max-opacity": String(maxOpacity * 0.6),
              "--aura-max-scale": String(maxScale),
              background: `radial-gradient(circle at 85% 20%, ${color} 0%, transparent 55%)`,
              mixBlendMode: "screen",
            } as React.CSSProperties}
          />
        </>
      )}
    </div>
  );
};
