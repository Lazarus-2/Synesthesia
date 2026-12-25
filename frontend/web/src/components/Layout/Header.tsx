"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import dynamic from "next/dynamic";
import {
  ChevronLeft,
  Heart,
  ListPlus,
  LogOut,
  Plus,
  Radio,
  User,
} from "lucide-react";
import { ConfidenceDot } from "../Analysis/ConfidenceDot";
import { PracticeLog } from "../Player/PracticeLog";
import { ModalDialog } from "./ModalDialog";
import { useAnalysisStore } from "../../store/useAnalysisStore";
import { useFavoritesStore } from "../../store/useFavoritesStore";
import { useAuthStore } from "../../store/useAuthStore";
import { useCollectionsStore } from "../../store/useCollectionsStore";
import { usePlayerStore, getWaveSurfer } from "../../store/usePlayerStore";
import { usePracticeStore } from "../../store/usePracticeStore";

const JamRoomModal = dynamic(
  () => import("../Jam/JamRoomModal").then((m) => m.JamRoomModal),
  { ssr: false }
);

const JamModalHost: React.FC<{
  isOpen: boolean;
  onClose: () => void;
  songId?: string;
  initialRoomId?: string;
}> = ({ isOpen, onClose, songId, initialRoomId }) => {
  const currentTime = usePlayerStore((s) => s.currentTime);
  const setIsPlaying = usePlayerStore((s) => s.setIsPlaying);
  const setLoopRegion = usePracticeStore((s) => s.setLoopRegion);
  const setPlaybackRate = usePracticeStore((s) => s.setPlaybackRate);

  return (
    <JamRoomModal
      isOpen={isOpen}
      onClose={onClose}
      songId={songId}
      initialRoomId={initialRoomId}
      currentPlayhead={currentTime}
      onFollowPlayhead={(t, rate, playing) => {
        const ws = getWaveSurfer();
        const dur = usePlayerStore.getState().duration;
        if (ws && dur > 0) {
          ws.seekTo(Math.min(0.999, Math.max(0, t / dur)));
        }
        setPlaybackRate(rate);
        if (usePlayerStore.getState().isPlaying !== playing) {
          setIsPlaying(playing);
        }
      }}
      onHardSeek={(targetSeconds) => {
        usePlayerStore.getState().seekToSeconds(targetSeconds);
      }}
      onReceiveLoopRegions={(regions) => {
        if (regions.length > 0) {
          const r = regions[0];
          if (r.end > r.start) {
            setLoopRegion(r.start, r.end, true);
          }
        }
      }}
    />
  );
};

