"use client";

// HomeClient — the interactive shell for the / route.
// Extracted from app/page.tsx (Plan 2 F1) so the Next.js page boundary
// stays a Server Component. The whole tree under here is still rendered
// client-side because every panel uses Zustand hooks, but we no longer
// implicitly opt the page module out of server rendering. This also lets
// future server-fetched data (initial analysis, user prefs from D4) pass
// down as props without a hooks dance.

import React, { Suspense, useEffect, useRef, useTransition } from "react";
import { useAppStore } from "../store/useAppStore";
import { useAnalysisStore } from "../store/useAnalysisStore";
import dynamic from "next/dynamic";
import { useAuthStore } from "../store/useAuthStore";
import { UploadModal } from "../components/Upload/UploadModal";
import { AnalyzingView } from "../components/Analysis/AnalyzingView";
import { Header } from "../components/Layout/Header";
import { BottomBar } from "../components/Player/BottomBar";
import { ToastContainer } from "../components/Layout/Toast";
import { RehearseBanner } from "../components/Player/RehearseBanner";

// ---------- Skeletons for React 19 Suspense Boundaries ----------

function PanelSkeleton({ label }: { label?: string }) {
  return (
    <div
      role="status"
      aria-label={label ? `Loading ${label}` : "Loading panel"}
      className="flex-grow flex flex-col p-6 space-y-4 animate-pulse bg-white/[0.02] rounded-lg"
    >
      <div className="h-6 w-1/3 bg-white/10 rounded" />
      <div className="h-28 w-full bg-white/5 rounded-lg" />
      <div className="space-y-2 pt-2">
        <div className="h-4 w-5/6 bg-white/5 rounded" />
        <div className="h-4 w-4/6 bg-white/5 rounded" />
        <div className="h-4 w-3/6 bg-white/5 rounded" />
      </div>
      <span className="sr-only">Loading {label || "content"}...</span>
    </div>
  );
}

function WaveformSkeleton() {
  return (
    <div
      role="status"
      aria-label="Loading waveform"
      className="w-full h-32 bg-white/[0.03] rounded-xl animate-pulse flex items-center justify-center border border-white/5"
    >
      <div className="flex items-center gap-1.5 w-3/4 justify-center opacity-30">
        {[40, 65, 30, 85, 50, 95, 45, 70, 35, 80, 60, 40, 75, 55, 90, 65, 30, 85, 40].map((h, i) => (
          <div key={i} className="w-1.5 bg-primary rounded-full transition-all" style={{ height: `${h}%` }} />
        ))}
      </div>
      <span className="sr-only">Loading waveform player...</span>
    </div>
  );
}

function TimelineSkeleton() {
  return (
    <div
      role="status"
      aria-label="Loading chord timeline"
      className="w-full h-24 bg-white/[0.03] rounded-xl animate-pulse flex items-center gap-3 p-4 border border-white/5 overflow-hidden"
    >
      {[1, 2, 3, 4, 5, 6].map((i) => (
        <div key={i} className="w-24 h-16 bg-white/5 rounded-lg shrink-0" />
      ))}
      <span className="sr-only">Loading chord timeline...</span>
    </div>
  );
}

// Dynamic Imports with loading skeletons
const WaveformPlayer = dynamic(
  () => import("../components/Player/WaveformPlayer").then((m) => m.WaveformPlayer),
  { ssr: false, loading: () => <WaveformSkeleton /> }
);
const ChordTimeline = dynamic(
  () => import("../components/Analysis/ChordTimeline").then((m) => m.ChordTimeline),
  { ssr: false, loading: () => <TimelineSkeleton /> }
);
const TheoryPanel = dynamic(
  () => import("../components/Analysis/TheoryPanel").then((m) => m.TheoryPanel),
  { ssr: false, loading: () => <PanelSkeleton label="theory" /> }
);
const ComparePanel = dynamic(
  () => import("../components/Analysis/ComparePanel").then((m) => m.ComparePanel),
  { ssr: false, loading: () => <PanelSkeleton label="compare" /> }
);
const PlayPanel = dynamic(
  () => import("../components/Player/PlayPanel").then((m) => m.PlayPanel),
  { ssr: false, loading: () => <PanelSkeleton label="play" /> }
);
const ChatPanel = dynamic(
  () => import("../components/Chat/ChatPanel").then((m) => m.ChatPanel),
  { ssr: false, loading: () => <PanelSkeleton label="chat" /> }
);
const SettingsPanel = dynamic(
  () => import("../components/Settings/SettingsPanel").then((m) => m.SettingsPanel),
  { ssr: false, loading: () => <PanelSkeleton label="settings" /> }
);
const StemMixer = dynamic(
  () => import("../components/Player/StemMixer").then((m) => m.StemMixer),
  { ssr: false, loading: () => <PanelSkeleton label="stems" /> }
);
const LyricsPanel = dynamic(
  () => import("../components/Lyrics/LyricsPanel").then((m) => m.LyricsPanel),
  { ssr: false, loading: () => <PanelSkeleton label="lyrics" /> }
);
const AuraRing = dynamic(
  () => import("../components/Synesthesia/AuraRing").then((m) => m.AuraRing),
  { ssr: false }
);
const ReharmSandbox = dynamic(
  () => import("../components/Player/ReharmSandbox").then((m) => m.ReharmSandbox),
  { ssr: false }
);
const AudioEngine = dynamic(
  () => import("../components/Player/AudioEngine").then((m) => m.AudioEngine),
  { ssr: false }
);

