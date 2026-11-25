/**
 * frontend/web/src/lib/collaboration/jamRoom.ts
 * Real-time collaborative Jam Room client managing WebSocket/WebTransport connections,
 * NTP clock synchronization, shared room state, 20Hz playhead distribution,
 * loop regions, and chord reharmonization overrides.
 */

import { NtpClockSync, SyncStats, calculateSlewRate, shouldHardSeek } from "./clockSync";

export type InstrumentRole = "Guitar" | "Piano" | "Bass" | "Drums" | "Vocal" | "Other";

export interface PeerAwareness {
  client_id: string;
  user_name: string;
  role: InstrumentRole | string;
  color: string;
  is_host: boolean;
  is_muted: boolean;
  is_solo: boolean;
  last_seen: number;
}

export interface RoomConfig {
  songId: string | null;
  tempo: number;
  masterPlaybackRate: number;
  isPlaying: boolean;
  masterPlayhead: number;
  hostId: string | null;
  lastPlayheadUpdate: number;
}

export interface LoopRegion {
  id: string;
  start: number;
  end: number;
  label?: string;
  color?: string;
}

export type ChordOverrides = Record<string, string>;

export interface JamRoomState {
  roomId: string;
  clientId: string;
  isHost: boolean;
  config: RoomConfig;
  loopRegions: LoopRegion[];
  chordOverrides: ChordOverrides;
  peers: PeerAwareness[];
}

export interface JamClientOptions {
  roomId: string;
  clientId?: string;
  userName?: string;
  role?: InstrumentRole | string;
  color?: string;
  serverUrl?: string; // Optional custom host/url (e.g. ws://localhost:8000)
  preferWebTransport?: boolean;
}

export interface JamClientCallbacks {
  onStateChange?: (state: JamRoomState) => void;
  onPlayheadUpdate?: (t: number, rate: number, isPlaying: boolean, sender: string) => void;
  onPeersChange?: (peers: PeerAwareness[]) => void;
  onLoopRegionsChange?: (regions: LoopRegion[]) => void;
  onChordOverridesChange?: (overrides: ChordOverrides) => void;
  onChatMessage?: (msg: { sender: string; user: string; text: string; timestamp: number }) => void;
  onSyncStatsChange?: (stats: SyncStats) => void;
  onConnectionChange?: (status: "connecting" | "connected" | "disconnected" | "reconnecting") => void;
}

export class JamRoomClient {
  private options: JamClientOptions;
  private callbacks: JamClientCallbacks = {};
  private ws: WebSocket | null = null;
  private clockSync: NtpClockSync;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private playheadThrottleTimer: number = 0;
  private isDestroyed: boolean = false;
  private connectionStatus: "connecting" | "connected" | "disconnected" | "reconnecting" = "disconnected";

  private state: JamRoomState = {
    roomId: "",
    clientId: "",
    isHost: false,
    config: {
      songId: null,
      tempo: 120.0,
      masterPlaybackRate: 1.0,
      isPlaying: false,
      masterPlayhead: 0.0,
      hostId: null,
      lastPlayheadUpdate: 0,
    },
    loopRegions: [],
    chordOverrides: {},
    peers: [],
  };

  constructor(options: JamClientOptions, callbacks: JamClientCallbacks = {}) {
    this.options = {
      userName: "Musician",
      role: "Guitar",
      color: "#ffd9ab",
      preferWebTransport: true,
      ...options,
    };
    this.callbacks = callbacks;
    this.state.roomId = options.roomId;
    this.state.clientId = options.clientId || "";

    this.clockSync = new NtpClockSync();
    this.clockSync.setStatsListener((stats) => {
      if (this.callbacks.onSyncStatsChange) {
        this.callbacks.onSyncStatsChange(stats);
      }
    });
  }

  /**
   * Access the underlying NTP clock synchronizer.
   */
  public getClockSync(): NtpClockSync {
    return this.clockSync;
  }

  /**
   * Current snapshot of shared jam room state.
   */
  public getState(): JamRoomState {
    return { ...this.state };
  }

  /**
   * Set or update event callbacks.
   */
  public setCallbacks(callbacks: JamClientCallbacks): void {
    this.callbacks = { ...this.callbacks, ...callbacks };
  }

  /**
   * Connect to the collaborative jam room.
   * Attempts WebTransport if preferred and available, falling back cleanly to WebSocket.
   */
  public async connect(): Promise<void> {
    this.isDestroyed = false;
    this.setConnectionStatus("connecting");

    // Attempt WebTransport if enabled and supported by browser
    if (this.options.preferWebTransport && typeof (window as any).WebTransport !== "undefined") {
      try {
        const wtSupported = await this.tryWebTransport();
        if (wtSupported) {
          return;
        }
      } catch (err) {
        // Fall back cleanly to WebSocket
      }
    }

    this.connectWebSocket();
  }

