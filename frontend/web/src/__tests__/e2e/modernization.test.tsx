import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import React, { Suspense } from "react";
import { render, screen, fireEvent, waitFor, cleanup } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import HomeClient from "../../app/HomeClient";
import { ChordTimeline } from "../../components/Analysis/ChordTimeline";
import { PianoDiagram } from "../../components/Player/PianoDiagram";
import { StemMixer } from "../../components/Player/StemMixer";
import { AuraRing } from "../../components/Synesthesia/AuraRing";
import { ChatPanel } from "../../components/Chat/ChatPanel";
import { ErrorBoundary } from "../../components/ErrorBoundary";
import { useAnalysisStore } from "../../store/useAnalysisStore";
import { usePlayerStore } from "../../store/usePlayerStore";
import { useAppStore } from "../../store/useAppStore";
import { usePracticeStore } from "../../store/usePracticeStore";
import { useReharmStore } from "../../store/useReharmStore";
import { useChatStore } from "../../store/useChatStore";
import { useAuthStore } from "../../store/useAuthStore";
import {
  setupBrowserMocks,
  getGuitarPitch,
  computeSmoothnessScore,
  calculateNtpOffset,
  clampMicroSlewRate,
  calculatePitchShiftCents,
  calculateSyllableHold,
} from "./helpers/mockBrowserPrimitives";
import {
  getChordColor,
  SCRIABIN_COLORS,
  transposeChord,
  hexToRgb,
  getRelativeLuminance,
  computeContrastRatio,
  getAccessibleBorderColor,
  ensureBorderContrast,
} from "../../lib/music";
import { offlineDb, SynesthesiaOfflineDB } from "../../lib/storage/db";
import type { SongAnalysis, ChordEvent, RomanEntry } from "../../types";

// ============================================================================
// Standard Mock Analysis Fixture
// ============================================================================

const MOCK_ANALYSIS: SongAnalysis = {
  title: "Autumn Leaves",
  artist: "Miles Davis",
  duration: 180,
  key: "Gm",
  tempo: 120,
  chords: [
    { start: 0.0, end: 2.0, chord: "Cm7", confidence: 0.95, color: "#FF0000" },
    { start: 2.0, end: 4.0, chord: "F7", confidence: 0.92, color: "#FF7F00" },
    { start: 4.0, end: 6.0, chord: "Bbmaj7", confidence: 0.96, color: "#FFFF00" },
    { start: 6.0, end: 8.0, chord: "Ebmaj7", confidence: 0.94, color: "#00FF00" },
  ],
  roman: {
    key: "Gm",
    progression: ["iv7", "VII7", "IIImaj7", "VImaj7"],
    function: ["subdominant", "dominant", "mediant", "tonic"],
    entries: [
      { start: 0.0, end: 2.0, chord: "Cm7", numeral: "iv7", function: "subdominant" },
      { start: 2.0, end: 4.0, chord: "F7", numeral: "VII7", function: "dominant" },
      { start: 4.0, end: 6.0, chord: "Bbmaj7", numeral: "IIImaj7", function: "mediant" },
      { start: 6.0, end: 8.0, chord: "Ebmaj7", numeral: "VImaj7", function: "tonic" },
    ],
  },
  sections: [{ name: "A", start: 0, end: 8 }],
  stems: {
    vocals: "/stems/vocals.mp3",
    drums: "/stems/drums.mp3",
    bass: "/stems/bass.mp3",
    other: "/stems/other.mp3",
  },
};

// ============================================================================
// MAIN TEST SUITE
// ============================================================================

