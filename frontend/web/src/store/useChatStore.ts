import { create } from 'zustand';
import { ChatMessage } from '../types';
import { API_V1, consumeSse, ApiError, type ScaffoldingStateEvent } from '../lib/apiClient';
import { getAuthToken } from './useAuthStore';
import { useAppStore } from './useAppStore';

const SESSION_KEY = 'synesthesia.chat.session';

const BLOOM_LEVEL_LABELS: Record<number, string> = {
  1: 'Perception (Remember / Listen)',
  2: 'Pattern Discovery (Understand / Compare)',
  3: 'Theoretical Synthesis (Analyze / Synthesize)',
  4: 'Creative Application (Create / Practice)',
};

function readSession(): string | null {
  if (typeof window === 'undefined') return null;
  const raw = window.localStorage.getItem(SESSION_KEY);
  if (!raw) return null;
  try { return JSON.parse(raw) as string; } catch { return null; }
}

function writeSession(id: string | null) {
  if (typeof window === 'undefined') return;
  if (id) window.localStorage.setItem(SESSION_KEY, JSON.stringify(id));
  else window.localStorage.removeItem(SESSION_KEY);
}

export interface ToolStatus { name: string; phase: 'start' | 'end' | 'error'; }

export interface ScaffoldingStateView {
  level: number;
  level_name: string;
  strikes: number;
  hint_count: number;
  bloom_label: string;
  relief_unlocked: boolean;
}

export interface ChatContext {
  loaded?: boolean;
  title?: string;
  artist?: string;
  key?: string;
  /** Backend emits `tempo` (BPM); kept as `tempo` to match the wire format. */
  tempo?: number;
  status?: 'ok' | 'degraded' | 'failed';
  summary?: string;
  scaffolding?: Partial<ScaffoldingStateView>;
}

interface ChatState {
  messages: ChatMessage[];
  isStreaming: boolean;
  sessionId: string | null;
  tutorMode: boolean;
  activeTool: ToolStatus | null;
  context: ChatContext | null;
  scaffolding: ScaffoldingStateView | null;

  addMessage: (msg: ChatMessage) => void;
  updateLastMessage: (contentChunk: string) => void;
  setTutorMode: (on: boolean) => void;
  clearChat: () => void;
  sendMessage: (content: string, analysisJobId?: string) => Promise<void>;
}

const WELCOME: ChatMessage = {
  id: 'welcome',
  role: 'assistant',
  content:
    "Hi! I'm your Synesthesia AI theory guide. Ask me anything about the song's progression, harmony, or arrangement!",
  timestamp: new Date(),
};

function normalizeScaffolding(
  raw: Partial<ScaffoldingStateEvent & { level_name?: string; relief_unlocked?: boolean }>
): ScaffoldingStateView {
  const level = Math.max(1, Math.min(4, Number(raw.level ?? 1)));
  const strikes = Math.max(0, Math.min(3, Number(raw.strikes ?? 0)));
  const hint_count = Number(raw.hint_count ?? strikes);
  const bloom_label = raw.bloom_label || raw.level_name || BLOOM_LEVEL_LABELS[level] || `Level ${level}`;
  const relief_unlocked = Boolean(raw.relief_unlocked ?? strikes >= 3);
  return {
    level,
    level_name: raw.level_name || bloom_label,
    strikes,
    hint_count,
    bloom_label,
    relief_unlocked,
  };
}

