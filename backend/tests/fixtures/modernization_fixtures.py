"""backend/tests/fixtures/modernization_fixtures.py
Self-contained in-process mocks for Redis Pub/Sub, SQLite WAL + JSON1, and Synthetic Audio.

Designed for opaque-box, hermetic, zero-external-daemon execution.
"""
from __future__ import annotations

import asyncio
import math
import struct
import wave
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# 1. In-Process Fake Redis with Pub/Sub Support
# ---------------------------------------------------------------------------

class FakeAsyncPubSub:
    """In-process async PubSub channel subscriber backed by asyncio.Queue."""

    def __init__(self, broker: FakeAsyncRedisWithPubSub) -> None:
        self.broker = broker
        self.subscribed_channels: set[str] = set()
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.closed: bool = False

    async def subscribe(self, *channels: str) -> None:
        for ch in channels:
            self.subscribed_channels.add(ch)
            self.broker._add_subscriber(ch, self.queue)

    async def unsubscribe(self, *channels: str) -> None:
        targets = channels if channels else list(self.subscribed_channels)
        for ch in targets:
            self.subscribed_channels.discard(ch)
            self.broker._remove_subscriber(ch, self.queue)

    async def get_message(
        self, ignore_subscribe_messages: bool = True, timeout: float = 0.0
    ) -> dict[str, Any] | None:
        try:
            if timeout <= 0:
                return self.queue.get_nowait()
            return await asyncio.wait_for(self.queue.get(), timeout=timeout)
        except (TimeoutError, asyncio.QueueEmpty):
            return None

    async def listen(self) -> AsyncGenerator[dict[str, Any], None]:
        while not self.closed:
            try:
                msg = await self.queue.get()
                yield msg
            except asyncio.CancelledError:
                break

    async def close(self) -> None:
        self.closed = True
        await self.unsubscribe()


class FakeAsyncRedisWithPubSub:
    """In-memory async stand-in for redis.asyncio.Redis supporting Pub/Sub.

    Requires zero external wheels or daemons. Fully supports:
    - get / set / setex / delete / ping
    - publish(channel, message)
    - pubsub() -> FakeAsyncPubSub
    - fail flag for network outage simulation
    """

    def __init__(self) -> None:
        self.store: dict[str, bytes] = {}
        self.subscribers: dict[str, set[asyncio.Queue]] = {}
        self.fail: bool = False

    def _maybe_fail(self) -> None:
        if self.fail:
            raise ConnectionError("Simulated Redis connection outage")

    def _add_subscriber(self, channel: str, queue: asyncio.Queue) -> None:
        self.subscribers.setdefault(channel, set()).add(queue)

    def _remove_subscriber(self, channel: str, queue: asyncio.Queue) -> None:
        if channel in self.subscribers:
            self.subscribers[channel].discard(queue)
            if not self.subscribers[channel]:
                del self.subscribers[channel]

    async def get(self, key: str) -> bytes | None:
        self._maybe_fail()
        return self.store.get(key)

    async def set(self, key: str, value: str | bytes, *args, **kwargs) -> bool:
        self._maybe_fail()
        self.store[key] = value.encode("utf-8") if isinstance(value, str) else value
        return True

    async def setex(self, key: str, ttl: int, value: str | bytes) -> bool:
        return await self.set(key, value)

    async def delete(self, *keys: str) -> int:
        self._maybe_fail()
        count = 0
        for k in keys:
            if self.store.pop(k, None) is not None:
                count += 1
        return count

    async def publish(self, channel: str, message: str | bytes) -> int:
        self._maybe_fail()
        payload = message.encode("utf-8") if isinstance(message, str) else message
        queues = self.subscribers.get(channel, set()).copy()
        for q in queues:
            await q.put({"type": "message", "channel": channel, "data": payload})
        return len(queues)

    def pubsub(self) -> FakeAsyncPubSub:
        return FakeAsyncPubSub(self)

    async def ping(self) -> bool:
        self._maybe_fail()
        return True


# ---------------------------------------------------------------------------
# 2. In-Memory SQLite WAL Mode Test Database with JSON1 Structures
# ---------------------------------------------------------------------------

