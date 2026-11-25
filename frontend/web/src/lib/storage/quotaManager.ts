import { offlineDb } from './db';
import { deleteSongFromOpfs } from './opfsStorage';

export const HIGH_WATERMARK_RATIO = 0.85; // 85% capacity threshold
export const TARGET_RATIO = 0.70; // 70% eviction target

export interface StorageStats {
  usage: number;
  quota: number;
  percentUsed: number;
  isPersisted: boolean;
}

/**
 * Request persistent storage to protect cached stems from automatic eviction.
 */
export async function persistStorage(): Promise<boolean> {
  if (typeof navigator === 'undefined' || !navigator.storage?.persist) {
    return false;
  }
  try {
    const isPersisted = await navigator.storage.persisted();
    if (isPersisted) return true;
    return await navigator.storage.persist();
  } catch (err) {
    console.warn('Failed to request persistent storage:', err);
    return false;
  }
}

/**
 * Get current storage usage and quota estimate.
 */
export async function getStorageStats(): Promise<StorageStats> {
  if (typeof navigator === 'undefined' || !navigator.storage?.estimate) {
    return { usage: 0, quota: 0, percentUsed: 0, isPersisted: false };
  }

  try {
    const [estimate, isPersisted] = await Promise.all([
      navigator.storage.estimate(),
      navigator.storage.persisted ? navigator.storage.persisted() : Promise.resolve(false),
    ]);

    const usage = estimate.usage ?? 0;
    const quota = estimate.quota ?? 0;
    const percentUsed = quota > 0 ? (usage / quota) * 100 : 0;

    return {
      usage,
      quota,
      percentUsed,
      isPersisted,
    };
  } catch (err) {
    console.warn('Failed to retrieve storage estimate:', err);
    return { usage: 0, quota: 0, percentUsed: 0, isPersisted: false };
  }
}

/**
 * Emergency and proactive LRU cache eviction:
 * Checks storage estimate. If usage exceeds high watermark (85%),
 * evicts unpinned songs sorted by lastPlayedAt ascending down to target (70%).
 */
export async function checkAndEvictStorage(
  targetRatio: number = TARGET_RATIO,
  highWatermarkRatio: number = HIGH_WATERMARK_RATIO
): Promise<{ evictedCount: number; freedBytes: number }> {
  if (typeof navigator === 'undefined' || !navigator.storage?.estimate) {
    return { evictedCount: 0, freedBytes: 0 };
  }

  // Request persistence
  await persistStorage();

  const estimate = await navigator.storage.estimate();
  let currentUsage = estimate.usage ?? 0;
  const quota = estimate.quota ?? 0;

  if (quota <= 0) {
    return { evictedCount: 0, freedBytes: 0 };
  }

  const currentRatio = currentUsage / quota;
  if (currentRatio <= highWatermarkRatio) {
    // Within acceptable limits
    return { evictedCount: 0, freedBytes: 0 };
  }

  const targetBytes = quota * targetRatio;
  let evictedCount = 0;
  let freedBytes = 0;

  // Retrieve unpinned songs sorted by lastPlayedAt ascending (LRU)
  const allSongs = await offlineDb.songs.toArray();
  const unpinnedSongs = allSongs
    .filter((s) => !s.pinned)
    .sort((a, b) => (a.lastPlayedAt ?? 0) - (b.lastPlayedAt ?? 0));

  for (const song of unpinnedSongs) {
    if (currentUsage <= targetBytes) {
      break;
    }

    try {
      // 1. Evict song files from OPFS
      await deleteSongFromOpfs(song.id);

      // 2. Delete song metadata from IndexedDB
      await offlineDb.songs.delete(song.id);

      const songSize = song.totalSizeBytes || 0;
      currentUsage -= songSize;
      freedBytes += songSize;
      evictedCount += 1;
    } catch (err) {
      console.error(`Failed to evict unpinned song ${song.id}:`, err);
    }
  }

  return { evictedCount, freedBytes };
}
