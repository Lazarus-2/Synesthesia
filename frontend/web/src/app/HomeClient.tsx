"use client";

import React, { Suspense, useEffect, useRef, useTransition } from "react";
import dynamic from "next/dynamic";
import { Settings } from "lucide-react";
import { useAppStore, type Tab } from "../store/useAppStore";
import { useAnalysisStore } from "../store/useAnalysisStore";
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
const LookaheadBanner = dynamic(
  () => import("../components/Player/LookaheadBanner").then((m) => m.LookaheadBanner),
  { ssr: false }
);
const MusicalAnnouncer = dynamic(
  () => import("../components/Analysis/MusicalAnnouncer").then((m) => m.MusicalAnnouncer),
  { ssr: false }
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
const WebGpuVisualizer = dynamic(
  () => import("../components/Synesthesia/WebGpuVisualizer").then((m) => m.WebGpuVisualizer),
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

const ALL_TABS: { id: Tab; label: string; isSettings?: boolean }[] = [
  { id: "play", label: "PLAY" },
  { id: "theory", label: "THEORY" },
  { id: "stems", label: "STEMS" },
  { id: "lyrics", label: "LYRICS" },
  { id: "compare", label: "COMPARE" },
  { id: "chat", label: "CHAT" },
  { id: "settings", label: "Settings", isSettings: true },
];

export default function HomeClient() {
  const { activeTab, setActiveTab, visualizerMode } = useAppStore();
  const { analysis, jobStatus } = useAnalysisStore();
  const loadExisting = useAnalysisStore((s) => s.loadExisting);
  const loadAuth = useAuthStore((s) => s.loadFromStorage);
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const [isTabPending, startTabTransition] = useTransition();

  const handleTabSelect = (tabId: Tab) => {
    startTabTransition(() => {
      setActiveTab(tabId);
    });
  };

  const handleTabKeyDown = (e: React.KeyboardEvent, idx: number) => {
    let nextIdx = -1;
    if (e.key === "ArrowRight") {
      e.preventDefault();
      nextIdx = (idx + 1) % ALL_TABS.length;
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      nextIdx = (idx - 1 + ALL_TABS.length) % ALL_TABS.length;
    } else if (e.key === "Home") {
      e.preventDefault();
      nextIdx = 0;
    } else if (e.key === "End") {
      e.preventDefault();
      nextIdx = ALL_TABS.length - 1;
    }
    if (nextIdx !== -1) {
      handleTabSelect(ALL_TABS[nextIdx].id);
      tabRefs.current[nextIdx]?.focus();
    }
  };

  useEffect(() => {
    loadAuth();
  }, [loadAuth]);

  const jobLoadAttempted = useRef(false);
  useEffect(() => {
    if (jobLoadAttempted.current) return;
    if (useAnalysisStore.getState().analysis) return;
    const jobId = new URLSearchParams(window.location.search).get("job");
    if (!jobId) return;
    jobLoadAttempted.current = true;
    void loadExisting(jobId);
  }, [loadExisting]);

  const isProcessing = jobStatus === "queued" || jobStatus === "processing" || jobStatus === "error";

  if (!analysis && !isProcessing) {
    return (
      <>
        <UploadModal />
        <ToastContainer />
      </>
    );
  }

  if (isProcessing) {
    return (
      <>
        <AnalyzingView />
        <ToastContainer />
      </>
    );
  }

  return (
    <div className="relative flex flex-col h-screen bg-background pb-16">
      {/* Scriabin Aura Ring — always mounted behind the player UI */}
      <Suspense fallback={null}>
        <AuraRing />
      </Suspense>

      <div className="relative z-10 flex flex-col h-full">
        <Header />

        <div className="flex-grow grid grid-cols-1 lg:grid-cols-12 gap-0 overflow-y-auto lg:overflow-hidden pb-24 lg:pb-0">
          {/* Left Panel — Torus Visualizer, Waveform, Lookahead, Chord Timeline (8 cols) */}
          <div className="lg:col-span-8 flex flex-col gap-0 p-4 lg:p-6 lg:pr-3 lg:overflow-y-auto hide-scrollbar reveal-up">
            <RehearseBanner />

            {visualizerMode === "torus" && (
              <div className="h-44 sm:h-52 rounded-xl overflow-hidden border border-white/10 mb-4 shrink-0">
                <Suspense fallback={null}>
                  <WebGpuVisualizer />
                </Suspense>
              </div>
            )}

            <Suspense fallback={<WaveformSkeleton />}>
              <WaveformPlayer />
            </Suspense>

            <Suspense fallback={null}>
              <LookaheadBanner />
            </Suspense>

            <div className="mt-4">
              <Suspense fallback={<TimelineSkeleton />}>
                <ChordTimeline />
              </Suspense>
            </div>
          </div>

          {/* Right Panel — Tabbed (4 cols) */}
          <div
            className="lg:col-span-4 flex flex-col glass-panel border-t border-l-0 lg:border-l lg:border-t-0 border-white/5 border-r-0 border-b-0 min-h-[70vh] lg:min-h-0 reveal-up"
            style={{ animationDelay: "0.12s" }}
          >
            {/* Horizontally scrollable W3C APG Tab Header */}
            <div
              role="tablist"
              aria-label="Analysis panels"
              className="flex border-b border-white/10 shrink-0 overflow-x-auto hide-scrollbar"
            >
              {ALL_TABS.map((tab, idx) => {
                const isSelected = activeTab === tab.id;
                const underlineColor = tab.id === "chat" ? "bg-secondary" : "bg-primary-container";
                return (
                  <button
                    key={tab.id}
                    ref={(el) => {
                      tabRefs.current[idx] = el;
                    }}
                    type="button"
                    role="tab"
                    tabIndex={isSelected ? 0 : -1}
                    aria-selected={isSelected}
                    aria-controls="analysis-tabpanel"
                    aria-label={tab.isSettings ? "Settings" : undefined}
                    className={`${
                      tab.isSettings ? "px-4 shrink-0" : "flex-1 min-w-[68px]"
                    } py-4 text-center text-xs font-semibold tracking-widest transition-colors relative focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary ${
                      isSelected ? "text-on-surface" : "text-on-surface-variant hover:text-on-surface"
                    }`}
                    onClick={() => handleTabSelect(tab.id)}
                    onKeyDown={(e) => handleTabKeyDown(e, idx)}
                  >
                    {tab.isSettings ? (
                      <Settings className="w-4 h-4 mx-auto" aria-hidden="true" />
                    ) : (
                      tab.label
                    )}
                    {isSelected && (
                      <div className={`absolute bottom-0 left-0 right-0 h-0.5 ${underlineColor}`} />
                    )}
                  </button>
                );
              })}
            </div>

            {/* Tab Content */}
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
        <Suspense fallback={null}>
          <MusicalAnnouncer />
        </Suspense>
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