const AddToCollectionMenu: React.FC<{ jobId: string }> = ({ jobId }) => {
  const [open, setOpen] = useState(false);
  const [newModalOpen, setNewModalOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [creating, setCreating] = useState(false);
  const items = useCollectionsStore((s) => s.items);
  const loaded = useCollectionsStore((s) => s.loaded);

  const toggle = () => {
    setOpen((v) => {
      const next = !v;
      if (next && !loaded) useCollectionsStore.getState().fetchAll();
      return next;
    });
  };

  const handleOpenNewModal = () => {
    setOpen(false);
    setNewName("");
    setNewModalOpen(true);
  };

  const handleCreateSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = newName.trim();
    if (!trimmed) return;
    setCreating(true);
    try {
      await useCollectionsStore.getState().create(trimmed, "collection", [jobId]);
      setNewModalOpen(false);
      setNewName("");
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="relative inline-block shrink-0">
      <button
        type="button"
        className="w-10 h-10 sm:w-12 sm:h-12 rounded-full glass-panel flex items-center justify-center hover:inner-glow-focus transition-all group shrink-0"
        onClick={toggle}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="Add to collection"
      >
        <ListPlus className="w-5 h-5 text-primary-container" aria-hidden="true" />
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-40" onClick={() => setOpen(false)} aria-hidden="true" />
          <ul
            className="absolute z-50 mt-2 right-0 min-w-[220px] max-h-80 overflow-y-auto glass-panel border border-white/10 rounded-lg overflow-hidden shadow-2xl"
            role="menu"
          >
            <li className="px-3 py-2 text-[10px] uppercase tracking-wider text-on-surface-variant border-b border-white/5">
              Add to collection
            </li>
            {loaded && items.length === 0 && (
              <li className="px-3 py-2 text-sm text-on-surface-variant">No collections yet.</li>
            )}
            {items.map((c) => (
              <li key={c.id}>
                <button
                  role="menuitem"
                  type="button"
                  className="w-full flex items-center justify-between gap-2 px-3 py-2 hover:bg-surface-container-high text-sm text-on-surface transition-colors text-left"
                  onClick={async () => {
                    await useCollectionsStore.getState().addSong(c.id, jobId);
                    setOpen(false);
                  }}
                >
                  <span className="line-clamp-1">{c.name}</span>
                  <span className="text-[10px] uppercase tracking-wider text-on-surface-variant shrink-0">
                    {c.kind === "setlist" ? "Setlist" : ""}
                  </span>
                </button>
              </li>
            ))}
            <li className="border-t border-white/5">
              <button
                role="menuitem"
                type="button"
                className="w-full flex items-center gap-2 px-3 py-2 hover:bg-surface-container-high text-sm text-primary transition-colors"
                onClick={handleOpenNewModal}
              >
                <Plus className="w-4 h-4" aria-hidden="true" />
                New collection
              </button>
            </li>
          </ul>
        </>
      )}

      <ModalDialog
        isOpen={newModalOpen}
        onClose={() => setNewModalOpen(false)}
        ariaLabelledBy="new-collection-modal-title"
      >
        <form
          onSubmit={handleCreateSubmit}
          className="glass-panel rounded-xl max-w-sm w-full p-6 border border-primary/20 bg-surface-container text-on-surface shadow-2xl space-y-4"
        >
          <h2 id="new-collection-modal-title" className="font-headline text-xl text-on-surface">
            New collection
          </h2>
          <label className="block text-xs text-on-surface-variant">
            Collection name
            <input
              type="text"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="e.g. Friday Gig"
              autoFocus
              required
              className="mt-1.5 w-full bg-surface-container-high border border-white/10 rounded-lg px-3 py-2 text-sm text-on-surface focus:border-primary focus:outline-none"
            />
          </label>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setNewModalOpen(false)}
              className="px-4 py-2 rounded-full glass-panel text-xs font-medium text-on-surface-variant hover:text-on-surface"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={creating || !newName.trim()}
              className="px-4 py-2 rounded-full primary-gradient text-on-primary text-xs font-semibold disabled:opacity-50"
            >
              {creating ? "Creating…" : "Create"}
            </button>
          </div>
        </form>
      </ModalDialog>
    </div>
  );
};

