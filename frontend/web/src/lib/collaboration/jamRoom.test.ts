import { describe, it, expect, vi, beforeEach } from "vitest";
import { JamRoomClient, JamRoomState, LoopRegion } from "./jamRoom";

describe("JamRoomClient State & Protocol Orchestration", () => {
  let client: JamRoomClient;

  beforeEach(() => {
    client = new JamRoomClient({
      roomId: "jam_test123",
      clientId: "peer_local",
      userName: "Alex",
      role: "Bass",
      color: "#6ee7b7",
    });
  });

  it("initializes with initial configuration and default state", () => {
    const state = client.getState();
    expect(state.roomId).toBe("jam_test123");
    expect(state.clientId).toBe("peer_local");
    expect(state.isHost).toBe(false);
    expect(state.config.isPlaying).toBe(false);
    expect(state.loopRegions).toEqual([]);
    expect(state.chordOverrides).toEqual({});
  });

  it("processes 'init' messages and updates state", () => {
    const onStateChange = vi.fn();
    const onPeersChange = vi.fn();
    client.setCallbacks({ onStateChange, onPeersChange });

    const mockInitialState = {
      room_id: "jam_test123",
      client_id: "peer_local",
      is_host: true,
      state: {
        config: {
          songId: "song_abc",
          tempo: 128,
          masterPlaybackRate: 1.0,
          isPlaying: true,
          masterPlayhead: 15.5,
          hostId: "peer_local",
          lastPlayheadUpdate: Date.now(),
        },
        loop_regions: [{ id: "l1", start: 8, end: 16, label: "Chorus" }],
        chord_overrides: { "8.0": "Cmaj7" },
        peers: [
          {
            client_id: "peer_local",
            user_name: "Alex",
            role: "Bass",
            color: "#6ee7b7",
            is_host: true,
            is_muted: false,
            is_solo: false,
            last_seen: Date.now(),
          },
        ],
      },
    };

    (client as any).handleMessage({ type: "init", ...mockInitialState });

    const state = client.getState();
    expect(state.isHost).toBe(true);
    expect(state.config.songId).toBe("song_abc");
    expect(state.config.tempo).toBe(128);
    expect(state.loopRegions.length).toBe(1);
    expect(state.loopRegions[0].label).toBe("Chorus");
    expect(state.chordOverrides["8.0"]).toBe("Cmaj7");
    expect(onStateChange).toHaveBeenCalled();
    expect(onPeersChange).toHaveBeenCalled();
  });

  it("handles incoming 20Hz playhead datagrams", () => {
    const onPlayhead = vi.fn();
    client.setCallbacks({ onPlayheadUpdate: onPlayhead });

    (client as any).handleMessage({
      type: "playhead",
      t: 42.5,
      rate: 1.0,
      isPlaying: true,
      sender: "peer_remote",
      server_time: 1700000000000,
    });

    const state = client.getState();
    expect(state.config.masterPlayhead).toBe(42.5);
    expect(state.config.isPlaying).toBe(true);
    expect(onPlayhead).toHaveBeenCalledWith(42.5, 1.0, true, "peer_remote");
  });

  it("handles synchronized loop region updates", () => {
    const onLoops = vi.fn();
    client.setCallbacks({ onLoopRegionsChange: onLoops });

    const newRegions: LoopRegion[] = [
      { id: "r1", start: 0, end: 8, label: "Intro", color: "#ffd9ab" },
      { id: "r2", start: 8, end: 24, label: "Verse A", color: "#d0bcff" },
    ];

    (client as any).handleMessage({
      type: "loop_regions",
      regions: newRegions,
    });

    expect(client.getState().loopRegions).toEqual(newRegions);
    expect(onLoops).toHaveBeenCalledWith(newRegions);
  });

  it("handles chord substitution overrides", () => {
    const onChords = vi.fn();
    client.setCallbacks({ onChordOverridesChange: onChords });

    (client as any).handleMessage({
      type: "chord_overrides",
      overrides: { "16.0": "Db7" },
    });

    expect(client.getState().chordOverrides["16.0"]).toBe("Db7");
    expect(onChords).toHaveBeenCalledWith({ "16.0": "Db7" });
  });

  it("handles awareness and updates peer lists", () => {
    const onPeers = vi.fn();
    client.setCallbacks({ onPeersChange: onPeers });

    const peers = [
      {
        client_id: "peer_local",
        user_name: "Alex",
        role: "Bass",
        color: "#6ee7b7",
        is_host: false,
        is_muted: false,
        is_solo: false,
        last_seen: Date.now(),
      },
      {
        client_id: "peer_host",
        user_name: "Miles",
        role: "Trumpet",
        color: "#ffd9ab",
        is_host: true,
        is_muted: false,
        is_solo: false,
        last_seen: Date.now(),
      },
    ];

    (client as any).handleMessage({
      type: "awareness",
      peers,
    });

    expect(client.getState().peers.length).toBe(2);
    expect(onPeers).toHaveBeenCalledWith(peers);
  });

  it("handles chat messages and cues", () => {
    const onChat = vi.fn();
    client.setCallbacks({ onChatMessage: onChat });

    (client as any).handleMessage({
      type: "chat",
      sender: "peer_host",
      user: "Miles",
      text: "Solo starting at bar 16",
      timestamp: 123456789,
    });

    expect(onChat).toHaveBeenCalledWith({
      sender: "peer_host",
      user: "Miles",
      text: "Solo starting at bar 16",
      timestamp: 123456789,
    });
  });

  it("computes AudioWorklet slew rate and phase adjustments", () => {
    // Simulate master playing at t = 10s updated just now
    const now = Date.now();
    (client as any).state.config = {
      songId: "test",
      tempo: 120,
      masterPlaybackRate: 1.0,
      isPlaying: true,
      masterPlayhead: 10.0,
      hostId: "peer_host",
      lastPlayheadUpdate: now,
    };

    // If local is at 10.002s (drift = -2ms, within 5ms deadband)
    const deadband = client.computeSlewRate(10.002);
    expect(deadband.slewRate).toBe(1.0);
    expect(deadband.mustSeek).toBe(false);

    // If local is at 9.980s (drift = +20ms, local behind)
    const slewing = client.computeSlewRate(9.98);
    expect(slewing.slewRate).toBeGreaterThan(1.0);
    expect(slewing.slewRate).toBeLessThanOrEqual(1.005);
    expect(slewing.mustSeek).toBe(false);

    // If local is far behind at 5.0s (drift = 5.0s > 1.5s)
    const hardSeek = client.computeSlewRate(5.0);
    expect(hardSeek.mustSeek).toBe(true);
    expect(hardSeek.slewRate).toBe(1.0);
  });

  it("disconnects cleanly without throwing", () => {
    expect(() => client.disconnect()).not.toThrow();
  });
});
