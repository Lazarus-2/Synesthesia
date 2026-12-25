"use client";

import React from "react";
import { AudioWaveform, Disc3, HelpCircle, PlayCircle } from "lucide-react";

/** Detect the music platform from a pasted URL.
 *
 *  Mirrors the backend's ``backend.ingestion.url_resolver.classify_url``
 *  so the smart-detect badge stays in sync with what the server accepts.
 */
export type Platform = "youtube" | "youtube_music" | "spotify" | "unknown";

export function classifyUrl(input: string): Platform {
  const url = input.trim();
  if (!url) return "unknown";
  if (url.startsWith("spotify:track:")) return "spotify";
  try {
    const parsed = new URL(url);
    const host = parsed.hostname.toLowerCase();
    if (host === "music.youtube.com") return "youtube_music";
    if (host === "open.spotify.com" || host === "embed.spotify.com") return "spotify";
    if (
      host === "youtube.com" ||
      host === "www.youtube.com" ||
      host === "m.youtube.com" ||
      host === "youtu.be"
    ) {
      return "youtube";
    }
    return "unknown";
  } catch {
    return "unknown";
  }
}

const _LABELS: Record<
  Platform,
  { label: string; Icon: React.ComponentType<{ className?: string }>; tint: string }
> = {
  youtube:       { label: "YouTube",       Icon: PlayCircle,    tint: "text-red-400 border-red-400/40 bg-red-400/10" },
  youtube_music: { label: "YouTube Music", Icon: Disc3,         tint: "text-red-300 border-red-300/40 bg-red-300/10" },
  spotify:       { label: "Spotify",       Icon: AudioWaveform, tint: "text-green-400 border-green-400/40 bg-green-400/10" },
  unknown:       { label: "Unknown",       Icon: HelpCircle,    tint: "text-on-surface-variant border-outline/30 bg-surface-container-high" },
};

export const PlatformBadge: React.FC<{ platform: Platform }> = ({ platform }) => {
  const cfg = _LABELS[platform];
  const Icon = cfg.Icon;
  return (
    <span
      className={`inline-flex items-center gap-1 px-2 py-1 rounded-md text-[10px] font-semibold uppercase tracking-wider border ${cfg.tint}`}
    >
      <Icon className="w-3.5 h-3.5" aria-hidden="true" />
      {cfg.label}
    </span>
  );
};
