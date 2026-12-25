"use client";

import React, { useEffect, useRef, useState } from "react";
import type { SignalsmithStretchNode } from "signalsmith-stretch";
import { usePracticeStore } from "../../store/usePracticeStore";
import { usePlayerStore, getWaveSurfer } from "../../store/usePlayerStore";
import {
  acquireSharedAudioContext,
  releaseSharedAudioContext,
  getMasterGainNode,
  ensureAudioContextResumed,
  getJamSlewRate,
  subscribeJamSlewRate,
} from "../../lib/audioGraph";

/** Audio-engine bridge.
 *
 *  Routes the WaveSurfer-driven ``<audio>`` element through the unified
 *  single-context WebAudio graph and Signalsmith Stretch WASM AudioWorklet:
 *
 *      MediaElementAudioSourceNode → SignalsmithStretch → MasterGain → MasterAnalyser → AudioDestinationNode
 *
 *  - ``transpose`` (± semitones) → formant-preserving WASM pitch shift
 *  - ``playbackRate`` * ``jamSlewRate`` → time-stretch (with pitchLock via preservesPitch)
 *
 *  Renders nothing (mounted once at the top of HomeClient).
 */
export const AudioEngine: React.FC = () => {
  const wavesurferRevision = usePlayerStore((s) => s.wavesurferRevision);
  const isPlaying = usePlayerStore((s) => s.isPlaying);
  const transpose = usePracticeStore((s) => s.transpose);
  const pitchLock = usePracticeStore((s) => s.pitchLock);
  const playbackRate = usePracticeStore((s) => s.playbackRate);
  const [jamSlewRate, setJamSlewState] = useState<number>(() => getJamSlewRate());

  const transposeRef = useRef(transpose);
  const pitchLockRef = useRef(pitchLock);
  const playbackRateRef = useRef(playbackRate);
  const jamSlewRateRef = useRef(jamSlewRate);

  useEffect(() => {
    transposeRef.current = transpose;
  }, [transpose]);
  useEffect(() => {
    pitchLockRef.current = pitchLock;
  }, [pitchLock]);
  useEffect(() => {
    playbackRateRef.current = playbackRate;
  }, [playbackRate]);
  useEffect(() => {
    jamSlewRateRef.current = jamSlewRate;
  }, [jamSlewRate]);

  useEffect(() => {
    return subscribeJamSlewRate((rate) => {
      setJamSlewState(rate);
    });
  }, []);

  const graphRef = useRef<{
    src: MediaElementAudioSourceNode;
    stretchNode: SignalsmithStretchNode | null;
    rawAudio: HTMLMediaElement;
    cleanup: () => void;
  } | null>(null);

  // Resume shared AudioContext on playback start or user gesture
  useEffect(() => {
    if (isPlaying) {
      void ensureAudioContextResumed();
    }
  }, [isPlaying]);

  useEffect(() => {
    const handleGesture = () => {
      void ensureAudioContextResumed();
    };
    window.addEventListener("click", handleGesture, { once: true, passive: true });
    window.addEventListener("keydown", handleGesture, { once: true, passive: true });
    return () => {
      window.removeEventListener("click", handleGesture);
      window.removeEventListener("keydown", handleGesture);
    };
  }, []);

  // Build the unified single-context audio graph once per media element
  useEffect(() => {
    const wavesurfer = getWaveSurfer();
    if (!wavesurfer) return;
    const media: HTMLMediaElement | undefined = (
      wavesurfer as unknown as { getMediaElement?: () => HTMLMediaElement }
    ).getMediaElement?.();
    if (!media) return;
    if (graphRef.current?.rawAudio === media) return;

    let cancelled = false;
    let acquiredContext = false;

    (async () => {
      const rawCtx = acquireSharedAudioContext();
      if (!rawCtx || cancelled) {
        if (rawCtx) void releaseSharedAudioContext();
        return;
      }
      acquiredContext = true;

      let src: MediaElementAudioSourceNode;
      try {
        src = rawCtx.createMediaElementSource(media);
      } catch (err) {
        console.warn("AudioEngine: createMediaElementSource failed:", err);
        void releaseSharedAudioContext();
        acquiredContext = false;
        return;
      }

      const masterGain = getMasterGainNode() ?? rawCtx.destination;

      let stretchNode: SignalsmithStretchNode | null = null;
      try {
        const SignalsmithStretch = (await import("signalsmith-stretch")).default;
        if (cancelled) return;
        stretchNode = await SignalsmithStretch(rawCtx, {
          numberOfInputs: 1,
          numberOfOutputs: 1,
          outputChannelCount: [2],
        });
        if (cancelled) {
          try {
            stretchNode.disconnect();
          } catch {
            /* ignore */
          }
          return;
        }
      } catch (err) {
        console.warn("AudioEngine: SignalsmithStretch worklet unavailable, routing direct:", err);
        stretchNode = null;
      }

      let wired = false;
      if (stretchNode) {
        try {
          src.connect(stretchNode);
          stretchNode.connect(masterGain);
          wired = true;
        } catch (err) {
          console.warn("AudioEngine: SignalsmithStretch connection failed, routing direct:", err);
          try {
            src.disconnect();
          } catch {
            /* ignore */
          }
          try {
            stretchNode.disconnect();
          } catch {
            /* ignore */
          }
          stretchNode = null;
        }
      }

      if (!wired) {
        try {
          src.connect(masterGain);
        } catch (err) {
          console.error("AudioEngine: direct master output connection failed:", err);
        }
      }

      const effectiveRate = Math.max(
        0.25,
        Math.min(2.0, playbackRateRef.current * jamSlewRateRef.current)
      );
      try {
        wavesurfer.setPlaybackRate(effectiveRate, pitchLockRef.current);
      } catch {
        media.playbackRate = effectiveRate;
      }

      if (stretchNode) {
        try {
          await stretchNode.schedule({
            active: true,
            semitones: transposeRef.current,
            rate: effectiveRate,
            formantCompensation: true,
          });
        } catch {
          /* ignore */
        }
      }

      graphRef.current = {
        src,
        stretchNode,
        rawAudio: media,
        cleanup: () => {
          try {
            src.disconnect();
          } catch {
            /* ignore */
          }
          try {
            stretchNode?.disconnect();
          } catch {
            /* ignore */
          }
          if (acquiredContext) {
            acquiredContext = false;
            void releaseSharedAudioContext();
          }
        },
      };
    })();

    return () => {
      cancelled = true;
      if (graphRef.current?.rawAudio === media) {
        graphRef.current.cleanup();
        graphRef.current = null;
      } else if (acquiredContext) {
        acquiredContext = false;
        void releaseSharedAudioContext();
      }
    };
  }, [wavesurferRevision]);

  // Live transpose, pitch-lock, playbackRate & Jam slew updates
  useEffect(() => {
    const wavesurfer = getWaveSurfer();
    const effectiveRate = Math.max(0.25, Math.min(2.0, playbackRate * jamSlewRate));
    if (wavesurfer) {
      try {
        wavesurfer.setPlaybackRate(effectiveRate, pitchLock);
      } catch {
        /* ignore if media not ready */
      }
    }

    const stretchNode = graphRef.current?.stretchNode;
    if (stretchNode) {
      void stretchNode
        .schedule({
          active: true,
          semitones: transpose,
          rate: effectiveRate,
          formantCompensation: true,
        })
        .catch(() => undefined);
    }
  }, [wavesurferRevision, transpose, pitchLock, playbackRate, jamSlewRate]);

  return null;
};

export default AudioEngine;
