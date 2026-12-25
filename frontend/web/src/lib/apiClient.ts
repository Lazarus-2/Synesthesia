/**
 * Centralized API client (Plan 2 F4).
 *
 * Every fetch to the Synesthesia backend goes through here so we get:
 *   - One base URL (set via NEXT_PUBLIC_API_URL; defaults to localhost:8001)
 *   - One canonical request shape (sets Accept, surfaces APIError envelopes)
 *   - One authenticated SSE consumer (Plan 2 D6 event-tagged protocol)
 *   - Easy single-site insertion of auth headers once D4's frontend bits land
 */

const FALLBACK_BASE = "http://localhost:8001";

/** Resolved base URL. Reads NEXT_PUBLIC_API_URL at module load. */
export const API_BASE_URL: string = (
  process.env.NEXT_PUBLIC_API_URL || FALLBACK_BASE
).replace(/\/+$/, "");

/** Versioned API root — every endpoint other than /health lives under here. */
export const API_V1 = `${API_BASE_URL}/api/v1`;

/** Returns `{ Authorization: "Bearer <jwt>" }` if a token is in localStorage,
 *  else `{}`. Read directly from storage so apiClient stays free of a
 *  store import cycle (useAuthStore imports apiClient). Mirrors the
 *  TOKEN_KEY in useAuthStore. */
export function authHeader(): Record<string, string> {
  if (typeof window === "undefined") return {};
  const raw = window.localStorage.getItem("synesthesia.auth.token");
  if (!raw) return {};
  try {
    const token = JSON.parse(raw) as string;
    return token ? { Authorization: `Bearer ${token}` } : {};
  } catch {
    return {};
  }
}

/** Shape of the backend's APIError envelope (mirrors backend/main.py). */
export interface ApiErrorPayload {
  status: "error";
  code: string;
  message: string;
  details?: Record<string, unknown> | null;
}

/** Thrown when a request returns a non-2xx response. */
export class ApiError extends Error {
  status: number;
  code: string;
  details?: Record<string, unknown> | null;

  constructor(status: number, payload: ApiErrorPayload | string) {
    if (typeof payload === "string") {
      super(payload);
      this.code = `HTTP_${status}`;
    } else {
      super(payload.message);
      this.code = payload.code;
      this.details = payload.details ?? undefined;
    }
    this.status = status;
    this.name = "ApiError";
  }
}

async function parseErrorBody(res: Response): Promise<ApiErrorPayload | string> {
  try {
    const body = await res.json();
    if (body && typeof body === "object" && body.code && body.message) {
      return body as ApiErrorPayload;
    }
    return JSON.stringify(body).slice(0, 200);
  } catch {
    return res.statusText || `HTTP ${res.status}`;
  }
}

export interface RequestOpts {
  /** Force the legacy root mount (`/health` is the only legitimate caller). */
  unversioned?: boolean;
  signal?: AbortSignal;
  headers?: Record<string, string>;
}

function resolveUrl(path: string, opts?: RequestOpts): string {
  if (path.startsWith("http://") || path.startsWith("https://")) return path;
  const cleaned = path.startsWith("/") ? path : `/${path}`;
  return opts?.unversioned ? `${API_BASE_URL}${cleaned}` : `${API_V1}${cleaned}`;
}

/** GET JSON. */
export async function apiGet<T = unknown>(
  path: string, opts?: RequestOpts,
): Promise<T> {
  const res = await fetch(resolveUrl(path, opts), {
    method: "GET",
    headers: { Accept: "application/json", ...authHeader(), ...(opts?.headers || {}) },
    signal: opts?.signal,
  });
  if (!res.ok) throw new ApiError(res.status, await parseErrorBody(res));
  return res.json() as Promise<T>;
}

/** POST JSON body. */
export async function apiPostJson<T = unknown>(
  path: string, body: unknown, opts?: RequestOpts,
): Promise<T> {
  const res = await fetch(resolveUrl(path, opts), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...authHeader(),
      ...(opts?.headers || {}),
    },
    body: JSON.stringify(body),
    signal: opts?.signal,
  });
  if (!res.ok) throw new ApiError(res.status, await parseErrorBody(res));
  return res.json() as Promise<T>;
}

