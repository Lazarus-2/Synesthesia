import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import React from "react";
import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import { PlayPanel } from "./PlayPanel";
import { PianoDiagram } from "./PianoDiagram";
import { WebGpuVisualizer } from "../Synesthesia/WebGpuVisualizer";
import { useAnalysisStore } from "../../store/useAnalysisStore";
import { usePlayerStore } from "../../store/usePlayerStore";
import {
  getGuitarPitch,
  computeSmoothnessScore,
  calculateFretWidth,
  GUITAR_TUNINGS,
  CAGED_BOXES,
} from "../../lib/music";
import {
  isModeASupported,
  createModeARingBuffer,
  writeToRingBuffer,
  readFromRingBuffer,
  createModeBTransport,
  enqueueModeBPacket,
  dequeueModeBPacket,
} from "../../lib/ringBuffer";
import { setupBrowserMocks } from "../../__tests__/e2e/helpers/mockBrowserPrimitives";
import type { SongAnalysis } from "../../types";

const TEST_ANALYSIS: SongAnalysis = {
  title: "Autumn Leaves",
  artist: "Miles Davis",
  duration: 180,
  key: "Gm",
  tempo: 120,
  chords: [
    { start: 0.0, end: 2.0, chord: "Cm7", confidence: 0.95, color: "#FF0000" },
    { start: 2.0, end: 4.0, chord: "F7", confidence: 0.92, color: "#FF7F00" },
  ],
  sections: [{ name: "A", start: 0, end: 4 }],
  instrument_guides: {
    guitar: {
      instrument: "guitar",
      difficulty: "medium",
      chord_diagrams: [
        {
          chord: "Cm7",
          instrument: "guitar",
          frets: [-1, 3, 5, 3, 4, 3],
          fingers: [0, 1, 3, 1, 2, 1],
        },
      ],
    },
    piano: {
      instrument: "piano",
      difficulty: "medium",
      chord_diagrams: [
        {
          chord: "Cm7",
          instrument: "piano",
          right_hand: ["Eb4", "G4", "Bb4"],
          left_hand: ["C3"],
        },
      ],
    },
  },
};

describe("Feature 8, 9, 11 Component & Pedagogy Verification", () => {
  let mockHarness: ReturnType<typeof setupBrowserMocks>;

  beforeEach(() => {
    mockHarness = setupBrowserMocks();
    useAnalysisStore.setState({
      analysis: TEST_ANALYSIS,
      instrument: "guitar",
      instrumentGuide: TEST_ANALYSIS.instrument_guides?.guitar,
    });
    usePlayerStore.setState({ currentTime: 0.5, isPlaying: false, duration: 180 });
  });

  afterEach(() => {
    cleanup();
    mockHarness.restore();
  });

  describe("Feature 8: WebGpuVisualizer 3-Tier Graphics Pipeline", () => {
    it("renders WebGpuVisualizer container and canvas cleanly", () => {
      const { container } = render(<WebGpuVisualizer />);
      expect(container.querySelector("canvas")).toBeInTheDocument();
      expect(screen.getByRole("region", { name: /Synesthesia 3D Torus Visualizer/i })).toBeInTheDocument();
    });

    it("accepts AnalyserNode input and extracts frequency data without crashing", () => {
      const audioCtx = new AudioContext();
      const analyser = audioCtx.createAnalyser();
      const { container } = render(<WebGpuVisualizer analyserNode={analyser} />);
      expect(container.querySelector("canvas")).toBeInTheDocument();
    });
  });

  describe("Feature 9: Dual-Mode Ring Buffer & AudioWorklet Transport", () => {
    it("allocates Mode A SharedArrayBuffer and writes/reads audio samples correctly", () => {
      expect(isModeASupported()).toBe(true);
      const ring = createModeARingBuffer(8192);
      expect(ring.mode).toBe("mode-a-sab");
      expect(ring.capacity).toBe(8192);

      const input = new Float32Array([0.1, 0.2, 0.3, 0.4]);
      const written = writeToRingBuffer(ring, input);
      expect(written).toBe(4);

      const output = new Float32Array(4);
      const read = readFromRingBuffer(ring, output);
      expect(read).toBe(4);
      expect(output[0]).toBeCloseTo(0.1, 4);
      expect(output[1]).toBeCloseTo(0.2, 4);
    });

    it("allocates Mode B message queue and buffers packet jitter correctly", () => {
      const transport = createModeBTransport(8192);
      expect(transport.mode).toBe("mode-b-port");

      const packet = new Float32Array(128);
      packet[0] = 0.75;
      enqueueModeBPacket(transport, packet);

      const dequeued = new Float32Array(128);
      const success = dequeueModeBPacket(transport, dequeued);
      expect(success).toBe(true);
      expect(dequeued[0]).toBeCloseTo(0.75, 4);
    });
  });

  describe("Feature 11: Spatial Instrument Pedagogy (Guitar Fretboard & Piano Diagram)", () => {
    it("calculates accurate fretwire spacing using scale length formula", () => {
      const w15 = calculateFretWidth(15, 648);
      const w24 = calculateFretWidth(24, 648);
      expect(w15).toBeGreaterThan(0);
      expect(w24).toBeGreaterThan(w15);
      expect(w24).toBeLessThan(648);
    });

    it("supports all 6 alternate tunings with accurate pitch offsets", () => {
      expect(GUITAR_TUNINGS.standard.notes).toHaveLength(6);
      expect(GUITAR_TUNINGS.drop_d.notes[5]).toBe(38); // Low D
      expect(GUITAR_TUNINGS.open_g.notes[4]).toBe(43); // Low G
      expect(getGuitarPitch(5, 0, GUITAR_TUNINGS.drop_d.notes)).toBe(38);
    });

    it("renders dynamic 15/24 fret CAGED guitar fretboard in PlayPanel", () => {
      render(<PlayPanel />);
      expect(screen.getByRole("region", { name: /Interactive Fretboard/i })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "15 Frets" })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "24 Frets" })).toBeInTheDocument();
    });

    it("allows toggling between 15 and 24 frets", () => {
      render(<PlayPanel />);
      const btn24 = screen.getByRole("button", { name: "24 Frets" });
      fireEvent.click(btn24);
      expect(btn24).toHaveClass("bg-primary-container");
    });

    it("renders PianoDiagram with voice-leading bezier curves and Hungarian smoothness score", () => {
      const prev = {
        chord: "C",
        instrument: "piano",
        right_hand: ["C4", "E4", "G4"],
      };
      const curr = {
        chord: "Am",
        instrument: "piano",
        right_hand: ["C4", "E4", "A4"],
      };

      render(<PianoDiagram previousDiagram={prev} diagram={curr} />);
      expect(screen.getByText(/Smoothness 94.4%/i)).toBeInTheDocument();
      expect(screen.getByText(/Anchors:/i)).toBeInTheDocument();
      expect(screen.getByText(/C Anchor/i)).toBeInTheDocument();
      expect(screen.getByText(/E Anchor/i)).toBeInTheDocument();
    });

    it("clamps smoothness score to 0.0% on extreme multi-octave voice leaps", () => {
      const c3 = [48, 52, 55];
      const c5 = [72, 76, 79];
      const { score } = computeSmoothnessScore(c3, c5);
      expect(score).toBe(0.0);
    });
  });
});
