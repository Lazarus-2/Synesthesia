import { authHeader } from './apiClient';
import { offlineDb } from './storage/db';
import {
  createAudioBlobUrlFromOpfs,
  deleteSongFromOpfs,
  getOpfsSongTotalSize,
  hasAudioInOpfs,
  listSongStemsInOpfs,
  readAudioFromOpfs,
  saveAudioStreamToOpfs,
} from './storage/opfsStorage';
import { checkAndEvictStorage, persistStorage } from './storage/quotaManager';

export interface CachedAudioUrlResult {
  url: string;
  revoke: boolean;
  fromCache: boolean;
}

export interface SongMetadataHint {
  title?: string;
  artist?: string;
  key?: string;
  tempo?: number;
  duration?: number;
}

async function touchSongMetadata(
  jobId: string,
  stemType: string,
  hint?: SongMetadataHint
): Promise<void> {
  try {
    const existing = await offlineDb.songs.get(jobId);
    const [stems, totalSizeBytes] = await Promise.all([
      listSongStemsInOpfs(jobId),
      getOpfsSongTotalSize(jobId),
    ]);
    const now = Date.now();
    await offlineDb.songs.put({
      id: jobId,
      title: hint?.title ?? existing?.title ?? jobId,
      artist: hint?.artist ?? existing?.artist ?? 'Unknown',
      key: hint?.key ?? existing?.key ?? 'C',
      tempo: hint?.tempo ?? existing?.tempo ?? 120,
      duration: hint?.duration ?? existing?.duration,
      lastPlayedAt: now,
      pinned: existing?.pinned ?? 0,
      totalSizeBytes,
      stems: stems.length > 0 ? stems : Array.from(new Set([...(existing?.stems ?? []), stemType])),
      updatedAt: now,
    });
  } catch {
    // IndexedDB may be disabled in private browsing / jsdom test runs; non-fatal.
  }
}

/**
 * Resolve a playable audio URL (OPFS cache hit -> fetch `/opus` -> save to OPFS ->
 * live stream fallback if OPFS fails or `/opus` is unavailable).
 */
export async function resolveCachedAudioUrl(
  jobId: string,
  stemType: string,
  opusUrl: string,
  fallbackUrl: string,
  opts?: { signal?: AbortSignal; metadata?: SongMetadataHint }
): Promise<CachedAudioUrlResult> {
  // 1. Serve immediately from OPFS if cached
  try {
    if (await hasAudioInOpfs(jobId, stemType)) {
      const blobUrl = await createAudioBlobUrlFromOpfs(jobId, stemType);
      await touchSongMetadata(jobId, stemType, opts?.metadata);
      return { url: blobUrl, revoke: true, fromCache: true };
    }
  } catch {
    // Fall through to network fetch
  }

  if (typeof navigator !== 'undefined' && navigator.onLine === false) {
    return { url: fallbackUrl, revoke: false, fromCache: false };
  }

  // 2. Fetch Opus stream with auth header and persist to OPFS
  try {
    await persistStorage();
    await checkAndEvictStorage();

    const res = await fetch(opusUrl, {
      headers: { ...authHeader() },
      signal: opts?.signal,
    });

    if (res.ok && res.body) {
      try {
        await saveAudioStreamToOpfs(jobId, stemType, res.body);
        await touchSongMetadata(jobId, stemType, opts?.metadata);
        const blobUrl = await createAudioBlobUrlFromOpfs(jobId, stemType);
        return { url: blobUrl, revoke: true, fromCache: false };
      } catch {
        // OPFS unsupported or persistent quota exhaustion -> fall back to live stream
        return { url: fallbackUrl, revoke: false, fromCache: false };
      }
    }
  } catch {
    // Network abort or /opus unavailable -> fall back cleanly
  }

  return { url: fallbackUrl, revoke: false, fromCache: false };
}

/**
 * Load an ArrayBuffer for WebAudio `decodeAudioData` (used by `StemMixer` for 4 stems):
 * OPFS cache hit -> fetch `/opus` + cache -> WAV fallback if `/opus` fails.
 */
export async function loadCachedStemArrayBuffer(
  jobId: string,
  stemType: string,
  opusUrl: string,
  wavFallbackUrl: string,
  opts?: { signal?: AbortSignal; metadata?: SongMetadataHint }
): Promise<{ buffer: ArrayBuffer; fromCache: boolean }> {
  // 1. Check OPFS first
  try {
    if (await hasAudioInOpfs(jobId, stemType)) {
      const file = await readAudioFromOpfs(jobId, stemType);
      const buffer = await file.arrayBuffer();
      if (buffer.byteLength > 0) {
        await touchSongMetadata(jobId, stemType, opts?.metadata);
        return { buffer, fromCache: true };
      }
    }
  } catch {
    // Fall through to network fetch
  }

  // 2. Fetch /opus, tee to OPFS + ArrayBuffer decode
  try {
    await persistStorage();
    await checkAndEvictStorage();

    const opusRes = await fetch(opusUrl, {
      headers: { ...authHeader() },
      signal: opts?.signal,
    });

    if (opusRes.ok) {
      if (opusRes.body) {
        const [cacheBranch, decodeBranch] = opusRes.body.tee();
        const cachePromise = saveAudioStreamToOpfs(jobId, stemType, cacheBranch)
          .then(() => touchSongMetadata(jobId, stemType, opts?.metadata))
          .catch(() => {
            // Quota or Safari fallback failure should not abort playback
          });
        const buf = await new Response(decodeBranch).arrayBuffer();
        await cachePromise;
        if (buf.byteLength > 0) {
          return { buffer: buf, fromCache: false };
        }
      } else {
        const buf = await opusRes.arrayBuffer();
        if (buf.byteLength > 0) {
          return { buffer: buf, fromCache: false };
        }
      }
    }
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw err;
    }
    // Fall through to WAV fallback
  }

  // 3. Fallback to WAV endpoint
  const wavRes = await fetch(wavFallbackUrl, {
    headers: { ...authHeader() },
    signal: opts?.signal,
  });
  if (!wavRes.ok) {
    throw new Error(`Failed to fetch stem ${stemType} (HTTP ${wavRes.status})`);
  }
  const buffer = await wavRes.arrayBuffer();
  return { buffer, fromCache: false };
}

/** Clear a single song from OPFS + Dexie. */
export async function evictSongFromCache(jobId: string): Promise<void> {
  await deleteSongFromOpfs(jobId);
  try {
    await offlineDb.songs.delete(jobId);
  } catch {
    // ignore
  }
}

/** Clear all cached songs from OPFS + Dexie (for SettingsPanel cache controls). */
export async function clearAllOfflineCache(): Promise<void> {
  try {
    const songs = await offlineDb.songs.toArray();
    await Promise.all(songs.map((s) => deleteSongFromOpfs(s.id)));
    await offlineDb.songs.clear();
  } catch {
    // ignore
  }
}