/** PUT JSON body. */
export async function apiPut<T = unknown>(
  path: string, body: unknown, opts?: RequestOpts,
): Promise<T> {
  const res = await fetch(resolveUrl(path, opts), {
    method: "PUT",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...authHeader(),
      ...(opts?.headers || {}),
    },
    body: JSON.stringify(body),
    signal: opts?.signal,
  });
  if (!res.ok) throw new ApiError(res.status, await parseErrorBody(res));
  return res.json() as Promise<T>;
}

/** DELETE (no body). */
export async function apiDelete<T = unknown>(
  path: string, opts?: RequestOpts,
): Promise<T> {
  const res = await fetch(resolveUrl(path, opts), {
    method: "DELETE",
    headers: { Accept: "application/json", ...authHeader(), ...(opts?.headers || {}) },
    signal: opts?.signal,
  });
  if (!res.ok) throw new ApiError(res.status, await parseErrorBody(res));
  return res.json() as Promise<T>;
}

/** POST FormData (no Content-Type — browser sets the boundary). */
export async function apiPostForm<T = unknown>(
  path: string, form: FormData, opts?: RequestOpts,
): Promise<T> {
  const res = await fetch(resolveUrl(path, opts), {
    method: "POST",
    headers: { Accept: "application/json", ...authHeader(), ...(opts?.headers || {}) },
    body: form,
    signal: opts?.signal,
  });
  if (!res.ok) throw new ApiError(res.status, await parseErrorBody(res));
  return res.json() as Promise<T>;
}

// ---------------------------------------------------------------------------
// Job cancellation & analytics endpoints (REC-TECH-03)
// ---------------------------------------------------------------------------

export interface CancelJobResponse {
  job_id: string;
  status: string;
}

/** Cooperatively cancel an in-flight analysis job. */
export async function cancelAnalysisJob(
  jobId: string,
  opts?: RequestOpts,
): Promise<CancelJobResponse> {
  return apiPostJson<CancelJobResponse>(
    `/jobs/${encodeURIComponent(jobId)}/cancel`,
    {},
    opts,
  );
}

export interface HarmonicTransitionItem {
  source_chord: string;
  target_chord: string;
  transition_count: number;
  transition_prob_pct: number;
}

export interface AnalyticsTransitionsResponse {
  transitions: HarmonicTransitionItem[];
}

export interface ChordFrequencyItem {
  chord: string;
  count: number;
}

export interface KeyFrequencyItem {
  key: string;
  count: number;
}

export interface TempoStatsSummary {
  avg: number;
  min: number;
  max: number;
  median: number;
  count: number;
  avg_tempo?: number;
  min_tempo?: number;
  max_tempo?: number;
  median_tempo?: number;
}

export interface AnalyticsFrequenciesResponse {
  chords: ChordFrequencyItem[];
  keys: KeyFrequencyItem[];
  tempo_stats: TempoStatsSummary;
}

/** Fetch harmonic transition matrix from embedded DuckDB / analytics router. */
export async function getAnalyticsTransitions(
  opts?: RequestOpts & { limit?: number },
): Promise<AnalyticsTransitionsResponse> {
  const qs = typeof opts?.limit === "number" ? `?limit=${encodeURIComponent(opts.limit)}` : "";
  return apiGet<AnalyticsTransitionsResponse>(`/analytics/transitions${qs}`, opts);
}

/** Fetch chord, key, and tempo frequency distributions from analytics router. */
export async function getAnalyticsFrequencies(
  opts?: RequestOpts & { limit?: number },
): Promise<AnalyticsFrequenciesResponse> {
  const qs = typeof opts?.limit === "number" ? `?limit=${encodeURIComponent(opts.limit)}` : "";
  return apiGet<AnalyticsFrequenciesResponse>(`/analytics/frequencies${qs}`, opts);
}

// ---------------------------------------------------------------------------
// SSE consumer (Plan 2 D6 protocol + AURA scaffolding / provider support)
// ---------------------------------------------------------------------------

/** One frame from a tagged SSE stream. */
export interface SseEvent<T = unknown> {
  event: string;
  data: T;
}

/** AURA Socratic Bloom scaffolding telemetry emitted via `event: scaffolding`. */
export interface ScaffoldingStateEvent {
  level: number;
  strikes: number;
  hint_count: number;
  bloom_label: string;
}