  /**
   * Attempt QUIC / WebTransport connection with 1.5s timeout.
   */
  private async tryWebTransport(): Promise<boolean> {
    const protocol = window.location.protocol === "https:" ? "https:" : "http:";
    const host = this.options.serverUrl
      ? this.options.serverUrl.replace(/^wss?:\/\//, "").replace(/^https?:\/\//, "")
      : window.location.host;
    const url = `${protocol}//${host}/jam/${this.options.roomId}/transport`;

    try {
      const WebTransportCtor = (window as any).WebTransport;
      const transport = new WebTransportCtor(url);

      const timeoutPromise = new Promise<never>((_, reject) =>
        setTimeout(() => reject(new Error("WebTransport handshake timeout (1.5s)")), 1500)
      );

      await Promise.race([transport.ready, timeoutPromise]);
      // If WebTransport succeeds, we could establish datagram streams.
      // In local dev/fallback environments without QUIC UDP gateway, this naturally rejects
      // within 1.5s and downgrades to WebSocket.
      return true;
    } catch {
      return false;
    }
  }

  /**
   * Establish WebSocket connection.
   */
  private connectWebSocket(): void {
    if (this.isDestroyed) return;

    let wsBase: string;
    if (this.options.serverUrl) {
      wsBase = this.options.serverUrl.replace(/^http/, "ws");
    } else if (typeof window !== "undefined") {
      const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
      wsBase = `${protocol}//${window.location.host}`;
    } else {
      wsBase = "ws://localhost:8000";
    }

    const params = new URLSearchParams({
      client_id: this.state.clientId,
      user: this.options.userName || "Musician",
      role: this.options.role || "Guitar",
      color: this.options.color || "#ffd9ab",
    });

    const url = `${wsBase}/jam/${this.options.roomId}/ws?${params.toString()}`;

    try {
      this.ws = new WebSocket(url);
    } catch (e) {
      this.scheduleReconnect();
      return;
    }

    this.ws.onopen = () => {
      this.setConnectionStatus("connected");
      // Start NTP clock sync through WebSocket transmission
      this.clockSync.start((ping) => {
        this.sendJson(ping);
      });
    };

    this.ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        this.handleMessage(msg);
      } catch (err) {
        // Discard malformed frames
      }
    };

    this.ws.onclose = () => {
      this.clockSync.stop();
      if (!this.isDestroyed) {
        this.setConnectionStatus("reconnecting");
        this.scheduleReconnect();
      } else {
        this.setConnectionStatus("disconnected");
      }
    };

