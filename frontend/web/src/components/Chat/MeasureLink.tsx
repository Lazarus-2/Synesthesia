"use client";

import React from "react";
import { PlayCircle } from "lucide-react";
import { usePlayerStore, getWaveSurfer } from "../../store/usePlayerStore";
import { useAnalysisStore } from "../../store/useAnalysisStore";

interface MeasureLinkProps {
  measure: number;
}

export const MeasureLink: React.FC<MeasureLinkProps> = ({ measure }) => {
  const handleClick = (e: React.MouseEvent) => {
    e.stopPropagation();
    e.preventDefault();

    const analysis = useAnalysisStore.getState().analysis;
    const ws = getWaveSurfer();
    const dur = usePlayerStore.getState().duration;

    let targetTime = 0;
    if (analysis) {
      if (analysis.beats && analysis.beats.length > 0) {
        // Measure 1 corresponds to 1st downbeat, Measure X to Xth downbeat
        const downbeats = analysis.beats.filter((b) => b.beat_number === 1 || b.is_downbeat);
        if (downbeats.length >= measure && measure >= 1) {
          targetTime = downbeats[measure - 1].time;
        } else if (downbeats.length > 0) {
          const avgMeasureSec =
            (downbeats[downbeats.length - 1].time - downbeats[0].time) /
            Math.max(1, downbeats.length - 1);
          targetTime = downbeats[0].time + (measure - 1) * avgMeasureSec;
        }
      } else if (analysis.tempo && analysis.tempo > 0) {
        let beatsPerMeasure = 4;
        if (analysis.time_signature) {
          const top = parseInt(analysis.time_signature.split("/")[0], 10);
          if (!isNaN(top) && top > 0) beatsPerMeasure = top;
        }
        const secondsPerMeasure = (beatsPerMeasure * 60) / analysis.tempo;
        targetTime = (measure - 1) * secondsPerMeasure;
      } else if (analysis.chords && analysis.chords.length > 0) {
        const chordIdx = Math.min(analysis.chords.length - 1, Math.max(0, measure - 1));
        targetTime = analysis.chords[chordIdx].start;
      }
    }

    targetTime = Math.max(0, targetTime);
    if (dur > 0 && targetTime > dur) targetTime = dur;

    usePlayerStore.getState().setCurrentTime(targetTime);
    if (ws && dur > 0) {
      ws.seekTo(Math.min(0.999, Math.max(0, targetTime / dur)));
    }
  };

  return (
    <button
      type="button"
      onClick={handleClick}
      aria-label={`Seek to measure ${measure}`}
      title={`Seek timeline to measure ${measure}`}
      className="inline-flex items-center gap-1 mx-1 px-2 py-0.5 rounded-md bg-secondary-container/20 text-on-secondary-container hover:bg-secondary-container/30 border border-secondary-container/30 text-xs font-mono font-medium transition-colors cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-primary"
    >
      <PlayCircle className="w-3.5 h-3.5 text-secondary" aria-hidden="true" />
      <span>m. {measure}</span>
    </button>
  );
};
