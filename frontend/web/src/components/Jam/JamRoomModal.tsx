"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  JamRoomClient,
  InstrumentRole,
  PeerAwareness,
  JamRoomState,
  LoopRegion,
  ChordOverrides,
} from "../../lib/collaboration/jamRoom";
import { SyncStats } from "../../lib/collaboration/clockSync";

export interface JamRoomModalProps {
  isOpen: boolean;
  onClose: () => void;
  songId?: string;
  initialRoomId?: string;
  currentPlayhead?: number;
  onFollowPlayhead?: (time: number, rate: number, isPlaying: boolean) => void;
  onReceiveLoopRegions?: (regions: LoopRegion[]) => void;
  onReceiveChordOverrides?: (overrides: ChordOverrides) => void;
}

const INSTRUMENT_ROLES: InstrumentRole[] = [
  "Guitar",
  "Piano",
  "Bass",
  "Drums",
  "Vocal",
  "Other",
];

const COLOR_PRESETS = [
  "#ffd9ab", // Amber (Synesthesia Primary)
  "#d0bcff", // Electric Violet
  "#6ee7b7", // Emerald
  "#67e8f9", // Cyan
  "#fca5a5", // Coral
  "#fbcfe8", // Pink
];

interface ChatMessage {
  sender: string;
  user: string;
  text: string;
  timestamp: number;
}

