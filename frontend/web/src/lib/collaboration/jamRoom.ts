/**
 * frontend/web/src/lib/collaboration/jamRoom.ts
 * Real-time collaborative Jam Room client managing WebTransport/WebSocket
 * negotiation (with 1.5s fallback), Yjs CRDT synchronization (`yjs` + `y-protocols`),
 * NTP clock synchronization, 20Hz playhead distribution, loop regions, and
 * chord reharmonization overrides.
 */

import * as Y from "yjs";
import * as syncProtocol from "y-protocols/sync";
import * as awarenessProtocol from "y-protocols/awareness";
import * as encoding from "lib0/encoding";
import * as decoding from "lib0/decoding";
import { API_BASE_URL, authHeader } from "../apiClient";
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
  serverUrl?: string; // Optional custom host/url (e.g. ws://localhost:8001)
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
  onTransportModeChange?: (mode: "webtransport" | "websocket" | "disconnected") => void;
}

const MSG_SYNC = 0;
const MSG_AWARENESS = 1;

interface WebTransportLike {
  ready: Promise<void>;
  closed: Promise<unknown>;
  datagrams: {
    readable: ReadableStream<Uint8Array>;
    writable: WritableStream<Uint8Array>;
  };
  createBidirectionalStream: () => Promise<{
    readable: ReadableStream<Uint8Array>;
    writable: WritableStream<Uint8Array>;
  }>;
  close: (closeInfo?: { closeCode?: number; reason?: string }) => void;
}

export class JamRoomClient {
  private options: JamClientOptions;
  private callbacks: JamClientCallbacks = {};
  private ws: WebSocket | null = null;
  private yjsWs: WebSocket | null = null;
  private webTransport: WebTransportLike | null = null;
  private wtDatagramWriter: WritableStreamDefaultWriter<Uint8Array> | null = null;
  private wtStreamWriter: WritableStreamDefaultWriter<Uint8Array> | null = null;
  private transportMode: "webtransport" | "websocket" | "disconnected" = "disconnected";
  private clockSync: NtpClockSync;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private playheadThrottleTimer: number = 0;
  private isDestroyed: boolean = false;
  private connectionStatus: "connecting" | "connected" | "disconnected" | "reconnecting" = "disconnected";

  // Yjs CRDT document & shared types
  private ydoc: Y.Doc;
  private yConfig: Y.Map<unknown>;
  private yLoops: Y.Array<LoopRegion>;
  private yChords: Y.Map<string>;
  private awareness: awarenessProtocol.Awareness;
  private textEncoder = new TextEncoder();
  private textDecoder = new TextDecoder();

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

    this.ydoc = new Y.Doc();
    this.yConfig = this.ydoc.getMap<unknown>("room_config");
    this.yLoops = this.ydoc.getArray<LoopRegion>("loop_regions");
    this.yChords = this.ydoc.getMap<string>("chord_overrides");
    this.awareness = new awarenessProtocol.Awareness(this.ydoc);

    this.awareness.setLocalStateField("user", {
      client_id: this.state.clientId,
      name: this.options.userName,
      role: this.options.role,
      color: this.options.color,
    });

    // Propagate local Yjs CRDT mutations to peers
    this.ydoc.on("update", (update: Uint8Array, origin: unknown) => {
      if (origin === "remote") return;
      const encoder = encoding.createEncoder();
      encoding.writeVarUint(encoder, MSG_SYNC);
      syncProtocol.writeUpdate(encoder, update);
      this.sendYjsFrame(encoding.toUint8Array(encoder));
    });

    // Reflect remote CRDT changes back into JamRoomState
    this.yLoops.observe((_event, tx) => {
      if (tx.origin !== "remote") return;
      this.state.loopRegions = this.yLoops.toArray();
      this.callbacks.onLoopRegionsChange?.(this.state.loopRegions);
      this.callbacks.onStateChange?.(this.getState());
    });

    this.yChords.observe((_event, tx) => {
      if (tx.origin !== "remote") return;
      const overrides: ChordOverrides = {};
      this.yChords.forEach((val, key) => {
        overrides[key] = val;
      });
      this.state.chordOverrides = overrides;
      this.callbacks.onChordOverridesChange?.(this.state.chordOverrides);
      this.callbacks.onStateChange?.(this.getState());
    });

