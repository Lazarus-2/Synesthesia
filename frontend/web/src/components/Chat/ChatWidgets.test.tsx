import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { parseChordName, chordIntervals, chordToNotes, auditionChord, auditionArpeggio } from "./audioWidgets";
import { ChordPillWidget } from "./ChordPillWidget";
import { ProgressionAuditionWidget } from "./ProgressionAuditionWidget";
import { MeasureLink } from "./MeasureLink";
import { ChatPanel } from "./ChatPanel";
import { useChatStore } from "../../store/useChatStore";
import { useAuthStore } from "../../store/useAuthStore";
import { usePlayerStore } from "../../store/usePlayerStore";
import { useAnalysisStore } from "../../store/useAnalysisStore";

describe("Feature 12: Audio Widgets & Socratic Scaffolding", () => {
  describe("audioWidgets logic", () => {
    it("correctly parses chord names, roots, qualities, and slash chords", () => {
      expect(parseChordName("F#m7b5")).toEqual({ root: "F#", quality: "m7b5", bass: undefined });
      expect(parseChordName("Cmaj7")).toEqual({ root: "C", quality: "maj7", bass: undefined });
      expect(parseChordName("G/B")).toEqual({ root: "G", quality: "", bass: "B" });
      expect(parseChordName("Dm7")).toEqual({ root: "D", quality: "m7", bass: undefined });
      expect(parseChordName("Db7")).toEqual({ root: "Db", quality: "7", bass: undefined });
    });

    it("computes standard chord intervals", () => {
      expect(chordIntervals("m7b5")).toEqual([0, 3, 6, 10]);
      expect(chordIntervals("maj7")).toEqual([0, 4, 7, 11]);
      expect(chordIntervals("m7")).toEqual([0, 3, 7, 10]);
      expect(chordIntervals("7")).toEqual([0, 4, 7, 10]);
      expect(chordIntervals("dim7")).toEqual([0, 3, 6, 9]);
      expect(chordIntervals("")).toEqual([0, 4, 7]);
      expect(chordIntervals("m")).toEqual([0, 3, 7]);
    });

    it("translates chords into correct MIDI note names", () => {
      const fsm7b5Notes = chordToNotes("F#m7b5");
      expect(fsm7b5Notes).toEqual(["F#4", "A4", "C5", "E5"]);

      const cmaj7Notes = chordToNotes("Cmaj7");
      expect(cmaj7Notes).toEqual(["C4", "E4", "G4", "B4"]);

      const dm7Notes = chordToNotes("Dm7");
      expect(dm7Notes).toEqual(["D4", "F4", "A4", "C5"]);

      const db7Notes = chordToNotes("Db7");
      expect(db7Notes).toEqual(["C#4", "F4", "G#4", "B4"]);
    });
  });

  describe("ChordPillWidget component", () => {
    it("renders chord name, CAGED badge, and voicing", () => {
      render(<ChordPillWidget name="F#m7b5" voicing="guitar" caged="A" />);
      expect(screen.getByText("F#m7b5")).toBeInTheDocument();
      expect(screen.getByText("CAGED: A")).toBeInTheDocument();
      expect(screen.getByText("guitar")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /Audition F#m7b5 chord/i })).toBeInTheDocument();
    });

    it("triggers audition on click and keyboard press", () => {
      render(<ChordPillWidget name="Cmaj7" />);
      const btn = screen.getByRole("button", { name: /Audition Cmaj7 chord/i });
      fireEvent.click(btn);
      fireEvent.keyDown(btn, { key: "Enter" });
      fireEvent.keyDown(btn, { key: " " });
    });
  });

  describe("ProgressionAuditionWidget component", () => {
    it("renders original and reharmonized progressions with interactive controls", () => {
      render(
        <ProgressionAuditionWidget
          original="Dm7,G7,Cmaj7"
          reharm="Dm7,Db7,Cmaj7"
        />
      );

      expect(screen.getByText(/A\/B Progression Audition/i)).toBeInTheDocument();
      expect(screen.getByText("Original (A):")).toBeInTheDocument();
      expect(screen.getByText("Reharm (B):")).toBeInTheDocument();
      expect(screen.getByText("Audition A")).toBeInTheDocument();
      expect(screen.getByText("Audition B")).toBeInTheDocument();
      expect(screen.getByText(/A\/B Compare/i)).toBeInTheDocument();

      // Switch tabs
      fireEvent.click(screen.getByText("B: Reharm"));
      fireEvent.click(screen.getByText("A: Original"));

      // Click audition buttons
      fireEvent.click(screen.getByText("Audition A"));
      fireEvent.click(screen.getByText("Audition B"));
    });
  });

  describe("MeasureLink component", () => {
    it("renders measure badge and seeks wavesurfer on click", () => {
      const seekToMock = vi.fn();
      usePlayerStore.setState({
        duration: 100,
        wavesurfer: {
          seekTo: seekToMock,
        } as unknown as any,
      });

      useAnalysisStore.setState({
        analysis: {
          title: "Test Song",
          artist: "Artist",
          duration: 100,
          key: "C major",
          tempo: 120,
          time_signature: "4/4",
          chords: [],
          sections: [],
        },
      });

      render(<MeasureLink measure={16} />);
      const btn = screen.getByRole("button", { name: /Seek to measure 16/i });
      expect(btn).toBeInTheDocument();
      expect(screen.getByText("m. 16")).toBeInTheDocument();

      fireEvent.click(btn);
      // At 120 BPM in 4/4, 1 measure = 2.0s, measure 16 = 30.0s (out of 100s = 0.30)
      expect(seekToMock).toHaveBeenCalledWith(0.3);
      expect(usePlayerStore.getState().currentTime).toBe(30);
    });
  });

  describe("ChatPanel interactive Markdown widget integration", () => {
    beforeEach(() => {
      useAuthStore.setState({ token: "fake-jwt-token" });
      useChatStore.setState({
        tutorMode: true,
        context: {
          loaded: true,
          title: "Clocks",
          key: "Eb major",
          tempo: 131,
          status: "ok",
          scaffolding: {
            level: 2,
            level_name: "Pattern Discovery (Understand / Compare)",
            strikes: 1,
            relief_unlocked: false,
          },
        } as any,
        messages: [
          {
            id: "msg-1",
            role: "assistant",
            content:
              "Listen to measure 16: [analysis:measure_16]. Notice this chord:\n" +
              '::chord-pill{name="F#m7b5" voicing="guitar" caged="A"}\n' +
              "Compare the original ii-V-I with the tritone substitution:\n" +
              '::progression-audition{original="Dm7,G7,Cmaj7" reharm="Dm7,Db7,Cmaj7"}\n' +
              "Source references: [analysis] [theory:tritone_sub]",
            timestamp: new Date(),
          },
        ],
      });
    });

    it("parses widgets, links, citations, and displays Socratic tier indicator", () => {
      render(<ChatPanel />);

      // Socratic header indicator
      expect(screen.getByText(/Cognitive Tier: Level 2/i)).toBeInTheDocument();
      expect(screen.getByText(/Pattern Discovery/i)).toBeInTheDocument();
      expect(screen.getByText(/\(1\/3 strikes\)/i)).toBeInTheDocument();

      // Deep link to measure 16
      expect(screen.getByText("m. 16")).toBeInTheDocument();

      // Chord pill widget
      expect(screen.getByText("F#m7b5")).toBeInTheDocument();
      expect(screen.getByText("CAGED: A")).toBeInTheDocument();

      // Progression audition widget
      expect(screen.getByText(/A\/B Progression Audition/i)).toBeInTheDocument();
      expect(screen.getByText("Original (A):")).toBeInTheDocument();
      expect(screen.getByText("Reharm (B):")).toBeInTheDocument();

      // Dismissible citation chips
      expect(screen.getByText("analysis")).toBeInTheDocument();
      expect(screen.getByText("theory · tritone_sub")).toBeInTheDocument();
    });
  });
});
