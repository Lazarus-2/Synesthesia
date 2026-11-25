/**
 * Dual-Mode SPSC Ring Buffer & AudioWorklet Transport Infrastructure
 *
 * Mode A: Lock-Free Single-Producer Single-Consumer (SPSC) Ring Buffer over SharedArrayBuffer
 * with 32-bit unbounded monotonic pointers, supporting zero-copy lock-free real-time audio.
 *
 * Mode B: Transferable Float32Array packet queue over MessagePort for cross-origin or
 * iframe environments where SharedArrayBuffer is unavailable.
 */

export const RING_BUFFER_CAPACITY = 8192; // 2^13 samples (~170ms at 48kHz)
export const RING_BUFFER_MASK = RING_BUFFER_CAPACITY - 1; // 8191
export const QUANTUM_FRAMES = 128; // WebAudio render quantum

export interface RingBufferState {
  mode: "mode-a-sab" | "mode-b-port";
  capacity: number;
  mask: number;
  sharedBuffer?: SharedArrayBuffer;
  atomicPointers?: Uint32Array; // [0] = head (write ptr), [1] = tail (read ptr)
  audioData?: Float32Array;
  modeBQueue?: Float32Array[];
}

/** Check if Mode A (SharedArrayBuffer) is available and secure in current context. */
export function isModeASupported(): boolean {
  return (
    typeof window !== "undefined" &&
    Boolean(window.crossOriginIsolated) &&
    typeof SharedArrayBuffer !== "undefined"
  );
}

/** Initialize Mode A lock-free SPSC ring buffer. */
export function createModeARingBuffer(capacity: number = RING_BUFFER_CAPACITY): RingBufferState {
  // Layout in SharedArrayBuffer:
  // [0..7]: 2 x uint32 atomic pointers (head at 0, tail at 4)
  // [8..8 + capacity * 4]: Float32 audio sample ring buffer
  const headerBytes = 8;
  const dataBytes = capacity * Float32Array.BYTES_PER_ELEMENT;
  const sab = new SharedArrayBuffer(headerBytes + dataBytes);

  const atomicPointers = new Uint32Array(sab, 0, 2);
  const audioData = new Float32Array(sab, headerBytes, capacity);

  Atomics.store(atomicPointers, 0, 0); // head
  Atomics.store(atomicPointers, 1, 0); // tail

  return {
    mode: "mode-a-sab",
    capacity,
    mask: capacity - 1,
    sharedBuffer: sab,
    atomicPointers,
    audioData,
  };
}

/** Write samples to Mode A SPSC ring buffer using monotonic pointer advance. */
export function writeToRingBuffer(ring: RingBufferState, input: Float32Array): number {
  if (ring.mode !== "mode-a-sab" || !ring.atomicPointers || !ring.audioData) return 0;

  const head = Atomics.load(ring.atomicPointers, 0);
  const tail = Atomics.load(ring.atomicPointers, 1);

  // Available space in ring buffer
  const occupied = (head - tail) >>> 0;
  const available = ring.capacity - occupied;
  const count = Math.min(input.length, available);
  if (count <= 0) return 0;

  const mask = ring.mask;
  const data = ring.audioData;

  for (let i = 0; i < count; i++) {
    const physicalIndex = ((head + i) >>> 0) & mask;
    data[physicalIndex] = input[i];
  }

  // Atomically commit new monotonic head pointer (rolls over safely at 2^32)
  const newHead = ((head + count) >>> 0);
  Atomics.store(ring.atomicPointers, 0, newHead);

  return count;
}

/** Read samples from Mode A SPSC ring buffer. */
export function readFromRingBuffer(ring: RingBufferState, output: Float32Array): number {
  if (ring.mode !== "mode-a-sab" || !ring.atomicPointers || !ring.audioData) return 0;

  const head = Atomics.load(ring.atomicPointers, 0);
  const tail = Atomics.load(ring.atomicPointers, 1);

  const available = (head - tail) >>> 0;
  const count = Math.min(output.length, available);
  if (count <= 0) {
    output.fill(0);
    return 0;
  }

  const mask = ring.mask;
  const data = ring.audioData;

  for (let i = 0; i < count; i++) {
    const physicalIndex = ((tail + i) >>> 0) & mask;
    output[i] = data[physicalIndex];
  }

  // Atomically commit new monotonic tail pointer
  const newTail = ((tail + count) >>> 0);
  Atomics.store(ring.atomicPointers, 1, newTail);

  return count;
}

/** Initialize Mode B transferable message queue. */
export function createModeBTransport(capacity: number = RING_BUFFER_CAPACITY): RingBufferState {
  return {
    mode: "mode-b-port",
    capacity,
    mask: capacity - 1,
    modeBQueue: [],
  };
}

/** Push packet into Mode B jitter buffer queue (handles up to 30ms latency jitter). */
export function enqueueModeBPacket(ring: RingBufferState, packet: Float32Array): void {
  if (!ring.modeBQueue) ring.modeBQueue = [];
  // Buffer up to 32 packets (~85ms of audio at 128 frames)
  if (ring.modeBQueue.length > 32) {
    ring.modeBQueue.shift(); // Drop oldest on overflow
  }
  ring.modeBQueue.push(new Float32Array(packet));
}

/** Pop packet from Mode B queue. */
export function dequeueModeBPacket(ring: RingBufferState, target: Float32Array): boolean {
  if (!ring.modeBQueue || ring.modeBQueue.length === 0) {
    target.fill(0);
    return false;
  }
  const packet = ring.modeBQueue.shift();
  if (packet) {
    target.set(packet.subarray(0, target.length));
    return true;
  }
  return false;
}