export const useChatStore = create<ChatState>((set, get) => ({
  messages: [WELCOME],
  isStreaming: false,
  sessionId: typeof window === 'undefined' ? null : readSession(),
  tutorMode: false,
  activeTool: null,
  context: null,
  scaffolding: null,

  addMessage: (msg) => set((state) => ({ messages: [...state.messages, msg] })),

  updateLastMessage: (contentChunk) =>
    set((state) => {
      if (state.messages.length === 0) return state;
      const newMessages = [...state.messages];
      const last = newMessages[newMessages.length - 1];
      // Replace with a NEW object (don't mutate in place) so the message's
      // identity changes each token — otherwise memoized rows (React Compiler)
      // can skip re-rendering and streamed text won't appear until the next
      // unrelated state change.
      newMessages[newMessages.length - 1] = { ...last, content: last.content + contentChunk };
      return { messages: newMessages };
    }),

  setTutorMode: (on) => set({ tutorMode: on }),

  clearChat: () => set({ messages: [{ ...WELCOME, timestamp: new Date() }], scaffolding: null }),

  sendMessage: async (content: string, analysisJobId?: string) => {
    const userMsg: ChatMessage = {
      id: Date.now().toString(),
      role: 'user',
      content,
      timestamp: new Date(),
    };
    get().addMessage(userMsg);
    set({ isStreaming: true, activeTool: null });

    const asstMsg: ChatMessage = {
      id: (Date.now() + 1).toString(),
      role: 'assistant',
      content: '',
      timestamp: new Date(),
    };
    get().addMessage(asstMsg);

    try {
      const token = getAuthToken();
      const llmProvider = useAppStore.getState().llmProvider;
      const headers: Record<string, string> = {
        'Content-Type': 'application/json',
        Accept: 'text/event-stream',
      };
      if (token) headers.Authorization = `Bearer ${token}`;

      // Server owns identity (JWT) + history + session. Forward llm_provider preference.
      const response = await fetch(`${API_V1}/chat/stream`, {
        method: 'POST',
        headers,
        body: JSON.stringify({
          message: content,
          analysis_job_id: analysisJobId ?? null,
          session_id: get().sessionId,
          tutor_mode: get().tutorMode,
          llm_provider: llmProvider,
        }),
      });
      if (!response.ok) {
        let payload: unknown = undefined;
        try { payload = await response.json(); } catch { /* no body */ }
        throw new ApiError(
          response.status,
          (payload as { status: 'error'; code: string; message: string }) || `HTTP ${response.status}`,
        );
      }
      if (!response.body) throw new Error('No SSE body returned');

      // Belt-and-suspenders: read session_id from the X-Session-Id response
      // header as a fallback in case the done SSE frame lacks it.
      const headerSessionId = response.headers.get('X-Session-Id');
      if (headerSessionId && !get().sessionId) {
        writeSession(headerSessionId);
        set({ sessionId: headerSessionId });
      }

      await consumeSse<{ text: string }, { session_id?: string }>(
        response.body,
        {
          onContext: (rawCtx) => {
            const ctx = rawCtx as ChatContext;
            if (ctx?.scaffolding) {
              const norm = normalizeScaffolding(ctx.scaffolding);
              set({ context: { ...ctx, scaffolding: norm }, scaffolding: norm });
            } else {
              set({ context: ctx });
            }
          },
          onScaffolding: (scaff) => {
            const norm = normalizeScaffolding(scaff);
            set((state) => ({
              scaffolding: norm,
              context: state.context ? { ...state.context, scaffolding: norm } : { scaffolding: norm },
            }));
          },
          onTool: (t) => {
            const toolStatus = t as ToolStatus;
            if (toolStatus.phase === 'end' || toolStatus.phase === 'error') {
              set({ activeTool: null });
            } else {
              set({ activeTool: toolStatus });
            }
          },
          onChunk: (data) => {
            const text = typeof data === 'string' ? data : data?.text;
            if (text) get().updateLastMessage(text);
          },
          onDone: (data) => {
            const sid = data && typeof data === 'object' ? (data as { session_id?: string }).session_id : undefined;
            if (sid) {
              writeSession(sid);
              set({ sessionId: sid });
            }
            set({ activeTool: null });
          },
          onError: (e) => {
            get().updateLastMessage(`\n\n*Error: ${e.message}*`);
          },
          onUnknown: (ev) => console.warn('chat SSE unknown event', ev),
        },
      );
    } catch (error) {
      console.error('Chat streaming error:', error);
      const msg = error instanceof ApiError ? error.message : 'Could not connect to AI assistant.';
      get().updateLastMessage(`\n\n*Error: ${msg}*`);
    } finally {
      set({ isStreaming: false, activeTool: null });
    }
  },
}));
