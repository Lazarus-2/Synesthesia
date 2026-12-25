import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import {
  acquireSharedAudioContext,
  releaseSharedAudioContext,
  getAudioContextRefCount,
  getMasterGainNode,
  getMasterAnalyserNode,
  setJamSlewRate,
  getJamSlewRate,
  subscribeJamSlewRate,
} from "../lib/audioGraph";
import {
  RING_BUFFER_HEADER_BYTES,
  createModeARingBuffer,
  writeStereoToRingBuffer,
  readStereoFromRingBuffer,
} from "../lib/ringBuffer";
import {
  openProgressStream,
  cancelAnalysisJob,
  streamChat,
  type ScaffoldingStateEvent,
} from "../lib/apiClient";
import {
  supportsOpfsCreateWritable,
  saveAudioStreamToOpfs,
} from "../lib/storage/opfsStorage";
import {
  resolveCachedAudioUrl,
  loadCachedStemArrayBuffer,
} from "../lib/audioCache";
import { offlineDb } from "../lib/storage/db";
import { JamRoomClient } from "../lib/collaboration/jamRoom";

function sseStreamFromText(text: string): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(encoder.encode(text));
      controller.close();
    },
  });
}

describe("M4 Core Modules Verification", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.useRealTimers();
    window.localStorage.clear();
  });

  describe("Unified AudioContext & 16-Byte Stereo RingBuffer (DEC-04 / REC-ARCH-05)", () => {
    beforeEach(async () => {
      while (getAudioContextRefCount() > 0) {
        await releaseSharedAudioContext();
      }
      setJamSlewRate(1.0);
    });

    it("reference-counts a single shared AudioContext and closes only when count reaches 0", async () => {
      const closeSpy = vi.fn().mockResolvedValue(undefined);
      const gainConnect = vi.fn();
      const analyserConnect = vi.fn();

      class MockAudioCtx {
        state = "running";
        destination = { kind: "destination" };
        close = closeSpy;
        resume = vi.fn().mockResolvedValue(undefined);
        createGain = vi.fn(() => ({
          gain: { value: 1 },
          connect: gainConnect,
          disconnect: vi.fn(),
          context: this,
        }));
        createAnalyser = vi.fn(() => ({
          fftSize: 2048,
          smoothingTimeConstant: 0.8,
          connect: analyserConnect,
          disconnect: vi.fn(),
          context: this,
        }));
      }

      vi.stubGlobal("AudioContext", MockAudioCtx);

      const ctx1 = acquireSharedAudioContext();
      const ctx2 = acquireSharedAudioContext();
      expect(ctx1).not.toBeNull();
      expect(ctx1).toBe(ctx2);
      expect(getAudioContextRefCount()).toBe(2);

      const masterGain = getMasterGainNode();
      const masterAnalyser = getMasterAnalyserNode();
      expect(masterGain).not.toBeNull();
      expect(masterAnalyser).not.toBeNull();
      expect(gainConnect).toHaveBeenCalledWith(masterAnalyser);
      expect(analyserConnect).toHaveBeenCalledWith(ctx1?.destination);

      await releaseSharedAudioContext();
      expect(getAudioContextRefCount()).toBe(1);
      expect(closeSpy).not.toHaveBeenCalled();

      await releaseSharedAudioContext();
      expect(getAudioContextRefCount()).toBe(0);
      expect(closeSpy).toHaveBeenCalledTimes(1);
    });

    it("clamps jam slew rate to [0.995, 1.005] and notifies subscribers", () => {
      const listener = vi.fn();
      const unsub = subscribeJamSlewRate(listener);

      expect(setJamSlewRate(1.05)).toBe(1.005);
      expect(getJamSlewRate()).toBe(1.005);
      expect(setJamSlewRate(0.8)).toBe(0.995);
      expect(getJamSlewRate()).toBe(0.995);
      expect(listener).toHaveBeenCalledTimes(2);

      unsub();
    });

    it("allocates a 16-byte stereo header in Mode A SAB and round-trips stereo samples", () => {
      expect(RING_BUFFER_HEADER_BYTES).toBe(16);
      const ring = createModeARingBuffer(64, 2);
      expect(ring.atomicPointers?.byteLength).toBe(16);
      expect(ring.atomicPointers?.[2]).toBe(2);
      expect(ring.channels).toBe(2);

      const inL = new Float32Array([0.1, 0.2, 0.3, 0.4]);
      const inR = new Float32Array([-0.1, -0.2, -0.3, -0.4]);
      expect(writeStereoToRingBuffer(ring, inL, inR)).toBe(4);

      const outL = new Float32Array(4);
      const outR = new Float32Array(4);
      expect(readStereoFromRingBuffer(ring, outL, outR)).toBe(4);
      expect(Array.from(outL).map((v) => Number(v.toFixed(2)))).toEqual([0.1, 0.2, 0.3, 0.4]);
      expect(Array.from(outR).map((v) => Number(v.toFixed(2)))).toEqual([-0.1, -0.2, -0.3, -0.4]);
    });
  });

  describe("Authenticated SSE, Cancel Job & AURA Scaffolding (REC-TECH-03)", () => {
    it("openProgressStream sends Authorization Bearer via fetch and parses tagged SSE frames", async () => {
      window.localStorage.setItem("synesthesia.auth.token", JSON.stringify("jwt-secret-123"));

      const fetchMock = vi.fn().mockResolvedValue(
        new Response(
          sseStreamFromText(
            'event: chunk\ndata: {"status":"processing","progress":42,"message":"Separating"}\n\n' +
              'event: done\ndata: {"status":"done","analysis":{"title":"Test"}}\n\n'
          ),
          { status: 200, headers: { "Content-Type": "text/event-stream" } }
        )
      );
      vi.stubGlobal("fetch", fetchMock);

      const onChunk = vi.fn();
      const onDone = vi.fn();
      const handle = openProgressStream("job_42", { onChunk, onDone });

      await vi.waitFor(() => {
        expect(onDone).toHaveBeenCalledTimes(1);
      });

      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("/api/v1/jobs/job_42/progress"),
        expect.objectContaining({
          headers: expect.objectContaining({
            Accept: "text/event-stream",
            Authorization: "Bearer jwt-secret-123",
          }),
        })
      );
      expect(onChunk).toHaveBeenCalledWith({
        status: "processing",
        progress: 42,
        message: "Separating",
      });
      handle.close();
      expect(handle.readyState).toBe(2);
    });

    it("cancelAnalysisJob POSTs to /api/v1/jobs/{jobId}/cancel with auth header", async () => {
      window.localStorage.setItem("synesthesia.auth.token", JSON.stringify("jwt-cancel"));
      const fetchMock = vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ job_id: "job_99", status: "cancelled" }), { status: 200 })
      );
      vi.stubGlobal("fetch", fetchMock);

      const res = await cancelAnalysisJob("job_99");
      expect(res).toEqual({ job_id: "job_99", status: "cancelled" });
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("/api/v1/jobs/job_99/cancel"),
        expect.objectContaining({
          method: "POST",
          headers: expect.objectContaining({ Authorization: "Bearer jwt-cancel" }),
        })
      );
    });

    it("streamChat forwards llm_provider and dispatches event: scaffolding", async () => {
      window.localStorage.setItem("synesthesia.auth.token", JSON.stringify("jwt-aura"));
      const fetchMock = vi.fn().mockResolvedValue(
        new Response(
          sseStreamFromText(
            'event: scaffolding\ndata: {"level":2,"strikes":1,"hint_count":1,"bloom_label":"Analyze"}\n\n' +
              'event: chunk\ndata: {"text":"Listen to the bass."}\n\n' +
              'event: done\ndata: {"session_id":"sess-1"}\n\n'
          ),
          {
            status: 200,
            headers: {
              "Content-Type": "text/event-stream",
              "X-Session-Id": "sess-1",
            },
          }
        )
      );
      vi.stubGlobal("fetch", fetchMock);

      const scaffoldingEvents: ScaffoldingStateEvent[] = [];
      const chunks: Array<{ text: string }> = [];

      const { sessionId } = await streamChat(
        {
          message: "Why is there an F7 here?",
          analysis_job_id: "job_1",
          session_id: "sess-1",
          tutor_mode: true,
          llm_provider: "anthropic",
        },
        {
          onScaffolding: (s) => scaffoldingEvents.push(s),
          onChunk: (c) => chunks.push(c),
        }
      );

      expect(sessionId).toBe("sess-1");
      expect(scaffoldingEvents).toEqual([
        { level: 2, strikes: 1, hint_count: 1, bloom_label: "Analyze" },
      ]);
      expect(chunks).toEqual([{ text: "Listen to the bass." }]);
      const [, init] = fetchMock.mock.calls[0];
      expect(JSON.parse(String(init.body))).toMatchObject({
        llm_provider: "anthropic",
        session_id: "sess-1",
      });
    });
  });

  describe("Dexie + OPFS Offline Cache & Safari Fallback (REC-TECH-04 / R-09)", () => {
    it("detects createWritable support and falls back to Worker createSyncAccessHandle on Safari", async () => {
      expect(supportsOpfsCreateWritable({ createWritable: vi.fn() } as unknown as FileSystemFileHandle)).toBe(true);
      expect(supportsOpfsCreateWritable({} as unknown as FileSystemFileHandle)).toBe(false);

      const mockFileHandle = {}; // No createWritable -> Safari path
      const mockSongDir = {
        getFileHandle: vi.fn().mockResolvedValue(mockFileHandle),
      };
      const mockSongsDir = {
        getDirectoryHandle: vi.fn().mockResolvedValue(mockSongDir),
      };
      const mockRoot = {
        getDirectoryHandle: vi.fn().mockResolvedValue(mockSongsDir),
      };

      vi.stubGlobal("navigator", {
        ...navigator,
        storage: {
          getDirectory: vi.fn().mockResolvedValue(mockRoot),
          persisted: vi.fn().mockResolvedValue(true),
          persist: vi.fn().mockResolvedValue(true),
          estimate: vi.fn().mockResolvedValue({ quota: 100000, usage: 100 }),
        },
      });

      const workerEvents: Array<Record<string, unknown>> = [];
      class MockWorker {
        private listeners: Record<string, Array<(ev: unknown) => void>> = {};
        addEventListener(type: string, cb: (ev: unknown) => void) {
          this.listeners[type] = this.listeners[type] || [];
          this.listeners[type].push(cb);
        }
        removeEventListener(type: string, cb: (ev: unknown) => void) {
          this.listeners[type] = (this.listeners[type] || []).filter((x) => x !== cb);
        }
        postMessage(payload: Record<string, unknown>) {
          workerEvents.push(payload);
          queueMicrotask(() => {
            for (const cb of this.listeners.message || []) {
              cb({ data: { ok: true } });
            }
          });
        }
        terminate = vi.fn();
      }

      vi.stubGlobal("Worker", MockWorker);
      const origCreate = URL.createObjectURL;
      const origRevoke = URL.revokeObjectURL;
      URL.createObjectURL = vi.fn(() => "blob:worker");
      URL.revokeObjectURL = vi.fn();

      const stream = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(new Uint8Array([1, 2, 3, 4]));
          controller.close();
        },
      });

      try {
        await saveAudioStreamToOpfs("song_safari", "vocals", stream);
        expect(workerEvents.map((e) => e.type)).toEqual(["open", "write", "close"]);
      } finally {
        URL.createObjectURL = origCreate;
        URL.revokeObjectURL = origRevoke;
      }
    });

    it("triggers LRU eviction on QuotaExceededError while protecting pinned songs", async () => {
      const files = new Map<string, Uint8Array>();
      let throwQuotaOnce = true;

      const makeDir = (songId: string) => ({
        getFileHandle: vi.fn(async (name: string) => {
          const key = `${songId}/${name}`;
          return {
            createWritable: vi.fn(async () => {
              const chunks: Uint8Array[] = [];
              return new WritableStream<Uint8Array>({
                write(chunk) {
                  if (throwQuotaOnce) {
                    throwQuotaOnce = false;
                    const err = new Error("Quota exceeded");
                    err.name = "QuotaExceededError";
                    throw err;
                  }
                  chunks.push(new Uint8Array(chunk));
                },
                close() {
                  const total = chunks.reduce((s, c) => s + c.byteLength, 0);
                  const merged = new Uint8Array(total);
                  let off = 0;
                  for (const c of chunks) {
                    merged.set(c, off);
                    off += c.byteLength;
                  }
                  files.set(key, merged);
                },
              });
            }),
            getFile: vi.fn(async () => new File([files.get(key) || new Uint8Array()], name)),
          };
        }),
      });

      const deletedSongs: string[] = [];
      const mockSongsDir = {
        getDirectoryHandle: vi.fn(async (songId: string) => makeDir(songId)),
        removeEntry: vi.fn(async (songId: string) => {
          deletedSongs.push(songId);
        }),
      };

      vi.stubGlobal("navigator", {
        ...navigator,
        storage: {
          getDirectory: vi.fn().mockResolvedValue({
            getDirectoryHandle: vi.fn().mockResolvedValue(mockSongsDir),
          }),
          persisted: vi.fn().mockResolvedValue(true),
          persist: vi.fn().mockResolvedValue(true),
          estimate: vi.fn().mockResolvedValue({ quota: 1000, usage: 950 }), // > 85% high watermark
        },
      });

      vi.spyOn(offlineDb.songs, "toArray").mockResolvedValue([
        {
          id: "pinned_song",
          title: "Pinned",
          artist: "A",
          key: "C",
          tempo: 120,
          lastPlayedAt: 10,
          pinned: 1,
          totalSizeBytes: 500,
        },
        {
          id: "old_unpinned",
          title: "Old",
          artist: "B",
          key: "G",
          tempo: 100,
          lastPlayedAt: 20,
          pinned: 0,
          totalSizeBytes: 500,
        },
      ]);
      const dbDeleteSpy = vi.spyOn(offlineDb.songs, "delete").mockResolvedValue(undefined);

      const stream = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(new Uint8Array([9, 8, 7, 6]));
          controller.close();
        },
      });

      await saveAudioStreamToOpfs("new_song", "full", stream);
      expect(deletedSongs).toEqual(["old_unpinned"]);
      expect(dbDeleteSpy).toHaveBeenCalledWith("old_unpinned");
      expect(files.get("new_song/full.opus")).toEqual(new Uint8Array([9, 8, 7, 6]));
    });

    it("resolveCachedAudioUrl and loadCachedStemArrayBuffer fetch /opus on miss and serve OPFS on hit", async () => {
      const files = new Map<string, Uint8Array>();

      const mockSongsDir = {
        getDirectoryHandle: vi.fn(async (songId: string, opts?: { create?: boolean }) => {
          const hasSong = Array.from(files.keys()).some((k) => k.startsWith(`${songId}/`));
          if (!opts?.create && !hasSong) {
            const err = new Error("Not found");
            err.name = "NotFoundError";
            throw err;
          }
          return {
            getFileHandle: vi.fn(async (name: string, fOpts?: { create?: boolean }) => {
              const key = `${songId}/${name}`;
              if (!fOpts?.create && !files.has(key)) {
                const err = new Error("Not found");
                err.name = "NotFoundError";
                throw err;
              }
              return {
                createWritable: vi.fn(async () => {
                  const chunks: Uint8Array[] = [];
                  return new WritableStream<Uint8Array>({
                    write(chunk) {
                      chunks.push(new Uint8Array(chunk));
                    },
                    close() {
                      const total = chunks.reduce((s, c) => s + c.byteLength, 0);
                      const merged = new Uint8Array(total);
                      let off = 0;
                      for (const c of chunks) {
                        merged.set(c, off);
                        off += c.byteLength;
                      }
                      files.set(key, merged);
                    },
                  });
                }),
                getFile: vi.fn(async () => {
                  const data = files.get(key) || new Uint8Array();
                  return {
                    size: data.byteLength,
                    arrayBuffer: async () => data.slice().buffer,
                  } as unknown as File;
                }),
              };
            }),
          };
        }),
      };

      vi.stubGlobal("navigator", {
        ...navigator,
        onLine: true,
        storage: {
          getDirectory: vi.fn().mockResolvedValue({
            getDirectoryHandle: vi.fn().mockResolvedValue(mockSongsDir),
          }),
          persisted: vi.fn().mockResolvedValue(true),
          persist: vi.fn().mockResolvedValue(true),
          estimate: vi.fn().mockResolvedValue({ quota: 100000, usage: 100 }),
        },
      });
      const origCreate = URL.createObjectURL;
      URL.createObjectURL = vi.fn(() => "blob:opfs-cached");

      const opusBytes = new Uint8Array([0x4f, 0x70, 0x75, 0x73]);
      const fetchMock = vi.fn().mockImplementation(
        async () =>
          new Response(
            new ReadableStream({
              start(controller) {
                controller.enqueue(opusBytes);
                controller.close();
              },
            }),
            { status: 200 }
          )
      );
      vi.stubGlobal("fetch", fetchMock);

      try {
        // 1. Miss -> fetches /opus and persists to OPFS
        const miss = await resolveCachedAudioUrl(
          "job_cache",
          "full",
          "http://localhost:8001/api/v1/audio/job_cache/opus",
          "http://localhost:8001/api/v1/audio/job_cache"
        );
        expect(miss).toEqual({ url: "blob:opfs-cached", revoke: true, fromCache: false });
        expect(fetchMock).toHaveBeenCalledTimes(1);

        // 2. Hit -> serves directly from OPFS without network fetch
        const hit = await resolveCachedAudioUrl(
          "job_cache",
          "full",
          "http://localhost:8001/api/v1/audio/job_cache/opus",
          "http://localhost:8001/api/v1/audio/job_cache"
        );
        expect(hit).toEqual({ url: "blob:opfs-cached", revoke: true, fromCache: true });
        expect(fetchMock).toHaveBeenCalledTimes(1);

        // 3. Stem ArrayBuffer load -> /opus tee + OPFS hit on second call
        const stemMiss = await loadCachedStemArrayBuffer(
          "job_cache",
          "drums",
          "http://localhost:8001/api/v1/stems/job_cache/drums/opus",
          "http://localhost:8001/api/v1/stems/job_cache/drums"
        );
        expect(stemMiss.fromCache).toBe(false);
        expect(new Uint8Array(stemMiss.buffer)).toEqual(opusBytes);

        const stemHit = await loadCachedStemArrayBuffer(
          "job_cache",
          "drums",
          "http://localhost:8001/api/v1/stems/job_cache/drums/opus",
          "http://localhost:8001/api/v1/stems/job_cache/drums"
        );
        expect(stemHit.fromCache).toBe(true);
        expect(new Uint8Array(stemHit.buffer)).toEqual(opusBytes);
      } finally {
        URL.createObjectURL = origCreate;
      }
    });
  });

  describe("Collaborative JamClient WebTransport Fallback & Yjs Sync (DEC-06 / R-05)", () => {
    it("falls back to WebSocket when WebTransport handshake exceeds 1.5s timeout", async () => {
      vi.useFakeTimers();

      class HangingWebTransport {
        ready = new Promise<void>(() => undefined); // never resolves
        closed = new Promise<void>(() => undefined);
        datagrams = {
          readable: new ReadableStream(),
          writable: new WritableStream(),
        };
        createBidirectionalStream = vi.fn();
        close = vi.fn();
      }

      const wsInstances: Array<{ url: string }> = [];
      class MockWs {
        static OPEN = 1;
        readyState = 1;
        binaryType = "blob";
        url: string;
        onopen: (() => void) | null = null;
        onmessage: ((ev: unknown) => void) | null = null;
        onclose: (() => void) | null = null;
        onerror: (() => void) | null = null;
        send = vi.fn();
        close = vi.fn();
        constructor(url: string) {
          this.url = url;
          wsInstances.push({ url });
        }
      }

      vi.stubGlobal("WebTransport", HangingWebTransport);
      vi.stubGlobal("WebSocket", MockWs);

      const client = new JamRoomClient({ roomId: "room_timeout", clientId: "c1" });
      const connectPromise = client.connect();
      await vi.advanceTimersByTimeAsync(1550);
      await connectPromise;

      expect(wsInstances.some((w) => w.url.includes("/api/v1/jam/room_timeout/ws"))).toBe(true);
      expect(wsInstances.some((w) => w.url.includes("/api/v1/jam/room_timeout/yjs"))).toBe(true);
      client.disconnect();
    });

    it("synchronizes loop regions and chord overrides between two clients via Yjs binary frames", () => {
      const clientA = new JamRoomClient({ roomId: "room_yjs", clientId: "peer_a" });
      const clientB = new JamRoomClient({ roomId: "room_yjs", clientId: "peer_b" });

      const framesFromA: Uint8Array[] = [];
      const framesFromB: Uint8Array[] = [];

      // Intercept sendYjsFrame to bridge binary Yjs protocol frames directly
      (clientA as unknown as { sendYjsFrame: (p: Uint8Array) => boolean }).sendYjsFrame = (p) => {
        framesFromA.push(p);
        (clientB as unknown as { handleYjsBinaryMessage: (d: Uint8Array) => void }).handleYjsBinaryMessage(p);
        return true;
      };
      (clientB as unknown as { sendYjsFrame: (p: Uint8Array) => boolean }).sendYjsFrame = (p) => {
        framesFromB.push(p);
        (clientA as unknown as { handleYjsBinaryMessage: (d: Uint8Array) => void }).handleYjsBinaryMessage(p);
        return true;
      };

      const onLoopsB = vi.fn();
      const onChordsB = vi.fn();
      clientB.setCallbacks({
        onLoopRegionsChange: onLoopsB,
        onChordOverridesChange: onChordsB,
      });

      clientA.updateLoopRegions([{ id: "l1", start: 4, end: 12, label: "Bridge" }]);
      clientA.updateChordOverrides({ "4.0": "G7alt" });

      expect(framesFromA.length).toBeGreaterThanOrEqual(2);
      expect(clientB.getState().loopRegions).toEqual([
        { id: "l1", start: 4, end: 12, label: "Bridge" },
      ]);
      expect(clientB.getState().chordOverrides).toEqual({ "4.0": "G7alt" });
      expect(onLoopsB).toHaveBeenCalled();
      expect(onChordsB).toHaveBeenCalled();

      clientA.disconnect();
      clientB.disconnect();
    });
  });
});