def init_sqlite_wal_schema(conn) -> None:
    """Initialize SQLite tables with WAL mode pragmas and JSON1 structures."""
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA foreign_keys = ON;")

    conn.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        username TEXT UNIQUE NOT NULL,
        instrument TEXT DEFAULT 'guitar',
        difficulty TEXT DEFAULT 'beginner',
        password_hash TEXT,
        created_at TEXT NOT NULL
    );
    """)

    conn.execute("""
    CREATE TABLE IF NOT EXISTS song_analyses (
        id TEXT PRIMARY KEY,
        file_hash TEXT,
        user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
        title TEXT,
        artist TEXT,
        duration REAL NOT NULL,
        key TEXT NOT NULL,
        tempo REAL NOT NULL,
        time_signature TEXT DEFAULT '4/4',
        chords_json TEXT NOT NULL,
        beats_json TEXT NOT NULL,
        sections_json TEXT NOT NULL,
        roman_json TEXT,
        theory_json TEXT,
        instrument_guides_json TEXT,
        stems_json TEXT,
        status TEXT DEFAULT 'ok',
        created_at TEXT NOT NULL
    );
    """)

    conn.execute("""
    CREATE TABLE IF NOT EXISTS chat_sessions (
        id TEXT PRIMARY KEY,
        user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
        title TEXT,
        messages_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """)

    conn.execute("""
    CREATE TABLE IF NOT EXISTS collections (
        id TEXT PRIMARY KEY,
        user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        description TEXT,
        song_ids_json TEXT DEFAULT '[]',
        created_at TEXT NOT NULL
    );
    """)

    conn.execute("""
    CREATE TABLE IF NOT EXISTS job_state (
        job_id TEXT PRIMARY KEY,
        status TEXT NOT NULL,
        progress INTEGER DEFAULT 0,
        message TEXT,
        result_json TEXT,
        heartbeat_ts REAL NOT NULL,
        updated_at TEXT NOT NULL
    );
    """)

    # Indexes
    conn.execute("CREATE INDEX IF NOT EXISTS idx_analyses_user ON song_analyses(user_id);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_user ON chat_sessions(user_id);")
    conn.commit()


# ---------------------------------------------------------------------------
# 3. Parametric Synthetic Waveform Generators
# ---------------------------------------------------------------------------

def render_stereo_wav(path: Path, duration_s: float = 3.0, sr: int = 44100) -> Path:
    """Render a 44.1 kHz 16-bit stereo WAV with distinct left/right harmonic chords."""
    path.parent.mkdir(parents=True, exist_ok=True)
    n_samples = int(duration_s * sr)
    buf = bytearray()
    amp = 0.2
    for i in range(n_samples):
        t = i / sr
        left_val = math.sin(2 * math.pi * 440.0 * t)   # A4 (440 Hz)
        right_val = math.sin(2 * math.pi * 554.37 * t) # C#5 (554.37 Hz)
        left_samp = max(-32768, min(32767, int(amp * left_val * 32767)))
        right_samp = max(-32768, min(32767, int(amp * right_val * 32767)))
        buf += struct.pack("<hh", left_samp, right_samp)

    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(bytes(buf))
    return path


def render_silence_wav(path: Path, duration_s: float = 2.0, sr: int = 22050) -> Path:
    """Render pure digital silence (zero amplitude) mono 16-bit PCM WAV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    n_samples = int(duration_s * sr)
    buf = b"\x00\x00" * n_samples
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(buf)
    return path


def render_mono_tone_wav(
    path: Path, freq: float = 440.0, duration_s: float = 2.0, sr: int = 22050, amp: float = 0.3
) -> Path:
    """Render a single pure sinusoidal frequency in mono 16-bit WAV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    n_samples = int(duration_s * sr)
    buf = bytearray()
    for i in range(n_samples):
        t = i / sr
        val = math.sin(2 * math.pi * freq * t)
        samp = max(-32768, min(32767, int(amp * val * 32767)))
        buf += struct.pack("<h", samp)

    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(bytes(buf))
    return path


def render_clipped_wav(path: Path, duration_s: float = 1.0, sr: int = 44100) -> Path:
    """Render square/clipped audio with maximum dynamic range (+6 dBFS saturation)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    n_samples = int(duration_s * sr)
    buf = bytearray()
    for i in range(n_samples):
        # High-frequency alternating max/min
        samp = 32767 if (i // 100) % 2 == 0 else -32768
        buf += struct.pack("<h", samp)

    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(bytes(buf))
    return path
