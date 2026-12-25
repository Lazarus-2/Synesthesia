"use client";

import React, { useState, useRef, useEffect } from "react";
import Link from "next/link";
import {
  AudioWaveform,
  BookOpen,
  Brain,
  GraduationCap,
  Loader2,
  Lock,
  Send,
  Sparkles,
  X,
} from "lucide-react";
import { useChatStore } from "../../store/useChatStore";
import { useAnalysisStore } from "../../store/useAnalysisStore";
import { useAuthStore } from "../../store/useAuthStore";
import { useAppStore } from "../../store/useAppStore";
import { ModalDialog } from "../Layout/ModalDialog";
import { ChordPillWidget } from "./ChordPillWidget";
import { ProgressionAuditionWidget } from "./ProgressionAuditionWidget";
import { MeasureLink } from "./MeasureLink";

const SUGGESTED_PROMPTS = [
  "Why does this progression feel sad?",
  "How do I play the hardest chord?",
  "Suggest a capo position.",
  "What songs sound similar?",
];

const THEORY_GLOSSARY: Record<string, { title: string; summary: string; example: string }> = {
  tritone_sub: {
    title: "Tritone Substitution (bII7)",
    summary:
      "Replaces a dominant seventh chord (V7) with a dominant seventh chord a tritone away (bII7). Both chords share the exact same tritone guide tones (3rd and 7th swapped enharmonically), creating smooth chromatic bass resolution down to I.",
    example: "In C major: Dm7 → G7 → Cmaj7 becomes Dm7 → Db7 → Cmaj7.",
  },
  secondary_dominant: {
    title: "Secondary Dominant (V/x)",
    summary:
      "A dominant seventh chord borrowed from the key of a diatonic target chord other than the tonic. It momentarily tonicizes the target chord.",
    example: "In C major: D7 (V7/V) resolves strongly to G7.",
  },
  modal_interchange: {
    title: "Modal Interchange (Borrowed Chords)",
    summary:
      "Borrowing chords from the parallel minor or major mode (same tonic, different mode) to add unexpected harmonic color.",
    example: "In C major: borrowing Fm or Abmaj7 from C minor.",
  },
  cadence: {
    title: "Harmonic Cadence",
    summary:
      "A two-chord harmonic punctuation at the end of a phrase (PAC: V→I in root position, Half: ends on V, Plagal: IV→I, Deceptive: V→vi).",
    example: "G7 → C (Perfect Authentic Cadence).",
  },
};

function getGlossaryEntry(topic: string) {
  const key = topic.toLowerCase().replace(/[^a-z0-9_]/g, "_");
  return (
    THEORY_GLOSSARY[key] ?? {
      title: topic.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()),
      summary:
        "Harmonic concept referenced by AURA in the context of this track's chord progression, voice leading, and functional analysis.",
      example: "Try auditioning the surrounding measures in the timeline or Reharm Sandbox.",
    }
  );
}

/** Split an assistant message into rendered text + the source citations it
 *  carries ([analysis], [theory:<id>]). Citations render as dismissible chips. */
function extractSources(content: string): { text: string; sources: string[] } {
  const sources = new Set<string>();
  const re = /\[(analysis|theory:[a-z0-9_-]+)\]/gi;
  let m: RegExpExecArray | null;
  while ((m = re.exec(content)) !== null) sources.add(m[1].toLowerCase());
  return { text: content.replace(re, "").replace(/\s{2,}/g, " ").trim(), sources: [...sources] };
}

function parseAttributes(raw: string): Record<string, string> {
  const attrs: Record<string, string> = {};
  const attrRe = /([a-zA-Z0-9_-]+)=(?:"([^"]*)"|'([^']*)'|([^\s}]+))/g;
  let m: RegExpExecArray | null;
  while ((m = attrRe.exec(raw)) !== null) {
    const key = m[1];
    const val = m[2] ?? m[3] ?? m[4] ?? "";
    attrs[key] = val;
  }
  return attrs;
}

const WIDGET_SPLIT_REGEX = /(::chord-pill\{[^}]+\}|::progression-audition\{[^}]+\}|\[analysis:(?:measure_?|m)?\d+\])/gi;

