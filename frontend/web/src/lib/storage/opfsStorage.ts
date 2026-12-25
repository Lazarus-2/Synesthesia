import { checkAndEvictStorage, persistStorage } from './quotaManager';

export { checkAndEvictStorage, persistStorage } from './quotaManager';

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
 * Detect whether main-thread `FileSystemFileHandle.createWritable()` is supported
 * (false on Safari, which requires a Dedicated Worker + `createSyncAccessHandle()`).
 */
export function supportsOpfsCreateWritable(fileHandle?: FileSystemFileHandle): boolean {
  if (fileHandle) {
    return typeof (fileHandle as unknown as { createWritable?: unknown }).createWritable === 'function';
  }
  return (
    typeof FileSystemFileHandle !== 'undefined' &&
    typeof FileSystemFileHandle.prototype.createWritable === 'function'
  );
}

/**
 * Write a stream into OPFS via a Dedicated Worker calling `createSyncAccessHandle()`
 * (Safari fallback when `fileHandle.createWritable()` is unavailable on main thread).
 */
async function writeViaSyncAccessWorker(
  songId: string,
  filename: string,
  stream: ReadableStream<Uint8Array>
): Promise<void> {
  if (
    typeof Worker === 'undefined' ||
    typeof Blob === 'undefined' ||
    typeof URL === 'undefined' ||
    typeof URL.createObjectURL !== 'function'
  ) {
    throw new Error('OPFS Worker fallback is unavailable in this environment');
  }

  const workerSource = `
    self.onmessage = async (event) => {
      const { type, songId, filename, buffer } = event.data || {};
      try {
        if (type === 'open') {
          const root = await navigator.storage.getDirectory();
          const songsDir = await root.getDirectoryHandle('songs', { create: true });
          const songDir = await songsDir.getDirectoryHandle(songId, { create: true });
          const fileHandle = await songDir.getFileHandle(filename, { create: true });
          if (typeof fileHandle.createSyncAccessHandle !== 'function') {
            throw new Error('createSyncAccessHandle is not supported');
          }
          self._accessHandle = await fileHandle.createSyncAccessHandle();
          self._accessHandle.truncate(0);
          self._offset = 0;
          self.postMessage({ ok: true });
        } else if (type === 'write') {
          const view = new Uint8Array(buffer);
          self._accessHandle.write(view, { at: self._offset });
          self._offset += view.byteLength;
          self.postMessage({ ok: true });
        } else if (type === 'close') {
          if (self._accessHandle) {
            self._accessHandle.flush();
            self._accessHandle.close();
            self._accessHandle = null;
          }
          self.postMessage({ ok: true });
        }
      } catch (err) {
        if (self._accessHandle) {
          try { self._accessHandle.close(); } catch {}
          self._accessHandle = null;
        }
        self.postMessage({
          ok: false,
          name: err && err.name ? err.name : 'Error',
          message: err && err.message ? err.message : String(err),
        });
      }
    };
  `;

  const workerUrl = URL.createObjectURL(new Blob([workerSource], { type: 'text/javascript' }));
  const worker = new Worker(workerUrl);

  const callWorker = (payload: Record<string, unknown>, transfer?: Transferable[]) =>
    new Promise<void>((resolve, reject) => {
      const onMessage = (ev: MessageEvent<{ ok: boolean; name?: string; message?: string }>) => {
        worker.removeEventListener('message', onMessage);
        worker.removeEventListener('error', onError);
        if (ev.data?.ok) {
          resolve();
        } else {
          const err = new Error(ev.data?.message || 'OPFS sync worker error');
          err.name = ev.data?.name || 'Error';
          reject(err);
        }
      };
      const onError = (ev: ErrorEvent) => {
        worker.removeEventListener('message', onMessage);
        worker.removeEventListener('error', onError);
        reject(new Error(ev.message || 'OPFS sync worker failed'));
      };
      worker.addEventListener('message', onMessage);
      worker.addEventListener('error', onError);
      if (transfer && transfer.length > 0) {
        worker.postMessage(payload, transfer);
      } else {
        worker.postMessage(payload);
      }
    });

  const reader = stream.getReader();
  try {
    await callWorker({ type: 'open', songId, filename });
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      if (value && value.byteLength > 0) {
        const copy = new Uint8Array(value);
        await callWorker({ type: 'write', buffer: copy.buffer }, [copy.buffer]);
      }
    }
    await callWorker({ type: 'close' });
  } finally {
    reader.releaseLock();
    worker.terminate();
    URL.revokeObjectURL(workerUrl);
  }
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
 * Automatically detects `createWritable()` vs Safari Dedicated Worker `createSyncAccessHandle()`.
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

  await persistStorage();

  const filename = `${stemType}.opus`;
  const [streamAttempt1, streamAttempt2] = responseStream.tee();

  const songDir = await getSongDirHandle(songId, true);
  const fileHandle = await songDir.getFileHandle(filename, { create: true });

  const writeAttempt = async (stream: ReadableStream<Uint8Array>) => {
    if (supportsOpfsCreateWritable(fileHandle)) {
      const writable = await fileHandle.createWritable();
      await stream.pipeTo(writable);
    } else {
      await writeViaSyncAccessWorker(songId, filename, stream);
    }
  };

  try {
    await writeAttempt(streamAttempt1);
    try {
      await streamAttempt2.cancel();
    } catch {
      // Ignored
    }
  } catch (err: unknown) {
    if (isQuotaExceededError(err)) {
      console.warn(`[OPFS] Quota exceeded saving ${songId}/${stemType}. Triggering emergency LRU eviction...`);
      await checkAndEvictStorage();
      await writeAttempt(streamAttempt2);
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