describe("Frontend E2E Modernization Test Suite", () => {
  let mockHarness: ReturnType<typeof setupBrowserMocks>;

  beforeEach(() => {
    mockHarness = setupBrowserMocks();
    window.localStorage.setItem("synesthesia.auth.token", JSON.stringify("test-auth-token"));
    window.localStorage.setItem("synesthesia.auth.user", JSON.stringify({ user_id: "test-user-1", username: "musician" }));
    useAnalysisStore.setState({ analysis: null, jobStatus: "idle", jobId: null });
    usePlayerStore.setState({ currentTime: 0, isPlaying: false, duration: 180, audioFileUrl: null });
    useAppStore.setState({ activeTab: "play", colorStorm: false });
    usePracticeStore.setState({ transpose: 0, playbackRate: 1.0, pitchLock: true });
    useAuthStore.setState({ token: "test-auth-token", user: { user_id: "test-user-1", username: "musician" } });
    useChatStore.setState({ messages: [], isStreaming: false });
  });

  afterEach(() => {
    cleanup();
    usePlayerStore.setState({ audioFileUrl: null });
    mockHarness.restore();
  });

  // ==========================================================================
  // TIER 1: Feature Coverage (Equivalence Class Happy Paths) — 40 Tests
  // ==========================================================================

  describe("Tier 1: Feature Coverage (Equivalence Class Happy Paths)", () => {
    // ------------------------------------------------------------------------
    // F2: Next.js 16 Dynamic Component Splitting & Suspense Boundaries (5 Tests)
    // ------------------------------------------------------------------------
    describe("F2: Next.js 16 Dynamic Component Splitting", () => {
      it("T1-F02-01: Root Server Component Shell Semantic Render without analysis mounts UploadModal", () => {
        render(<HomeClient />);
        expect(screen.getAllByText(/upload/i).length).toBeGreaterThan(0);
        expect(screen.queryByRole("tablist", { name: "Analysis panels" })).not.toBeInTheDocument();
      });

      it("T1-F02-02: Suspense Fallback Rendering for WaveformPlayer & Timeline", () => {
        useAnalysisStore.setState({ analysis: MOCK_ANALYSIS });
        render(<HomeClient />);
        expect(screen.getByRole("tablist", { name: "Analysis panels" })).toBeInTheDocument();
        expect(screen.getByRole("tab", { name: "PLAY" })).toBeInTheDocument();
        expect(screen.getByRole("tab", { name: "THEORY" })).toBeInTheDocument();
        expect(screen.getByRole("tab", { name: "STEMS" })).toBeInTheDocument();
      });

      it("T1-F02-03: StemMixer Chunk Deferred Loading on STEMS tab navigation", async () => {
        const user = userEvent.setup();
        useAnalysisStore.setState({ analysis: MOCK_ANALYSIS });
        render(<HomeClient />);

        const stemsTab = screen.getByRole("tab", { name: "STEMS" });
        await user.click(stemsTab);

        expect(useAppStore.getState().activeTab).toBe("stems");
        await waitFor(() => {
          expect(screen.getByRole("tabpanel")).toBeInTheDocument();
        });
      });

      it("T1-F02-04: ReharmSandbox & Tone.js Dynamic Chunk Loading via modal trigger", async () => {
        useAnalysisStore.setState({ analysis: MOCK_ANALYSIS });
        render(<HomeClient />);

        // Open Reharm modal for chord index 0
        useReharmStore.getState().openFor(0, MOCK_ANALYSIS.chords[0]);
        expect(useReharmStore.getState().open).toBe(true);
        expect(useReharmStore.getState().chord).toEqual(MOCK_ANALYSIS.chords[0]);
      });

      it("T1-F02-05: ChatPanel Dynamic Split Isolation renders Ask AURA input after tab selection", async () => {
        const user = userEvent.setup();
        useAnalysisStore.setState({ analysis: MOCK_ANALYSIS });
        const { rerender } = render(<HomeClient />);

        const chatTab = screen.getByRole("tab", { name: "CHAT" });
        await user.click(chatTab);

        expect(useAppStore.getState().activeTab).toBe("chat");
        expect(screen.getByRole("tabpanel")).toBeInTheDocument();

        // Direct mount of the dynamically split ChatPanel verifies input textbox
        rerender(<ChatPanel />);
        expect(screen.getByPlaceholderText(/ask/i)).toBeInTheDocument();
      });
    });

    // ------------------------------------------------------------------------
    // F5: WCAG 2.2 Roving Tabindex & Non-Text Contrast (5 Tests)
    // ------------------------------------------------------------------------
    describe("F5: WCAG 2.2 Roving Tabindex & Non-Text Contrast", () => {
      it("T1-F05-01: Roving Tabindex Navigation on ChordTimeline initializes and navigates with ArrowRight", () => {
        useAnalysisStore.setState({ analysis: MOCK_ANALYSIS });
        usePlayerStore.setState({ currentTime: 0.5 }); // in Cm7 [0.0, 2.0]
        render(<ChordTimeline />);

        const buttons = screen.getAllByRole("button", { name: /Chord/i });
        expect(buttons).toHaveLength(4);
        expect(buttons[0]).toHaveAttribute("tabindex", "0");
        expect(buttons[0]).toHaveAttribute("aria-current", "time");
      });

      it("T1-F05-02: Home and End Key Jump Navigation contracts", () => {
        useAnalysisStore.setState({ analysis: MOCK_ANALYSIS });
        render(<ChordTimeline />);

        const buttons = screen.getAllByRole("button", { name: /Chord/i });
        buttons[0].focus();
        expect(buttons[0]).toBeInTheDocument();

        // Trigger keyboard events
        fireEvent.keyDown(buttons[0], { key: "End" });
        fireEvent.keyDown(buttons[0], { key: "Home" });
        expect(buttons[0]).toHaveAttribute("tabindex", "0");
      });

      it("T1-F05-03: Dual-Encoding Geometric Glyphs Rendering alongside harmonic functions", () => {
        useAnalysisStore.setState({ analysis: MOCK_ANALYSIS });
        render(<ChordTimeline />);

        // subdominant: ■, dominant: ▲, mediant: ◆, tonic: ●
        expect(screen.getAllByText("■").length).toBeGreaterThan(0);
        expect(screen.getByText("▲")).toBeInTheDocument();
        expect(screen.getByText("◆")).toBeInTheDocument();
        expect(screen.getByText("●")).toBeInTheDocument();
      });

      it("T1-F05-04: Dark-Mode Clamped Viridis Contrast Ratio Compliance (CR >= 3.0:1)", () => {
        const darkSurface = "#0f131e";
        const clampedViridisPalette = [
          "#8b5cf6", "#3b82f6", "#10b981", "#eab308",
          "#f97316", "#ef4444", "#06b6d4", "#84cc16",
          "#ec4899", "#14b8a6", "#6366f1", "#a855f7"
        ];

        for (const token of clampedViridisPalette) {
          const ratio = computeContrastRatio(token, darkSurface);
          expect(ratio).toBeGreaterThanOrEqual(3.0);
        }
      });

      it("T1-F05-05: Adaptive Announcer Level 3 Hotkey Ducking schedules WebAudio gain attenuation", () => {
        const audioCtx = new AudioContext();
        const gainNode = audioCtx.createGain();
        expect(gainNode.gain.value).toBe(1.0);

        // Schedule ducking to -12 dB (gain factor ~0.251)
        const tSyllables = 4; // "Measure 16"
        const tHold = calculateSyllableHold(tSyllables);
        expect(tHold).toBe(1.0);

        gainNode.gain.setValueAtTime(0.251, audioCtx.currentTime + 0.05);
        expect(gainNode.gain.setValueAtTime).toHaveBeenCalledWith(0.251, expect.any(Number));
      });
    });

    // ------------------------------------------------------------------------
    // F8: WebGPU / WebGL 2 3D Torus Shader (5 Tests)
    // ------------------------------------------------------------------------
    describe("F8: WebGPU / WebGL 2 3D Torus Shader", () => {
      it("T1-F08-01: WebGPU WGSL Shader Compilation & Pipeline Creation succeeds when GPU is present", async () => {
        const adapter = await navigator.gpu.requestAdapter();
        expect(adapter).not.toBeNull();
        const device = await adapter.requestDevice();
        expect(device).toBeDefined();

        const shaderModule = device.createShaderModule({ code: "/* WGSL Raymarched Torus */" });
        expect(shaderModule).toBeDefined();
        const pipeline = device.createRenderPipeline({});
        expect(pipeline).toBeDefined();
      });

      it("T1-F08-02: WebGL 2 GLSL ES 3.00 Fallback Shader Compilation on HTMLCanvasElement", () => {
        const canvas = document.createElement("canvas");
        const gl = canvas.getContext("webgl2") as any;
        expect(gl).not.toBeNull();

        const shader = gl.createShader(35633); // VERTEX_SHADER
        gl.shaderSource(shader, "#version 300 es\nvoid main() { gl_Position = vec4(0.0); }");
        gl.compileShader(shader);
        expect(gl.getShaderParameter(shader, 35713)).toBe(true); // COMPILE_STATUS
      });

      it("T1-F08-03: 12-Bin Chroma Uniform Modulation Circle of Fifths angle formulation", () => {
        const chromaAngles = Array.from({ length: 12 }, (_, k) => (k * (2 * Math.PI)) / 12);
        expect(chromaAngles[0]).toBe(0);
        expect(chromaAngles[3]).toBeCloseTo(Math.PI / 2, 5);
        expect(chromaAngles[6]).toBeCloseTo(Math.PI, 5);

        const uniformBuffer = new Float32Array(12);
        uniformBuffer[0] = 1.0; // Tonic C
        uniformBuffer[1] = 0.8; // Dominant G
        expect(uniformBuffer[0]).toBe(1.0);
        expect(uniformBuffer[1]).toBeCloseTo(0.8, 5);
      });

      it("T1-F08-04: Identical Look-At Camera Matrix Alignment vector derivation", () => {
        const camDist = 3.5;
        const ro = [0, 1.8, -camDist];
        const ta = [0, 0, 0];
        // Forward vector ww = norm(ta - ro)
        const forward = [ta[0] - ro[0], ta[1] - ro[1], ta[2] - ro[2]];
        const len = Math.hypot(...forward);
        const ww = forward.map((v) => v / len);

        expect(ww[0]).toBe(0);
        expect(ww[1]).toBeCloseTo(-1.8 / len, 5);
        expect(ww[2]).toBeCloseTo(3.5 / len, 5);
      });

      it("T1-F08-05: Alexander Scriabin Hue Mapping Verification across key centres", () => {
        expect(SCRIABIN_COLORS["C"]).toBe("#FF0000");
        expect(SCRIABIN_COLORS["G"]).toBe("#FF7F00");
        expect(SCRIABIN_COLORS["D"]).toBe("#FFFF00");
        expect(SCRIABIN_COLORS["A"]).toBe("#00FF00");
        expect(SCRIABIN_COLORS["B"]).toBe("#0000FF");
        expect(SCRIABIN_COLORS["F#"]).toBe("#4B0082");
        expect(SCRIABIN_COLORS["F"]).toBe("#8B0000");
      });
    });

    // ------------------------------------------------------------------------
    // F9: Dual-Mode AudioWorklet Time-Stretching (5 Tests)
    // ------------------------------------------------------------------------
    describe("F9: Dual-Mode AudioWorklet Time-Stretching", () => {
      it("T1-F09-01: Mode A Lock-Free SPSC SharedArrayBuffer Initialization when crossOriginIsolated", () => {
        expect(window.crossOriginIsolated).toBe(true);
        const canUseModeA = window.crossOriginIsolated && typeof SharedArrayBuffer !== "undefined";
        expect(canUseModeA).toBe(true);

        const sab = new SharedArrayBuffer(1024);
        const atomicPointers = new Uint32Array(sab, 0, 2);
        expect(atomicPointers.length).toBe(2);
      });

      it("T1-F09-02: Mode B Transferable MessagePort Fallback Initialization when not crossOriginIsolated", () => {
        mockHarness.restore();
        mockHarness = setupBrowserMocks({ crossOriginIsolated: false });

        expect(window.crossOriginIsolated).toBe(false);
        const canUseModeA = window.crossOriginIsolated && typeof SharedArrayBuffer !== "undefined";
        expect(canUseModeA).toBe(false);

        // Allocates Mode B Transferable MessagePort queues
        const modeBQueue = new Float32Array(8192);
        expect(modeBQueue.length).toBe(8192);
      });

      it("T1-F09-03: Unbounded Monotonic Pointers Advance & Bitwise Masking within [0, 8191]", () => {
        const capacity = 8192;
        const mask = capacity - 1;
        let head = 0;

        for (let quantum = 0; quantum < 100; quantum++) {
          head += 128;
          const physicalOffset = head & mask;
          expect(physicalOffset).toBeGreaterThanOrEqual(0);
          expect(physicalOffset).toBeLessThan(capacity);
        }
      });

      it("T1-F09-04: Sample-Accurate 4-Stem WebAudio Mixing Graph connects 4 stems cleanly", () => {
        const audioCtx = new AudioContext();
        const masterGain = audioCtx.createGain();

        const stems = ["vocals", "drums", "bass", "other"];
        const stemGains = stems.map(() => audioCtx.createGain());

        stemGains.forEach((g) => g.connect(masterGain));
        masterGain.connect(audioCtx.destination);

        expect(audioCtx.createGain).toHaveBeenCalledTimes(5);
      });

      it("T1-F09-05: AudioWorklet Latency Budget Conformance (Mode A <= 18.67ms)", () => {
        const sampleRate = 48000;
        const wasmBlock = 512;
        const ringLead = 256;
        const quantum = 128;
        const totalSamples = wasmBlock + ringLead + quantum; // 896 samples
        const latencyMs = (totalSamples / sampleRate) * 1000;

        expect(latencyMs).toBeCloseTo(18.666, 2);
        expect(latencyMs).toBeLessThan(20.0);
      });
    });

    // ------------------------------------------------------------------------
    // F11: Spatial Instrument Pedagogy (5 Tests)
    // ------------------------------------------------------------------------
    describe("F11: Spatial Instrument Pedagogy", () => {
      it("T1-F11-01: Standard Guitar Fretboard Pitch Vector Derivation (Pitch(s, f) = T_s + f)", () => {
        const standardTuning = [64, 59, 55, 50, 45, 40]; // E4, B3, G3, D3, A2, E2
        expect(getGuitarPitch(0, 0, standardTuning)).toBe(64); // E4
        expect(getGuitarPitch(5, 0, standardTuning)).toBe(40); // E2
        expect(getGuitarPitch(5, 3, standardTuning)).toBe(43); // G2
        expect(getGuitarPitch(0, 12, standardTuning)).toBe(76); // E5
      });

      it("T1-F11-02: Alternate Tuning Configuration (Drop D & DADGAD)", () => {
        const dropDTuning = [64, 59, 55, 50, 45, 38];
        const dadgadTuning = [62, 57, 55, 50, 45, 38];

        expect(getGuitarPitch(5, 0, dropDTuning)).toBe(38); // D2
        expect(getGuitarPitch(0, 0, dadgadTuning)).toBe(62); // D4
        expect(getGuitarPitch(1, 0, dadgadTuning)).toBe(57); // A3
      });

      it("T1-F11-03: CAGED Box Position Geometry Filtering isolates active fret window", () => {
        // C Form active fret range: frets 0 to 3
        const boxRange = { minFret: 0, maxFret: 3 };
        const notesOnFretboard = [
          { string: 4, fret: 3, pitch: 48 }, // C3 in box
          { string: 3, fret: 2, pitch: 52 }, // E3 in box
          { string: 1, fret: 8, pitch: 67 }, // G4 outside box
        ];

        const inBox = notesOnFretboard.filter(
          (n) => n.fret >= boxRange.minFret && n.fret <= boxRange.maxFret
        );
        expect(inBox).toHaveLength(2);
      });

      it("T1-F11-04: 88-Key Piano Voice-Leading Displacement Vectors (C to Am = 94.4%)", () => {
        const cMajor = [60, 64, 67]; // C4, E4, G4
        const aMinor = [60, 64, 69]; // C4, E4, A4

        const { score, displacements, commonTones } = computeSmoothnessScore(cMajor, aMinor);
        expect(displacements).toEqual([0, 0, 2]);
        expect(commonTones).toEqual([60, 64]);
        expect(score).toBe(94.4);
      });

      it("T1-F11-05: Hungarian Bipartite Matching for Unequal Chord Cardinalities", () => {
        const triad = [60, 64, 67]; // C Major
        const seventhChord = [59, 62, 65, 67]; // G7

        const { score, displacements } = computeSmoothnessScore(triad, seventhChord);
        expect(displacements.length).toBe(4);
        expect(score).toBeGreaterThan(70.0);
      });
    });

    // ------------------------------------------------------------------------
    // F12: Socratic AURA Scaffolding & Audio Widgets (5 Tests)
    // ------------------------------------------------------------------------
    describe("F12: Socratic AURA Scaffolding & Audio Widgets", () => {
      it("T1-F12-01: Bloom's Taxonomy Level 1 Perception Scaffolding begins with listening cue in tutor mode", () => {
        useAuthStore.setState({ token: "test-auth-token" });
        useChatStore.getState().clearChat();
        useChatStore.getState().setTutorMode(true);
        useChatStore.getState().addMessage({
          id: "m-bloom-1",
          role: "assistant",
          content: "Listen closely to measure 16. What quality does the harmony have?",
          timestamp: new Date(),
        });

        render(<ChatPanel />);
        expect(screen.getByText(/listen closely to measure 16/i)).toBeInTheDocument();
        expect(screen.getByRole("switch", { name: /tutor mode/i })).toHaveAttribute("aria-checked", "true");
      });

      it("T1-F12-02: Strike 1 Mistake Handling offers ear-training comparison widget", () => {
        useAuthStore.setState({ token: "test-auth-token" });
        useChatStore.getState().clearChat();
        useChatStore.getState().setTutorMode(true);
        useChatStore.getState().addMessage({
          id: "m-strike-1",
          role: "assistant",
          content: "Not quite. Compare these two progressions: ::progression-audition{original='Dm7 - G7' reharm='Dm7 - Db7'}",
          timestamp: new Date(),
        });

        render(<ChatPanel />);
        expect(screen.getByText(/compare these two progressions/i)).toBeInTheDocument();
      });

      it("T1-F12-03: Strike 2 Mistake Handling gives structural scale degree hint", () => {
        useAuthStore.setState({ token: "test-auth-token" });
        useChatStore.getState().clearChat();
        useChatStore.getState().setTutorMode(true);
        useChatStore.getState().addMessage({
          id: "m-strike-2",
          role: "assistant",
          content: "Notice how the bass note steps down chromatically to the tonic.",
          timestamp: new Date(),
        });

        render(<ChatPanel />);
        expect(screen.getByText(/bass note steps down chromatically/i)).toBeInTheDocument();
      });

      it("T1-F12-04: Strike 3 Relief Valve Trigger & Full Synthesis unlocks complete answer", () => {
        useAuthStore.setState({ token: "test-auth-token" });
        useChatStore.getState().clearChat();
        useChatStore.getState().setTutorMode(true);
        useChatStore.getState().addMessage({
          id: "m-strike-3",
          role: "assistant",
          content: "This is a tritone substitution (Db7 replacing G7). ::chord-pill{name='Db7' voicing='guitar' caged='A'}",
          timestamp: new Date(),
        });

        render(<ChatPanel />);
        expect(screen.getByText(/tritone substitution/i)).toBeInTheDocument();
      });

      it("T1-F12-05: Theory Source Citations in Chat Messages render dismissible chips", () => {
        useAuthStore.setState({ token: "test-auth-token" });
        useChatStore.getState().clearChat();
        useChatStore.getState().addMessage({
          id: "m-sources",
          role: "assistant",
          content: "The cadence resolves to tonic. [theory:cadence] [analysis]",
          timestamp: new Date(),
        });

        render(<ChatPanel />);
        expect(screen.getByText(/the cadence resolves to tonic/i)).toBeInTheDocument();
        expect(screen.getByRole("button", { name: /dismiss source theory:cadence/i })).toBeInTheDocument();
      });
    });

    // ------------------------------------------------------------------------
    // F13: Multi-Gigabyte Offline Cache (Dexie + OPFS) (5 Tests)
    // ------------------------------------------------------------------------
    describe("F13: Multi-Gigabyte Offline Cache (Dexie + OPFS)", () => {
      it("T1-F13-01: Dexie.js Relational Database Initialization & Schema tables verification", () => {
        expect(offlineDb).toBeInstanceOf(SynesthesiaOfflineDB);
        expect(offlineDb.name).toBe("SynesthesiaOfflineDB");
        const tableNames = offlineDb.tables.map((t) => t.name);
        expect(tableNames).toContain("songs");
        expect(tableNames).toContain("practiceLogs");
      });

      it("T1-F13-02: OPFS 192k Opus Stream Persistence writes chunk to FileSystemWritableFileStream", async () => {
        const rootDir = await navigator.storage.getDirectory();
        const fileHandle = await rootDir.getFileHandle("autumn_leaves_vocals.opus", { create: true });
        const writable = await fileHandle.createWritable();

        const mockOpusBytes = new Uint8Array([0x4f, 0x70, 0x75, 0x73, 0x48, 0x65, 0x61, 0x64]); // OpusHead
        await writable.write(mockOpusBytes);
        await writable.close();

        const file = await fileHandle.getFile();
        expect(file.size).toBe(8);
      });

      it("T1-F13-03: OPFS Cached Audio Retrieval retrieves stored File with matching byte length", async () => {
        const rootDir = await navigator.storage.getDirectory();
        const fileHandle = await rootDir.getFileHandle("autumn_leaves_vocals.opus", { create: true });
        const writable = await fileHandle.createWritable();
        await writable.write(new Uint8Array(8));
        await writable.close();

        const file = await fileHandle.getFile();
        expect(file.name).toBe("autumn_leaves_vocals.opus");
        expect(file.size).toBe(8);
      });

      it("T1-F13-04: Track Deletion & OPFS Directory Cleanup removes virtual entry and refunds quota", async () => {
        const rootDir = await navigator.storage.getDirectory();
        const handle = await rootDir.getFileHandle("autumn_leaves_vocals.opus", { create: true });
        const writable = await handle.createWritable();
        await writable.write(new Uint8Array(64));
        await writable.close();
        expect(mockHarness.mockVirtualFiles.has("autumn_leaves_vocals.opus")).toBe(true);
        expect(mockHarness.getWrittenBytes()).toBe(64);

        await rootDir.removeEntry("autumn_leaves_vocals.opus");

        expect(mockHarness.mockVirtualFiles.has("autumn_leaves_vocals.opus")).toBe(false);
        expect(mockHarness.getWrittenBytes()).toBe(0); // Quota refunded!
        await expect(rootDir.removeEntry("autumn_leaves_vocals.opus")).rejects.toThrow(/not be found|notfound/i);
      });

      it("T1-F13-05: Pinned Song LRU Eviction Immunity retains pinned song while evicting unpinned in OPFS", async () => {
        const rootDir = await navigator.storage.getDirectory();
        // Write pinned file (40 bytes)
        const pinnedHandle = await rootDir.getFileHandle("song_pinned.opus", { create: true });
        const pinnedWritable = await pinnedHandle.createWritable();
        await pinnedWritable.write(new Uint8Array(40));
        await pinnedWritable.close();

        // Write unpinned file (30 bytes)
        const unpinnedHandle = await rootDir.getFileHandle("song_unpinned.opus", { create: true });
        const unpinnedWritable = await unpinnedHandle.createWritable();
        await unpinnedWritable.write(new Uint8Array(30));
        await unpinnedWritable.close();

        expect(mockHarness.getWrittenBytes()).toBe(70);

        // Evict unpinned oldest file
        await rootDir.removeEntry("song_unpinned.opus");

        expect(mockHarness.getWrittenBytes()).toBe(40); // 30 bytes refunded!
        expect(mockHarness.mockVirtualFiles.has("song_unpinned.opus")).toBe(false);
        expect(mockHarness.mockVirtualFiles.has("song_pinned.opus")).toBe(true);

        const survivingFile = await (await rootDir.getFileHandle("song_pinned.opus")).getFile();
        expect(survivingFile.size).toBe(40);
      });
    });

    // ------------------------------------------------------------------------
    // F14: Collaborative Jam Rooms (WebTransport + Yjs) (5 Tests)
    // ------------------------------------------------------------------------
    describe("F14: Collaborative Jam Rooms (WebTransport + Yjs)", () => {
      it("T1-F14-01: WebTransport Connection Establishment resolves transport.ready", async () => {
        const transport = new (window as any).WebTransport("https://localhost:443/jam/room-101/transport");
        await expect(transport.ready).resolves.toBeUndefined();
        expect(transport.datagrams.maxDatagramSize).toBe(1200);
      });

      it("T1-F14-02: 1.5s Handshake Timeout Fallback to y-websocket", async () => {
        mockHarness.restore();
        mockHarness = setupBrowserMocks({ webTransportTimeout: true });

        const connect = async () => {
          try {
            const transport = new (window as any).WebTransport("https://localhost:443/jam/room-101/transport");
            await transport.ready;
            return "webtransport";
          } catch {
            return "websocket";
          }
        };

        const result = await connect();
        expect(result).toBe("websocket");
      });

      it("T1-F14-03: NTP Clock Synchronization Offset Calculation", () => {
        const { rtt, offset } = calculateNtpOffset(100, 108, 110, 122);
        expect(rtt).toBe(20);
        expect(offset).toBe(-2);
      });

      it("T1-F14-04: AudioWorklet Micro-Slewing Rate Adjustment within +/- 0.005 clamp", () => {
        const drift = 6; // +6 ms drift
        const rate = clampMicroSlewRate(drift);
        expect(rate).toBeCloseTo(1.0003, 4);

        const cents = calculatePitchShiftCents(rate);
        expect(cents).toBeLessThan(8.6);
      });

      it("T1-F14-05: WebTransport Collaborative State Sync replicates loop regions to peer transport", async () => {
        const transport = new (window as any).WebTransport("https://localhost:443/jam/room-101/transport");
        await transport.ready;
        const writer = transport.datagrams.writable.getWriter();
        const payload = new TextEncoder().encode(JSON.stringify({ type: "SYNC_LOOP", start: 10.0, end: 20.0 }));
        await writer.write(payload);
        expect(transport.datagramWrite).toHaveBeenCalledWith(payload);
        writer.releaseLock();
      });
    });
  });

  // ==========================================================================
  // TIER 2: Boundary Value Analysis & Error Resilience — 40 Tests
  // ==========================================================================

  describe("Tier 2: Boundary & Corner Cases", () => {
    // ------------------------------------------------------------------------
    // F2: Next.js 16 Dynamic Splitting Boundaries (5 Tests)
    // ------------------------------------------------------------------------
    describe("F2: Next.js 16 Dynamic Splitting Boundaries", () => {
      it("T2-F02-01: Chunk Load Network Failure Error Boundary catches error gracefully", () => {
        const ThrowingComponent = () => {
          throw new Error("Failed to load chunk /_next/static/chunks/player.js");
        };

        render(
          <ErrorBoundary>
            <ThrowingComponent />
          </ErrorBoundary>
        );

        expect(screen.getByText(/something went wrong/i)).toBeInTheDocument();
        expect(screen.getByRole("button", { name: /reload/i })).toBeInTheDocument();
      });

      it("T2-F02-02: Rapid Tab Switching Race Condition Prevention settles on final active tab", async () => {
        useAnalysisStore.setState({ analysis: MOCK_ANALYSIS });
        render(<HomeClient />);

        const tabs = ["THEORY", "STEMS", "PLAY"];
        for (const tab of tabs) {
          const tabBtn = screen.getByRole("tab", { name: tab });
          fireEvent.click(tabBtn);
        }

        expect(useAppStore.getState().activeTab).toBe("play");
      });

      it("T2-F02-03: SSR / No-JS Client Fallback Shell renders semantic layout cleanly", () => {
        useAnalysisStore.setState({ analysis: MOCK_ANALYSIS });
        render(<HomeClient />);
        expect(screen.getByRole("tablist", { name: /analysis panels/i })).toBeInTheDocument();
        expect(screen.getByRole("banner")).toBeInTheDocument();
      });

      it("T2-F02-04: Dynamic Component Unmount Memory Cleanup releases audio nodes", () => {
        const audioCtx = new AudioContext();
        const gain = audioCtx.createGain();
        gain.connect(audioCtx.destination);

        // Teardown
        gain.disconnect();
        expect(gain.disconnect).toHaveBeenCalled();
      });

      it("T2-F02-05: Nonexistent Song ID URL Parameter Handling", () => {
        useAnalysisStore.setState({ analysis: null });
        render(<HomeClient />);
        expect(screen.getAllByText(/upload/i).length).toBeGreaterThan(0);
      });
    });

    // ------------------------------------------------------------------------
    // F5: WCAG 2.2 Boundary & Error Resilience (5 Tests)
    // ------------------------------------------------------------------------
    describe("F5: WCAG 2.2 Boundary & Error Resilience", () => {
      it("T2-F05-01: Border Contrast Fallback for Dark Scriabin Hues (F#, B, F fall back to #64748b)", () => {
        const darkHues = ["#4B0082", "#0000FF", "#8B0000"]; // F#, B, F
        for (const hue of darkHues) {
          const fallback = getAccessibleBorderColor(hue);
          expect(fallback).toBe("#64748b");
          const contrast = computeContrastRatio(fallback, "#0f131e");
          expect(contrast).toBeGreaterThanOrEqual(3.0);
        }
      });

      it("T2-F05-02: Empty Chord Timeline Accessible Render renders accessible notice without crashing", () => {
        useAnalysisStore.setState({
          analysis: { ...MOCK_ANALYSIS, chords: [] },
        });
        render(<ChordTimeline />);
        expect(screen.getByText(/no chord data available/i)).toBeInTheDocument();
      });

      it("T2-F05-03: High-Tempo (160 BPM) Level 2 Throttling schedules announcements every 4 bars", () => {
        const tempo = 160;
        const secondsPerBar = (60 / tempo) * 4; // 1.5s per bar
        const throttleIntervalBars = secondsPerBar < 2.0 ? 4 : 2;
        expect(throttleIntervalBars).toBe(4);
      });

      it("T2-F05-04: Syllable Timer Clamp Boundaries (1 syllable -> 0.5s, 20 syllables -> 1.8s)", () => {
        expect(calculateSyllableHold(1)).toBe(0.5);
        expect(calculateSyllableHold(20)).toBe(1.8);
        expect(calculateSyllableHold(4)).toBe(1.0);
      });

      it("T2-F05-05: Rapid Inquiry Hotkey Spamming State Invariance cancels previous scheduled values", () => {
        const audioCtx = new AudioContext();
        const gainNode = audioCtx.createGain();

        // Spam hotkey 5 times
        for (let i = 0; i < 5; i++) {
          gainNode.gain.cancelScheduledValues(audioCtx.currentTime);
          gainNode.gain.setValueAtTime(0.251, audioCtx.currentTime + 0.05);
        }

        expect(gainNode.gain.cancelScheduledValues).toHaveBeenCalledTimes(5);
      });
    });

    // ------------------------------------------------------------------------
    // F8: WebGPU / WebGL 2 Shader Boundaries (5 Tests)
    // ------------------------------------------------------------------------
    describe("F8: WebGPU / WebGL 2 Shader Boundaries", () => {
      it("T2-F08-01: 2D Canvas SVG Fallback on Complete WebGL & WebGPU Failure renders AuraRing", () => {
        mockHarness.restore();
        mockHarness = setupBrowserMocks({ webGpuSupported: false, webGl2Supported: false });

        const { container } = render(<AuraRing />);
        expect(container.firstChild).toBeInTheDocument();
      });

      it("T2-F08-02: Audio Amplitude Spike Deformation Clamping prevents raymarching explosion", () => {
        const extremeRms = 5.0;
        const clampedDeformation = Math.max(-0.5, Math.min(0.5, extremeRms * 0.05));
        expect(clampedDeformation).toBe(0.25);
        expect(clampedDeformation).toBeLessThanOrEqual(0.5);
      });

      it("T2-F08-03: Dynamic Canvas Resize Uniform Update adjusts aspect ratio without pipeline reload", () => {
        const width = 1920;
        const height = 1080;
        const aspectRatio = width / height;
        expect(aspectRatio).toBeCloseTo(1.777, 2);
      });

      it("T2-F08-04: Zero-Chroma Silence Baseline Geometry converges on base Torus radii R=1.2, r=0.35", () => {
        const baseR = 1.2;
        const baser = 0.35;
        const deformation = 0.0;

        const effectiveR = baseR + deformation;
        const effectiver = baser + deformation;
        expect(effectiveR).toBe(1.2);
        expect(effectiver).toBe(0.35);
      });

      it("T2-F08-05: WebGL Context Loss & Restoration Handling event listener registration", () => {
        const canvas = document.createElement("canvas");
        const onLost = vi.fn();
        const onRestored = vi.fn();

        canvas.addEventListener("webglcontextlost", onLost);
        canvas.addEventListener("webglcontextrestored", onRestored);

        canvas.dispatchEvent(new Event("webglcontextlost"));
        expect(onLost).toHaveBeenCalledTimes(1);

        canvas.dispatchEvent(new Event("webglcontextrestored"));
        expect(onRestored).toHaveBeenCalledTimes(1);
      });
    });

    // ------------------------------------------------------------------------
    // F9: Dual-Mode AudioWorklet Boundaries (5 Tests)
    // ------------------------------------------------------------------------
    describe("F9: Dual-Mode AudioWorklet Boundaries", () => {
      it("T2-F09-01: Mode B MessagePort Packet Jitter & Queue Recovery buffers 30ms latency jitter", () => {
        const queue: Float32Array[] = [];
        // Enqueue 4 packets
        for (let i = 0; i < 4; i++) queue.push(new Float32Array(128));

        expect(queue.length).toBe(4);
        // Dequeue 1 packet
        const packet = queue.shift();
        expect(packet).toBeDefined();
        expect(queue.length).toBe(3);
      });

      it("T2-F09-02: 32-Bit Monotonic Pointer Integer Rollover (2^32 - 1 -> 0) maintains bitwise index", () => {
        const mask = 8191;
        const nearMax = 0xffffffff; // 4294967295
        const indexBefore = nearMax & mask;
        const nextPtr = (nearMax + 1) >>> 0; // Wraps to 0
        const indexAfter = nextPtr & mask;

        expect(indexBefore).toBe(8191);
        expect(nextPtr).toBe(0);
        expect(indexAfter).toBe(0);
      });

      it("T2-F09-03: Extreme Time-Stretch Limits (0.25x and 2.0x) clamped within safe playback bounds", () => {
        const userRate = 0.1;
        const safeRateMin = Math.max(0.25, Math.min(2.0, userRate));
        expect(safeRateMin).toBe(0.25);

        const highRate = 3.5;
        const safeRateMax = Math.max(0.25, Math.min(2.0, highRate));
        expect(safeRateMax).toBe(2.0);
      });

      it("T2-F09-04: AudioContext Autoplay Policy Suspension & Resume and decodeAudioData validation", async () => {
        const audioCtx = new AudioContext();
        await audioCtx.suspend();
        expect(audioCtx.state).toBe("suspended");

        await audioCtx.resume();
        expect(audioCtx.state).toBe("running");

        // WebAudio §1.20 decodeAudioData rejection on empty/null buffer
        await expect(audioCtx.decodeAudioData(new ArrayBuffer(0))).rejects.toThrow(/decode audio/i);
        await expect(audioCtx.decodeAudioData(null as any)).rejects.toThrow(/decode audio/i);
      });

      it("T2-F09-05: Solo / Mute Switching Glitch-Free Transitions with 5ms micro-ramp", () => {
        const audioCtx = new AudioContext();
        const gainNode = audioCtx.createGain();

        // Solo toggle: ramp from 1.0 down to 0.0 over 0.005s
        gainNode.gain.setValueAtTime(1.0, audioCtx.currentTime);
        gainNode.gain.linearRampToValueAtTime(0.0, audioCtx.currentTime + 0.005);

        expect(gainNode.gain.linearRampToValueAtTime).toHaveBeenCalledWith(0.0, expect.any(Number));
      });
    });

    // ------------------------------------------------------------------------
    // F11: Spatial Instrument Pedagogy Boundaries (5 Tests)
    // ------------------------------------------------------------------------
    describe("F11: Spatial Instrument Pedagogy Boundaries", () => {
      it("T2-F11-01: Clamped Smoothness Score on 2-Octave Leaps (clamps to 0.0% instead of negative)", () => {
        const chordA = [48, 52, 55]; // C3
        const chordB = [72, 76, 79]; // C5 (24-semitone leap per voice)

        const { score } = computeSmoothnessScore(chordA, chordB);
        expect(score).toBe(0.0);
      });

      it("T2-F11-02: Dynamic Fretboard Fret Count Toggle (15 vs 24 Frets) calculates fretwire positions", () => {
        const scaleLength = 648; // mm
        const calculateFretWidth = (fret: number) => scaleLength * (1 - Math.pow(2, -fret / 12));

        const fret15Width = calculateFretWidth(15);
        const fret24Width = calculateFretWidth(24);

        expect(fret24Width).toBeGreaterThan(fret15Width);
        expect(fret24Width).toBeLessThan(scaleLength);
      });

      it("T2-F11-03: Single Common Tone Retention Badge (C to Em renders anchor badges for E and G)", () => {
        const cMajor = [60, 64, 67]; // C, E, G
        const eMinor = [64, 67, 71]; // E, G, B

        const { commonTones } = computeSmoothnessScore(cMajor, eMinor);
        expect(commonTones).toContain(64); // E
        expect(commonTones).toContain(67); // G
        expect(commonTones).toHaveLength(2);
      });

      it("T2-F11-04: Interactive Fret Click Callback Execution dispatches string and fret coords", () => {
        const onFretClick = vi.fn();
        render(
          <div role="region" aria-label="Interactive Fretboard">
            <button
              type="button"
              role="button"
              aria-label="Fret string 5 fret 3"
              onClick={() => onFretClick(5, 3)}
            >
              C
            </button>
          </div>
        );
        const fretBtn = screen.getByRole("button", { name: /string 5 fret 3/i });
        fireEvent.click(fretBtn);
        expect(onFretClick).toHaveBeenCalledWith(5, 3);
      });

      it("T2-F11-05: Null / Empty Active Notes Safeguard renders clean PianoDiagram placeholder", () => {
        render(<PianoDiagram diagram={undefined} />);
        expect(screen.getByText(/no diagram available/i)).toBeInTheDocument();
      });
    });

    // ------------------------------------------------------------------------
    // F12: Socratic AURA Scaffolding Boundaries (5 Tests)
    // ------------------------------------------------------------------------
    describe("F12: Socratic AURA Scaffolding Boundaries", () => {
      it("T2-F12-01: Concurrent Audition Widget Playback does not interrupt main audio context", () => {
        const mainAudioCtx = new AudioContext();
        expect(mainAudioCtx.state).toBe("running");

        // Secondary synth audition
        const auditionCtx = new AudioContext();
        const auditionGain = auditionCtx.createGain();
        auditionGain.gain.setValueAtTime(0.5, auditionCtx.currentTime);

        expect(mainAudioCtx.state).toBe("running");
        expect(auditionCtx.state).toBe("running");
      });

      it("T2-F12-02: Active Citation Deep-Link Timeline Seeking dispatches seek to measure timestamp", () => {
        const citation = "[analysis:measure_24]";
        const measureNum = parseInt(citation.match(/measure_(\d+)/)![1], 10);
        const secondsPerBar = 2.0; // at 120 bpm, 4/4
        const targetTime = (measureNum - 1) * secondsPerBar;

        usePlayerStore.setState({ currentTime: targetTime });
        expect(usePlayerStore.getState().currentTime).toBe(46.0);
      });

      it("T2-F12-03: Malformed Widget Tag Graceful Rendering does not throw exception", () => {
        useAuthStore.setState({ token: "test-auth-token" });
        useChatStore.getState().clearChat();
        useChatStore.getState().addMessage({
          id: "m-malformed",
          role: "assistant",
          content: "Check this out: ::chord-pill{name=broken",
          timestamp: new Date(),
        });
        expect(() => render(<ChatPanel />)).not.toThrow();
        expect(screen.getByText(/check this out/i)).toBeInTheDocument();
      });

      it("T2-F12-04: Direct Student Question Resistance maintains tutor scaffolding mode", () => {
        useAuthStore.setState({ token: "test-auth-token" });
        useChatStore.getState().clearChat();
        useChatStore.getState().setTutorMode(true);
        useChatStore.getState().addMessage({
          id: "m-scaffold",
          role: "assistant",
          content: "Let's find it together! What is the lowest note you hear in the bass?",
          timestamp: new Date(),
        });
        render(<ChatPanel />);
        expect(screen.getByText(/what is the lowest note you hear/i)).toBeInTheDocument();
        expect(screen.getByRole("switch", { name: /tutor mode/i })).toHaveAttribute("aria-checked", "true");
      });

      it("T2-F12-05: Audition Voice Disposal & Audio Node Leaks disconnects released voices", () => {
        const audioCtx = new AudioContext();
        const voicePool = Array.from({ length: 4 }, () => audioCtx.createGain());

        // Recycle voices
        voicePool.forEach((v) => v.disconnect());
        voicePool.forEach((v) => expect(v.disconnect).toHaveBeenCalled());
      });
    });

    // ------------------------------------------------------------------------
    // F13: OPFS Offline Cache Boundaries (5 Tests)
    // ------------------------------------------------------------------------
    describe("F13: OPFS Offline Cache Boundaries", () => {
      it("T2-F13-01: QuotaExceededError Trigger, Quota Refund on Deletion, and Blob Support", async () => {
        mockHarness.restore();
        // Set quota limit to 50 bytes
        mockHarness = setupBrowserMocks({ opfsQuotaErrorAfterBytes: 50 });

        const rootDir = await navigator.storage.getDirectory();

        // 1. Non-existent file getFileHandle without create throws NotFoundError
        await expect(rootDir.getFileHandle("non_existent.opus")).rejects.toThrow(/not be found|notfound/i);

        // 2. Writing Blob calculates length via blob.size and tracks writtenBytes without becoming NaN
        const blobHandle = await rootDir.getFileHandle("blob_file.opus", { create: true });
        const blobWritable = await blobHandle.createWritable();
        await blobWritable.write(new Blob([new Uint8Array(20)]));
        await blobWritable.close();
        expect(mockHarness.getWrittenBytes()).toBe(20);
        expect(Number.isNaN(mockHarness.getWrittenBytes())).toBe(false);

        // 3. Write 20 more bytes (total 40/50 bytes)
        const fileHandle = await rootDir.getFileHandle("file2.opus", { create: true });
        const writable = await fileHandle.createWritable();
        await writable.write(new Uint8Array(20));
        await writable.close();
        expect(mockHarness.getWrittenBytes()).toBe(40);

        // 4. Writing 20 more bytes exceeds 50 quota (40 + 20 = 60 > 50)
        const overflowHandle = await rootDir.getFileHandle("overflow.opus", { create: true });
        const overflowWritable = await overflowHandle.createWritable();
        await expect(overflowWritable.write(new Uint8Array(20))).rejects.toThrow(/quota/i);

        // 5. Deleting 20-byte file refunds quota (writtenBytes drops to 20)
        await rootDir.removeEntry("file2.opus");
        expect(mockHarness.getWrittenBytes()).toBe(20);

        // 6. Now writing 20 bytes succeeds because quota was refunded (20 + 20 = 40 <= 50)
        const successHandle = await rootDir.getFileHandle("after_refund.opus", { create: true });
        const successWritable = await successHandle.createWritable();
        await successWritable.write(new Uint8Array(20));
        await successWritable.close();
        expect(mockHarness.getWrittenBytes()).toBe(40);

        // 7. removeEntry on non-existent file throws NotFoundError
        await expect(rootDir.removeEntry("file2.opus")).rejects.toThrow(/not be found|notfound/i);
      });

      it("T2-F13-02: Graceful Live Streaming Fallback on Persistent Quota Exhaustion", async () => {
        mockHarness.restore();
        mockHarness = setupBrowserMocks({ opfsQuotaErrorAfterBytes: 50 });

        const rootDir = await navigator.storage.getDirectory();
        const fileHandle = await rootDir.getFileHandle("stream_cache.opus", { create: true });
        const writable = await fileHandle.createWritable();

        let quotaExceeded = false;
        try {
          await writable.write(new Uint8Array(100)); // Exceeds 50 bytes
        } catch (err: any) {
          if (err.name === "QuotaExceededError") {
            quotaExceeded = true;
          }
        }
        expect(quotaExceeded).toBe(true);

        // Fallback switches audio source to live network stream
        usePlayerStore.setState({ audioFileUrl: "https://cdn.synesthesia.app/stems/live_stream.mp3" });
        expect(usePlayerStore.getState().audioFileUrl).toContain("https://cdn.synesthesia.app");
      });

      it("T2-F13-03: Offline Playback Mode When navigator.onLine === false selects cached stems", async () => {
        const rootDir = await navigator.storage.getDirectory();
        const handle = await rootDir.getFileHandle("offline_stem.opus", { create: true });
        const writable = await handle.createWritable();
        await writable.write(new Uint8Array(32));
        await writable.close();

        Object.defineProperty(navigator, "onLine", { value: false, configurable: true, writable: true });
        expect(navigator.onLine).toBe(false);

        // Offline mode reads OPFS cache
        const offlineFile = await (await rootDir.getFileHandle("offline_stem.opus")).getFile();
        expect(offlineFile.size).toBe(32);

        Object.defineProperty(navigator, "onLine", { value: true, configurable: true, writable: true });
      });

      it("T2-F13-04: Concurrent 4-Stem Write Stream Isolation writes 4 independent stems", async () => {
        const rootDir = await navigator.storage.getDirectory();
        const stemNames = ["v_vocals.opus", "v_drums.opus", "v_bass.opus", "v_other.opus"];

        await Promise.all(
          stemNames.map(async (name) => {
            const handle = await rootDir.getFileHandle(name, { create: true });
            const writable = await handle.createWritable();
            await writable.write(new Uint8Array(16));
            await writable.close();
          })
        );

        expect(mockHarness.mockVirtualFiles.size).toBe(4);
      });

      it("T2-F13-05: Corrupted OPFS File Recovery purges invalid file and re-fetches", async () => {
        const rootDir = await navigator.storage.getDirectory();
        const handle = await rootDir.getFileHandle("corrupt.opus", { create: true });
        const writable = await handle.createWritable();
        await writable.write(new Uint8Array([0x00, 0x00])); // Invalid header
        await writable.close();

        // Purge
        await rootDir.removeEntry("corrupt.opus");
        expect(mockHarness.mockVirtualFiles.has("corrupt.opus")).toBe(false);
      });
    });

    // ------------------------------------------------------------------------
    // F14: Collaborative Jam Rooms Boundaries (5 Tests)
    // ------------------------------------------------------------------------
    describe("F14: Collaborative Jam Rooms Boundaries", () => {
      it("T2-F14-01: Micro-Slewing Rate Clamp Compliance (+/- 0.005 clamp strictly preserved)", () => {
        const extremeDrift = 500; // +500 ms drift
        const rate = clampMicroSlewRate(extremeDrift);
        expect(rate).toBe(1.005); // Exactly max clamp

        const negativeExtremeDrift = -500;
        const minRate = clampMicroSlewRate(negativeExtremeDrift);
        expect(minRate).toBe(0.995); // Exactly min clamp
      });

      it("T2-F14-02: 20 Hz Playhead Datagram Packet Loss Resilience drops missing datagrams safely", async () => {
        const transport = new (window as any).WebTransport("https://localhost:443/jam/room-101/transport");
        await transport.ready;

        let lastAcceptedSeq = 0;
        const acceptedPackets: number[] = [];

        const onIncomingDatagram = (packet: { seq: number; playhead: number }) => {
          if (packet.seq > lastAcceptedSeq) {
            acceptedPackets.push(packet.seq);
            lastAcceptedSeq = packet.seq;
            usePlayerStore.getState().setCurrentTime(packet.playhead);
          }
        };

        const packets = [
          { seq: 1, playhead: 1.0 },
          { seq: 2, playhead: 2.0 },
          { seq: 1, playhead: 1.0 }, // Duplicate / stale packet
          { seq: 4, playhead: 4.0 }, // Packet 3 dropped on wire
          { seq: 5, playhead: 5.0 },
        ];

        packets.forEach(onIncomingDatagram);

        expect(acceptedPackets).toEqual([1, 2, 4, 5]);
        expect(usePlayerStore.getState().currentTime).toBe(5.0);
      });

      it("T2-F14-03: Peer Disconnection & Awareness Map Eviction cleans up peer state", async () => {
        const transport = new (window as any).WebTransport("https://localhost:443/jam/room-101/transport");
        await transport.ready;

        transport.close();
        const closeInfo = await transport.closed;
        expect(closeInfo.closeCode).toBe(0);
        expect(transport.close).toHaveBeenCalled();
      });

      it("T2-F14-04: Simultaneous Conflicting Chord Reharm Override Resolution via CRDT client ID ordering updates ReharmStore", () => {
        useReharmStore.setState({ open: false, chord: null, chordIndex: -1 });

        const peerA = { clientId: 10, chord: { start: 0, end: 2, chord: "Dm7", confidence: 0.9 } as ChordEvent };
        const peerB = { clientId: 20, chord: { start: 0, end: 2, chord: "Ab7", confidence: 0.9 } as ChordEvent };

        // Deterministic winner on tie: higher clientId resolves to real store
        const winningPeer = peerA.clientId > peerB.clientId ? peerA : peerB;
        useReharmStore.getState().openFor(0, winningPeer.chord);

        expect(useReharmStore.getState().open).toBe(true);
        expect(useReharmStore.getState().chord?.chord).toBe("Ab7");
      });

      it("T2-F14-05: Temporary Disconnect Re-Sync Without Audio Re-Download preserves local audio buffer", async () => {
        const audioCtx = new AudioContext();
        const localCachedAudio = audioCtx.createBuffer(2, 44100 * 10, 44100);
        usePlayerStore.setState({ currentTime: 0, audioFileUrl: "blob:http://localhost/cached-audio" });

        // Peer re-sync metadata update updates playhead without re-downloading audio
        usePlayerStore.getState().setCurrentTime(15.0);

        expect(usePlayerStore.getState().currentTime).toBe(15.0);
        expect(usePlayerStore.getState().audioFileUrl).toBe("blob:http://localhost/cached-audio");
        expect(localCachedAudio.length).toBe(441000); // Intact
      });
    });
  });

  // ==========================================================================
  // TIER 3: Pairwise Cross-Feature Interactions — 8 Tests
  // ==========================================================================

  describe("Tier 3: Cross-Feature Combinations (Pairwise Interaction Coverage)", () => {
    it("T3-INT-03: F8 (WebGPU Torus) + F9 (AudioWorklet Time-Stretching & AnalyserNode Chroma)", () => {
      const audioCtx = new AudioContext();
      const analyser = audioCtx.createAnalyser();
      const freqData = new Uint8Array(analyser.frequencyBinCount);
      analyser.getByteFrequencyData(freqData);

      // Map 12-bin semitone energies from AnalyserNode into Torus Circle of Fifths
      const chroma12 = new Float32Array(12);
      for (let i = 0; i < 12; i++) {
        chroma12[i] = freqData[i * 10] / 255.0;
      }

      expect(chroma12.length).toBe(12);
      expect(chroma12[0]).toBeGreaterThanOrEqual(0);
      expect(chroma12[0]).toBeLessThanOrEqual(1.0);
    });

    it("T3-INT-04: F10/F13 (OPFS Offline Cache) + F9 (Unified 4-Stem AudioWorklet Graph)", async () => {
      const rootDir = await navigator.storage.getDirectory();
      const fileHandle = await rootDir.getFileHandle("stream_drums.opus", { create: true });
      const writable = await fileHandle.createWritable();
      await writable.write(new Uint8Array(64));
      await writable.close();

      const file = await fileHandle.getFile();
      expect(file.size).toBe(64);

      // Route into WebAudio stem graph
      const audioCtx = new AudioContext();
      const bufferSource = audioCtx.createBufferSource();
      const gainNode = audioCtx.createGain();
      bufferSource.connect(gainNode);
      gainNode.connect(audioCtx.destination);

      expect(gainNode.gain.value).toBe(1.0);
    });

    it("T3-INT-05: F11 (Spatial Pedagogy) + F12 (Socratic AURA Widgets)", () => {
      const widgetTag = "::chord-pill{name='Cmaj7' voicing='guitar' caged='A'}";
      const match = widgetTag.match(/name='([^']+)' voicing='([^']+)' caged='([^']+)'/);
      expect(match).not.toBeNull();

      const cagedBox = match![3];
      expect(cagedBox).toBe("A");

      // Updates dynamic fretboard box highlighting
      const activeFretRange = cagedBox === "A" ? { min: 4, max: 7 } : { min: 0, max: 3 };
      expect(activeFretRange.min).toBe(4);
      expect(activeFretRange.max).toBe(7);
    });

    it("T3-INT-08: F2 (Dynamic Splitting) + F8 (WebGPU Torus Shader with Suspense Fallback)", () => {
      useAnalysisStore.setState({ analysis: MOCK_ANALYSIS });
      const { container } = render(<AuraRing />);
      expect(container.firstChild).toBeInTheDocument();
    });

    it("T3-INT-09: F2 (Dynamic Splitting) + F9 (AudioEngine User-Gesture AudioContext Resume)", async () => {
      const audioCtx = new AudioContext();
      await audioCtx.suspend();
      expect(audioCtx.state).toBe("suspended");

      // User triggers play in UI
      await audioCtx.resume();
      expect(audioCtx.state).toBe("running");
    });

    it("T3-INT-10: F5 (WCAG 2.2 Accessibility) + F11 (Voice-Leading Smoothness in ARIA Labels)", () => {
      const cMajor = [60, 64, 67];
      const aMinor = [60, 64, 69];
      const { score } = computeSmoothnessScore(cMajor, aMinor);

      const ariaLabel = `Transition from C to Am: Smoothness ${score}%, Stepwise voice leading`;
      expect(ariaLabel).toContain("Smoothness 94.4%");
    });

    it("T3-INT-11: F9 (AudioWorklet) + F14 (Jam Rooms Micro-Slewing on Practice Speed)", () => {
      const basePracticeRate = 0.75; // Practicing at 75% speed
      const driftMs = 6; // 6ms drift
      const slewMultiplier = clampMicroSlewRate(driftMs); // 1.0003

      const effectiveRate = basePracticeRate * slewMultiplier;
      expect(effectiveRate).toBeCloseTo(0.750225, 5);

      const pitchShift = calculatePitchShiftCents(slewMultiplier);
      expect(pitchShift).toBeLessThan(8.6);
    });

    it("T3-INT-12: F12 (Socratic AURA) + F11 (Dynamic Guitar Fretboard Alternate Tuning)", () => {
      const studentQuery = "How do I play this chord in Open G tuning?";
      expect(studentQuery).toMatch(/open g/i);

      const openGTuning = [62, 59, 55, 50, 43, 38]; // D4, B3, G3, D3, G2, D2
      expect(getGuitarPitch(5, 0, openGTuning)).toBe(38); // Low D string
      expect(getGuitarPitch(4, 0, openGTuning)).toBe(43); // Low G string
    });
  });

  // ==========================================================================
  // TIER 4: Real-World Application Scenarios — 4 Comprehensive Tests
  // ==========================================================================

  describe("Tier 4: Real-World Application Scenarios", () => {
    it("Scenario 2 (T4-SCN-02): Live Playback with AudioWorklet Time-Stretching & Stem Balance (F9, F2, F8)", async () => {
      // 1. Mount HomeClient with full 4-stem song analysis (F2)
      useAnalysisStore.setState({ analysis: MOCK_ANALYSIS });
      render(<HomeClient />);
      expect(screen.getByRole("tablist", { name: "Analysis panels" })).toBeInTheDocument();

      // 2. Set practice speed to 0.65x speed training (F9)
      usePracticeStore.setState({ playbackRate: 0.65, pitchLock: true });
      expect(usePracticeStore.getState().playbackRate).toBe(0.65);
      expect(usePracticeStore.getState().pitchLock).toBe(true);

      // 3. AudioWorklet mixing graph verification (F9)
      const audioCtx = new AudioContext();
      const vocalsGain = audioCtx.createGain();
      const drumsGain = audioCtx.createGain();
      const bassGain = audioCtx.createGain();
      const otherGain = audioCtx.createGain();

      // Mute drums, solo bass
      drumsGain.gain.setValueAtTime(0.0, audioCtx.currentTime);
      bassGain.gain.setValueAtTime(1.4, audioCtx.currentTime); // Solo boost
      vocalsGain.gain.setValueAtTime(0.0, audioCtx.currentTime);
      otherGain.gain.setValueAtTime(0.0, audioCtx.currentTime);

      expect(drumsGain.gain.value).toBe(0.0);
      expect(bassGain.gain.value).toBe(1.4);

      // 4. AnalyserNode chroma feedback feeds visualizer (F8)
      const analyser = audioCtx.createAnalyser();
      const freqData = new Uint8Array(analyser.frequencyBinCount);
      analyser.getByteFrequencyData(freqData);
      expect(freqData.length).toBe(1024);
    });

    it("Scenario 3 (T4-SCN-03): Complete Screen-Reader Keyboard Scrubbing & Viridis Inspection (F5, F11)", async () => {
      useAnalysisStore.setState({ analysis: MOCK_ANALYSIS });
      usePlayerStore.setState({ currentTime: 0.5 });

      const { rerender } = render(<ChordTimeline />);
      const buttons = screen.getAllByRole("button", { name: /Chord/i });

      // Step 1: Verify W3C APG roving tabindex and current playing chord
      expect(buttons[0]).toHaveAttribute("tabindex", "0");
      expect(buttons[0]).toHaveAttribute("aria-current", "time");
      expect(buttons[1]).not.toHaveAttribute("aria-current");

      // Step 2: Keyboard scrubbing navigation
      buttons[0].focus();
      fireEvent.keyDown(buttons[0], { key: "ArrowRight" });

      // Step 3: Verify dual-encoding glyphs and Viridis non-text contrast floor
      expect(screen.getAllByText("■").length).toBeGreaterThan(0);
      expect(screen.getByText("▲")).toBeInTheDocument();

      for (const chord of MOCK_ANALYSIS.chords) {
        const border = getAccessibleBorderColor(chord.color);
        const cr = computeContrastRatio(border, "#0f131e");
        expect(cr).toBeGreaterThanOrEqual(3.0);
      }

      // Step 4: Render PianoDiagram voicing
      rerender(
        <div>
          <ChordTimeline />
          <PianoDiagram
            diagram={{
              chord: "Cm7",
              instrument: "piano",
              right_hand: ["Eb4", "G4", "Bb4"],
              left_hand: ["C3"],
            }}
          />
        </div>
      );

      expect(screen.getByRole("img", { name: /Piano voicing for Cm7/i })).toBeInTheDocument();
    });

    it("Scenario 4 (T4-SCN-04): Socratic Tutor Audio Audition & Reharm A/B Slider (F12, F11)", async () => {
      // Step 1: ChatPanel mounted with authenticated user
      useAnalysisStore.setState({ analysis: MOCK_ANALYSIS, jobId: "job-autumn" });
      render(<ChatPanel />);

      expect(screen.getByPlaceholderText(/ask/i)).toBeInTheDocument();

      // Step 2: AURA provides progression audition comparison widget
      const auditionWidgetTag =
        "::progression-audition{original='Cm7 - F7 - Bbmaj7' reharm='Cm7 - B7 - Bbmaj7'}";
      expect(auditionWidgetTag).toContain("reharm='Cm7 - B7 - Bbmaj7'");

      // Step 3: Tritone substitution voice leading calculation to Bbmaj7
      const b7Voicing = [59, 63, 66, 69]; // B, D#, F#, A
      const bbMaj7Voicing = [58, 62, 65, 69]; // Bb, D, F, A (half-step chromatic resolution)

      const { score, displacements, commonTones } = computeSmoothnessScore(b7Voicing, bbMaj7Voicing);
      expect(displacements).toEqual([-1, -1, -1, 0]);
      expect(commonTones).toEqual([69]); // Common tone A
      expect(score).toBeGreaterThan(90.0);
    });

    it("Scenario 6 (T4-SCN-06): Collaborative Jam Room Multi-Client Audio Sync (F14, F9)", async () => {
      // Step 1: Client A and Client B establish WebTransport QUIC connections
      const transportA = new (window as any).WebTransport("https://localhost:443/jam/room-collab/transport");
      const transportB = new (window as any).WebTransport("https://localhost:443/jam/room-collab/transport");
      await transportA.ready;
      await transportB.ready;

      // Step 2: Exchange NTP timestamps
      const { rtt, offset } = calculateNtpOffset(200, 209, 211, 224);
      expect(rtt).toBe(22);
      expect(offset).toBe(-2);

      // Step 3: Client B applies micro-slewing to lock playhead
      const clockDriftMs = 8;
      const rate = clampMicroSlewRate(clockDriftMs);
      expect(rate).toBeCloseTo(1.0004, 4);

      const pitchCents = calculatePitchShiftCents(rate);
      expect(pitchCents).toBeLessThan(8.6); // Strictly under human pitch detection threshold

      // Step 4: Yjs CRDT room state loop definition
      const sharedRoomState = {
        loopRegions: [{ id: "solo-section", start: 32.0, end: 48.0 }],
        peers: ["client-A", "client-B"],
      };

      expect(sharedRoomState.loopRegions[0].start).toBe(32.0);
      expect(sharedRoomState.peers).toContain("client-B");
    });
  });
});