function renderAssistantContent(content: string, msgId: string) {
  const parts = content.split(WIDGET_SPLIT_REGEX);
  return (
    <div>
      {parts.map((part, idx) => {
        if (!part) return null;
        const pillMatch = part.match(/^::chord-pill\{([^}]+)\}$/i);
        if (pillMatch) {
          const attrs = parseAttributes(pillMatch[1]);
          return (
            <span key={`${msgId}-pill-${idx}`} className="inline-block mx-1 align-middle">
              <ChordPillWidget
                name={attrs.name || "C"}
                voicing={attrs.voicing}
                caged={attrs.caged}
              />
            </span>
          );
        }
        const progMatch = part.match(/^::progression-audition\{([^}]+)\}$/i);
        if (progMatch) {
          const attrs = parseAttributes(progMatch[1]);
          return (
            <ProgressionAuditionWidget
              key={`${msgId}-prog-${idx}`}
              original={attrs.original || ""}
              reharm={attrs.reharm || ""}
            />
          );
        }
        const measureMatch = part.match(/^\[analysis:(?:measure_?|m)?(\d+)\]$/i);
        if (measureMatch) {
          const measureNum = parseInt(measureMatch[1], 10);
          return (
            <MeasureLink
              key={`${msgId}-measure-${idx}`}
              measure={measureNum}
            />
          );
        }
        return (
          <span key={`${msgId}-text-${idx}`} className="whitespace-pre-wrap">
            {part}
          </span>
        );
      })}
    </div>
  );
}