    this.ws.onerror = () => {
      // Handled by onclose
    };
  }

  private handleMessage(msg: any): void {
    if (!msg || typeof msg !== "object") return;

    switch (msg.type) {
      case "init": {
        this.state.roomId = msg.room_id || this.options.roomId;
        this.state.clientId = msg.client_id;
        this.state.isHost = !!msg.is_host;
        if (msg.state) {
          if (msg.state.config) this.state.config = msg.state.config;
          if (msg.state.loop_regions) this.state.loopRegions = msg.state.loop_regions;
          if (msg.state.chord_overrides) this.state.chordOverrides = msg.state.chord_overrides;
          if (msg.state.peers) this.state.peers = msg.state.peers;
        }
        this.callbacks.onStateChange?.(this.getState());
        this.callbacks.onPeersChange?.(this.state.peers);
        break;
      }

      case "pong": {
        this.clockSync.handlePong(msg);
        break;
      }

      case "playhead": {
        const { t, rate, isPlaying, sender } = msg;
        this.state.config.masterPlayhead = t;
        this.state.config.masterPlaybackRate = rate;
        this.state.config.isPlaying = isPlaying;
        this.state.config.lastPlayheadUpdate = msg.server_time || Date.now();

        this.callbacks.onPlayheadUpdate?.(t, rate, isPlaying, sender);
        this.callbacks.onStateChange?.(this.getState());
        break;
      }

      case "loop_regions": {
        this.state.loopRegions = msg.regions || [];
        this.callbacks.onLoopRegionsChange?.(this.state.loopRegions);
        this.callbacks.onStateChange?.(this.getState());
        break;
      }

      case "chord_overrides": {
        this.state.chordOverrides = msg.overrides || {};
        this.callbacks.onChordOverridesChange?.(this.state.chordOverrides);
        this.callbacks.onStateChange?.(this.getState());
        break;
      }

      case "awareness": {
        if (Array.isArray(msg.peers)) {
          this.state.peers = msg.peers;
          // Verify if our client host status changed
          const me = this.state.peers.find((p) => p.client_id === this.state.clientId);
          if (me) {
            this.state.isHost = me.is_host;
          }
          this.callbacks.onPeersChange?.(this.state.peers);
          this.callbacks.onStateChange?.(this.getState());
        }
        break;
      }

      case "room_config": {
        if (msg.config) {
          this.state.config = { ...this.state.config, ...msg.config };
          this.callbacks.onStateChange?.(this.getState());
        }
        break;
      }

      case "chat": {
        this.callbacks.onChatMessage?.({
          sender: msg.sender,
          user: msg.user,
          text: msg.text,
          timestamp: msg.timestamp || Date.now(),
        });
        break;
      }
    }
  }

  /**
   * Broadcast local playhead position to peers (up to 20Hz / 50ms interval).
   *
   * @param playheadSeconds Audio current time in seconds
   * @param playbackRate Current speed (1.0 = nominal)
   * @param isPlaying Playback running flag
   */
  public broadcastPlayhead(playheadSeconds: number, playbackRate: number = 1.0, isPlaying: boolean = true): void {
    const now = Date.now();
    if (now - this.playheadThrottleTimer < 45) {
      return; // Cap distribution frequency to ~20Hz
    }
    this.playheadThrottleTimer = now;

    this.sendJson({
      type: "playhead",
      t: playheadSeconds,
      rate: playbackRate,
      isPlaying,
      sender: this.state.clientId,
    });
  }

  /**
   * Update and broadcast synchronized loop regions.
   */
  public updateLoopRegions(regions: LoopRegion[]): void {
    this.state.loopRegions = regions;
    this.sendJson({
      type: "loop_regions",
      regions,
    });
    this.callbacks.onLoopRegionsChange?.(regions);
    this.callbacks.onStateChange?.(this.getState());
  }

  /**
   * Update and broadcast chord substitutions / reharmonizations.
   */
  public updateChordOverrides(overrides: ChordOverrides): void {
    this.state.chordOverrides = { ...this.state.chordOverrides, ...overrides };
    this.sendJson({
      type: "chord_overrides",
      overrides: this.state.chordOverrides,
    });
    this.callbacks.onChordOverridesChange?.(this.state.chordOverrides);
    this.callbacks.onStateChange?.(this.getState());
  }

  /**
   * Update and broadcast awareness (user name, role, color, mute/solo flags).
   */
  public updateAwareness(updates: {
    user?: string;
    role?: InstrumentRole | string;
    color?: string;
    is_muted?: boolean;
    is_solo?: boolean;
  }): void {
    if (updates.user) this.options.userName = updates.user;
    if (updates.role) this.options.role = updates.role;
    if (updates.color) this.options.color = updates.color;

    this.sendJson({
      type: "awareness",
      user: this.options.userName,
      role: this.options.role,
      color: this.options.color,
      ...updates,
    });
  }

  /**
   * Update and broadcast room configuration (songId, tempo, etc.).
   */
  public updateRoomConfig(config: Partial<RoomConfig>): void {
    this.state.config = { ...this.state.config, ...config };
    this.sendJson({
      type: "room_config",
      config: this.state.config,
    });
    this.callbacks.onStateChange?.(this.getState());
  }

  /**
   * Send a rehearsal chat or cue message to the room.
   */
  public sendChatMessage(text: string): void {
    if (!text.trim()) return;
    this.sendJson({
      type: "chat",
      text: text.trim(),
    });
  }

  /**
   * Compute slewing rate adjustment for local AudioWorklet based on master playhead drift.
   */
  public computeSlewRate(localPlayheadSeconds: number): {
    slewRate: number;
    driftSeconds: number;
    mustSeek: boolean;
  } {
    const { masterPlayhead, masterPlaybackRate, isPlaying, lastPlayheadUpdate } = this.state.config;
    if (!isPlaying || lastPlayheadUpdate === 0) {
      return { slewRate: 1.0, driftSeconds: 0, mustSeek: false };
    }

    // Extrapolate master playhead using elapsed synchronized time
    const currentSyncTime = this.clockSync.getSynchronizedTime();
    const elapsedSeconds = Math.max(0, (currentSyncTime - lastPlayheadUpdate) / 1000.0);
    const estimatedMasterPlayhead = masterPlayhead + elapsedSeconds * masterPlaybackRate;

    const driftSeconds = estimatedMasterPlayhead - localPlayheadSeconds;
    const mustSeek = shouldHardSeek(driftSeconds, 1.5);
    const slewRate = mustSeek ? 1.0 : calculateSlewRate(driftSeconds);

    return { slewRate, driftSeconds, mustSeek };
  }

  private sendJson(data: any): boolean {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(data));
      return true;
    }
    return false;
  }

  private setConnectionStatus(status: "connecting" | "connected" | "disconnected" | "reconnecting"): void {
    this.connectionStatus = status;
    this.callbacks.onConnectionChange?.(status);
  }

  private scheduleReconnect(): void {
    if (this.isDestroyed || this.reconnectTimer) return;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.connectWebSocket();
    }, 2000);
  }

  /**
   * Disconnect and release all resources.
   */
  public disconnect(): void {
    this.isDestroyed = true;
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.clockSync.stop();
    if (this.ws) {
      this.ws.onclose = null;
      this.ws.onerror = null;
      this.ws.close();
      this.ws = null;
    }
    this.setConnectionStatus("disconnected");
  }
}
