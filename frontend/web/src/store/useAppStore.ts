import { create } from 'zustand';
import type { PaletteMode } from '../lib/music';

export type Tab = "play" | "theory" | "stems" | "lyrics" | "compare" | "chat" | "settings";
export type Theme = "light" | "dark";
export type LlmProvider = "local" | "openai" | "anthropic";
export type AnnouncerLevel = 0 | 1 | 2 | 3;
export type VisualizerMode = "torus" | "aura";

interface AppState {
  activeTab: Tab;
  setActiveTab: (tab: Tab) => void;
  theme: Theme;
  setTheme: (theme: Theme) => void;

  // Settings
  instrument: string;
  setInstrument: (inst: string) => void;
  difficulty: string;
  setDifficulty: (diff: string) => void;

  // LLM Provider
  llmProvider: LlmProvider;
  setLlmProvider: (provider: LlmProvider) => void;

  // Synesthesia visuals & CVD palette
  colorStorm: boolean;
  setColorStorm: (on: boolean) => void;
  toggleColorStorm: () => void;
  paletteMode: PaletteMode;
  setPaletteMode: (mode: PaletteMode) => void;
  visualizerMode: VisualizerMode;
  setVisualizerMode: (mode: VisualizerMode) => void;
  toggleVisualizerMode: () => void;

  // Adaptive Musical Announcer verbosity (0=Silent, 1=Landmarks, 2=Downbeat Barlines, 3=On-Demand)
  announcerLevel: AnnouncerLevel;
  setAnnouncerLevel: (level: AnnouncerLevel) => void;

  // Interactive theory glossary drawer topic (triggered by [theory:*] links in AURA chat)
  theoryGlossaryTopic: string | null;
  setTheoryGlossaryTopic: (topic: string | null) => void;

  // App-wide error handling
  error: string | null;
  setError: (error: string | null) => void;
}

export const useAppStore = create<AppState>((set) => ({
  activeTab: "play",
  setActiveTab: (tab) => set({ activeTab: tab }),
  theme: "dark",
  setTheme: (theme) => set({ theme }),

  instrument: "guitar",
  setInstrument: (instrument) => set({ instrument }),
  difficulty: "beginner",
  setDifficulty: (difficulty) => set({ difficulty }),

  llmProvider: "local",
  setLlmProvider: (llmProvider) => set({ llmProvider }),

  colorStorm: false,
  setColorStorm: (colorStorm) => set({ colorStorm }),
  toggleColorStorm: () => set((s) => ({ colorStorm: !s.colorStorm })),
  paletteMode: "scriabin",
  setPaletteMode: (paletteMode) => set({ paletteMode }),
  visualizerMode: "torus",
  setVisualizerMode: (visualizerMode) => set({ visualizerMode }),
  toggleVisualizerMode: () =>
    set((s) => ({ visualizerMode: s.visualizerMode === "torus" ? "aura" : "torus" })),

  announcerLevel: 1,
  setAnnouncerLevel: (announcerLevel) => set({ announcerLevel }),

  theoryGlossaryTopic: null,
  setTheoryGlossaryTopic: (theoryGlossaryTopic) => set({ theoryGlossaryTopic }),

  error: null,
  setError: (error) => set({ error }),
}));
