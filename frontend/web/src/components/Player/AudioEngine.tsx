"use client";

import React, { useEffect, useRef } from "react";
import { usePracticeStore } from "../../store/usePracticeStore";
import { usePlayerStore } from "../../store/usePlayerStore";
import {
  getSharedAudioContext,
  ensureAudioContextResumed,
  initDualModeTransport,
} from "../../lib/audioGraph";
import { isModeASupported, RingBufferState } from "../../lib/ringBuffer";

/** Audio-engine bridge.
 *
 *  Routes the WaveSurfer-driven ``<audio>`` element through a SoundTouch
 *  Dual-Mode AudioWorklet:
 *
 *      MediaElementAudioSourceNode → SoundTouch worklet → Master Bus → AudioDestinationNode
 *
 *  Features Dual-Mode AudioWorklet Transport:
 *    - Mode A (when crossOriginIsolated && SharedArrayBuffer available):
 *        Lock-free SPSC Ring Buffer over SharedArrayBuffer with unbounded 32-bit monotonic pointers.
 *    - Mode B (when not crossOriginIsolated):
 *        Transferable Float32Array over MessagePort for cross-origin or iframe embedding.
 *
 *  The worklet does BOTH jobs the practice tools need:
 *    - ``pitchSemitones``  → transpose (±, pitch only, tempo unchanged)
 *    - ``playbackRate``    → pitch-PRESERVED time-stretch (clamped to [0.25, 2.0]).
 *
 *  Renders nothing (mounted once at the top of HomeClient).
 */
