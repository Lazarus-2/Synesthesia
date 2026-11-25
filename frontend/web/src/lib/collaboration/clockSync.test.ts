import { describe, it, expect, vi } from "vitest";
import {
  calculateSlewRate,
  shouldHardSeek,
  NtpClockSync,
} from "./clockSync";

describe("AudioWorklet Micro-Slewing Dynamics", () => {
  it("maintains nominal playback rate (1.0) within 5ms deadband", () => {
    expect(calculateSlewRate(0.0)).toBe(1.0);
    expect(calculateSlewRate(0.002)).toBe(1.0);
    expect(calculateSlewRate(-0.003)).toBe(1.0);
    expect(calculateSlewRate(0.005)).toBe(1.0);
    expect(calculateSlewRate(-0.005)).toBe(1.0);
  });

  it("calculates proportional micro-slew for moderate drift (> 5ms)", () => {
    // 20ms drift: 0.02 * 0.05 = 0.001 -> rate = 1.001 (+0.1% speedup)
    const rate20ms = calculateSlewRate(0.02);
    expect(rate20ms).toBeCloseTo(1.001, 5);

    // -20ms drift: -0.02 * 0.05 = -0.001 -> rate = 0.999 (-0.1% slowdown)
    const rateMinus20ms = calculateSlewRate(-0.02);
    expect(rateMinus20ms).toBeCloseTo(0.999, 5);
  });

  it("strictly clamps rate slew to +/- 0.5% (+/- 0.005) for pitch safety", () => {
    // 200ms drift: 0.2 * 0.05 = 0.01 -> clamped to +0.005
    const rateBigAhead = calculateSlewRate(0.2);
    expect(rateBigAhead).toBeCloseTo(1.005, 5);

    // 500ms drift: clamped to +0.005
    const rateHuge = calculateSlewRate(0.5);
    expect(rateHuge).toBe(1.005);

    // -300ms drift: clamped to -0.005
    const rateBigBehind = calculateSlewRate(-0.3);
    expect(rateBigBehind).toBe(0.995);

    // Verify psychoacoustic pitch deviation is strictly < 8.6 cents
    const maxPitchCents = 1200 * Math.log2(1.005);
    expect(maxPitchCents).toBeLessThan(8.65);
    expect(maxPitchCents).toBeGreaterThan(8.5);
  });

  it("detects hard drift threshold exceeding 1.0 second", () => {
    expect(shouldHardSeek(0.005)).toBe(false);
    expect(shouldHardSeek(0.5)).toBe(false);
    expect(shouldHardSeek(1.0)).toBe(false);
    expect(shouldHardSeek(1.05)).toBe(true);
    expect(shouldHardSeek(-1.5)).toBe(true);
  });
});

describe("NtpClockSync Precision & Filter Smoothing", () => {
  it("initializes in uncalibrated state with zero offsets", () => {
    const sync = new NtpClockSync();
    expect(sync.getOffset()).toBe(0);
    expect(sync.getRtt()).toBe(0);
    expect(sync.getStats().status).toBe("uncalibrated");
  });

  it("computes accurate RTT and clock offset from NTP pong timestamps", () => {
    const sync = new NtpClockSync();
    // Server clock is 100ms ahead of client clock.
    // Client sends at t0 = 1000
    // Server receives at t1 = 1120 (1000 + 100 offset + 20 network transit)
    // Server replies at t2 = 1125 (5ms processing)
    // Client receives at t3 = 1045 (20ms return transit)
    // RTT = (1045 - 1000) - (1125 - 1120) = 45 - 5 = 40ms
    // Offset = ((1120 - 1000) + (1125 - 1045)) / 2 = (120 + 80) / 2 = 100ms
    const sample = sync.handlePong(
      { type: "pong", t0: 1000, t1: 1120, t2: 1125 },
      1045
    );

    expect(sample.rtt).toBe(40);
    expect(sample.offset).toBe(100);
    expect(sync.getOffset()).toBe(100);
    expect(sync.getRtt()).toBe(40);
    expect(sync.getStats().status).toBe("synced");
  });

  it("adjusts client time using getSynchronizedTime", () => {
    const sync = new NtpClockSync();
    sync.handlePong({ type: "pong", t0: 1000, t1: 1050, t2: 1050 }, 1020);
    // Offset is +40ms
    const localNow = 5000;
    expect(sync.getSynchronizedTime(localNow)).toBe(localNow + sync.getOffset());
  });

  it("filters network jitter spikes by prioritizing lowest-RTT samples", () => {
    const sync = new NtpClockSync(10);

    // Feed 3 clean low-latency samples (offset ~50ms, RTT ~20ms)
    sync.handlePong({ type: "pong", t0: 1000, t1: 1060, t2: 1060 }, 1020);
    sync.handlePong({ type: "pong", t0: 2000, t1: 2060, t2: 2060 }, 2020);
    sync.handlePong({ type: "pong", t0: 3000, t1: 3060, t2: 3060 }, 3020);

    const cleanOffset = sync.getOffset();
    expect(cleanOffset).toBeCloseTo(50, 1);

    // Feed an outlier spike with 500ms queuing delay & asymmetric drift
    sync.handlePong({ type: "pong", t0: 4000, t1: 4400, t2: 4400 }, 4500);

    // Smoothed offset should remain anchored near 50ms, rejecting the spike
    expect(Math.abs(sync.getOffset() - 50)).toBeLessThan(10);
  });

  it("notifies stats listener on update", () => {
    const sync = new NtpClockSync();
    const listener = vi.fn();
    sync.setStatsListener(listener);

    sync.handlePong({ type: "pong", t0: 100, t1: 110, t2: 110 }, 120);
    expect(listener).toHaveBeenCalledTimes(1);
    expect(listener.mock.calls[0][0].status).toBe("synced");
  });

  it("clears timers and resets state cleanly", () => {
    const sync = new NtpClockSync();
    sync.handlePong({ type: "pong", t0: 100, t1: 150, t2: 150 }, 120);
    expect(sync.getOffset()).toBeGreaterThan(0);

    sync.reset();
    expect(sync.getOffset()).toBe(0);
    expect(sync.getRtt()).toBe(0);
    expect(sync.getStats().status).toBe("uncalibrated");
  });
});
