/**
 * frontend/web/src/lib/collaboration/clockSync.ts
 * High-precision NTP clock synchronization and AudioWorklet micro-slewing
 * for collaborative real-time audio playback.
 */

export interface NtpSample {
  t0: number; // Client transmit time (ms)
  t1: number; // Server receive time (ms)
  t2: number; // Server transmit time (ms)
  t3: number; // Client receive time (ms)
  offset: number; // Estimated (Server - Client) offset in ms
  rtt: number; // Round-trip latency in ms
}

export interface SyncStats {
  offsetMs: number;
  rttMs: number;
  sampleCount: number;
  status: "uncalibrated" | "synced" | "slewing" | "reconnecting";
  lastSyncTime: number;
}

/**
 * Returns a high-precision wall clock millisecond timestamp.
 * Combines performance.timeOrigin + performance.now() when available,
 * falling back gracefully to Date.now().
 */
export function getHighResTimeMs(): number {
  if (typeof performance !== "undefined" && performance.timeOrigin && typeof performance.now === "function") {
    return performance.timeOrigin + performance.now();
  }
  return Date.now();
}

/**
 * AudioWorklet micro-slewing playback rate calculator.
 *
 * Slew Dynamics & Pitch Invariance:
 * - Deadband: If |drift| <= 5ms (0.005s), rate remains nominal (1.0).
 * - Slew: If |drift| > 5ms, calculates:
 *     rate = 1.0 + Math.min(0.005, Math.max(-0.005, driftSeconds * 0.05))
 * - Rate clamp: Clamped to +/-0.005 (+/-0.5%, max 5ms/second catch-up velocity).
 *   This ensures pitch deviation is strictly < 8.6 cents, well below human
 *   psychoacoustic perception threshold (10-15 cents) in musical contexts.
 *
 * @param driftSeconds Master playhead minus local playhead (positive means local is behind).
 */
export function calculateSlewRate(driftSeconds: number): number {
  if (Math.abs(driftSeconds) <= 0.005) {
    return 1.0;
  }
  const correction = driftSeconds * 0.05;
  const clamped = Math.min(0.005, Math.max(-0.005, correction));
  return 1.0 + clamped;
}

/**
 * Determines whether the clock drift is large enough to necessitate
 * a hard playhead seek rather than gradual micro-slewing.
 */
export function shouldHardSeek(driftSeconds: number, thresholdSeconds: number = 1.0): boolean {
  return Math.abs(driftSeconds) > thresholdSeconds;
}

export class NtpClockSync {
  private samples: NtpSample[] = [];
  private maxSamples: number = 10;
  private currentOffset: number = 0;
  private currentRtt: number = 0;
  private syncTimer: ReturnType<typeof setInterval> | null = null;
  private burstTimer: ReturnType<typeof setTimeout> | null = null;
  private sendPingCallback: ((msg: { type: "ping"; t0: number }) => void) | null = null;
  private onStatsChange: ((stats: SyncStats) => void) | null = null;
  private lastSyncTimestamp: number = 0;

  constructor(maxSamples: number = 10) {
    this.maxSamples = maxSamples;
  }

  /**
   * Register a callback to receive updated sync statistics.
   */
  public setStatsListener(cb: ((stats: SyncStats) => void) | null): void {
    this.onStatsChange = cb;
  }

  /**
   * Start NTP clock synchronization with periodic pings and initial fast burst.
   *
   * @param sendPingFn Function invoked to transmit the JSON ping over WebSocket/datagram
   * @param intervalMs Steady-state interval between NTP pings (default: 2000ms)
   */
  public start(
    sendPingFn: (msg: { type: "ping"; t0: number }) => void,
    intervalMs: number = 2000
  ): void {
    this.stop();
    this.sendPingCallback = sendPingFn;

    // Send immediate ping
    this.ping();

    // Fast initial burst: send 3 additional pings at 250ms intervals to lock offset quickly
    let burstCount = 0;
    const sendBurst = () => {
      if (burstCount < 3 && this.sendPingCallback) {
        burstCount++;
        this.ping();
        this.burstTimer = setTimeout(sendBurst, 250);
      }
    };
    this.burstTimer = setTimeout(sendBurst, 250);

    // Steady state periodic pings
    this.syncTimer = setInterval(() => {
      this.ping();
    }, intervalMs);
  }