export const AudioEngine: React.FC = () => {
  const wavesurfer = usePlayerStore((s) => s.wavesurfer);
  const isPlaying = usePlayerStore((s) => s.isPlaying);
  const transpose = usePracticeStore((s) => s.transpose);
  const pitchLock = usePracticeStore((s) => s.pitchLock);
  const playbackRate = usePracticeStore((s) => s.playbackRate);

  const transposeRef = useRef(transpose);
  useEffect(() => {
    transposeRef.current = transpose;
  }, [transpose]);

  const transportRef = useRef<RingBufferState | null>(null);

  const graphRef = useRef<{
    src: MediaElementAudioSourceNode;
    soundTouchNode: AudioWorkletNode | null;
    rawAudio: HTMLMediaElement;
    cleanup: () => void;
  } | null>(null);

  // Resume AudioContext on playback start or user gesture to satisfy browser autoplay policy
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

  // Build the unified audio graph once per media element
  useEffect(() => {
    if (!wavesurfer) return;
    const media: HTMLMediaElement | undefined = (
      wavesurfer as unknown as { getMediaElement?: () => HTMLMediaElement }
    ).getMediaElement?.();
    if (!media) return;
    if (graphRef.current?.rawAudio === media) return; // already built

    let cancelled = false;

    (async () => {
      // Prefer Tone's context if loaded, otherwise fallback to shared AudioContext
      let rawCtx: AudioContext | null = null;
      let toneCtx: any = null;

      try {
        const tone = await import("tone");
        toneCtx = tone.getContext();
        rawCtx = toneCtx.rawContext as unknown as AudioContext;
      } catch {
        rawCtx = getSharedAudioContext();
      }

      if (!rawCtx || cancelled) return;

      let src: MediaElementAudioSourceNode;
      try {
        src = rawCtx.createMediaElementSource(media);
      } catch (err) {
        console.warn("AudioEngine: createMediaElementSource failed:", err);
        return;
      }

      // Initialize Dual-Mode Transport (Mode A vs Mode B)
      const transport = initDualModeTransport();
      transportRef.current = transport;

      // Load SoundTouch / time-stretch worklet processor
      let soundTouchNode: AudioWorkletNode | null = null;
      try {
        if (toneCtx?.addAudioWorkletModule) {
          await toneCtx.addAudioWorkletModule("/soundtouch-processor.js");
          if (cancelled) return;
          soundTouchNode = toneCtx.createAudioWorkletNode("soundtouch-processor", {
            numberOfInputs: 1,
            numberOfOutputs: 1,
            outputChannelCount: [2],
          });
        } else if (rawCtx.audioWorklet?.addModule) {
          await rawCtx.audioWorklet.addModule("/soundtouch-processor.js");
          if (cancelled) return;
          soundTouchNode = new AudioWorkletNode(rawCtx, "soundtouch-processor", {
            numberOfInputs: 1,
            numberOfOutputs: 1,
            outputChannelCount: [2],
          });
        }
      } catch (err) {
        console.warn("AudioEngine: SoundTouch worklet unavailable, routing direct:", err);
        soundTouchNode = null;
      }

      // Configure Dual-Mode transport on worklet port
      if (soundTouchNode?.port) {
        try {
          if (transport.mode === "mode-a-sab" && transport.sharedBuffer) {
            soundTouchNode.port.postMessage({
              type: "INIT_TRANSPORT",
              mode: "mode-a-sab",
              sab: transport.sharedBuffer,
              capacity: transport.capacity,
              mask: transport.mask,
            });
          } else {
            soundTouchNode.port.postMessage({
              type: "INIT_TRANSPORT",
              mode: "mode-b-port",
              capacity: transport.capacity,
            });
          }
        } catch {
          /* ignore */
        }
      }

      // Wire: src → [soundTouchNode] → destination
      const dest = rawCtx.destination;
      const stNode = soundTouchNode as unknown as AudioNode | null;
      let wired = false;

      if (stNode) {
        try {
          src.connect(stNode);
          stNode.connect(dest);
          wired = true;
        } catch (err) {
          console.warn("AudioEngine: soundtouch connection failed, routing direct:", err);
          try { src.disconnect(); } catch { /* */ }
          try { stNode.disconnect(); } catch { /* */ }
          soundTouchNode = null;
        }
      }

      if (!wired) {
        try {
          src.connect(dest);
        } catch (err) {
          console.error("AudioEngine: direct output connection failed:", err);
        }
      }

      // Seed initial transpose and clamped playback rate
      if (soundTouchNode) {
        const ps = soundTouchNode.parameters.get("pitchSemitones");
        if (ps) ps.value = transposeRef.current;

        const pr = soundTouchNode.parameters.get("playbackRate");
        if (pr) {
          const safeRate = Math.max(0.25, Math.min(2.0, playbackRate));
          pr.value = pitchLock ? safeRate : 1.0;
        }
      }

      graphRef.current = {
        src,
        soundTouchNode,
        rawAudio: media,
        cleanup: () => {
          try { src.disconnect(); } catch { /* */ }
          try { (soundTouchNode as unknown as AudioNode | null)?.disconnect(); } catch { /* */ }
        },
      };
    })();

    return () => {
      cancelled = true;
    };
  }, [wavesurfer]);

  // Live transpose update
  useEffect(() => {
    const node = graphRef.current?.soundTouchNode;
    const ps = node?.parameters.get("pitchSemitones");
    if (ps) ps.value = transpose;
  }, [transpose]);

  // Live pitch-lock slowdown update clamped between [0.25, 2.0]
  useEffect(() => {
    const node = graphRef.current?.soundTouchNode;
    const pr = node?.parameters.get("playbackRate");
    if (pr) {
      const safeRate = Math.max(0.25, Math.min(2.0, playbackRate));
      pr.value = pitchLock ? safeRate : 1.0;
    }
  }, [pitchLock, playbackRate]);

  // Cleanup on audio element change
  useEffect(() => {
    return () => {
      const g = graphRef.current;
      const liveMedia = (
        wavesurfer as unknown as { getMediaElement?: () => HTMLMediaElement } | null
      )?.getMediaElement?.();
      if (g && g.rawAudio !== liveMedia) {
        g.cleanup();
        graphRef.current = null;
      }
    };
  }, [wavesurfer]);

  return null;
};

export default AudioEngine;
