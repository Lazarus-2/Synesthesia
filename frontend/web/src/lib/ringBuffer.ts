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
export const RING_BUFFER_HEADER_BYTES = 16; // [0]=head, [1]=tail, [2]=channels, [3]=flags (4 x uint32)

export interface RingBufferState {
  mode: "mode-a-sab" | "mode-b-port";
  capacity: number;
  mask: number;
  channels: number;
  sharedBuffer?: SharedArrayBuffer;
  atomicPointers?: Uint32Array; // [0]=head, [1]=tail, [2]=channels, [3]=flags
  audioData?: Float32Array; // Alias of channel0 for mono helper compatibility
  channel0?: Float32Array;
  channel1?: Float32Array;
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

/** Initialize Mode A lock-free SPSC ring buffer with 16-byte stereo header. */
export function createModeARingBuffer(
  capacity: number = RING_BUFFER_CAPACITY,
  channels: number = 2
): RingBufferState {
  // Layout in SharedArrayBuffer (16-byte aligned stereo header):
  // [0..3]   : Uint32[0] = head (monotonic producer pointer)
  // [4..7]   : Uint32[1] = tail (monotonic consumer pointer)
  // [8..11]  : Uint32[2] = channel count (2 = stereo)
  // [12..15] : Uint32[3] = flags / status word
  // [16..16 + capacity * 4 - 1]                  : Float32 channel 0
  // [16 + capacity * 4..16 + capacity * 8 - 1]   : Float32 channel 1 (when channels >= 2)
  const channelCount = Math.max(1, channels);
  const dataBytes = capacity * channelCount * Float32Array.BYTES_PER_ELEMENT;
  const sab = new SharedArrayBuffer(RING_BUFFER_HEADER_BYTES + dataBytes);

  const atomicPointers = new Uint32Array(sab, 0, 4);
  const channel0 = new Float32Array(sab, RING_BUFFER_HEADER_BYTES, capacity);
  const channel1 =
    channelCount >= 2
      ? new Float32Array(
          sab,
          RING_BUFFER_HEADER_BYTES + capacity * Float32Array.BYTES_PER_ELEMENT,
          capacity
        )
      : undefined;

  Atomics.store(atomicPointers, 0, 0); // head
  Atomics.store(atomicPointers, 1, 0); // tail
  Atomics.store(atomicPointers, 2, channelCount);
  Atomics.store(atomicPointers, 3, 0);

  return {
    mode: "mode-a-sab",
    capacity,
    mask: capacity - 1,
    channels: channelCount,
    sharedBuffer: sab,
    atomicPointers,
    audioData: channel0,
    channel0,
    channel1,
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

/** Write stereo channels to Mode A SPSC ring buffer. */
export function writeStereoToRingBuffer(
  ring: RingBufferState,
  inCh0: Float32Array,
  inCh1: Float32Array
): number {
  if (ring.mode !== "mode-a-sab" || !ring.atomicPointers || !ring.channel0) return 0;

  const head = Atomics.load(ring.atomicPointers, 0);
  const tail = Atomics.load(ring.atomicPointers, 1);
  const occupied = (head - tail) >>> 0;
  const available = ring.capacity - occupied;
  const count = Math.min(inCh0.length, inCh1.length, available);
  if (count <= 0) return 0;

  const mask = ring.mask;
  const ch0 = ring.channel0;
  const ch1 = ring.channel1 ?? ring.channel0;

  for (let i = 0; i < count; i++) {
    const physicalIndex = ((head + i) >>> 0) & mask;
    ch0[physicalIndex] = inCh0[i];
    ch1[physicalIndex] = inCh1[i];
  }

  Atomics.store(ring.atomicPointers, 0, (head + count) >>> 0);
  return count;
}

/** Read stereo channels from Mode A SPSC ring buffer. */
export function readStereoFromRingBuffer(
  ring: RingBufferState,
  outCh0: Float32Array,
  outCh1: Float32Array
): number {
  if (ring.mode !== "mode-a-sab" || !ring.atomicPointers || !ring.channel0) return 0;

  const head = Atomics.load(ring.atomicPointers, 0);
  const tail = Atomics.load(ring.atomicPointers, 1);
  const available = (head - tail) >>> 0;
  const count = Math.min(outCh0.length, outCh1.length, available);
  if (count <= 0) {
    outCh0.fill(0);
    outCh1.fill(0);
    return 0;
  }

  const mask = ring.mask;
  const ch0 = ring.channel0;
  const ch1 = ring.channel1 ?? ring.channel0;

  for (let i = 0; i < count; i++) {
    const physicalIndex = ((tail + i) >>> 0) & mask;
    outCh0[i] = ch0[physicalIndex];
    outCh1[i] = ch1[physicalIndex];
  }

  Atomics.store(ring.atomicPointers, 1, (tail + count) >>> 0);
  return count;
}

/** Initialize Mode B transferable message queue. */
export function createModeBTransport(
  capacity: number = RING_BUFFER_CAPACITY,
  channels: number = 2
): RingBufferState {
  return {
    mode: "mode-b-port",
    capacity,
    mask: capacity - 1,
    channels: Math.max(1, channels),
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
