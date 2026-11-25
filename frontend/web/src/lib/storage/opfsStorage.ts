import { checkAndEvictStorage } from './quotaManager';

export { checkAndEvictStorage } from './quotaManager';

/**
 * Check if an error represents storage quota exceeded.
 */
function isQuotaExceededError(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false;
  const e = err as { name?: string; code?: number; message?: string };
  return (
    e.name === 'QuotaExceededError' ||
    e.code === 22 || // DOMException.QUOTA_EXCEEDED_ERR
    e.name === 'NS_ERROR_DOM_QUOTA_REACHED' ||
    (typeof e.message === 'string' && e.message.toLowerCase().includes('quota'))
  );
}

/**
 * Get or create the directory handle for a specific song in OPFS.
 */
async function getSongDirHandle(
  songId: string,
  create: boolean = false
): Promise<FileSystemDirectoryHandle> {
  if (typeof navigator === 'undefined' || !navigator.storage?.getDirectory) {
    throw new Error('OPFS is not supported in this environment');
  }

  const root = await navigator.storage.getDirectory();
  const songsDir = await root.getDirectoryHandle('songs', { create });
  return await songsDir.getDirectoryHandle(songId, { create });
}

/**
 * Streams audio data from a ReadableStream directly into OPFS.
 * If quota is exceeded, triggers emergency LRU eviction and retries once.
 */
export async function saveAudioStreamToOpfs(
  songId: string,
  stemType: string,
  responseStream: ReadableStream<Uint8Array>
): Promise<void> {
  if (typeof navigator === 'undefined' || !navigator.storage?.getDirectory) {
    throw new Error('OPFS is not supported in this environment');
  }

  const filename = `${stemType}.opus`;
  const [streamAttempt1, streamAttempt2] = responseStream.tee();

  const songDir = await getSongDirHandle(songId, true);
  const fileHandle = await songDir.getFileHandle(filename, { create: true });

  try {
    const writable = await fileHandle.createWritable();
    await streamAttempt1.pipeTo(writable);
    try {
      await streamAttempt2.cancel();
    } catch {
      // Ignored
    }
  } catch (err: unknown) {
    if (isQuotaExceededError(err)) {
      console.warn(`[OPFS] Quota exceeded saving ${songId}/${stemType}. Triggering emergency LRU eviction...`);
      await checkAndEvictStorage();

      // Retry once with the second branch of the tee'd stream
      const retryWritable = await fileHandle.createWritable();
      await streamAttempt2.pipeTo(retryWritable);
    } else {
      try {
        await streamAttempt2.cancel();
      } catch {
        // Ignored
      }
      throw err;
    }
  }
}

/**
 * Read a cached audio stem File from OPFS.
 */
export async function readAudioFromOpfs(songId: string, stemType: string): Promise<File> {
  const filename = `${stemType}.opus`;
  const songDir = await getSongDirHandle(songId, false);
  const fileHandle = await songDir.getFileHandle(filename, { create: false });
  return await fileHandle.getFile();
}

/**
 * Delete a song's directory and all its stems from OPFS.
 */
export async function deleteSongFromOpfs(songId: string): Promise<void> {
  if (typeof navigator === 'undefined' || !navigator.storage?.getDirectory) {
    return;
  }
  try {
    const root = await navigator.storage.getDirectory();
    const songsDir = await root.getDirectoryHandle('songs', { create: false });
    await songsDir.removeEntry(songId, { recursive: true });
  } catch (err: unknown) {
    const error = err as { name?: string };
    if (error?.name !== 'NotFoundError') {
      console.warn(`Failed to delete song ${songId} from OPFS:`, err);
    }
  }
}

/**
 * Check if a specific stem exists in OPFS for a given song.
 */
export async function hasAudioInOpfs(songId: string, stemType: string): Promise<boolean> {
  try {
    const file = await readAudioFromOpfs(songId, stemType);
    return file.size > 0;
  } catch {
    return false;
  }
}

/**
 * List all stem names stored in OPFS for a given song.
 */
export async function listSongStemsInOpfs(songId: string): Promise<string[]> {
  try {
    const songDir = await getSongDirHandle(songId, false);
    const stems: string[] = [];
    // Iterate over directory entries
    // @ts-expect-error - FileSystemDirectoryHandle.values() is supported in modern browsers
    for await (const entry of songDir.values()) {
      if (entry.kind === 'file' && entry.name.endsWith('.opus')) {
        stems.push(entry.name.replace(/\.opus$/, ''));
      }
    }
    return stems;
  } catch {
    return [];
  }
}

/**
 * Calculate total bytes stored in OPFS for a given song.
 */
export async function getOpfsSongTotalSize(songId: string): Promise<number> {
  try {
    const songDir = await getSongDirHandle(songId, false);
    let total = 0;
    // @ts-expect-error - FileSystemDirectoryHandle.values() is supported in modern browsers
    for await (const entry of songDir.values()) {
      if (entry.kind === 'file') {
        const fileHandle = entry as FileSystemFileHandle;
        const file = await fileHandle.getFile();
        total += file.size;
      }
    }
    return total;
  } catch {
    return 0;
  }
}

/**
 * Retrieve a blob URL for a stem file stored in OPFS.
 */
export async function createAudioBlobUrlFromOpfs(
  songId: string,
  stemType: string
): Promise<string> {
  const file = await readAudioFromOpfs(songId, stemType);
  return URL.createObjectURL(file);
}
