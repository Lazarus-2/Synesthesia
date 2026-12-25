import React from "react";
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import { ChordTimeline } from "../components/Analysis/ChordTimeline";
import { MusicalAnnouncer } from "../components/Analysis/MusicalAnnouncer";
import { CagedFretboard } from "../components/Player/PlayPanel";
import { PianoDiagram } from "../components/Player/PianoDiagram";
import { ModalDialog } from "../components/Layout/ModalDialog";
import {
  extractCircleOfFifthsChroma,
  CIRCLE_OF_FIFTHS_ORDER,
} from "../components/Synesthesia/WebGpuVisualizer";
import { parseChordSymbol } from "../lib/music";
import {
  acquireSharedAudioContext,
  releaseSharedAudioContext,
  getMasterGainNode,
} from "../lib/audioGraph";
import { useAnalysisStore } from "../store/useAnalysisStore";
import { usePlayerStore } from "../store/usePlayerStore";
import { usePracticeStore } from "../store/usePracticeStore";
import { useAppStore } from "../store/useAppStore";
import { useReharmStore } from "../store/useReharmStore";
import { setupBrowserMocks } from "./e2e/helpers/mockBrowserPrimitives";
import type { SongAnalysis } from "../types";

const BASE_ANALYSIS: SongAnalysis = {
  title: "Tier-5 Probe Track",
  artist: "Synesthesia",
  duration: 16,
  key: "C major",
  tempo: 120,
  time_signature: "4/4",
  chords: [
    { start: 0.0, end: 2.0, chord: "C", confidence: 0.95, color: "#FF0000" },
    { start: 2.0, end: 4.0, chord: "G/B", confidence: 0.9, color: "#FF7F00" },
    { start: 4.0, end: 6.0, chord: "Am", confidence: 0.92, color: "#00FF00" },
    { start: 6.0, end: 8.0, chord: "F#m7b5", confidence: 0.88, color: "#4B0082" },
  ],
  roman: {
    key: "C major",
    progression: ["I", "V6", "vi", "viiø7/V"],
    function: ["tonic", "dominant", "submediant", "secondary_dominant"],
    entries: [],
  },
  sections: [
    { name: "Intro", start: 0, end: 8, confidence: 0.9 },
    { name: "Verse", start: 8, end: 16, confidence: 0.9 },
  ],
};

