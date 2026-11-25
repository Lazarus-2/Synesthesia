import { describe, it, expect, beforeEach } from "vitest";
import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import { ChordTimeline } from "../components/Analysis/ChordTimeline";
import { useAnalysisStore } from "../store/useAnalysisStore";
import { usePlayerStore } from "../store/usePlayerStore";
import type { SongAnalysis } from "../types";
import { computeContrastRatio, ensureBorderContrast, getChordColor } from "../lib/music";

const TEST_ANALYSIS: SongAnalysis = {
  title: "Giant Steps",
  artist: "John Coltrane",
  duration: 60,
  key: "B",
  tempo: 280,
  chords: [
    { start: 0.0, end: 1.0, chord: "Bmaj7", confidence: 0.98, color: "#0000FF" },
    { start: 1.0, end: 2.0, chord: "D7", confidence: 0.95, color: "#FFFF00" },
    { start: 2.0, end: 3.0, chord: "Gmaj7", confidence: 0.97, color: "#FF7F00" },
    { start: 3.0, end: 4.0, chord: "Bb7", confidence: 0.94, color: "#708090" },
    { start: 4.0, end: 5.0, chord: "Ebmaj7", confidence: 0.99, color: "#FFC0CB" },
  ],
  roman: {
    key: "B",
    progression: ["Imaj7", "V7/III", "IIImaj7", "V7/VI", "VImaj7"],
    function: ["tonic", "secondary_dominant", "mediant", "dominant", "tonic"],
    entries: [
      { start: 0.0, end: 1.0, chord: "Bmaj7", numeral: "Imaj7", function: "tonic" },
      { start: 1.0, end: 2.0, chord: "D7", numeral: "V7/III", function: "secondary_dominant", is_secondary: true },
      { start: 2.0, end: 3.0, chord: "Gmaj7", numeral: "IIImaj7", function: "mediant" },
      { start: 3.0, end: 4.0, chord: "Bb7", numeral: "V7/VI", function: "dominant" },
      { start: 4.0, end: 5.0, chord: "Ebmaj7", numeral: "VImaj7", function: "tonic" },
    ],
  },
  sections: [{ name: "A", start: 0, end: 5 }],
};