  /**
   * Transmit an NTP ping datagram.
   */
  public ping(): void {
    if (!this.sendPingCallback) return;
    const t0 = getHighResTimeMs();
    this.sendPingCallback({ type: "ping", t0 });
  }

  /**
   * Process a server pong response.
   *
   * NTP formula:
   *   Delta_t = ((t1 - t0) + (t2 - t3)) / 2
   *   RTT     = (t3 - t0) - (t2 - t1)
   *
   * @param pong Server pong payload with t0, t1, t2
   * @param t3 Optional local receive timestamp (defaults to current high-res time)
   */
  public handlePong(
    pong: { type: string; t0: number; t1: number; t2: number },
    t3: number = getHighResTimeMs()
  ): NtpSample {
    const { t0, t1, t2 } = pong;

    const rtt = Math.max(0, (t3 - t0) - (t2 - t1));
    const offset = ((t1 - t0) + (t2 - t3)) / 2;

    const sample: NtpSample = { t0, t1, t2, t3, offset, rtt };
    this.samples.push(sample);
    if (this.samples.length > this.maxSamples) {
      this.samples.shift();
    }

    this.recomputeOffset();
    this.lastSyncTimestamp = t3;
    this.notifyStats();

    return sample;
  }

  /**
   * Recompute smoothed offset using lowest-RTT weighted filtering.
   * Outliers with high RTT (network jitter spikes) are discarded.
   */
  private recomputeOffset(): void {
    if (this.samples.length === 0) return;

    // Sort by RTT ascending to prioritize packets with minimum queuing delay
    const sortedByRtt = [...this.samples].sort((a, b) => a.rtt - b.rtt);

    // Take the best 50% lowest-latency samples (or at least 1)
    const bestCount = Math.max(1, Math.ceil(sortedByRtt.length * 0.5));
    const bestSamples = sortedByRtt.slice(0, bestCount);

    // Compute median offset among best samples to eliminate asymmetric routing outliers
    const offsets = bestSamples.map((s) => s.offset).sort((a, b) => a - b);
    const mid = Math.floor(offsets.length / 2);
    const medianOffset = offsets.length % 2 === 0
      ? (offsets[mid - 1] + offsets[mid]) / 2
      : offsets[mid];

    // Compute average RTT of best samples
    const avgRtt = bestSamples.reduce((sum, s) => sum + s.rtt, 0) / bestSamples.length;

    // Exponential smoothing with previous offset to prevent micro-jumps
    if (this.samples.length <= 2) {
      this.currentOffset = medianOffset;
    } else {
      this.currentOffset = 0.8 * medianOffset + 0.2 * this.currentOffset;
    }
    this.currentRtt = avgRtt;
  }

  /**
   * Returns current synchronized server time in milliseconds.
   */
  public getSynchronizedTime(localMs: number = getHighResTimeMs()): number {
    return localMs + this.currentOffset;
  }

  /**
   * Returns current clock offset in milliseconds (Server - Client).
   */
  public getOffset(): number {
    return this.currentOffset;
  }

  /**
   * Returns current estimated round-trip time in milliseconds.
   */
  public getRtt(): number {
    return this.currentRtt;
  }

  /**
   * Returns current sync statistics and status.
   */
  public getStats(): SyncStats {
    let status: SyncStats["status"] = "uncalibrated";
    if (this.samples.length > 0) {
      status = "synced";
    }
    return {
      offsetMs: this.currentOffset,
      rttMs: this.currentRtt,
      sampleCount: this.samples.length,
      status,
      lastSyncTime: this.lastSyncTimestamp,
    };
  }

  /**
   * Pitch-safe AudioWorklet micro-slewing function bound to instance.
   */
  public calculateSlewRate(driftSeconds: number): number {
    return calculateSlewRate(driftSeconds);
  }

  private notifyStats(): void {
    if (this.onStatsChange) {
      this.onStatsChange(this.getStats());
    }
  }

  /**
   * Stop NTP synchronization and clear timers.
   */
  public stop(): void {
    if (this.syncTimer) {
      clearInterval(this.syncTimer);
      this.syncTimer = null;
    }
    if (this.burstTimer) {
      clearTimeout(this.burstTimer);
      this.burstTimer = null;
    }
    this.sendPingCallback = null;
  }

  /**
   * Reset sample history and clock offsets.
   */
  public reset(): void {
    this.stop();
    this.samples = [];
    this.currentOffset = 0;
    this.currentRtt = 0;
    this.lastSyncTimestamp = 0;
    this.notifyStats();
  }
}