describe("Tier-5 Adversarial & Regression Checks", () => {
  let mockHarness: ReturnType<typeof setupBrowserMocks>;

  beforeEach(() => {
    mockHarness = setupBrowserMocks();
    useAnalysisStore.setState({ analysis: BASE_ANALYSIS, jobId: "t5-job" });
    usePlayerStore.setState({ currentTime: 0.5, isPlaying: false, duration: 16 });
    usePracticeStore.setState({ transpose: 0, playbackRate: 1.0, pitchLock: true });
    useAppStore.setState({ paletteMode: "scriabin", announcerLevel: 1 });
    useReharmStore.setState({ open: false, chordIndex: null, chord: null });
  });

  afterEach(async () => {
    cleanup();
    await releaseSharedAudioContext();
    mockHarness.restore();
  });

  it("ChordTimeline synchronizes aria-label on transpose, renders quality glyphs without roman, and opens ReharmSandbox on Shift+Enter", () => {
    usePracticeStore.setState({ transpose: 2 });
    useAppStore.setState({ paletteMode: "okabe_ito" });

    render(<ChordTimeline />);

    // Transposed C -> D, G/B -> A/C#
    const firstBtn = screen.getByRole("button", { name: /Chord C at 0:00, transposed D/i });
    expect(firstBtn).toBeInTheDocument();
    expect(firstBtn).toHaveTextContent("D");
    expect(screen.getByRole("button", { name: /Chord G\/B at 0:02, transposed A\/C#/i })).toBeInTheDocument();

    // Fallback quality glyphs render when roman.entries is empty (C -> ●, Am -> ▲, F#m7b5 -> ◆)
    expect(screen.getAllByText("●").length).toBeGreaterThan(0);
    expect(screen.getByText("▲")).toBeInTheDocument();
    expect(screen.getByText("◆")).toBeInTheDocument();

    // Shift+Enter triggers ReharmSandbox store openFor
    fireEvent.keyDown(firstBtn, { key: "Enter", shiftKey: true });
    expect(useReharmStore.getState().open).toBe(true);
    expect(useReharmStore.getState().chordIndex).toBe(0);
  });

  it("MusicalAnnouncer Level 3 '?'/'I' ducks masterGain to -12dB (0.251) and schedules recovery to 1.0, while Level 2 never ducks", () => {
    const ctx = acquireSharedAudioContext()!;
    const masterGain = getMasterGainNode()!;
    // MockGainNode in mockBrowserPrimitives omits readonly AudioNode.context; bind it so audioGraph reuses the same GainNode
    Object.defineProperty(masterGain, "context", { value: ctx, configurable: true });
    const setTargetSpy = vi.spyOn(masterGain.gain, "setTargetAtTime");
    const cancelSpy = vi.spyOn(masterGain.gain, "cancelScheduledValues");

    // Level 2 playback -> must emit polite barline announcement with ZERO ducking
    useAppStore.setState({ announcerLevel: 2 });
    usePlayerStore.setState({ isPlaying: true, currentTime: 0.25 });
    render(<MusicalAnnouncer />);
    expect(setTargetSpy).not.toHaveBeenCalled();

    // Level 3 '?' inquiry -> ducks to 0.251 then schedules recovery to 1.0 in [now+0.5, now+1.8]
    const nowBefore = ctx.currentTime;
    useAppStore.setState({ announcerLevel: 3 });
    fireEvent.keyDown(window, { key: "?" });

    expect(cancelSpy).toHaveBeenCalledTimes(1);
    expect(setTargetSpy).toHaveBeenNthCalledWith(1, 0.251, expect.any(Number), 0.05);
    expect(setTargetSpy).toHaveBeenNthCalledWith(2, 1.0, expect.any(Number), 0.15);
    const duckAt = setTargetSpy.mock.calls[0][1] as number;
    const recoverAt = setTargetSpy.mock.calls[1][1] as number;
    expect(duckAt).toBeGreaterThanOrEqual(nowBefore);
    expect(recoverAt - duckAt).toBeGreaterThanOrEqual(0.5);
    expect(recoverAt - duckAt).toBeLessThanOrEqual(1.8);
  });

  it("CagedFretboard and parseChordSymbol handle dim, aug, sus2, sus4, m7b5, and G/B slash chords", () => {
    expect(parseChordSymbol("Bdim").pitchClasses).toEqual(["B", "D", "F"]);
    expect(parseChordSymbol("Caug").pitchClasses).toEqual(["C", "E", "G#"]);
    expect(parseChordSymbol("Dsus2").pitchClasses).toEqual(["D", "E", "A"]);
    expect(parseChordSymbol("Gsus4").pitchClasses).toEqual(["G", "C", "D"]);
    expect(parseChordSymbol("F#m7b5").pitchClasses).toEqual(["F#", "A", "C", "E"]);
    expect(parseChordSymbol("G/B")).toMatchObject({ root: "G", bass: "B", isSlash: true });

    const onFretClick = vi.fn();
    render(<CagedFretboard chordName="G/B" onFretClick={onFretClick} />);
    expect(screen.getByText("Root (G)")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Fret string 4 fret 2" }));
    expect(onFretClick).toHaveBeenCalledWith(4, 2, 47);
  });

  it("PianoDiagram preserves 'Smoothness 100%' on initial single-chord render", () => {
    render(
      <PianoDiagram
        diagram={{ chord: "C", instrument: "piano", right_hand: ["C4", "E4", "G4"] }}
      />
    );
    expect(screen.getByText("Smoothness 100%")).toBeInTheDocument();
  });

  it("WebGpuVisualizer extractCircleOfFifthsChroma safely ignores out-of-range frequencies and zero params", () => {
    expect(Array.from(extractCircleOfFifthsChroma(new Uint8Array(0), 0, 0))).toEqual(
      new Array(12).fill(0)
    );
    const fftSize = 4096;
    const sampleRate = 44100;
    const bytes = new Uint8Array(fftSize / 2);
    // C4 = 261.63 Hz -> bin ~24 -> pc 0 -> CoF index 0
    bytes[Math.round((261.63 * fftSize) / sampleRate)] = 200;
    // G4 = 392.00 Hz -> bin ~36 -> pc 7 -> CoF index 1
    bytes[Math.round((392.0 * fftSize) / sampleRate)] = 255;
    const cof = extractCircleOfFifthsChroma(bytes, sampleRate, fftSize);
    expect(cof[CIRCLE_OF_FIFTHS_ORDER.indexOf(0)]).toBeGreaterThan(0.7);
    expect(cof[CIRCLE_OF_FIFTHS_ORDER.indexOf(7)]).toBeCloseTo(1.0, 2);
  });

  it("ModalDialog restores focus to trigger button when closed via Escape", () => {
    const Harness: React.FC = () => {
      const [open, setOpen] = React.useState(false);
      return (
        <div>
          <button type="button" onClick={() => setOpen(true)}>
            Open Modal
          </button>
          <ModalDialog isOpen={open} onClose={() => setOpen(false)} ariaLabel="Focus Restore Modal">
            <div>Inside</div>
          </ModalDialog>
        </div>
      );
    };
    render(<Harness />);
    const trigger = screen.getByRole("button", { name: "Open Modal" });
    trigger.focus();
    fireEvent.click(trigger);

    const dialog = screen.getByRole("dialog", { name: "Focus Restore Modal" });
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(trigger);
  });
});