describe("ChordTimeline — WCAG 2.2 Roving Tabindex & Non-Text Contrast", () => {
  beforeEach(() => {
    useAnalysisStore.setState({ analysis: TEST_ANALYSIS });
    usePlayerStore.setState({ currentTime: 0.5 }); // in Bmaj7 [0.0, 1.0]
  });

  describe("W3C APG Roving Tabindex Implementation", () => {
    it("ensures exactly ONE chord element has tabIndex=0 on initialization", () => {
      render(<ChordTimeline />);
      const chordButtons = screen.getAllByRole("button", { name: /Chord/i });
      expect(chordButtons).toHaveLength(5);

      // Active chord has tabIndex="0"
      expect(chordButtons[0]).toHaveAttribute("tabindex", "0");
      expect(chordButtons[0]).toHaveAttribute("aria-current", "time");

      // All sibling chords have tabIndex="-1"
      for (let i = 1; i < chordButtons.length; i++) {
        expect(chordButtons[i]).toHaveAttribute("tabindex", "-1");
        expect(chordButtons[i]).not.toHaveAttribute("aria-current");
      }
    });

    it("navigates forward using ArrowRight and updates roving tabindex", () => {
      render(<ChordTimeline />);
      const chordButtons = screen.getAllByRole("button", { name: /Chord/i });

      chordButtons[0].focus();
      fireEvent.keyDown(chordButtons[0], { key: "ArrowRight" });

      // Focus shifted to index 1 (D7)
      expect(chordButtons[1]).toHaveAttribute("tabindex", "0");
      expect(chordButtons[0]).toHaveAttribute("tabindex", "-1");
    });

    it("navigates backward using ArrowLeft and updates roving tabindex", () => {
      render(<ChordTimeline />);
      const chordButtons = screen.getAllByRole("button", { name: /Chord/i });

      // Move to chord 2 first
      fireEvent.keyDown(chordButtons[0], { key: "ArrowRight" });
      fireEvent.keyDown(chordButtons[1], { key: "ArrowRight" });
      expect(chordButtons[2]).toHaveAttribute("tabindex", "0");

      // Now move back with ArrowLeft
      fireEvent.keyDown(chordButtons[2], { key: "ArrowLeft" });
      expect(chordButtons[1]).toHaveAttribute("tabindex", "0");
      expect(chordButtons[2]).toHaveAttribute("tabindex", "-1");
    });

    it("jumps to first/last chord with Home and End keys", () => {
      render(<ChordTimeline />);
      const chordButtons = screen.getAllByRole("button", { name: /Chord/i });

      // Press End to jump to last element
      fireEvent.keyDown(chordButtons[0], { key: "End" });
      expect(chordButtons[4]).toHaveAttribute("tabindex", "0");
      expect(chordButtons[0]).toHaveAttribute("tabindex", "-1");

      // Press Home to jump back to first element
      fireEvent.keyDown(chordButtons[4], { key: "Home" });
      expect(chordButtons[0]).toHaveAttribute("tabindex", "0");
      expect(chordButtons[4]).toHaveAttribute("tabindex", "-1");
    });

    it("clamps navigation boundaries at first and last elements", () => {
      render(<ChordTimeline />);
      const chordButtons = screen.getAllByRole("button", { name: /Chord/i });

      // ArrowLeft at index 0 should clamp at index 0
      fireEvent.keyDown(chordButtons[0], { key: "ArrowLeft" });
      expect(chordButtons[0]).toHaveAttribute("tabindex", "0");

      // Jump to end, ArrowRight should clamp at index 4
      fireEvent.keyDown(chordButtons[0], { key: "End" });
      expect(chordButtons[4]).toHaveAttribute("tabindex", "0");
      fireEvent.keyDown(chordButtons[4], { key: "ArrowRight" });
      expect(chordButtons[4]).toHaveAttribute("tabindex", "0");
    });
  });

  describe("WCAG 2.2 SC 1.4.11 Non-Text Contrast Compliance", () => {
    it("ensures active chord border achieves CR >= 3.0:1 against #0f131e surface", () => {
      render(<ChordTimeline />);
      const activeChord = screen.getByRole("button", { name: /Chord Bmaj7.*current/i });
      expect(activeChord).toBeInTheDocument();

      // Bmaj7 root B has dark Scriabin color #0000FF, which ensureBorderContrast falls back to #64748b
      const accessibleBorder = ensureBorderContrast(getChordColor("Bmaj7"));
      const cr = computeContrastRatio(accessibleBorder, "#0f131e");
      expect(cr).toBeGreaterThanOrEqual(3.0);
      expect(accessibleBorder).toBe("#64748b");
    });

    it("verifies all chords in the progression have border contrast CR >= 3.0:1", () => {
      for (const event of TEST_ANALYSIS.chords) {
        const border = ensureBorderContrast(getChordColor(event.chord));
        const cr = computeContrastRatio(border, "#0f131e");
        expect(cr).toBeGreaterThanOrEqual(3.0);
      }
    });
  });

  describe("Dual-Encoding Geometric Shape Glyphs", () => {
    it("renders geometric glyphs for harmonic functions", () => {
      render(<ChordTimeline />);
      // tonic: ●, secondary_dominant: ★, mediant: ◆, dominant: ▲
      expect(screen.getAllByText("●").length).toBeGreaterThan(0);
      expect(screen.getByText("★")).toBeInTheDocument();
      expect(screen.getByText("◆")).toBeInTheDocument();
      expect(screen.getByText("▲")).toBeInTheDocument();
    });
  });

  describe("Empty Analysis State", () => {
    it("renders accessible fallback when no chords are present", () => {
      useAnalysisStore.setState({ analysis: { ...TEST_ANALYSIS, chords: [] } });
      render(<ChordTimeline />);
      expect(screen.getByText(/no chord data available/i)).toBeInTheDocument();
    });
  });
});
