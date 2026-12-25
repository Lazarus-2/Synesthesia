"use client";

import React, { useEffect, useState } from "react";
import { Check, Loader2, X } from "lucide-react";
import { useAnalysisStore } from "../../store/useAnalysisStore";
import { useToastStore } from "../../store/useToastStore";
import { cancelAnalysisJob } from "../../lib/apiClient";

const STEPS = [
  { label: "Listening", threshold: 5 },
  { label: "Detecting chords", threshold: 30 },
  { label: "Analyzing theory", threshold: 60 },
  { label: "Generating your guide", threshold: 90 },
];

// Constellation positions are rolled once at module load — the visual is
// pure decoration, and computing them at render time tripped
// ``react-hooks/purity``. A static array also avoids the re-mount jitter
// you'd get from a per-mount useMemo.
const CONSTELLATION = Array.from({ length: 30 }, () => ({
  size: Math.random() * 2 + 2,
  left: Math.random() * 100,
  top: Math.random() * 100,
  duration: Math.random() * 4 + 3,
  delay: Math.random() * 5,
}));

function getActiveStep(progress: number): number {
  for (let i = STEPS.length - 1; i >= 0; i--) {
    if (progress >= STEPS[i].threshold) return i;
  }
  return 0;
}

export const AnalyzingView: React.FC = () => {
  const { jobId, jobStatus, jobProgress, jobMessage, stopProgressStream, setJobStatus, setJobId } =
    useAnalysisStore();

  const [shown, setShown] = useState(0);
  const [cancelling, setCancelling] = useState(false);

  useEffect(() => {
    if (jobStatus !== "queued" && jobStatus !== "processing") return;
    const id = setInterval(() => {
      setShown((s) => {
        if (jobProgress < s - 5) return jobProgress; // new job → reset
        if (jobProgress > s) return jobProgress; // real milestone → snap up
        const ceiling = Math.min(jobProgress + 12, 95);
        return s >= ceiling ? s : Math.min(ceiling, s + 0.4);
      });
    }, 350);
    return () => clearInterval(id);
  }, [jobStatus, jobProgress]);

  // Only show when actively processing
  if (jobStatus === "idle" || jobStatus === "done") return null;

  const activeStep = getActiveStep(jobProgress);
  const isError = jobStatus === "error";

  const handleCancel = async () => {
    if (cancelling) return;
    setCancelling(true);
    try {
      if (jobId) {
        await cancelAnalysisJob(jobId);
      }
      useToastStore.getState().info("Analysis cancelled", "Returned to upload view.");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Cancellation requested";
      useToastStore.getState().info("Analysis stopped", msg);
    } finally {
      stopProgressStream();
      setJobStatus("idle", 0, "");
      setJobId(null);
      setCancelling(false);
    }
  };

  return (
    <div className="fixed inset-0 z-40 bg-background flex items-center justify-center relative overflow-hidden">
      {/* Background constellation dots */}
      <div className="absolute inset-0 pointer-events-none z-0">
        {CONSTELLATION.map((p, i) => (
          <div
            key={i}
            className="absolute rounded-full bg-white/10 animate-pulse-glow"
            style={{
              width: `${p.size}px`,
              height: `${p.size}px`,
              left: `${p.left}%`,
              top: `${p.top}%`,
              animationDuration: `${p.duration}s`,
              animationDelay: `${p.delay}s`,
            }}
          />
        ))}
      </div>

      <div className="max-w-[600px] w-full flex flex-col items-center px-5 relative z-10">
        {/* Animated Waveform Icon */}
        <div className="relative w-48 h-48 mb-12 flex items-center justify-center">
          {/* Glowing aura */}
          <div className="absolute inset-0 bg-primary-container rounded-full blur-[60px] opacity-20 animate-pulse-glow mix-blend-screen" />
          {/* Inner glass container with wave bars */}
          <div className="relative z-10 w-32 h-32 rounded-full border border-white/10 bg-white/[0.03] backdrop-blur-xl flex items-center justify-center gap-[3px] shadow-[inset_0_0_0_1px_rgba(255,181,71,0.1)]">
            {[6, 10, 16, 20, 24, 20, 16, 10, 6].map((h, i) => (
              <div
                key={i}
                className="w-1.5 bg-gradient-to-t from-primary to-tertiary-container rounded-full wave-bar"
                style={{ height: `${h}px`, opacity: 0.7 + i * 0.03 }}
              />
            ))}
          </div>
        </div>

        {/* Pipeline Step Indicator */}
        {!isError && (
          <div className="w-full bg-white/[0.03] backdrop-blur-xl border border-white/10 rounded-xl p-8 shadow-[0_8px_32px_rgba(0,0,0,0.4)] mb-8">
            <div className="flex flex-col gap-6">
              {STEPS.map((step, i) => {
                const isDone = i < activeStep || (i === activeStep && jobProgress >= STEPS[i].threshold + 10);
                const isActive = i === activeStep && !isDone;

                return (
                  <React.Fragment key={step.label}>
                    {i > 0 && (
                      <div
                        className={`w-0.5 h-4 ml-[15px] -my-4 rounded-full ${
                          isDone ? "bg-secondary-container/30" : isActive ? "bg-primary-container/30" : "bg-white/10"
                        }`}
                      />
                    )}
                    <div className="flex items-center gap-4">
                      <div
                        className={`w-8 h-8 rounded-full flex items-center justify-center shrink-0 ${
                          isDone
                            ? "bg-secondary-container/20 border border-secondary-container glow-violet"
                            : isActive
                            ? "border border-primary-container bg-primary-container/10 inner-glow-focus"
                            : "border border-white/20 bg-white/5"
                        }`}
                      >
                        {isDone ? (
                          <Check className="w-4 h-4 text-on-secondary-container" aria-hidden="true" />
                        ) : isActive ? (
                          <Loader2 className="w-4 h-4 text-primary-container animate-spin" aria-hidden="true" />
                        ) : (
                          <span className="text-xs font-medium text-on-surface-variant">{i + 1}</span>
                        )}
                      </div>
                      <p
                        className={`${
                          isDone
                            ? "text-on-surface"
                            : isActive
                            ? "text-primary font-medium"
                            : "text-on-surface-variant"
                        }`}
                      >
                        {isActive ? `${step.label}...` : step.label}
                      </p>
                    </div>
                  </React.Fragment>
                );
              })}
            </div>
          </div>
        )}

        {/* Status Text */}
        <div className="text-center w-full">
          {isError ? (
            <>
              <h2 className="font-headline text-2xl font-medium text-error mb-2">Analysis Failed</h2>
              <p className="text-on-surface-variant mb-6">{jobMessage}</p>
              <button
                type="button"
                onClick={() => useAnalysisStore.getState().setJobStatus("idle")}
                className="px-6 py-3 primary-gradient text-on-primary rounded-full font-semibold text-sm tracking-wider uppercase hover:opacity-90 transition-opacity focus:outline-none focus-visible:ring-2 focus-visible:ring-primary"
              >
                Try another song
              </button>
            </>
          ) : (
            <>
              <h2 className="font-headline text-2xl font-medium text-on-surface mb-2">
                {jobMessage || "Processing..."}
              </h2>
              <div
                className="w-full h-2.5 rounded-full bg-white/10 overflow-hidden mt-4 mb-3"
                role="progressbar"
                aria-valuenow={Math.round(shown)}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-label="Analysis progress"
              >
                <div
                  className="progress-fill progress-shimmer relative h-full rounded-full bg-gradient-to-r from-primary to-tertiary-container"
                  style={{ width: `${Math.max(4, Math.min(100, shown))}%` }}
                />
              </div>
              <p className="text-on-surface-variant flex items-center justify-center gap-2 tabular-nums mb-6">
                <span className="w-2 h-2 rounded-full bg-primary-container animate-pulse" />
                {shown > 0 ? `${Math.round(shown)}% complete` : "Starting analysis…"}
              </p>
              <button
                type="button"
                onClick={handleCancel}
                disabled={cancelling}
                className="inline-flex items-center gap-1.5 px-5 py-2 rounded-full glass-panel border border-white/15 text-xs font-semibold uppercase tracking-wider text-on-surface-variant hover:text-error hover:border-error/40 transition-colors disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary"
              >
                <X className="w-4 h-4" aria-hidden="true" />
                {cancelling ? "Cancelling…" : "Cancel Analysis"}
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