export const Header: React.FC = () => {
  const { analysis, jobId } = useAnalysisStore();
  const favoriteIds = useFavoritesStore((s) => s.ids);
  const isFavorite = jobId ? favoriteIds.includes(jobId) : false;
  const token = useAuthStore((s) => s.token);
  const user = useAuthStore((s) => s.user);
  const logout = useAuthStore((s) => s.logout);

  const [jamOpen, setJamOpen] = useState(false);
  const [initialJamRoom, setInitialJamRoom] = useState<string | undefined>(undefined);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const jamParam = new URLSearchParams(window.location.search).get("jam");
    if (jamParam) {
      queueMicrotask(() => {
        setInitialJamRoom(jamParam);
        setJamOpen(true);
      });
    }
  }, []);

  if (!analysis) return null;

  return (
    <>
      <header className="w-full px-3 sm:px-6 lg:px-16 py-3 sm:py-5 flex flex-col sm:flex-row sm:justify-between sm:items-center gap-2 sm:gap-4 glass-panel border-b-0 border-white/5 sticky top-0 z-40 shrink-0">
        <div className="flex items-center gap-2 sm:gap-4 lg:gap-6 min-w-0 w-full sm:w-auto">
          <button
            type="button"
            aria-label="Back to upload"
            className="w-9 h-9 sm:w-10 sm:h-10 rounded-full flex items-center justify-center hover:bg-white/5 transition-colors group shrink-0 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary"
            onClick={() => {
              useAnalysisStore.getState().stopProgressStream();
              useAnalysisStore.getState().setAnalysis(null);
              useAnalysisStore.getState().setJobStatus("idle");
            }}
          >
            <ChevronLeft
              className="w-5 h-5 text-on-surface-variant group-hover:text-primary transition-colors"
              aria-hidden="true"
            />
          </button>
          <div className="flex flex-col min-w-0">
            <h1 className="font-headline text-xl sm:text-2xl lg:text-4xl font-semibold tracking-tight text-white mb-0.5 truncate">
              {analysis.title || "Untitled"}
            </h1>
            <p className="text-on-surface-variant text-xs sm:text-sm truncate">
              {analysis.artist || "Unknown Artist"}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-1.5 sm:gap-3 lg:gap-4 overflow-x-auto hide-scrollbar shrink-0 max-w-full -mx-3 px-3 sm:mx-0 sm:px-0">
          {/* Key Badge */}
          <div className="px-3 py-1 rounded-full bg-white/5 border border-white/10 flex items-center gap-2 shrink-0">
            <span className="text-xs text-secondary tracking-wider uppercase font-medium">
              Key
            </span>
            <span className="text-sm font-semibold text-on-surface">
              {analysis.key || "—"}
            </span>
            <ConfidenceDot value={analysis.key_confidence} label="Key detection" />
          </div>
          {/* Tempo Badge */}
          <div className="px-3 py-1 rounded-full bg-white/5 border border-white/10 flex items-center gap-2 shrink-0">
            <span className="text-xs text-on-surface-variant tracking-wider uppercase font-medium">
              BPM
            </span>
            <span className="text-sm font-semibold text-on-surface">
              {Math.round(analysis.tempo) || "—"}
            </span>
            <ConfidenceDot value={analysis.tempo_confidence} label="Tempo detection" />
          </div>
          {/* Time Signature Badge */}
          <div className="px-3 py-1 rounded-full bg-white/5 border border-white/10 flex items-center gap-2 shrink-0">
            <span className="text-xs text-on-surface-variant tracking-wider uppercase font-medium">
              Time
            </span>
            <span className="text-sm font-semibold text-on-surface">
              {analysis.time_signature || "—"}
            </span>
            <ConfidenceDot value={analysis.time_signature_confidence} label="Meter detection" />
          </div>
          {/* Practice Log Badge */}
          <PracticeLog />

          {/* Collaborative Jam Room trigger */}
          <button
            type="button"
            onClick={() => setJamOpen(true)}
            aria-label="Jam Room"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full glass-panel border border-primary/30 text-xs font-semibold text-primary hover:bg-primary/10 transition-colors shrink-0 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary"
          >
            <Radio className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Jam</span>
          </button>

          {/* Navigation links */}
          <Link
            href="/library"
            className="text-xs sm:text-sm text-on-surface-variant hover:text-primary transition-colors shrink-0 px-1"
          >
            Library
          </Link>
          <Link
            href="/collections"
            className="text-xs sm:text-sm text-on-surface-variant hover:text-primary transition-colors shrink-0 px-1"
          >
            Collections
          </Link>

          {/* Add to collection (auth-gated) */}
          {token && jobId && <AddToCollectionMenu jobId={jobId} />}

          {/* Auth User Menu / Sign In */}
          {token && user ? (
            <div className="flex items-center gap-1.5 shrink-0">
              <span className="hidden md:inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-white/5 border border-white/10 text-xs text-on-surface">
                <User className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
                <span className="max-w-[80px] truncate">{user.username}</span>
              </span>
              <button
                type="button"
                onClick={logout}
                aria-label="Sign out"
                title="Sign out"
                className="w-9 h-9 rounded-full glass-panel flex items-center justify-center text-on-surface-variant hover:text-error transition-colors shrink-0"
              >
                <LogOut className="w-4 h-4" aria-hidden="true" />
              </button>
            </div>
          ) : (
            <Link
              href="/login"
              className="px-3 py-1 rounded-full glass-panel text-xs font-semibold text-primary hover:border-primary/40 transition-colors shrink-0"
            >
              Sign in
            </Link>
          )}

          {/* Favorite Button */}
          <button
            type="button"
            className="w-10 h-10 sm:w-12 sm:h-12 rounded-full glass-panel flex items-center justify-center hover:inner-glow-focus transition-all group ml-1 sm:ml-2 shrink-0 disabled:opacity-40"
            onClick={() => {
              if (!jobId) return;
              const fav = useFavoritesStore.getState();
              if (fav.has(jobId)) fav.remove(jobId);
              else fav.add(jobId);
            }}
            disabled={!jobId}
            aria-pressed={isFavorite}
            aria-label={isFavorite ? "Remove from favorites" : "Add to favorites"}
          >
            <Heart
              className={`w-5 h-5 text-primary-container ${isFavorite ? "fill-current" : ""}`}
              aria-hidden="true"
            />
          </button>
        </div>
      </header>

      {jamOpen && (
        <JamModalHost
          isOpen={jamOpen}
          onClose={() => setJamOpen(false)}
          songId={jobId ?? undefined}
          initialRoomId={initialJamRoom}
        />
      )}
    </>
  );
};