const RIGHT_TABS = [
  { id: "play" as const, label: "PLAY" },
  { id: "theory" as const, label: "THEORY" },
  { id: "stems" as const, label: "STEMS" },
  { id: "lyrics" as const, label: "LYRICS" },
] as const;

export default function HomeClient() {
  const { activeTab, setActiveTab } = useAppStore();
  const { analysis, jobStatus } = useAnalysisStore();
  const loadExisting = useAnalysisStore((s) => s.loadExisting);
  const loadAuth = useAuthStore((s) => s.loadFromStorage);

  const [isTabPending, startTabTransition] = useTransition();

  const handleTabSelect = (tabId: typeof activeTab) => {
    startTabTransition(() => {
      setActiveTab(tabId);
    });
  };

  // Rehydrate the JWT from localStorage once on mount so an authed user who
  // hard-reloads the player keeps the chat tab unlocked (no sign-in flash).
  useEffect(() => {
    loadAuth();
  }, [loadAuth]);

  // Open an already-analyzed song in the full player via `/?job=<id>` (Library
  // and Collections link here). Read the query param client-only from
  // window.location — NOT useSearchParams, which would force a Suspense
  // boundary and fail the static build for this page. Guard so it runs once
  // and only when nothing is already loaded.
  const jobLoadAttempted = useRef(false);
  useEffect(() => {
    if (jobLoadAttempted.current) return;
    if (useAnalysisStore.getState().analysis) return;
    const jobId = new URLSearchParams(window.location.search).get("job");
    if (!jobId) return;
    jobLoadAttempted.current = true;
    void loadExisting(jobId);
  }, [loadExisting]);

  // Show analyzing overlay when processing
  const isProcessing = jobStatus === "queued" || jobStatus === "processing" || jobStatus === "error";

  // Landing page (no analysis loaded)
  if (!analysis && !isProcessing) {
    return (
      <>
        <UploadModal />
        <ToastContainer />
      </>
    );
  }

  // Analyzing overlay. Render ONLY AnalyzingView — UploadModal is an opaque
  // fixed z-50 layer and (since `analysis` is still null while processing) it
  // would render ON TOP of the z-40 AnalyzingView, hiding the progress bar.
  if (isProcessing) {
    return (
      <>
        <AnalyzingView />
        <ToastContainer />
      </>
    );
  }

  // Player View — Stitch 12-col grid layout
  return (
    <div className="relative flex flex-col h-screen bg-background pb-16">
      {/* Scriabin Aura Ring — fixed full-screen glow behind the UI. */}
      <Suspense fallback={null}>
        <AuraRing />
      </Suspense>

      <div className="relative z-10 flex flex-col h-full">
        <Header />

        {/* On mobile the two panels STACK and the whole area scrolls (with bottom
            padding so content clears the fixed transport bar); on lg+ it's a
            fixed-height 12-col split where each panel scrolls independently. */}
        <div className="flex-grow grid grid-cols-1 lg:grid-cols-12 gap-0 overflow-y-auto lg:overflow-hidden pb-24 lg:pb-0">
          {/* Left Panel — Waveform, Chord Timeline (8 cols) */}
          <div className="lg:col-span-8 flex flex-col gap-0 p-4 lg:p-6 lg:pr-3 lg:overflow-y-auto hide-scrollbar reveal-up">
            <RehearseBanner />
            <Suspense fallback={<WaveformSkeleton />}>
              <WaveformPlayer />
            </Suspense>
            <div className="mt-4">
              <Suspense fallback={<TimelineSkeleton />}>
                <ChordTimeline />
              </Suspense>
            </div>
          </div>

          {/* Right Panel — Tabbed (4 cols). Mobile: a tall, self-contained panel
              below the waveform; lg+: fills the column height. */}
          <div
            className="lg:col-span-4 flex flex-col glass-panel border-t border-l-0 lg:border-l lg:border-t-0 border-white/5 border-r-0 border-b-0 min-h-[70vh] lg:min-h-0 reveal-up"
            style={{ animationDelay: "0.12s" }}
          >
            {/* Tab Header */}
            <div role="tablist" aria-label="Analysis panels" className="flex border-b border-white/10 shrink-0">
              {RIGHT_TABS.map((tab) => (
                <button
                  key={tab.id}
                  role="tab"
                  aria-selected={activeTab === tab.id}
                  aria-controls="analysis-tabpanel"
                  className={`flex-1 py-4 text-center text-xs font-semibold tracking-widest transition-colors relative focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary ${
                    activeTab === tab.id
                      ? "text-on-surface"
                      : "text-on-surface-variant hover:text-on-surface"
                  }`}
                  onClick={() => handleTabSelect(tab.id)}
                >
                  {tab.label}
                  {activeTab === tab.id && (
                    <div className="absolute bottom-0 left-0 right-0 h-0.5 bg-primary-container" />
                  )}
                </button>
              ))}
              {/* Extra tabs outside the "Play/Theory/Stems" group */}
              <button
                role="tab"
                aria-selected={activeTab === "compare"}
                aria-controls="analysis-tabpanel"
                className={`flex-1 py-4 text-center text-xs font-semibold tracking-widest transition-colors relative focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary ${
                  activeTab === "compare"
                    ? "text-on-surface"
                    : "text-on-surface-variant hover:text-on-surface"
                }`}
                onClick={() => handleTabSelect("compare")}
              >
                COMPARE
                {activeTab === "compare" && (
                  <div className="absolute bottom-0 left-0 right-0 h-0.5 bg-primary-container" />
                )}
              </button>
              <button
                role="tab"
                aria-selected={activeTab === "chat"}
                aria-controls="analysis-tabpanel"
                className={`flex-1 py-4 text-center text-xs font-semibold tracking-widest transition-colors relative focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary ${
                  activeTab === "chat"
                    ? "text-on-surface"
                    : "text-on-surface-variant hover:text-on-surface"
                }`}
                onClick={() => handleTabSelect("chat")}
              >
                CHAT
                {activeTab === "chat" && (
                  <div className="absolute bottom-0 left-0 right-0 h-0.5 bg-secondary-container" />
                )}
              </button>
              <button
                role="tab"
                aria-selected={activeTab === "settings"}
                aria-controls="analysis-tabpanel"
                aria-label="Settings"
                className={`px-4 py-4 text-center transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary ${
                  activeTab === "settings"
                    ? "text-on-surface"
                    : "text-on-surface-variant hover:text-on-surface"
                }`}
                onClick={() => handleTabSelect("settings")}
              >
                <span className="material-symbols-outlined text-lg">settings</span>
              </button>
            </div>

            {/* Tab Content — keyed by tab so each panel fades in on switch */}
            <div
              id="analysis-tabpanel"
              role="tabpanel"
              key={activeTab}
              className={`flex-grow overflow-hidden flex flex-col fade-in transition-opacity duration-150 ${
                isTabPending ? "opacity-70" : "opacity-100"
              }`}
            >
              <Suspense fallback={<PanelSkeleton label={activeTab} />}>
                {activeTab === "play" && <PlayPanel />}
                {activeTab === "theory" && <TheoryPanel />}
                {activeTab === "stems" && <StemMixer />}
                {activeTab === "lyrics" && <LyricsPanel />}
                {activeTab === "compare" && <ComparePanel />}
                {activeTab === "chat" && <ChatPanel />}
                {activeTab === "settings" && <SettingsPanel />}
              </Suspense>
            </div>
          </div>
        </div>

        <BottomBar />
        <ToastContainer />
      </div>
      <Suspense fallback={null}>
        <ReharmSandbox />
      </Suspense>
      <Suspense fallback={null}>
        <AudioEngine />
      </Suspense>
    </div>
  );
}