export const JamRoomModal: React.FC<JamRoomModalProps> = ({
  isOpen,
  onClose,
  songId,
  initialRoomId,
  currentPlayhead = 0,
  onFollowPlayhead,
  onReceiveLoopRegions,
  onReceiveChordOverrides,
}) => {
  // Connection & Room state
  const [activeRoomId, setActiveRoomId] = useState<string | null>(initialRoomId || null);
  const [roomIdInput, setRoomIdInput] = useState(initialRoomId || "");
  const [prevInitialRoomId, setPrevInitialRoomId] = useState(initialRoomId);
  if (initialRoomId !== prevInitialRoomId) {
    setPrevInitialRoomId(initialRoomId);
    if (initialRoomId && !activeRoomId) {
      setRoomIdInput(initialRoomId);
    }
  }
  const [userName, setUserName] = useState("Musician");
  const [selectedRole, setSelectedRole] = useState<InstrumentRole>("Guitar");
  const [selectedColor, setSelectedColor] = useState(COLOR_PRESETS[0]);
  const [connectionStatus, setConnectionStatus] = useState<
    "connecting" | "connected" | "disconnected" | "reconnecting"
  >("disconnected");

  // Live session state
  const [roomState, setRoomState] = useState<JamRoomState | null>(null);
  const [peers, setPeers] = useState<PeerAwareness[]>([]);
  const [syncStats, setSyncStats] = useState<SyncStats>({
    offsetMs: 0,
    rttMs: 0,
    sampleCount: 0,
    status: "uncalibrated",
    lastSyncTime: 0,
  });

  // Client synchronized toggles
  const [followHostPlayhead, setFollowHostPlayhead] = useState(true);
  const [broadcastPlayhead, setBroadcastPlayhead] = useState(false);
  const [shareLoops, setShareLoops] = useState(true);
  const [shareReharms, setShareReharms] = useState(true);

  // Chat / Rehearsal cues
  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([]);
  const [chatInput, setChatInput] = useState("");
  const [copiedLink, setCopiedLink] = useState(false);

  const clientRef = useRef<JamRoomClient | null>(null);

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      if (clientRef.current) {
        clientRef.current.disconnect();
        clientRef.current = null;
      }
    };
  }, []);

  // Connect / Join a room
  const joinRoom = useCallback(
    (targetRoomId: string) => {
      const trimmed = targetRoomId.trim();
      if (!trimmed) return;

      if (clientRef.current) {
        clientRef.current.disconnect();
        clientRef.current = null;
      }

      const client = new JamRoomClient(
        {
          roomId: trimmed,
          userName,
          role: selectedRole,
          color: selectedColor,
        },
        {
          onConnectionChange: (status) => setConnectionStatus(status),
          onStateChange: (state) => {
            setRoomState(state);
            setPeers(state.peers);
          },
          onPeersChange: (newPeers) => setPeers(newPeers),
          onSyncStatsChange: (stats) => setSyncStats(stats),
          onPlayheadUpdate: (t, rate, isPlaying, sender) => {
            if (followHostPlayhead && onFollowPlayhead) {
              onFollowPlayhead(t, rate, isPlaying);
            }
          },
          onLoopRegionsChange: (regions) => {
            if (shareLoops && onReceiveLoopRegions) {
              onReceiveLoopRegions(regions);
            }
          },
          onChordOverridesChange: (overrides) => {
            if (shareReharms && onReceiveChordOverrides) {
              onReceiveChordOverrides(overrides);
            }
          },
          onChatMessage: (msg) => {
            setChatMessages((prev) => [...prev.slice(-49), msg]);
          },
        }
      );

      clientRef.current = client;
      setActiveRoomId(trimmed);
      client.connect();
    },
    [
      userName,
      selectedRole,
      selectedColor,
      followHostPlayhead,
      shareLoops,
      shareReharms,
      onFollowPlayhead,
      onReceiveLoopRegions,
      onReceiveChordOverrides,
    ]
  );

  // Create a brand new room
  const handleCreateRoom = useCallback(() => {
    const randomId = `jam_${Math.random().toString(36).substring(2, 9)}`;
    joinRoom(randomId);
  }, [joinRoom]);

  // Leave active room
  const handleLeaveRoom = useCallback(() => {
    if (clientRef.current) {
      clientRef.current.disconnect();
      clientRef.current = null;
    }
    setActiveRoomId(null);
    setRoomState(null);
    setPeers([]);
    setConnectionStatus("disconnected");
    setChatMessages([]);
  }, []);

  // Copy room link to clipboard
  const handleCopyInvite = useCallback(() => {
    if (!activeRoomId) return;
    const shareUrl =
      typeof window !== "undefined"
        ? `${window.location.origin}${window.location.pathname}?jam=${activeRoomId}`
        : activeRoomId;
    navigator.clipboard.writeText(shareUrl).then(() => {
      setCopiedLink(true);
      setTimeout(() => setCopiedLink(false), 2000);
    });
  }, [activeRoomId]);

  // Send rehearsal cue / chat
  const handleSendChat = useCallback(
    (e?: React.FormEvent) => {
      if (e) e.preventDefault();
      if (!chatInput.trim() || !clientRef.current) return;
      clientRef.current.sendChatMessage(chatInput);
      setChatInput("");
    },
    [chatInput]
  );

  // Periodic playhead broadcasting when active as master
  useEffect(() => {
    if (!activeRoomId || !broadcastPlayhead || !clientRef.current) return;
    const interval = setInterval(() => {
      clientRef.current?.broadcastPlayhead(currentPlayhead, 1.0, true);
    }, 50); // 20Hz
    return () => clearInterval(interval);
  }, [activeRoomId, broadcastPlayhead, currentPlayhead]);

  // Calculate live slewing metrics
  const slewRateMetrics = useMemo(() => {
    if (!roomState || !roomState.config.isPlaying || !activeRoomId) {
      return { rate: 1.0, driftMs: 0, statusLabel: "In Sync" };
    }
    const currentSync = syncStats.offsetMs;
    const driftMs = Math.round(currentSync);
    const absDrift = Math.abs(driftMs);

    let statusLabel = "In Sync (< 5ms)";
    let rate = 1.0;
    if (absDrift > 5) {
      const correction = (driftMs / 1000) * 0.05;
      rate = 1.0 + Math.min(0.005, Math.max(-0.005, correction));
      statusLabel = `Micro-Slewing (${rate > 1.0 ? "+" : ""}${((rate - 1.0) * 100).toFixed(2)}%)`;
    }
    return { rate, driftMs, statusLabel };
  }, [roomState, syncStats.offsetMs, activeRoomId]);

  if (!isOpen) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="jam-modal-title"
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-md animate-fade-in"
    >
      <div className="relative w-full max-w-4xl max-h-[90vh] flex flex-col rounded-2xl glass-panel bg-surface-container/95 border border-white/10 shadow-2xl overflow-hidden text-on-surface">
        {/* Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-white/10 bg-surface-container-high/60">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-primary/20 border border-primary/30 flex items-center justify-center text-primary">
              <span aria-hidden="true" className="material-symbols-outlined text-2xl">sensors</span>
            </div>
            <div>
              <h2 id="jam-modal-title" className="text-xl font-bold font-headline text-primary">
                Collaborative Jam Room
              </h2>
              <p className="text-xs text-on-surface/60">
                Sub-10ms NTP Audio Clock Sync • 20Hz Playhead • WebTransport & Yjs
              </p>
            </div>
          </div>

          <div className="flex items-center gap-3">
            {/* Status indicator */}
            <div className="flex items-center gap-2 px-3 py-1 rounded-full text-xs font-medium glass-panel border border-white/10">
              <span
                className={`w-2 h-2 rounded-full ${
                  connectionStatus === "connected"
                    ? "bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.8)]"
                    : connectionStatus === "connecting" || connectionStatus === "reconnecting"
                    ? "bg-amber-400 animate-ping"
                    : "bg-red-400"
                }`}
              />
              <span className="capitalize">{connectionStatus}</span>
            </div>

            <button
              onClick={onClose}
              className="p-2 rounded-full hover:bg-white/10 text-on-surface/70 hover:text-white transition"
              aria-label="Close Modal"
            >
              <span aria-hidden="true" className="material-symbols-outlined text-xl">close</span>
            </button>
          </div>
        </div>

        {/* Content Body */}
        <div className="flex-1 overflow-y-auto p-6 space-y-6">
          {/* Room Connection Card */}
          {!activeRoomId ? (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-6 p-6 rounded-xl glass-panel border border-white/10 bg-surface-container-low/60">
              {/* Profile Config */}
              <div className="space-y-4">
                <h3 className="text-sm font-semibold text-primary uppercase tracking-wider">
                  1. Your Musician Profile
                </h3>
                <div>
                  <label className="block text-xs text-on-surface/70 mb-1">Display Name</label>
                  <input
                    type="text"
                    value={userName}
                    onChange={(e) => setUserName(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg bg-surface-container-highest/60 border border-white/10 focus:border-primary/50 outline-none text-sm"
                    placeholder="e.g. Jimi, Miles, Jaco"
                  />
                </div>

                <div>
                  <label className="block text-xs text-on-surface/70 mb-1">Instrument Role</label>
                  <div className="grid grid-cols-3 gap-2">
                    {INSTRUMENT_ROLES.map((role) => (
                      <button
                        key={role}
                        type="button"
                        onClick={() => setSelectedRole(role)}
                        className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition ${
                          selectedRole === role
                            ? "bg-primary text-on-primary border-primary font-bold shadow-md"
                            : "glass-panel border-white/10 text-on-surface/80 hover:border-primary/30"
                        }`}
                      >
                        {role}
                      </button>
                    ))}
                  </div>
                </div>

                <div>
                  <label className="block text-xs text-on-surface/70 mb-1">Avatar Color</label>
                  <div className="flex items-center gap-3">
                    {COLOR_PRESETS.map((color) => (
                      <button
                        key={color}
                        type="button"
                        onClick={() => setSelectedColor(color)}
                        style={{ backgroundColor: color }}
                        className={`w-7 h-7 rounded-full border-2 transition ${
                          selectedColor === color
                            ? "border-white scale-110 shadow-lg"
                            : "border-transparent opacity-80 hover:opacity-100"
                        }`}
                        aria-label={`Select color ${color}`}
                      />
                    ))}
                  </div>
                </div>
              </div>

              {/* Join or Create Action */}
              <div className="space-y-4 flex flex-col justify-between border-t md:border-t-0 md:border-l border-white/10 pt-4 md:pt-0 md:pl-6">
                <div>
                  <h3 className="text-sm font-semibold text-primary uppercase tracking-wider mb-2">
                    2. Connect to Session
                  </h3>
                  <p className="text-xs text-on-surface/60 mb-4">
                    Host a collaborative jam or enter a shared Room ID to synchronize audio,
                    loops, and reharms in real-time.
                  </p>

                  <button
                    onClick={handleCreateRoom}
                    className="w-full py-2.5 px-4 rounded-xl primary-gradient text-on-primary font-bold text-sm shadow-lg hover:brightness-110 transition flex items-center justify-center gap-2 mb-4"
                  >
                    <span aria-hidden="true" className="material-symbols-outlined text-lg">add_circle</span>
                    Create New Jam Room
                  </button>

                  <div className="relative flex py-2 items-center">
                    <div className="flex-grow border-t border-white/10" />
                    <span className="flex-shrink mx-3 text-xs text-on-surface/40 uppercase">Or</span>
                    <div className="flex-grow border-t border-white/10" />
                  </div>

                  <div className="flex gap-2 mt-2">
                    <input
                      type="text"
                      value={roomIdInput}
                      onChange={(e) => setRoomIdInput(e.target.value)}
                      placeholder="Enter Room ID (e.g. jam_a8f92b)"
                      className="flex-1 px-3 py-2 rounded-lg bg-surface-container-highest/60 border border-white/10 focus:border-primary/50 outline-none text-sm"
                    />
                    <button
                      onClick={() => joinRoom(roomIdInput)}
                      disabled={!roomIdInput.trim()}
                      className="px-4 py-2 rounded-lg glass-panel hover:bg-primary/20 border border-primary/30 text-primary font-semibold text-sm transition disabled:opacity-40 disabled:cursor-not-allowed"
                    >
                      Join
                    </button>
                  </div>
                </div>
              </div>
            </div>
          ) : (
            <>
              {/* Active Room Top Bar */}
              <div className="flex flex-wrap items-center justify-between gap-4 p-4 rounded-xl glass-panel border border-white/10 bg-surface-container-high/40">
                <div className="flex items-center gap-3">
                  <div className="px-3 py-1.5 rounded-lg bg-surface-container-highest border border-white/10 font-mono text-sm text-primary font-bold">
                    {activeRoomId}
                  </div>
                  <button
                    onClick={handleCopyInvite}
                    className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg glass-panel hover:bg-white/10 text-xs font-medium text-on-surface/90 transition border border-white/10"
                  >
                    <span aria-hidden="true" className="material-symbols-outlined text-base">
                      {copiedLink ? "check" : "share"}
                    </span>
                    {copiedLink ? "Copied!" : "Invite Link"}
                  </button>
                  {roomState?.isHost && (
                    <span className="px-2.5 py-1 rounded-full bg-primary/20 text-primary border border-primary/30 text-xs font-semibold flex items-center gap-1">
                      <span aria-hidden="true" className="material-symbols-outlined text-sm">stars</span>
                      Host
                    </span>
                  )}
                </div>

                <div className="flex items-center gap-3">
                  <button
                    onClick={handleLeaveRoom}
                    className="px-3 py-1.5 rounded-lg bg-red-500/20 hover:bg-red-500/30 border border-red-500/30 text-red-300 text-xs font-semibold transition flex items-center gap-1.5"
                  >
                    <span aria-hidden="true" className="material-symbols-outlined text-base">logout</span>
                    Leave Room
                  </button>
                </div>
              </div>

              {/* Real-Time Telemetry & Sync Metrics */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                {/* RTT Metric */}
                <div className="p-4 rounded-xl glass-panel border border-white/10 bg-surface-container-low/40">
                  <div className="flex items-center justify-between text-xs text-on-surface/60 mb-1">
                    <span>Round-Trip Latency (RTT)</span>
                    <span aria-hidden="true" className="material-symbols-outlined text-base text-primary/70">
                      network_check
                    </span>
                  </div>
                  <div className="text-2xl font-bold font-mono text-white">
                    {syncStats.rttMs.toFixed(1)}{" "}
                    <span className="text-sm font-normal text-on-surface/60">ms</span>
                  </div>
                  <div className="text-[11px] text-on-surface/50 mt-1">
                    {syncStats.sampleCount} NTP datagram samples
                  </div>
                </div>

                {/* Clock Offset Metric */}
                <div className="p-4 rounded-xl glass-panel border border-white/10 bg-surface-container-low/40">
                  <div className="flex items-center justify-between text-xs text-on-surface/60 mb-1">
                    <span>Clock Offset (Δt)</span>
                    <span aria-hidden="true" className="material-symbols-outlined text-base text-secondary">
                      schedule
                    </span>
                  </div>
                  <div className="text-2xl font-bold font-mono text-secondary">
                    {syncStats.offsetMs >= 0 ? "+" : ""}
                    {syncStats.offsetMs.toFixed(2)}{" "}
                    <span className="text-sm font-normal text-on-surface/60">ms</span>
                  </div>
                  <div className="text-[11px] text-on-surface/50 mt-1">
                    Lowest-RTT median filtered
                  </div>
                </div>

                {/* Micro-Slewing Status */}
                <div className="p-4 rounded-xl glass-panel border border-white/10 bg-surface-container-low/40">
                  <div className="flex items-center justify-between text-xs text-on-surface/60 mb-1">
                    <span>AudioWorklet Slew</span>
                    <span aria-hidden="true" className="material-symbols-outlined text-base text-emerald-400">
                      graphic_eq
                    </span>
                  </div>
                  <div className="text-2xl font-bold font-mono text-emerald-300">
                    {slewRateMetrics.rate.toFixed(4)}x
                  </div>
                  <div className="text-[11px] text-emerald-400/80 mt-1 flex items-center gap-1">
                    <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
                    {slewRateMetrics.statusLabel}
                  </div>
                </div>
              </div>

              {/* Band Members (Awareness) */}
              <div className="p-4 rounded-xl glass-panel border border-white/10 bg-surface-container-low/30 space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-bold text-primary flex items-center gap-2">
                    <span aria-hidden="true" className="material-symbols-outlined text-lg">groups</span>
                    Band Members ({peers.length})
                  </h3>
                  <span className="text-xs text-on-surface/50">
                    Live Role &amp; Sync Awareness
                  </span>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-3">
                  {peers.map((peer) => (
                    <div
                      key={peer.client_id}
                      className="flex items-center justify-between p-3 rounded-xl glass-panel border border-white/10 bg-surface-container-high/40 hover:border-white/20 transition"
                    >
                      <div className="flex items-center gap-3">
                        <div
                          className="w-9 h-9 rounded-full flex items-center justify-center text-xs font-bold text-black border border-white/20 shadow-md"
                          style={{ backgroundColor: peer.color || "#ffd9ab" }}
                        >
                          {(peer.user_name || "M")[0].toUpperCase()}
                        </div>
                        <div>
                          <div className="text-sm font-semibold flex items-center gap-1.5">
                            <span>{peer.user_name}</span>
                            {peer.is_host && (
                              <span aria-hidden="true" className="text-amber-400 text-xs material-symbols-outlined">
                                star
                              </span>
                            )}
                          </div>
                          <span className="text-xs text-on-surface/60">{peer.role}</span>
                        </div>
                      </div>

                      <div className="flex items-center gap-1">
                        <span
                          className="px-2 py-0.5 rounded-full text-[10px] font-mono bg-emerald-400/20 text-emerald-300 border border-emerald-400/30"
                          title="Synced"
                        >
                          SYNC
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              {/* Synchronized Jam Controls */}
              <div className="p-4 rounded-xl glass-panel border border-white/10 bg-surface-container-low/30 space-y-4">
                <h3 className="text-sm font-bold text-primary flex items-center gap-2">
                  <span aria-hidden="true" className="material-symbols-outlined text-lg">tune</span>
                  Collaboration Toggles
                </h3>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <label className="flex items-center justify-between p-3 rounded-lg glass-panel border border-white/10 cursor-pointer hover:bg-white/5 transition">
                    <div>
                      <div className="text-sm font-medium text-white">Follow Host Playhead</div>
                      <div className="text-xs text-on-surface/50">
                        Automatically slew playback to master clock
                      </div>
                    </div>
                    <input
                      type="checkbox"
                      checked={followHostPlayhead}
                      onChange={(e) => setFollowHostPlayhead(e.target.checked)}
                      className="w-4 h-4 accent-primary rounded cursor-pointer"
                    />
                  </label>

                  <label className="flex items-center justify-between p-3 rounded-lg glass-panel border border-white/10 cursor-pointer hover:bg-white/5 transition">
                    <div>
                      <div className="text-sm font-medium text-white">Broadcast Playhead</div>
                      <div className="text-xs text-on-surface/50">
                        Stream local playhead to band at 20Hz
                      </div>
                    </div>
                    <input
                      type="checkbox"
                      checked={broadcastPlayhead}
                      onChange={(e) => setBroadcastPlayhead(e.target.checked)}
                      className="w-4 h-4 accent-primary rounded cursor-pointer"
                    />
                  </label>

                  <label className="flex items-center justify-between p-3 rounded-lg glass-panel border border-white/10 cursor-pointer hover:bg-white/5 transition">
                    <div>
                      <div className="text-sm font-medium text-white">Sync Loop Regions</div>
                      <div className="text-xs text-on-surface/50">
                        Broadcast and follow practice loop bookmarks
                      </div>
                    </div>
                    <input
                      type="checkbox"
                      checked={shareLoops}
                      onChange={(e) => setShareLoops(e.target.checked)}
                      className="w-4 h-4 accent-primary rounded cursor-pointer"
                    />
                  </label>

                  <label className="flex items-center justify-between p-3 rounded-lg glass-panel border border-white/10 cursor-pointer hover:bg-white/5 transition">
                    <div>
                      <div className="text-sm font-medium text-white">Share Chord Reharms</div>
                      <div className="text-xs text-on-surface/50">
                        Synchronize real-time chord substitutions
                      </div>
                    </div>
                    <input
                      type="checkbox"
                      checked={shareReharms}
                      onChange={(e) => setShareReharms(e.target.checked)}
                      className="w-4 h-4 accent-primary rounded cursor-pointer"
                    />
                  </label>
                </div>
              </div>

              {/* Rehearsal Cues & Chat */}
              <div className="p-4 rounded-xl glass-panel border border-white/10 bg-surface-container-low/30 space-y-3">
                <h3 className="text-sm font-bold text-primary flex items-center gap-2">
                  <span aria-hidden="true" className="material-symbols-outlined text-lg">chat</span>
                  Rehearsal Cues &amp; Chat
                </h3>

                <div className="h-32 overflow-y-auto p-3 rounded-lg bg-surface-container-highest/40 border border-white/10 space-y-2 text-xs">
                  {chatMessages.length === 0 ? (
                    <div className="text-on-surface/40 italic text-center py-8">
                      No rehearsal cues sent yet. Send cues like &ldquo;Take chorus x2&rdquo; or &ldquo;Solo start&rdquo;!
                    </div>
                  ) : (
                    chatMessages.map((msg, i) => (
                      <div key={i} className="flex items-start gap-2">
                        <span className="font-semibold text-primary">{msg.user}:</span>
                        <span className="text-on-surface/90">{msg.text}</span>
                        <span className="ml-auto text-[10px] text-on-surface/40">
                          {new Date(msg.timestamp).toLocaleTimeString([], {
                            hour: "2-digit",
                            minute: "2-digit",
                            second: "2-digit",
                          })}
                        </span>
                      </div>
                    ))
                  )}
                </div>

                <form onSubmit={handleSendChat} className="flex gap-2">
                  <input
                    type="text"
                    value={chatInput}
                    onChange={(e) => setChatInput(e.target.value)}
                    placeholder="Send a rehearsal cue..."
                    className="flex-1 px-3 py-1.5 rounded-lg bg-surface-container-highest/60 border border-white/10 text-xs outline-none focus:border-primary/50"
                  />
                  <button
                    type="submit"
                    disabled={!chatInput.trim()}
                    className="px-4 py-1.5 rounded-lg primary-gradient text-on-primary font-bold text-xs shadow hover:brightness-110 disabled:opacity-40 transition"
                  >
                    Send
                  </button>
                </form>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};

export default JamRoomModal;