export const ChatPanel: React.FC = () => {
  const {
    messages,
    isStreaming,
    sendMessage,
    tutorMode,
    setTutorMode,
    activeTool,
    context,
    scaffolding,
  } = useChatStore();
  const { analysis, jobId } = useAnalysisStore();
  const token = useAuthStore((s) => s.token);
  const theoryGlossaryTopic = useAppStore((s) => s.theoryGlossaryTopic);
  const setTheoryGlossaryTopic = useAppStore((s) => s.setTheoryGlossaryTopic);
  const [input, setInput] = useState("");
  const [dismissed, setDismissed] = useState<Set<string>>(new Set());
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
  }, [messages, activeTool]);

  const handleSend = (text?: string) => {
    const value = (text ?? input).trim();
    if (!value || isStreaming) return;
    sendMessage(value, jobId ?? undefined);
    setInput("");
  };

  if (!token) {
    return (
      <div className="flex flex-col items-center justify-center h-full gap-3 p-6 text-center">
        <Lock className="w-8 h-8 text-secondary" aria-hidden="true" />
        <p className="text-sm text-on-surface font-semibold">Sign in to chat</p>
        <p className="text-xs text-on-surface-variant max-w-[28ch]">
          AURA keeps your conversation history private to your account. Sign in to ask about this song.
        </p>
        <Link
          href="/login"
          className="primary-gradient text-on-primary text-sm font-semibold px-5 py-2 rounded-full hover:opacity-90"
        >
          Sign in
        </Link>
      </div>
    );
  }

  const activeScaffolding = scaffolding ?? context?.scaffolding ?? null;
  const contextStatus = context?.status;
  const isDegraded =
    contextStatus === "degraded" || contextStatus === "failed";

  let discussing: string | null = null;
  if (context?.loaded !== false && (context?.title || context?.key)) {
    const parts: string[] = [];
    if (context.key) parts.push(context.key);
    if (context.tempo != null) parts.push(`${Math.round(context.tempo)} BPM`);
    const detail = parts.length ? ` (${parts.join(", ")})` : "";
    discussing = `Discussing: ${context.title ?? "this song"}${detail}`;
  } else if (analysis) {
    discussing = `Discussing: ${analysis.title} (${analysis.key}, ${Math.round(analysis.tempo)} BPM)`;
  }

  const glossaryEntry = theoryGlossaryTopic ? getGlossaryEntry(theoryGlossaryTopic) : null;

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="p-4 border-b border-white/10 bg-white/5 shrink-0">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Sparkles className="w-4 h-4 text-secondary" aria-hidden="true" />
            <h3 className="text-sm font-semibold text-on-surface uppercase tracking-wider">
              AI Theory Guide
            </h3>
          </div>
          {/* Tutor-mode toggle */}
          <button
            type="button"
            role="switch"
            aria-checked={tutorMode}
            aria-label="Tutor mode"
            onClick={() => setTutorMode(!tutorMode)}
            className={`flex items-center gap-1 text-[11px] font-semibold px-2.5 py-1 rounded-full border transition-colors ${
              tutorMode
                ? "bg-secondary-container/40 text-on-secondary-container border-secondary-container/40"
                : "text-on-surface-variant border-white/10 hover:text-on-surface"
            }`}
          >
            <GraduationCap className="w-3.5 h-3.5" aria-hidden="true" />
            Tutor
          </button>
        </div>
        {discussing && (
          <div
            className={`mt-2 inline-flex items-center gap-1 text-[11px] rounded-full px-2.5 py-1 border ${
              isDegraded
                ? "text-warning bg-warning/10 border-warning/30"
                : "text-on-surface-variant bg-white/5 border-white/10"
            }`}
            title={isDegraded ? `Analysis is ${contextStatus} — some facts may be unreliable` : undefined}
          >
            <AudioWaveform className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            {isDegraded && <span aria-label="partial analysis">⚠</span>}
            {discussing}
          </div>
        )}
        {tutorMode && (
          <div className="mt-2 inline-flex items-center gap-1.5 text-[11px] rounded-full px-2.5 py-1 bg-secondary-container/20 text-on-secondary-container border border-secondary-container/30">
            <Brain className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            <span>
              Cognitive Tier: Level {activeScaffolding?.level ?? 1}
              {" — "}
              {activeScaffolding?.level_name ?? "Perception (Remember / Listen)"}
            </span>
            {activeScaffolding?.relief_unlocked ? (
              <span className="ml-1 text-warning font-bold">· Relief Valve Active 🔓</span>
            ) : activeScaffolding?.strikes ? (
              <span className="ml-1 opacity-85 font-mono">
                ({activeScaffolding.strikes}/3 strikes)
              </span>
            ) : null}
          </div>
        )}
      </div>

      {/* Messages (a11y: live log region) */}
      <div
        ref={scrollRef}
        role="log"
        aria-live="polite"
        className="flex-grow overflow-y-auto hide-scrollbar p-4 space-y-4"
      >
        {messages.map((msg) => {
          const { text, sources } =
            msg.role === "assistant" ? extractSources(msg.content) : { text: msg.content, sources: [] };
          return (
            <div
              key={msg.id}
              className={`flex ${msg.role === "user" ? "justify-end" : "justify-start"}`}
            >
              <div
                className={`max-w-[85%] rounded-xl px-4 py-3 text-sm leading-relaxed ${
                  msg.role === "user"
                    ? "bg-secondary-container/30 text-on-secondary-container border border-secondary-container/20"
                    : "bg-white/5 text-on-surface border border-white/5"
                }`}
              >
                {msg.role === "assistant" && msg.content === "" && isStreaming ? (
                  <div className="flex items-center gap-2 text-on-surface-variant">
                    <Loader2 className="w-3.5 h-3.5 animate-spin" aria-hidden="true" />
                    Thinking...
                  </div>
                ) : (
                  <>
                    {msg.role === "assistant" ? (
                      renderAssistantContent(text, msg.id)
                    ) : (
                      <div className="whitespace-pre-wrap">{text}</div>
                    )}
                    {sources.length > 0 && (
                      <div className="flex flex-wrap gap-1 mt-2">
                        {sources
                          .filter((s) => !dismissed.has(`${msg.id}:${s}`))
                          .map((s) => {
                            const isTheory = s.startsWith("theory:");
                            const topic = isTheory ? s.slice(7) : s;
                            return (
                              <span
                                key={s}
                                className="inline-flex items-center gap-1 text-[10px] text-on-surface-variant bg-white/5 border border-white/10 rounded-full pl-2 pr-1 py-0.5"
                              >
                                {isTheory ? (
                                  <button
                                    type="button"
                                    onClick={() => setTheoryGlossaryTopic(topic)}
                                    aria-label={`Open theory glossary for ${topic}`}
                                    className="inline-flex items-center gap-1 hover:text-primary transition-colors"
                                  >
                                    <BookOpen className="w-3 h-3 text-secondary" aria-hidden="true" />
                                    <span>{`theory · ${topic}`}</span>
                                  </button>
                                ) : (
                                  <span>{s}</span>
                                )}
                                <button
                                  type="button"
                                  aria-label={`Dismiss source ${s}`}
                                  onClick={() =>
                                    setDismissed((d) => new Set(d).add(`${msg.id}:${s}`))
                                  }
                                  className="p-0.5 rounded-full hover:bg-white/10 hover:text-on-surface"
                                >
                                  <X className="w-3 h-3" aria-hidden="true" />
                                </button>
                              </span>
                            );
                          })}
                      </div>
                    )}
                  </>
                )}
              </div>
            </div>
          );
        })}

        {/* Transient tool-status pill */}
        {isStreaming && activeTool && activeTool.phase === "start" && (
          <div className="flex justify-start">
            <div className="inline-flex items-center gap-1.5 text-[11px] text-on-surface-variant bg-white/5 border border-white/10 rounded-full px-3 py-1">
              <Loader2 className="w-3 h-3 animate-spin" aria-hidden="true" />
              Using {activeTool.name}…
            </div>
          </div>
        )}
      </div>

      {/* Suggested-prompt pills */}
      {messages.filter((m) => m.role === "user").length === 0 && (
        <div className="px-4 pb-2 flex flex-wrap gap-2 shrink-0">
          {SUGGESTED_PROMPTS.map((p) => (
            <button
              key={p}
              type="button"
              onClick={() => handleSend(p)}
              disabled={isStreaming}
              className="text-[11px] text-on-surface-variant bg-white/5 border border-white/10 rounded-full px-3 py-1.5 hover:bg-white/10 disabled:opacity-50"
            >
              {p}
            </button>
          ))}
        </div>
      )}

      {/* Input Bar */}
      <div className="p-3 border-t border-white/10 shrink-0">
        <div className="flex items-center gap-2 glass-panel rounded-xl px-4 py-2 glow-focus">
          <input
            className="flex-grow bg-transparent border-none text-sm text-on-surface focus:ring-0 focus:outline-none placeholder:text-outline"
            placeholder="Ask about chords, theory, techniques..."
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && handleSend()}
            disabled={isStreaming}
          />
          <button
            type="button"
            aria-label="send"
            className={`w-9 h-9 rounded-full flex items-center justify-center transition-all shrink-0 ${
              input.trim() && !isStreaming ? "primary-gradient hover:opacity-90" : "bg-white/10"
            }`}
            onClick={() => handleSend()}
            disabled={!input.trim() || isStreaming}
          >
            <Send className="w-4 h-4 text-on-primary-container" aria-hidden="true" />
          </button>
        </div>
      </div>

      {/* Theory Glossary Drawer/Modal */}
      <ModalDialog
        isOpen={Boolean(glossaryEntry)}
        onClose={() => setTheoryGlossaryTopic(null)}
        ariaLabelledBy="theory-glossary-title"
      >
        {glossaryEntry && (
          <div className="glass-panel rounded-xl max-w-md w-full p-6 border border-secondary/30 bg-surface-container/95 text-on-surface shadow-2xl space-y-3">
            <div className="flex items-center justify-between gap-3">
              <div className="flex items-center gap-2">
                <BookOpen className="w-5 h-5 text-secondary" aria-hidden="true" />
                <h3 id="theory-glossary-title" className="font-headline text-xl text-on-surface">
                  {glossaryEntry.title}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setTheoryGlossaryTopic(null)}
                aria-label="Close theory glossary"
                className="p-1 rounded-full text-on-surface-variant hover:text-on-surface hover:bg-white/10"
              >
                <X className="w-4 h-4" aria-hidden="true" />
              </button>
            </div>
            <p className="text-sm text-on-surface-variant leading-relaxed">
              {glossaryEntry.summary}
            </p>
            <div className="p-3 rounded-lg bg-surface-container-high border border-white/10 text-xs text-primary font-mono">
              {glossaryEntry.example}
            </div>
          </div>
        )}
      </ModalDialog>
    </div>
  );
};