export interface SseHandlers<TChunk = unknown, TDone = unknown> {
  onChunk?: (data: TChunk) => void;
  onDone?: (data: TDone) => void;
  onError?: (data: { code?: string; message: string; details?: unknown }) => void;
  /** Phase-2 AURA: the "Discussing: …" authoritative facts frame. */
  onContext?: (data: unknown) => void;
  /** Phase-2 AURA: tool start/end status pills ({name, phase}). */
  onTool?: (data: unknown) => void;
  /** Phase-3 AURA: Bloom 4-tier scaffolding state frame. */
  onScaffolding?: (data: ScaffoldingStateEvent) => void;
  /** Catch-all for unknown event names — used during the D6 transition so
   *  legacy `data: ...` frames without an `event:` tag still surface. */
  onUnknown?: (event: SseEvent) => void;
}

export interface ChatRequestPayload {
  message: string;
  analysis_job_id?: string | null;
  session_id?: string | null;
  tutor_mode?: boolean;
  llm_provider?: string | null;
}

export interface ChatResponsePayload {
  reply: string;
  session_id: string;
}

/** Send a non-streaming AURA chat message with optional `llm_provider`. */
export async function sendChat(
  payload: ChatRequestPayload,
  opts?: RequestOpts,
): Promise<ChatResponsePayload> {
  return apiPostJson<ChatResponsePayload>("/chat", payload, opts);
}

/** Stream an AURA chat response via authenticated fetch + consumeSse. */
export async function streamChat(
  payload: ChatRequestPayload,
  handlers: SseHandlers<{ text: string }, { session_id?: string }>,
  opts?: RequestOpts,
): Promise<{ sessionId: string | null }> {
  const res = await fetch(resolveUrl("/chat/stream", opts), {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      ...authHeader(),
      ...(opts?.headers || {}),
    },
    body: JSON.stringify(payload),
    signal: opts?.signal,
  });
  if (!res.ok) throw new ApiError(res.status, await parseErrorBody(res));
  if (!res.body) throw new Error("No SSE body returned");

  const sessionId = res.headers.get("X-Session-Id");
  await consumeSse<{ text: string }, { session_id?: string }>(res.body, handlers);
  return { sessionId };
}

/**
 * Consume a tagged SSE stream from a ReadableStream<Uint8Array>.
 */
export function consumeSse<TChunk = unknown, TDone = unknown>(
  source: ReadableStream<Uint8Array>,
  handlers: SseHandlers<TChunk, TDone>,
): Promise<void> {
  const reader = source.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  return (async () => {
    try {
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");

        // SSE frames are delimited by a blank line.
        let frameEnd: number;
        while ((frameEnd = buffer.indexOf("\n\n")) !== -1) {
          const frame = buffer.slice(0, frameEnd);
          buffer = buffer.slice(frameEnd + 2);
          handleFrame(frame, handlers);
        }
      }
      if (buffer.trim()) {
        handleFrame(buffer, handlers);
      }
    } finally {
      reader.releaseLock();
    }
  })();
}

function handleFrame<TChunk, TDone>(
  frame: string, handlers: SseHandlers<TChunk, TDone>,
): void {
  let eventName: string | null = null;
  let dataRaw = "";
  for (const line of frame.split("\n")) {
    if (line.startsWith(":")) continue; // SSE comment / heartbeat
    if (line.startsWith("event:")) eventName = line.slice(6).trim();
    else if (line.startsWith("data:")) {
      dataRaw += (dataRaw ? "\n" : "") + line.slice(5);
    }
  }
  dataRaw = dataRaw.trim();
  if (!dataRaw && eventName === null) return;

  // Legacy completion sentinel.
  if (dataRaw === "[DONE]") {
    handlers.onDone?.(undefined as unknown as TDone);
    return;
  }

  let data: unknown = dataRaw;
  try {
    data = JSON.parse(dataRaw);
  } catch {
    /* keep dataRaw as string */
  }

  switch (eventName) {
    case "chunk":
      handlers.onChunk?.(data as TChunk);
      return;
    case "done":
      handlers.onDone?.(data as TDone);
      return;
    case "error":
      handlers.onError?.(data as { message: string; code?: string });
      return;
    case "context":
      handlers.onContext?.(data);
      return;
    case "tool":
      handlers.onTool?.(data);
      return;
    case "scaffolding":
      handlers.onScaffolding?.(data as ScaffoldingStateEvent);
      return;
    default:
      // Untagged frame (legacy): infer from payload shape.
      if (data && typeof data === "object") {
        const o = data as Record<string, unknown>;
        if (o.status === "done") {
          handlers.onDone?.(data as TDone);
          return;
        }
        if (o.status === "error") {
          handlers.onError?.({
            code: typeof o.code === "string" ? o.code : undefined,
            message: typeof o.message === "string" ? o.message : "Unknown error",
            details: o.details,
          });
          return;
        }
        if ("chunk" in o) {
          handlers.onChunk?.(o.chunk as TChunk);
          return;
        }
      }
      handlers.onUnknown?.({ event: eventName ?? "message", data });
  }
}

