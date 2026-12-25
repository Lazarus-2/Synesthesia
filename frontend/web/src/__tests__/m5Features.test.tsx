import React from "react";
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import { ModalDialog } from "../components/Layout/ModalDialog";
import {
  MusicalAnnouncer,
  computeLevel2ThrottleBars,
  computeDuckHoldSeconds,
} from "../components/Analysis/MusicalAnnouncer";
import { LookaheadBanner, computeLookaheadState } from "../components/Player/LookaheadBanner";
import {
  DifficultyHeatmap,
  computeMeasureDifficulties,
} from "../components/Analysis/DifficultyHeatmap";
import { CagedFretboard } from "../components/Player/PlayPanel";
import { PianoDiagram } from "../components/Player/PianoDiagram";
import {
  WebGpuVisualizer,
  CIRCLE_OF_FIFTHS_ORDER,
  extractCircleOfFifthsChroma,
} from "../components/Synesthesia/WebGpuVisualizer";
import { AuraRing } from "../components/Synesthesia/AuraRing";
import { SpeedTrainer } from "../components/Player/SpeedTrainer";
import { ChatPanel } from "../components/Chat/ChatPanel";
import { useAnalysisStore } from "../store/useAnalysisStore";
import { usePlayerStore } from "../store/usePlayerStore";
import { usePracticeStore } from "../store/usePracticeStore";
import { useSpeedTrainerStore } from "../store/useSpeedTrainerStore";
import { useAppStore } from "../store/useAppStore";
import { useChatStore } from "../store/useChatStore";
import { useAuthStore } from "../store/useAuthStore";
import { setupBrowserMocks } from "./e2e/helpers/mockBrowserPrimitives";
import type { SongAnalysis } from "../types";

const SAMPLE_ANALYSIS: SongAnalysis = {
  title: "M5 Suite Song",
  artist: "Synesthesia Band",
  duration: 16,
  key: "C major",
  tempo: 120,
  time_signature: "4/4",
  chords: [
    { start: 0.0, end: 2.0, chord: "C", confidence: 0.95, color: "#FF0000" },
    { start: 2.0, end: 4.0, chord: "F#dim7", confidence: 0.9, color: "#4B0082" },
    { start: 4.0, end: 6.0, chord: "G7", confidence: 0.92, color: "#FF7F00" },
    { start: 6.0, end: 8.0, chord: "C", confidence: 0.96, color: "#FF0000" },
  ],
  roman: {
    key: "C major",
    progression: ["I", "vii°7/V", "V7", "I"],
    function: ["tonic", "secondary_dominant", "dominant", "tonic"],
    entries: [
      { start: 0.0, end: 2.0, chord: "C", numeral: "I", function: "tonic" },
      { start: 2.0, end: 4.0, chord: "F#dim7", numeral: "vii°7/V", function: "secondary_dominant" },
      { start: 4.0, end: 6.0, chord: "G7", numeral: "V7", function: "dominant" },
      { start: 6.0, end: 8.0, chord: "C", numeral: "I", function: "tonic" },
    ],
  },
  sections: [
    { name: "Verse", start: 0, end: 8, confidence: 0.9 },
    { name: "Chorus", start: 8, end: 16, confidence: 0.9 },
  ],
};