    this.yConfig.observe((_event, tx) => {
      if (tx.origin !== "remote") return;
      const cfg: Partial<RoomConfig> = {};
      this.yConfig.forEach((val, key) => {
        (cfg as Record<string, unknown>)[key] = val;
      });
      this.state.config = { ...this.state.config, ...cfg };
      this.callbacks.onStateChange?.(this.getState());
    });

    this.awareness.on(
      "update",
      (
        { added, updated, removed }: { added: number[]; updated: number[]; removed: number[] },
        origin: unknown
      ) => {
        if (origin === "remote") return;
        const changed = added.concat(updated).concat(removed);
        if (changed.length === 0) return;
        const encoder = encoding.createEncoder();
        encoding.writeVarUint(encoder, MSG_AWARENESS);
        encoding.writeVarUint8Array(
          encoder,
          awarenessProtocol.encodeAwarenessUpdate(this.awareness, changed)
        );
        this.sendYjsFrame(encoding.toUint8Array(encoder));
      }
    );

    this.clockSync = new NtpClockSync();
    this.clockSync.setStatsListener((stats) => {
      if (this.callbacks.onSyncStatsChange) {
        this.callbacks.onSyncStatsChange(stats);
      }
    });
  }

  public getYDoc(): Y.Doc {
    return this.ydoc;
  }

  public getAwareness(): awarenessProtocol.Awareness {
    return this.awareness;
  }

  public getTransportMode(): "webtransport" | "websocket" | "disconnected" {
    return this.transportMode;
  }

  public getConnectionStatus(): "connecting" | "connected" | "disconnected" | "reconnecting" {
    return this.connectionStatus;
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
   * Attempts WebTransport if preferred and available (with 1.5s timeout),
   * falling back cleanly to WebSocket + Yjs CRDT sync.
   */
  public async connect(): Promise<void> {
    this.isDestroyed = false;
    this.setConnectionStatus("connecting");

    const hasWebTransport =
      typeof window !== "undefined" &&
      typeof (window as unknown as { WebTransport?: unknown }).WebTransport !== "undefined";

    if (this.options.preferWebTransport && hasWebTransport) {
      try {
        const wtSupported = await this.tryWebTransport();
        if (wtSupported) {
          return;
        }
      } catch {
        // Fall back cleanly to WebSocket
      }
    }

    this.connectWebSocket();
  }

  private resolveBackendBaseUrls(): { httpBase: string; wsBase: string } {
    const rawBase = this.options.serverUrl || API_BASE_URL;
    const cleaned = rawBase.replace(/\/+$/, "");
    const httpBase = cleaned.startsWith("ws://")
      ? cleaned.replace(/^ws:\/\//, "http://")
      : cleaned.startsWith("wss://")
      ? cleaned.replace(/^wss:\/\//, "https://")
      : cleaned;
    const wsBase = httpBase.replace(/^http/, "ws");
    return { httpBase, wsBase };
  }

  private buildAuthQueryParams(): URLSearchParams {
    const params = new URLSearchParams({
      client_id: this.state.clientId,
      user: this.options.userName || "Musician",
      role: this.options.role || "Guitar",
      color: this.options.color || "#ffd9ab",
    });
    const auth = authHeader();
    if (auth.Authorization && auth.Authorization.startsWith("Bearer ")) {
      params.set("token", auth.Authorization.slice(7));
    }
    return params;
  }

  /**
   * Attempt real QUIC / WebTransport connection with 1.5s timeout, opening
   * datagram + bidirectional streams for NTP/playhead + Yjs/control frames.
   */
  private async tryWebTransport(): Promise<boolean> {
    const { httpBase } = this.resolveBackendBaseUrls();
    const httpsBase = httpBase.replace(/^http:\/\//, "https://");
    const params = this.buildAuthQueryParams();
    const url = `${httpsBase}/api/v1/jam/${encodeURIComponent(this.options.roomId)}/transport?${params.toString()}`;

    const WebTransportCtor = (
      window as unknown as { WebTransport?: new (url: string) => WebTransportLike }
    ).WebTransport;
    if (!WebTransportCtor) return false;

    let transport: WebTransportLike | null = null;
    let timeoutHandle: ReturnType<typeof setTimeout> | null = null;

    try {
      transport = new WebTransportCtor(url);
      const timeoutPromise = new Promise<never>((_, reject) => {
        timeoutHandle = setTimeout(
          () => reject(new Error("WebTransport handshake timeout (1.5s)")),
          1500
        );
      });

      await Promise.race([transport.ready, timeoutPromise]);
      if (this.isDestroyed) {
        transport.close();
        return false;
      }

      // Acquire datagram writer & bidirectional reliable stream
      const datagramWriter = transport.datagrams.writable.getWriter();
      const bidi = await transport.createBidirectionalStream();
      const streamWriter = bidi.writable.getWriter();

      this.webTransport = transport;
      this.wtDatagramWriter = datagramWriter;
      this.wtStreamWriter = streamWriter;
      this.setTransportMode("webtransport");
      this.setConnectionStatus("connected");

      // Start reading incoming datagrams and reliable control/Yjs stream
      void this.pumpWebTransportReadable(transport.datagrams.readable);
      void this.pumpWebTransportReadable(bidi.readable);

      // Start NTP clock sync over WebTransport datagrams
      this.clockSync.start((ping) => {
        this.sendJson(ping);
      });

      // Initiate Yjs SyncStep1 over bidirectional stream
      this.sendInitialYjsSync();

      // Fall back to WebSocket if WebTransport session closes unexpectedly
      void transport.closed
        .catch(() => undefined)
        .finally(() => {
          if (!this.isDestroyed && this.webTransport === transport) {
            this.cleanupWebTransport();
            this.setConnectionStatus("reconnecting");
            this.connectWebSocket();
          }
        });

      return true;
    } catch {
      if (transport) {
        try {
          transport.close();
        } catch {
          /* ignore */
        }
      }
      this.cleanupWebTransport();
      return false;
    } finally {
      if (timeoutHandle) {
        clearTimeout(timeoutHandle);
      }
    }
  }

  private async pumpWebTransportReadable(readable: ReadableStream<Uint8Array>): Promise<void> {
    const reader = readable.getReader();
    try {
      while (!this.isDestroyed) {
        const { value, done } = await reader.read();
        if (done) break;
        if (!value || value.byteLength === 0) continue;

        // Heuristic: JSON control frames start with '{' (0x7b); binary Yjs frames start with varuint 0/1
        if (value[0] === 0x7b) {
          try {
            const msg = JSON.parse(this.textDecoder.decode(value));
            this.handleMessage(msg);
          } catch {
            /* ignore malformed JSON frame */
          }
        } else {
          this.handleYjsBinaryMessage(value);
        }
      }
    } catch {
      /* stream closed */
    } finally {
      reader.releaseLock();
    }
  }

  private cleanupWebTransport(): void {
    try {
      this.wtDatagramWriter?.releaseLock();
    } catch {
      /* ignore */
    }
    try {
      this.wtStreamWriter?.releaseLock();
    } catch {
      /* ignore */
    }
    if (this.webTransport) {
      try {
        this.webTransport.close();
      } catch {
        /* ignore */
      }
    }
    this.wtDatagramWriter = null;
    this.wtStreamWriter = null;
    this.webTransport = null;
  }

  /**
   * Establish WebSocket control + Yjs CRDT synchronization channels.
   */
  private connectWebSocket(): void {
    if (this.isDestroyed) return;

    const { wsBase } = this.resolveBackendBaseUrls();
    const params = this.buildAuthQueryParams();

    const controlUrl = `${wsBase}/api/v1/jam/${encodeURIComponent(this.options.roomId)}/ws?${params.toString()}`;
    const yjsUrl = `${wsBase}/api/v1/jam/${encodeURIComponent(this.options.roomId)}/yjs?${params.toString()}`;

    try {
      this.ws = new WebSocket(controlUrl);
    } catch {
      this.scheduleReconnect();
      return;
    }

    this.ws.onopen = () => {
      this.setTransportMode("websocket");
      this.setConnectionStatus("connected");
      this.clockSync.start((ping) => {
        this.sendJson(ping);
      });
    };

    this.ws.onmessage = (event) => {
      if (event.data instanceof ArrayBuffer) {
        this.handleYjsBinaryMessage(new Uint8Array(event.data));
        return;
      }
      try {
        const msg = JSON.parse(String(event.data));
        this.handleMessage(msg);
      } catch {
        // Discard malformed frames
      }
    };

    this.ws.onclose = () => {
      this.clockSync.stop();
      if (!this.isDestroyed) {
        this.setConnectionStatus("reconnecting");
        this.scheduleReconnect();
      } else {
        this.setTransportMode("disconnected");
        this.setConnectionStatus("disconnected");
      }
    };

    this.ws.onerror = () => {
      // Handled by onclose
    };

    // Connect companion Yjs CRDT binary sync WebSocket (best-effort)
    try {
      const yjsSocket = new WebSocket(yjsUrl);
      yjsSocket.binaryType = "arraybuffer";
      yjsSocket.onopen = () => {
        this.sendInitialYjsSync();
      };
      yjsSocket.onmessage = (event) => {
        if (event.data instanceof ArrayBuffer) {
          this.handleYjsBinaryMessage(new Uint8Array(event.data));
        } else if (typeof Blob !== "undefined" && event.data instanceof Blob) {
          void event.data.arrayBuffer().then((buf) => {
            this.handleYjsBinaryMessage(new Uint8Array(buf));
          });
        }
      };
      yjsSocket.onerror = () => {
        /* non-fatal if server omits /yjs */
      };
      this.yjsWs = yjsSocket;
    } catch {
      this.yjsWs = null;
    }
  }

  private sendInitialYjsSync(): void {
    const syncEncoder = encoding.createEncoder();
    encoding.writeVarUint(syncEncoder, MSG_SYNC);
    syncProtocol.writeSyncStep1(syncEncoder, this.ydoc);
    this.sendYjsFrame(encoding.toUint8Array(syncEncoder));

    const awarenessEncoder = encoding.createEncoder();
    encoding.writeVarUint(awarenessEncoder, MSG_AWARENESS);
    encoding.writeVarUint8Array(
      awarenessEncoder,
      awarenessProtocol.encodeAwarenessUpdate(this.awareness, [this.ydoc.clientID])
    );
    this.sendYjsFrame(encoding.toUint8Array(awarenessEncoder));
  }

  private handleYjsBinaryMessage(data: Uint8Array): void {
    try {
      const decoder = decoding.createDecoder(data);
      const messageType = decoding.readVarUint(decoder);
      if (messageType === MSG_SYNC) {
        const encoder = encoding.createEncoder();
        encoding.writeVarUint(encoder, MSG_SYNC);
        syncProtocol.readSyncMessage(decoder, encoder, this.ydoc, "remote");
        if (encoding.length(encoder) > 1) {
          this.sendYjsFrame(encoding.toUint8Array(encoder));
        }
      } else if (messageType === MSG_AWARENESS) {
        awarenessProtocol.applyAwarenessUpdate(
          this.awareness,
          decoding.readVarUint8Array(decoder),
          "remote"
        );
      }
    } catch {
      // Ignore malformed Yjs binary frame
    }
  }

  private sendYjsFrame(payload: Uint8Array): boolean {
    if (this.wtStreamWriter) {
      void this.wtStreamWriter.write(payload).catch(() => undefined);
      return true;
    }
    if (this.yjsWs && this.yjsWs.readyState === WebSocket.OPEN) {
      this.yjsWs.send(payload);
      return true;
    }
    return false;
  }

  private handleMessage(msg: Record<string, unknown>): void {
    if (!msg || typeof msg !== "object") return;

    switch (msg.type) {
      case "init": {
        this.state.roomId = (msg.room_id as string) || this.options.roomId;
        this.state.clientId = (msg.client_id as string) || this.state.clientId;
        this.state.isHost = Boolean(msg.is_host);
        const st = msg.state as
          | {
              config?: RoomConfig;
              loop_regions?: LoopRegion[];
              chord_overrides?: ChordOverrides;
              peers?: PeerAwareness[];
            }
          | undefined;
        if (st) {
          if (st.config) this.state.config = st.config;
          if (st.loop_regions) this.state.loopRegions = st.loop_regions;
          if (st.chord_overrides) this.state.chordOverrides = st.chord_overrides;
          if (st.peers) this.state.peers = st.peers;
          this.ydoc.transact(() => {
            if (st.loop_regions) {
              this.yLoops.delete(0, this.yLoops.length);
              this.yLoops.insert(0, st.loop_regions);
            }
            if (st.chord_overrides) {
              for (const [k, v] of Object.entries(st.chord_overrides)) {
                this.yChords.set(k, v);
              }
            }
            if (st.config) {
              for (const [k, v] of Object.entries(st.config)) {
                this.yConfig.set(k, v);
              }
            }
          }, "remote");
        }
        this.callbacks.onStateChange?.(this.getState());
        this.callbacks.onPeersChange?.(this.state.peers);
        break;
      }

      case "pong": {
        this.clockSync.handlePong(msg as { type: string; t0: number; t1: number; t2: number });
        break;
      }

      case "playhead": {
        const t = Number(msg.t ?? 0);
        const rate = Number(msg.rate ?? 1.0);
        const isPlaying = Boolean(msg.isPlaying);
        const sender = String(msg.sender ?? "");
        this.state.config.masterPlayhead = t;
        this.state.config.masterPlaybackRate = rate;
        this.state.config.isPlaying = isPlaying;
        this.state.config.lastPlayheadUpdate = Number(msg.server_time || Date.now());

        this.callbacks.onPlayheadUpdate?.(t, rate, isPlaying, sender);
        this.callbacks.onStateChange?.(this.getState());
        break;
      }

      case "loop_regions": {
        const regions = Array.isArray(msg.regions) ? (msg.regions as LoopRegion[]) : [];
        this.state.loopRegions = regions;
        this.ydoc.transact(() => {
          this.yLoops.delete(0, this.yLoops.length);
          if (regions.length > 0) this.yLoops.insert(0, regions);
        }, "remote");
        this.callbacks.onLoopRegionsChange?.(this.state.loopRegions);
        this.callbacks.onStateChange?.(this.getState());
        break;
      }

      case "chord_overrides": {
        const overrides =
          msg.overrides && typeof msg.overrides === "object"
            ? (msg.overrides as ChordOverrides)
            : {};
        this.state.chordOverrides = overrides;
        this.ydoc.transact(() => {
          for (const [k, v] of Object.entries(overrides)) {
            this.yChords.set(k, v);
          }
        }, "remote");
        this.callbacks.onChordOverridesChange?.(this.state.chordOverrides);
        this.callbacks.onStateChange?.(this.getState());
        break;
      }

      case "awareness": {
        if (Array.isArray(msg.peers)) {
          this.state.peers = msg.peers as PeerAwareness[];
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
        if (msg.config && typeof msg.config === "object") {
          const cfg = msg.config as Partial<RoomConfig>;
          this.state.config = { ...this.state.config, ...cfg };
          this.ydoc.transact(() => {
            for (const [k, v] of Object.entries(cfg)) {
              this.yConfig.set(k, v);
            }
          }, "remote");
          this.callbacks.onStateChange?.(this.getState());
        }
        break;
      }

      case "chat": {
        this.callbacks.onChatMessage?.({
          sender: String(msg.sender ?? ""),
          user: String(msg.user ?? "Musician"),
          text: String(msg.text ?? ""),
          timestamp: Number(msg.timestamp || Date.now()),
        });
        break;
      }
    }
  }

  /**
   * Broadcast local playhead position to peers (up to 20Hz / 50ms interval).
   */
  public broadcastPlayhead(playheadSeconds: number, playbackRate: number = 1.0, isPlaying: boolean = true): void {
    const now = Date.now();
    if (now - this.playheadThrottleTimer < 45) {
      return;
    }
    this.playheadThrottleTimer = now;

    this.sendDatagramJson({
      type: "playhead",
      t: playheadSeconds,
      rate: playbackRate,
      isPlaying,
      sender: this.state.clientId,
    });
  }

  /**
   * Update and broadcast synchronized loop regions via Yjs CRDT + control channel.
   */
  public updateLoopRegions(regions: LoopRegion[]): void {
    this.state.loopRegions = regions;
    this.ydoc.transact(() => {
      this.yLoops.delete(0, this.yLoops.length);
      if (regions.length > 0) this.yLoops.insert(0, regions);
    }, "local");
    this.sendJson({
      type: "loop_regions",
      regions,
    });
    this.callbacks.onLoopRegionsChange?.(regions);
    this.callbacks.onStateChange?.(this.getState());
  }

  /**
   * Update and broadcast chord substitutions / reharmonizations via Yjs CRDT + control channel.
   */
  public updateChordOverrides(overrides: ChordOverrides): void {
    this.state.chordOverrides = { ...this.state.chordOverrides, ...overrides };
    this.ydoc.transact(() => {
      for (const [k, v] of Object.entries(overrides)) {
        this.yChords.set(k, v);
      }
    }, "local");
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

    this.awareness.setLocalStateField("user", {
      client_id: this.state.clientId,
      name: this.options.userName,
      role: this.options.role,
      color: this.options.color,
      is_muted: updates.is_muted,
      is_solo: updates.is_solo,
    });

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
    this.ydoc.transact(() => {
      for (const [k, v] of Object.entries(config)) {
        this.yConfig.set(k, v);
      }
    }, "local");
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

    const currentSyncTime = this.clockSync.getSynchronizedTime();
    const elapsedSeconds = Math.max(0, (currentSyncTime - lastPlayheadUpdate) / 1000.0);
    const estimatedMasterPlayhead = masterPlayhead + elapsedSeconds * masterPlaybackRate;

    const driftSeconds = estimatedMasterPlayhead - localPlayheadSeconds;
    const mustSeek = shouldHardSeek(driftSeconds, 1.5);
    const slewRate = mustSeek ? 1.0 : calculateSlewRate(driftSeconds);

    return { slewRate, driftSeconds, mustSeek };
  }

  private sendDatagramJson(data: Record<string, unknown>): boolean {
    if (this.wtDatagramWriter) {
      const encoded = this.textEncoder.encode(JSON.stringify(data));
      void this.wtDatagramWriter.write(encoded).catch(() => undefined);
      return true;
    }
    return this.sendJson(data);
  }

  private sendJson(data: Record<string, unknown>): boolean {
    if (this.wtStreamWriter) {
      const encoded = this.textEncoder.encode(JSON.stringify(data));
      void this.wtStreamWriter.write(encoded).catch(() => undefined);
      return true;
    }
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

  private setTransportMode(mode: "webtransport" | "websocket" | "disconnected"): void {
    this.transportMode = mode;
    this.callbacks.onTransportModeChange?.(mode);
  }

  private scheduleReconnect(): void {
    if (this.isDestroyed || this.reconnectTimer) return;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.connectWebSocket();
    }, 2000);
  }

  /**
   * Disconnect and release all resources (WebTransport, WebSockets, Yjs Doc & Awareness).
   */
  public disconnect(): void {
    this.isDestroyed = true;
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.clockSync.stop();
    this.cleanupWebTransport();
    if (this.ws) {
      this.ws.onclose = null;
      this.ws.onerror = null;
      this.ws.close();
      this.ws = null;
    }
    if (this.yjsWs) {
      this.yjsWs.onclose = null;
      this.yjsWs.onerror = null;
      this.yjsWs.close();
      this.yjsWs = null;
    }
    try {
      awarenessProtocol.removeAwarenessStates(this.awareness, [this.ydoc.clientID], "local");
      this.awareness.destroy();
      this.ydoc.destroy();
    } catch {
      /* ignore */
    }
    this.setTransportMode("disconnected");
    this.setConnectionStatus("disconnected");
  }
}