/**
 * Open an authenticated `fetch` SSE stream against `/jobs/{jobId}/progress`,
 * sending `Authorization: Bearer <token>` and using `AbortController` cleanup.
 *
 * Returns an EventSource-compatible closeable handle so existing callers
 * (`useAnalysisStore`) can call `.close()` seamlessly without native
 * `EventSource` header limitations.
 */
export function openProgressStream(
  jobId: string,
  handlers: SseHandlers,
  opts?: { unversioned?: boolean; maxReconnects?: number },
): EventSource {
  const path = `/jobs/${encodeURIComponent(jobId)}/progress`;
  const url = opts?.unversioned ? `${API_BASE_URL}${path}` : `${API_V1}${path}`;
  const controller = new AbortController();
  const maxReconnects = opts?.maxReconnects ?? 3;

  let closed = false;
  let terminalReceived = false;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  let readyState = 0; // 0 = CONNECTING, 1 = OPEN, 2 = CLOSED

  const wrappedHandlers: SseHandlers = {
    onChunk: (data) => handlers.onChunk?.(data),
    onContext: (data) => handlers.onContext?.(data),
    onTool: (data) => handlers.onTool?.(data),
    onScaffolding: (data) => handlers.onScaffolding?.(data),
    onUnknown: (ev) => handlers.onUnknown?.(ev),
    onDone: (data) => {
      terminalReceived = true;
      readyState = 2;
      handlers.onDone?.(data);
    },
    onError: (data) => {
      terminalReceived = true;
      readyState = 2;
      handlers.onError?.(data);
    },
  };

  const connect = async (attempt: number): Promise<void> => {
    if (closed || controller.signal.aborted) return;
    readyState = 0;

    try {
      const res = await fetch(url, {
        method: "GET",
        headers: {
          Accept: "text/event-stream",
          ...authHeader(),
        },
        signal: controller.signal,
      });

      if (closed || controller.signal.aborted) return;

      if (!res.ok) {
        const errBody = await parseErrorBody(res);
        const msg = typeof errBody === "string" ? errBody : errBody.message;
        const code = typeof errBody === "string" ? `HTTP_${res.status}` : errBody.code;
        if (res.status >= 400 && res.status < 500) {
          terminalReceived = true;
          readyState = 2;
          handlers.onError?.({ code, message: msg });
          return;
        }
        throw new ApiError(res.status, errBody);
      }

      if (!res.body) {
        throw new Error("SSE response missing body stream");
      }

      readyState = 1;
      await consumeSse(res.body, wrappedHandlers);

      if (!closed && !terminalReceived && !controller.signal.aborted) {
        if (attempt < maxReconnects) {
          const delayMs = Math.min(4000, 500 * Math.pow(2, attempt));
          reconnectTimer = setTimeout(() => {
            void connect(attempt + 1);
          }, delayMs);
        } else {
          readyState = 2;
          handlers.onError?.({ message: "SSE connection closed" });
        }
      }
    } catch (err) {
      if (closed || controller.signal.aborted) return;
      if (err instanceof DOMException && err.name === "AbortError") return;

      if (attempt < maxReconnects) {
        const delayMs = Math.min(4000, 500 * Math.pow(2, attempt));
        reconnectTimer = setTimeout(() => {
          void connect(attempt + 1);
        }, delayMs);
      } else {
        readyState = 2;
        handlers.onError?.({
          message: err instanceof Error ? err.message : "SSE connection error",
        });
      }
    }
  };

  void connect(0);

  const handle = {
    CONNECTING: 0 as const,
    OPEN: 1 as const,
    CLOSED: 2 as const,
    url,
    withCredentials: false,
    onerror: null,
    onmessage: null,
    onopen: null,
    get readyState() {
      return readyState;
    },
    close() {
      closed = true;
      readyState = 2;
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      controller.abort();
    },
    addEventListener() {
      /* handled via SseHandlers */
    },
    removeEventListener() {
      /* handled via SseHandlers */
    },
    dispatchEvent() {
      return false;
    },
  };

  return handle as unknown as EventSource;
}