describe("M5 Features Comprehensive Unit Tests", () => {
  let mockHarness: ReturnType<typeof setupBrowserMocks>;

  beforeEach(() => {
    mockHarness = setupBrowserMocks();
    useAnalysisStore.setState({ analysis: SAMPLE_ANALYSIS, jobId: "m5-job-1" });
    usePlayerStore.setState({ currentTime: 0.5, isPlaying: false, duration: 16 });
    usePracticeStore.setState({
      practiceMode: false,
      loopStart: null,
      loopEnd: null,
      playbackRate: 1.0,
      pitchLock: false,
      transpose: 0,
    });
    useSpeedTrainerStore.setState({
      enabled: false,
      startPct: 60,
      targetPct: 100,
      stepPct: 5,
      loopsPerStep: 2,
      currentPass: 0,
      currentPct: 60,
      safetyCatchMessage: null,
    });
    useAppStore.setState({
      announcerLevel: 1,
      paletteMode: "scriabin",
      visualizerMode: "torus",
      colorStorm: false,
      theoryGlossaryTopic: null,
    });
  });

  afterEach(() => {
    cleanup();
    mockHarness.restore();
  });

  describe("ModalDialog (REC-UI-01)", () => {
    it("renders dialog when open and closes on Escape", () => {
      const onClose = vi.fn();
      render(
        <ModalDialog isOpen={true} onClose={onClose} ariaLabel="Test Modal">
          <div>Modal Content</div>
        </ModalDialog>
      );
      const dialog = screen.getByRole("dialog", { name: "Test Modal" });
      expect(dialog).toBeInTheDocument();
      expect(screen.getByText("Modal Content")).toBeInTheDocument();

      fireEvent.keyDown(dialog, { key: "Escape" });
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });

  describe("MusicalAnnouncer (REC-FEAT-03)", () => {
    it("computes Level 2 tempo throttling intervals & syllable hold clamp", () => {
      expect(computeLevel2ThrottleBars(80)).toBe(1);
      expect(computeLevel2ThrottleBars(120)).toBe(2);
      expect(computeLevel2ThrottleBars(160)).toBe(4);
      expect(computeDuckHoldSeconds("C")).toBe(0.5);
      expect(computeDuckHoldSeconds("a ".repeat(40))).toBe(1.8);
    });

    it("emits assertive snapshot on '?' hotkey, ignores inputs, and handles tempo=0", () => {
      render(
        <div>
          <input aria-label="test-input" />
          <MusicalAnnouncer />
        </div>
      );

      // Inside input -> ignored
      const inp = screen.getByLabelText("test-input");
      fireEvent.keyDown(inp, { key: "?" });
      const live = screen.getByRole("status");
      expect(live).toHaveTextContent("");

      // Global '?' -> emits snapshot
      fireEvent.keyDown(window, { key: "?" });
      expect(live.textContent).toContain("Bar 1");
      expect(live.textContent).toContain("C");

      // Empty chords + tempo=0 -> safe fallback
      useAnalysisStore.setState({
        analysis: { ...SAMPLE_ANALYSIS, tempo: 0, chords: [], duration: 0 },
      });
      fireEvent.keyDown(window, { key: "i" });
      expect(live.textContent).toContain("No chord data available");
    });

    it("keeps polite announcer silent when announcerLevel is 0", () => {
      useAppStore.setState({ announcerLevel: 0 });
      usePlayerStore.setState({ isPlaying: true, currentTime: 0.5 });
      render(<MusicalAnnouncer />);
      const polite = screen.getByRole("region", { name: "Musical Announcer" });
      expect(polite).toHaveTextContent("");
    });
  });

  describe("LookaheadBanner (REC-FEAT-05)", () => {
    it("computes 3-beat countdown progress and final-beat peripheral bleed", () => {
      // Tempo 120 BPM => 0.5s/beat, 3-beat lookahead = 1.5s. Next chord F#dim7 starts at 2.0s.
      const st = computeLookaheadState(SAMPLE_ANALYSIS.chords, 1.75, 120, SAMPLE_ANALYSIS.roman?.entries);
      expect(st.currentChord).toBe("C");
      expect(st.nextChord).toBe("F#dim7");
      expect(st.nextRoman).toBe("vii°7/V");
      expect(st.tauRemain).toBeCloseTo(0.25, 3);
      expect(st.activeSegments).toBe(4);
      expect(st.peripheralBleed).toBeGreaterThan(0.4);
    });

    it("renders region with Now/Next chords (and is not a <section>)", () => {
      usePlayerStore.setState({ currentTime: 1.5 });
      const { container } = render(<LookaheadBanner />);
      const region = screen.getByRole("region", { name: "Chord Lookahead" });
      expect(region).toBeInTheDocument();
      expect(container.querySelector("section")).toBeNull();
      expect(screen.getByText("F#dim7")).toBeInTheDocument();
    });
  });

  describe("DifficultyHeatmap (REC-FEAT-05)", () => {
    it("scores chromatic/diminished measures higher than diatonic triads", () => {
      const measures = computeMeasureDifficulties(
        SAMPLE_ANALYSIS.chords,
        8,
        120,
        "4/4",
        "C major"
      );
      expect(measures.length).toBe(4);
      expect(measures[1].score).toBeGreaterThan(measures[0].score);
    });

    it("activates Practice Mode and 2-bar micro-loop when clicking a measure", () => {
      const { container } = render(<DifficultyHeatmap />);
      const region = screen.getByRole("region", { name: "Difficulty Heatmap" });
      expect(region).toBeInTheDocument();
      expect(container.querySelector("section")).toBeNull();

      const m2 = screen.getByRole("button", { name: /Measure 2 difficulty/i });
      fireEvent.click(m2);
      expect(usePracticeStore.getState().practiceMode).toBe(true);
      expect(usePracticeStore.getState().loopStart).toBe(2);
      expect(usePracticeStore.getState().loopEnd).toBe(6);
    });
  });

  describe("CagedFretboard Complex Chords, Scale Ghosts & Fret Preview (REC-FEAT-01)", () => {
    it("parses extended qualities/slash chords, renders ghost scale dots, and calls onFretClick", () => {
      const onFretClick = vi.fn();
      const { container } = render(<CagedFretboard chordName="F#m7b5" onFretClick={onFretClick} />);
      expect(screen.getByText("Root (F#)")).toBeInTheDocument();
      expect(container.querySelectorAll('[data-ghost-scale="true"]').length).toBeGreaterThan(0);

      fireEvent.click(screen.getByRole("button", { name: "Fret string 0 fret 5" }));
      expect(screen.getByText(/String 1, Fret 5:/i)).toBeInTheDocument();
      expect(onFretClick).toHaveBeenCalledWith(0, 5, 69);
    });
  });

  describe("PianoDiagram Voice-Leading Vectors & 88-Key Scroll (REC-FEAT-02)", () => {
    it("renders Hungarian voice-leading step/leap arrows and scrollable 88-key container", () => {
      const prev = { chord: "C", instrument: "piano", right_hand: ["C4", "E4", "G4"] };
      const curr = { chord: "Dm7", instrument: "piano", right_hand: ["D4", "F4", "A4", "C5"] };
      const { container } = render(<PianoDiagram previousDiagram={prev} diagram={curr} />);

      expect(container.querySelectorAll("g.voice-leading-curves path").length).toBeGreaterThan(0);
      expect(container.querySelector('path[data-direction="step_up"]')).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "88-Key View" }));
      expect(container.querySelector(".overflow-x-auto")).toBeInTheDocument();
    });
  });

  describe("WebGpuVisualizer Circle-of-Fifths FFT & Region (REC-FEAT-02)", () => {
    it("maps 440Hz FFT bin to A pitch class in Circle-of-Fifths order", () => {
      const fftSize = 2048;
      const sampleRate = 44100;
      const binCount = fftSize / 2;
      const bytes = new Uint8Array(binCount);
      const bin440 = Math.round((440 * fftSize) / sampleRate); // ~20 => 430.66 Hz -> A4 (MIDI 69, pc 9)
      bytes[bin440] = 255;

      const cof = extractCircleOfFifthsChroma(bytes, sampleRate, fftSize);
      const aIndexInCof = CIRCLE_OF_FIFTHS_ORDER.indexOf(9); // index 3
      expect(cof[aIndexInCof]).toBeGreaterThan(0.1);
    });

    it("renders as <div role='region'> and never <section>", () => {
      const { container } = render(<WebGpuVisualizer />);
      expect(screen.getByRole("region", { name: /Synesthesia 3D Torus Visualizer/i })).toBeInTheDocument();
      expect(container.querySelector("section")).toBeNull();
    });
  });

  describe("AuraRing CSS Breathing (REC-DES-03)", () => {
    it("uses CSS .aura-breathe without spawning a 60fps RAF loop", () => {
      const rafSpy = vi.spyOn(window, "requestAnimationFrame");
      const { container } = render(<AuraRing />);
      expect(container.querySelector(".aura-breathe")).toBeInTheDocument();
      expect(rafSpy).not.toHaveBeenCalled();
      rafSpy.mockRestore();
    });
  });

  describe("SpeedTrainer -5% Safety Catch (REC-FEAT-05)", () => {
    it("keeps Off/On as first button, drops tempo -5%, and shows dismissible banner", () => {
      usePracticeStore.setState({ loopStart: 2, loopEnd: 8 });
      useSpeedTrainerStore.setState({
        enabled: true,
        startPct: 60,
        targetPct: 100,
        stepPct: 5,
        currentPct: 80,
        currentPass: 3,
      });
      const { container } = render(<SpeedTrainer />);
      const buttons = container.querySelectorAll("button");
      expect(buttons[0]).toHaveTextContent("On");

      const catchBtn = screen.getByRole("button", { name: "Safety catch -5%" });
      fireEvent.click(catchBtn);

      expect(useSpeedTrainerStore.getState().currentPct).toBe(75);
      expect(screen.getByText(/Taking it down to 75% to solidify muscle memory/i)).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "Dismiss safety catch notice" }));
      expect(screen.queryByText(/solidify muscle memory/i)).not.toBeInTheDocument();
    });
  });

  describe("ChatPanel Scaffolding, Theory Glossary & Dismiss (REC-FEAT-05)", () => {
    it("reads scaffolding directly from useChatStore and opens/dismisses theory chips independently", () => {
      useAuthStore.setState({ token: "jwt-m5", user: { user_id: "u1", username: "tester" } });
      useChatStore.setState({
        tutorMode: true,
        context: { loaded: true, title: "M5 Suite Song", key: "C major", tempo: 120, status: "ok" },
        scaffolding: {
          level: 3,
          level_name: "Theoretical Synthesis (Analyze / Synthesize)",
          strikes: 3,
          hint_count: 3,
          bloom_label: "Theoretical Synthesis",
          relief_unlocked: true,
        },
        messages: [
          {
            id: "asst-1",
            role: "assistant",
            content: "Consider tritone substitution [theory:tritone_sub].",
            timestamp: new Date(),
          },
        ],
      });

      render(<ChatPanel />);
      expect(screen.getByText(/Cognitive Tier: Level 3/i)).toBeInTheDocument();
      expect(screen.getByText(/Relief Valve Active/i)).toBeInTheDocument();

      // Clicking theory chip opens glossary modal
      fireEvent.click(screen.getByRole("button", { name: "Open theory glossary for tritone_sub" }));
      expect(screen.getByRole("dialog")).toBeInTheDocument();
      expect(screen.getByRole("heading", { name: /Tritone Substitution/i })).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Close theory glossary" }));

      // Dismissing source chip removes it
      const dismissBtn = screen.getByRole("button", { name: "Dismiss source theory:tritone_sub" });
      fireEvent.click(dismissBtn);
      expect(screen.queryByRole("button", { name: "Dismiss source theory:tritone_sub" })).not.toBeInTheDocument();
    });
  });
});
