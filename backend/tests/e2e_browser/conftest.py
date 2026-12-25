"""Opaque-box Playwright & API fixtures for Synesthesia E2E tests."""

from __future__ import annotations

import datetime as _dt
import io
import json
import os
import sys
import time
import wave
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

_E2E_DIR = Path(__file__).resolve().parent
if str(_E2E_DIR) not in sys.path:
    sys.path.insert(0, str(_E2E_DIR))

from helpers.api_client import E2EApiClient  # noqa: E402
from helpers.audio_factory import (  # noqa: E402
    write_chord_progression_wav,
    write_click_track_wav,
    write_clipped_wav,
    write_silence_wav,
)
from helpers.sse_scripts import build_aura_chat_sse  # noqa: E402

try:
    from playwright.sync_api import Browser, BrowserContext, Page, Route, sync_playwright
except ImportError:
    sync_playwright = None  # type: ignore[assignment]
    Browser = Any  # type: ignore[misc,assignment]
    BrowserContext = Any  # type: ignore[misc,assignment]
    Page = Any  # type: ignore[misc,assignment]
    Route = Any  # type: ignore[misc,assignment]

_ARTIFACT_DIR = _E2E_DIR / "artifacts"
_SCREENSHOT_DIR = _ARTIFACT_DIR / "screenshots"
_VIDEO_DIR = _ARTIFACT_DIR / "video"
_REPORT_PATH = _ARTIFACT_DIR / "run_report.md"
_FIXTURE_AUDIO_DIR = _ARTIFACT_DIR / "tmp_audio"

_DEFAULT_FRONTEND_URL = os.environ.get("E2E_FRONTEND_URL", "http://127.0.0.1:3001").rstrip("/")
_DEFAULT_API_URL = os.environ.get("E2E_API_URL", "http://127.0.0.1:8001").rstrip("/")

_NOISE_CONSOLE_SUBSTRINGS = (
    "[Fast Refresh]",
    "[HMR]",
    "ServiceWorker",
    "Hydration failed because the server rendered HTML didn't match the client",
    "Failed to load resource: the server responded with a status of",
)

WEBAUDIO_DUCK_SPY_SCRIPT = """
(() => {
  window.__duckCalls = [];
  window.__cancelCalls = [];
  const isMasterParam = (param) =>
    Boolean(window.__synesthesiaMasterGain && param === window.__synesthesiaMasterGain.gain);
  const origSetTarget = AudioParam.prototype.setTargetAtTime;
  const origLinear = AudioParam.prototype.linearRampToValueAtTime;
  const origExp = AudioParam.prototype.exponentialRampToValueAtTime;
  const origCancel = AudioParam.prototype.cancelScheduledValues;
  AudioParam.prototype.setTargetAtTime = function(target, startTime, tc) {
    window.__duckCalls.push({ method: 'setTargetAtTime', target, startTime, tc, isMaster: isMasterParam(this) });
    return origSetTarget.apply(this, arguments);
  };
  AudioParam.prototype.linearRampToValueAtTime = function(value, endTime) {
    window.__duckCalls.push({ method: 'linearRampToValueAtTime', target: value, startTime: endTime, tc: 0, isMaster: isMasterParam(this) });
    return origLinear.apply(this, arguments);
  };
  AudioParam.prototype.exponentialRampToValueAtTime = function(value, endTime) {
    window.__duckCalls.push({ method: 'exponentialRampToValueAtTime', target: value, startTime: endTime, tc: 0, isMaster: isMasterParam(this) });
    return origExp.apply(this, arguments);
  };
  AudioParam.prototype.cancelScheduledValues = function(startTime) {
    window.__cancelCalls.push({ startTime, isMaster: isMasterParam(this) });
    return origCancel.apply(this, arguments);
  };
  const OrigCtx = window.BaseAudioContext || window.AudioContext;
  if (OrigCtx && OrigCtx.prototype && OrigCtx.prototype.createGain) {
    const origCreateGain = OrigCtx.prototype.createGain;
    const desc = Object.getOwnPropertyDescriptor(AudioParam.prototype, 'value');
    OrigCtx.prototype.createGain = function() {
      const node = origCreateGain.apply(this, arguments);
      if (desc && desc.get && desc.set && node && node.gain) {
        const param = node.gain;
        Object.defineProperty(param, 'value', {
          configurable: true,
          get: () => desc.get.call(param),
          set: (v) => {
            window.__duckCalls.push({ method: 'gain.value', target: v, startTime: 0, tc: 0, isMaster: isMasterParam(param) });
            return desc.set.call(param, v);
          },
        });
      }
      return node;
    };
  }
})();
"""

_SALTED_SONGS: dict[str, list[str]] = {
    "song1_c_major.wav": ["C", "F", "G", "C"],
    "song2_g_major.wav": ["G", "C", "D", "G"],
    "song3_a_minor.wav": ["Am", "F", "G", "Am"],
    "song4_d_major.wav": ["D", "G", "Em", "D"],
    "song5_e_minor.wav": ["Em", "Am", "D", "G"],
}


def _find_cached_chromium(headless: bool) -> str | None:
    """Resolve an explicit or cached ms-playwright Chromium executable."""
    explicit = os.environ.get("E2E_CHROMIUM_EXECUTABLE")
    if explicit and Path(explicit).exists():
        return explicit

    bases: list[Path] = []
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        bases.append(Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"]))
    if os.environ.get("LOCALAPPDATA"):
        bases.append(Path(os.environ["LOCALAPPDATA"]) / "ms-playwright")
    bases.append(Path.home() / ".cache" / "ms-playwright")

    if sys.platform.startswith("win"):
        patterns = (
            ["chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe"]
            if headless
            else ["chromium-*/chrome-win64/chrome.exe"]
        )
        patterns.append("chromium-*/chrome-win64/chrome.exe")
    else:
        patterns = (
            ["chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell"]
            if headless
            else ["chromium-*/chrome-linux/chrome"]
        )
        patterns.append("chromium-*/chrome-linux/chrome")

    for base in bases:
        if not base.exists():
            continue
        for pat in patterns:
            matches = sorted(base.glob(pat), reverse=True)
            for candidate in matches:
                if candidate.exists():
                    return str(candidate)
    return None


def _launch_chromium(pw: Any, headless: bool) -> Browser:
    """Launch headless/headed Chromium, falling back to cached ms-playwright builds."""
    try:
        return pw.chromium.launch(headless=headless)
    except Exception as exc:
        if "Executable doesn't exist" not in str(exc):
            raise
        cached = _find_cached_chromium(headless=headless)
        if not cached:
            raise
        return pw.chromium.launch(headless=headless, executable_path=cached)


def _build_wav_bytes_in_memory(
    chords: list[str] | None = None,
    chord_dur_s: float = 2.0,
    sample_rate: int = 22050,
) -> bytes:
    """Create a real playable WAV payload in memory for mocked browser audio routes."""
    tmp_buf = io.BytesIO()
    chords = chords or ["G", "Am7", "G/B", "C", "D7", "G"]
    n_per = int(chord_dur_s * sample_rate)
    import math
    import struct

    frames = bytearray()
    root_freqs = [196.0, 220.0, 246.94, 261.63, 293.66, 196.0]
    for idx in range(len(chords)):
        f0 = root_freqs[idx % len(root_freqs)]
        for i in range(n_per):
            t = i / sample_rate
            s = 0.25 * (
                math.sin(2.0 * math.pi * f0 * t)
                + 0.5 * math.sin(2.0 * math.pi * f0 * 1.5 * t)
            )
            s16 = max(-32768, min(32767, int(s * 32767)))
            frames += struct.pack("<h", s16)

    with wave.open(tmp_buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return tmp_buf.getvalue()


_MINIMAL_MIDI_BYTES = bytes.fromhex(
    "4d546864000000060000000101e0"
    "4d54726b0000001300903c408170803c0000ff2f00"
)


def _cors_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
        "Access-Control-Allow-Headers": "Authorization, Content-Type, Accept, Range",
        "Access-Control-Expose-Headers": "Content-Range, Accept-Ranges, Content-Length",
    }
    if extra:
        headers.update(extra)
    return headers


def _default_mock_analysis(
    job_id: str = "sample-blackbird",
    chords: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    default_chords = chords or [
        {"chord": "G", "start": 0.0, "end": 4.0, "confidence": 0.95, "color": "#FF7F00"},
        {"chord": "Am7", "start": 4.0, "end": 8.0, "confidence": 0.94, "color": "#00FF00"},
        {"chord": "G/B", "start": 8.0, "end": 12.0, "confidence": 0.92, "color": "#FF7F00"},
        {"chord": "C", "start": 12.0, "end": 16.0, "confidence": 0.96, "color": "#FF0000"},
        {"chord": "D7", "start": 16.0, "end": 20.0, "confidence": 0.93, "color": "#FFFF00"},
        {"chord": "G", "start": 20.0, "end": 24.0, "confidence": 0.97, "color": "#FF7F00"},
    ]
    return {
        "_id": job_id,
        "job_id": job_id,
        "title": "Blackbird",
        "artist": "The Beatles",
        "duration": 24.0,
        "key": "G major",
        "key_confidence": 0.91,
        "tempo": 96.0,
        "tempo_confidence": 0.94,
        "time_signature": "3/4",
        "time_signature_confidence": 0.89,
        "chords": default_chords,
        "beats": [
            {"time": i * 0.625, "beat_number": (i % 3) + 1, "is_downbeat": (i % 3) == 0}
            for i in range(36)
        ],
        "sections": [
            {"name": "Intro", "start": 0.0, "end": 8.0, "confidence": 0.92},
            {"name": "Verse", "start": 8.0, "end": 16.0, "confidence": 0.88},
            {"name": "Chorus", "start": 16.0, "end": 24.0, "confidence": 0.84},
        ],
        "roman": {
            "key": "G major",
            "progression": ["I", "ii7", "I/3", "IV", "V7", "I"],
            "function": ["tonic", "supertonic", "tonic", "subdominant", "dominant", "tonic"],
            "entries": [
                {"chord": "G", "numeral": "I", "function": "tonic", "start": 0.0},
                {"chord": "Am7", "numeral": "ii7", "function": "supertonic", "start": 4.0},
                {"chord": "G/B", "numeral": "I/3", "function": "tonic", "start": 8.0},
                {"chord": "C", "numeral": "IV", "function": "subdominant", "start": 12.0},
                {"chord": "D7", "numeral": "V7", "function": "dominant", "start": 16.0, "cadence": "PAC"},
                {"chord": "G", "numeral": "I", "function": "tonic", "start": 20.0},
            ],
            "cadences": [{"index": 4, "type": "PAC"}],
            "modulations": [],
        },
        "theory": {
            "pattern_name": "Descending Bass Line",
            "notable_techniques": ["Voice Leading", "Slash Bass"],
            "function_explanation": "Blackbird walks smoothly from I through ii7 and I/3 to IV and V7.",
            "similar_song": "Mother Nature's Son — The Beatles",
        },
        "vibe_palette": ["#FF7F00", "#00FF00", "#FF0000", "#FFFF00"],
        "theory_explanation": "Blackbird sits firmly in G major with a classic descending bass walk.",
        "similar_songs": [
            {
                "title": "Dust in the Wind",
                "artist": "Kansas",
                "similarity": 0.82,
                "url": "https://musicbrainz.org",
            }
        ],
        "stems": {},
    }


def _default_instrument_guide(instrument: str) -> dict[str, Any]:
    if instrument == "piano":
        return {
            "instrument": "piano",
            "difficulty": "intermediate",
            "chord_diagrams": [
                {"chord": "G", "right_hand": ["G4", "B4", "D5"], "left_hand": ["G2", "D3"]},
                {"chord": "Am7", "right_hand": ["G4", "C5", "E5"], "left_hand": ["A2", "E3"]},
                {"chord": "G/B", "right_hand": ["G4", "B4", "D5"], "left_hand": ["B2"]},
                {"chord": "C", "right_hand": ["C4", "E4", "G4"], "left_hand": ["C3"]},
                {"chord": "D7", "right_hand": ["C4", "F#4", "A4"], "left_hand": ["D3"]},
                {"chord": "Am", "right_hand": ["C4", "E4", "A4"], "left_hand": ["A2"]},
                {"chord": "F#", "right_hand": ["F#4", "A#4", "C#5"], "left_hand": ["F#2"]},
                {"chord": "B", "right_hand": ["F#4", "B4", "D#5"], "left_hand": ["B2"]},
                {"chord": "C#m", "right_hand": ["G#4", "C#5", "E5"], "left_hand": ["C#3"]},
                {"chord": "G#m", "right_hand": ["G#4", "B4", "D#5"], "left_hand": ["G#2"]},
                {"chord": "D", "right_hand": ["F#4", "A4", "D5"], "left_hand": ["D3"]},
                {"chord": "F", "right_hand": ["F4", "A4", "C5"], "left_hand": ["F2"]},
                {"chord": "Em", "right_hand": ["G4", "B4", "E5"], "left_hand": ["E2"]},
            ],
        }
    return {
        "instrument": instrument,
        "difficulty": "intermediate",
        "strum_pattern": "D . D U . U D U",
        "chord_diagrams": [
            {"chord": "G", "frets": [3, 2, 0, 0, 0, 3], "fingers": [2, 1, 0, 0, 0, 3]},
            {"chord": "Am7", "frets": [-1, 0, 2, 0, 1, 0], "fingers": [0, 0, 2, 0, 1, 0]},
            {"chord": "G/B", "frets": [-1, 2, 0, 0, 0, 3], "fingers": [0, 1, 0, 0, 0, 3]},
            {"chord": "C", "frets": [-1, 3, 2, 0, 1, 0], "fingers": [0, 3, 2, 0, 1, 0]},
            {"chord": "D7", "frets": [-1, -1, 0, 2, 1, 2], "fingers": [0, 0, 0, 2, 1, 3]},
            {"chord": "Am", "frets": [-1, 0, 2, 2, 1, 0], "fingers": [0, 0, 2, 3, 1, 0]},
        ],
    }


def seed_mock_player(
    page: Page,
    analysis_override: dict[str, Any] | None = None,
    chords: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Intercept backend API + media routes via `page.route()` for deterministic UI testing."""
    base_analysis = _default_mock_analysis(chords=chords)
    if analysis_override:
        for k, v in analysis_override.items():
            base_analysis[k] = v
    job_id = str(base_analysis.get("job_id") or base_analysis.get("_id") or "sample-blackbird")
    wav_bytes = _build_wav_bytes_in_memory(
        [c["chord"] for c in base_analysis.get("chords", [])] or None,
        chord_dur_s=2.0,
    )

    def _fulfill_options_or(route: Route, fn: Callable[[], None]) -> None:
        if route.request.method == "OPTIONS":
            route.fulfill(status=204, headers=_cors_headers())
            return
        fn()

    def _handle_analyze(route: Route) -> None:
        def _do() -> None:
            parsed = urlparse(route.request.url)
            qs = parse_qs(parsed.query)
            inst = (qs.get("instrument") or ["guitar"])[0]
            req_job = parsed.path.rstrip("/").split("/")[-1]
            payload_analysis = dict(base_analysis)
            payload_analysis["_id"] = req_job
            payload_analysis["job_id"] = req_job
            body = {
                "job_id": req_job,
                "status": "done",
                "analysis": payload_analysis,
                "instrument_guide": _default_instrument_guide(inst),
                "audio_url": f"/api/v1/audio/{req_job}",
            }
            route.fulfill(
                status=200,
                headers=_cors_headers({"Content-Type": "application/json"}),
                body=json.dumps(body),
            )

        _fulfill_options_or(route, _do)

    def _handle_share(route: Route) -> None:
        def _do() -> None:
            req_job = urlparse(route.request.url).path.rstrip("/").split("/")[-1]
            payload_analysis = dict(base_analysis)
            payload_analysis["_id"] = req_job
            payload_analysis["job_id"] = req_job
            body = {
                "job_id": req_job,
                "status": "done",
                "analysis": payload_analysis,
                "instrument_guide": None,
                "audio_url": f"/api/v1/audio/{req_job}",
            }
            route.fulfill(
                status=200,
                headers=_cors_headers({"Content-Type": "application/json"}),
                body=json.dumps(body),
            )

        _fulfill_options_or(route, _do)

    def _handle_audio(route: Route) -> None:
        def _do() -> None:
            range_hdr = route.request.headers.get("range")
            total = len(wav_bytes)
            if range_hdr and range_hdr.startswith("bytes="):
                start_s, _, end_s = range_hdr[6:].partition("-")
                start = int(start_s) if start_s else 0
                end = int(end_s) if end_s else total - 1
                end = min(end, total - 1)
                chunk = wav_bytes[start : end + 1]
                route.fulfill(
                    status=206,
                    headers=_cors_headers(
                        {
                            "Content-Type": "audio/wav",
                            "Accept-Ranges": "bytes",
                            "Content-Range": f"bytes {start}-{end}/{total}",
                            "Content-Length": str(len(chunk)),
                        }
                    ),
                    body=chunk,
                )
                return
            route.fulfill(
                status=200,
                headers=_cors_headers(
                    {
                        "Content-Type": "audio/wav",
                        "Accept-Ranges": "bytes",
                        "Content-Length": str(total),
                    }
                ),
                body=wav_bytes,
            )

        _fulfill_options_or(route, _do)

    def _handle_midi(route: Route) -> None:
        _fulfill_options_or(
            route,
            lambda: route.fulfill(
                status=200,
                headers=_cors_headers(
                    {
                        "Content-Type": "audio/midi",
                        "Content-Disposition": f'attachment; filename="{job_id}_full.mid"',
                    }
                ),
                body=_MINIMAL_MIDI_BYTES,
            ),
        )

    def _handle_lyrics(route: Route) -> None:
        _fulfill_options_or(
            route,
            lambda: route.fulfill(
                status=200,
                headers=_cors_headers({"Content-Type": "application/json"}),
                body=json.dumps(
                    {
                        "synced_lyrics": (
                            "[00:00.00]Blackbird singing in the dead of night\n"
                            "[00:08.00]Take these broken wings and learn to fly\n"
                            "[00:16.00]All your life you were only waiting for this moment to arise\n"
                        ),
                        "plain_lyrics": "Blackbird singing in the dead of night\nTake these broken wings and learn to fly",
                        "source": "lrclib",
                        "cached": True,
                    }
                ),
            ),
        )

    def _handle_reharm(route: Route) -> None:
        _fulfill_options_or(
            route,
            lambda: route.fulfill(
                status=200,
                headers=_cors_headers({"Content-Type": "application/json"}),
                body=json.dumps(
                    {
                        "suggestions": [
                            {
                                "type": "tritone_sub",
                                "label": "Tritone substitution",
                                "chord": "Ab7",
                                "explanation": "V7 to bII7 shares the same tritone guide tones.",
                            },
                            {
                                "type": "modal_interchange",
                                "label": "Modal interchange",
                                "chord": "Dm",
                                "explanation": "Borrows from the parallel minor mode.",
                            },
                            {
                                "type": "relative_sub",
                                "label": "Relative substitution",
                                "chord": "Bm7",
                                "explanation": "Shares two common tones in G major.",
                            },
                        ]
                    }
                ),
            ),
        )

    def _handle_chat_stream(route: Route) -> None:
        _fulfill_options_or(
            route,
            lambda: route.fulfill(
                status=200,
                headers=_cors_headers({"Content-Type": "text/event-stream"}),
                body=build_aura_chat_sse(
                    title=str(base_analysis.get("title", "Blackbird")),
                    key=str(base_analysis.get("key", "G major")),
                    tempo=float(base_analysis.get("tempo", 96.0)),
                    status="ok",
                    text="The G chord anchors the verse with smooth voice leading. [analysis]",
                    tool_events=[
                        {"phase": "start", "name": "get_chord_voicing"},
                        {"phase": "end", "name": "get_chord_voicing"},
                    ],
                ),
            ),
        )

    def _handle_library(route: Route) -> None:
        _fulfill_options_or(
            route,
            lambda: route.fulfill(
                status=200,
                headers=_cors_headers({"Content-Type": "application/json"}),
                body=json.dumps(
                    {
                        "items": [
                            {
                                "job_id": job_id,
                                "title": base_analysis.get("title", "Blackbird"),
                                "artist": base_analysis.get("artist", "The Beatles"),
                                "key": base_analysis.get("key", "G major"),
                                "tempo": base_analysis.get("tempo", 96.0),
                                "duration": base_analysis.get("duration", 24.0),
                                "created_at": _dt.datetime.now(_dt.UTC).isoformat(),
                                "vibe_palette": base_analysis.get("vibe_palette", []),
                            }
                        ],
                        "total": 1,
                        "limit": 24,
                        "offset": 0,
                    }
                ),
            ),
        )

    def _handle_health_ready(route: Route) -> None:
        _fulfill_options_or(
            route,
            lambda: route.fulfill(
                status=200,
                headers=_cors_headers({"Content-Type": "application/json"}),
                body=json.dumps({"status": "ok", "checks": {"sqlite": {"ok": True, "latency_ms": 1.1}}}),
            ),
        )

    page.route("**/api/v1/analyze/*", _handle_analyze)
    page.route("**/api/v1/share/*", _handle_share)
    page.route("**/api/v1/audio/**", _handle_audio)
    page.route("**/api/v1/stems/**", _handle_audio)
    page.route("**/api/v1/midi/**", _handle_midi)
    page.route("**/api/v1/lyrics*", _handle_lyrics)
    page.route("**/api/v1/theory/reharmonize", _handle_reharm)
    page.route("**/api/v1/chat/stream", _handle_chat_stream)
    page.route("**/api/v1/library*", _handle_library)
    page.route("**/health/ready", _handle_health_ready)

    return base_analysis


# ----------------------------------------------------------------------------
# Session fixtures: synthetic WAVs + run_report + URL/backend checks
# ----------------------------------------------------------------------------


@pytest.fixture(scope="session", autouse=True)
def _regen_session_wavs() -> Iterator[None]:
    """Generate 5 session-salted WAVs + deterministic test WAVs once per session."""
    _FIXTURE_AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    salt_int = int.from_bytes(os.urandom(8), "big")
    base_detune = (salt_int % 1000) / 100.0 + 0.11

    for idx, (filename, progression) in enumerate(_SALTED_SONGS.items(), start=1):
        write_chord_progression_wav(
            _FIXTURE_AUDIO_DIR / filename,
            progression,
            chord_dur_s=1.5,
            sample_rate=22050,
            detune_hz=base_detune + 0.13 * idx,
            channels=2,
        )

    # Deterministic fixtures referenced in TEST_INFRA.md
    write_chord_progression_wav(
        _FIXTURE_AUDIO_DIR / "c_major_4_4.wav",
        ["C", "F", "G", "C"],
        chord_dur_s=2.0,
        sample_rate=22050,
        detune_hz=0.0,
        channels=2,
    )
    write_click_track_wav(
        _FIXTURE_AUDIO_DIR / "g_major_3_4.wav",
        bpm=96.0,
        beats_per_bar=3,
        bars=6,
        sample_rate=22050,
    )
    write_silence_wav(_FIXTURE_AUDIO_DIR / "silence.wav", duration_s=2.0, sample_rate=22050)
    write_clipped_wav(_FIXTURE_AUDIO_DIR / "clipped.wav", duration_s=2.0, sample_rate=22050)
    yield


@pytest.fixture(scope="session")
def frontend_url() -> str:
    return os.environ.get("E2E_FRONTEND_URL", _DEFAULT_FRONTEND_URL).rstrip("/")


@pytest.fixture(scope="session")
def api_url() -> str:
    return os.environ.get("E2E_API_URL", _DEFAULT_API_URL).rstrip("/")


@pytest.fixture(scope="session")
def backend_available(api_url: str) -> bool:
    try:
        resp = httpx.get(f"{api_url}/health", timeout=2.0, trust_env=False)
        return resp.status_code == 200
    except Exception:
        return False


@pytest.fixture
def require_backend(backend_available: bool, api_url: str) -> None:
    if not backend_available:
        pytest.skip(f"Backend not reachable at {api_url}/health (UI-smoke mode)")


@pytest.fixture(scope="session")
def fixture_audio_dir() -> Path:
    return _FIXTURE_AUDIO_DIR


@pytest.fixture(scope="session")
def screenshot_dir() -> Path:
    _SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    return _SCREENSHOT_DIR


@pytest.fixture(scope="session")
def shared_auth_users(backend_available: bool, api_url: str) -> dict[str, dict[str, str]]:
    """Create primary ('a') and secondary ('b') test users once per session."""
    if not backend_available:
        pytest.skip(f"Backend not reachable at {api_url}/health (UI-smoke mode)")
    users: dict[str, dict[str, str]] = {}
    with httpx.Client(base_url=api_url, timeout=15.0, trust_env=False) as client:
        for key in ("a", "b"):
            username = f"e2e_shared_{key}_{os.urandom(4).hex()}"
            password = "SharedE2EPassword1!"
            resp = client.post(
                "/api/v1/auth/signup",
                json={"username": username, "password": password},
            )
            assert resp.status_code == 200, (
                f"shared_auth_users[{key}] signup failed: {resp.status_code} {resp.text}"
            )
            data = resp.json()
            users[key] = {
                "user_id": data["user_id"],
                "username": username,
                "password": password,
                "token": data["token"],
            }
    return users


@pytest.fixture(scope="session")
def sample_job_id(
    backend_available: bool,
    api_url: str,
    fixture_audio_dir: Path,
    _regen_session_wavs: None,
) -> str:
    """Resolve 'sample-blackbird' if seeded, else upload & poll c_major_4_4.wav once per session."""
    if not backend_available:
        pytest.skip(f"Backend not reachable at {api_url}/health (UI-smoke mode)")
    with httpx.Client(base_url=api_url, timeout=30.0, trust_env=False) as client:
        probe = client.get("/api/v1/share/sample-blackbird")
        if probe.status_code == 200:
            return "sample-blackbird"

        wav_path = fixture_audio_dir / "c_major_4_4.wav"
        with wav_path.open("rb") as fh:
            up = client.post(
                "/api/v1/analyze",
                files={"file": (wav_path.name, fh, "audio/wav")},
                data={"instrument": "guitar", "difficulty": "beginner"},
            )
        assert up.status_code == 200, (
            f"sample_job_id fallback upload failed: {up.status_code} {up.text}"
        )
        job_id = str(up.json()["job_id"])

        deadline = time.monotonic() + 60.0
        while time.monotonic() < deadline:
            r = client.get(f"/api/v1/analyze/{job_id}")
            if r.status_code == 200:
                payload = r.json()
                if payload.get("status") == "done":
                    return job_id
                if payload.get("status") == "error":
                    raise AssertionError(f"sample_job_id fallback analysis errored: {r.text}")
            time.sleep(0.5)
        raise AssertionError(f"sample_job_id fallback job {job_id} did not reach status=='done' within 60s")


@pytest.fixture
def api(api_url: str) -> Iterator[E2EApiClient]:
    client = E2EApiClient(base_url=api_url)
    try:
        yield client
    finally:
        client.close()


@pytest.fixture
def allow_console_errors() -> list[str]:
    return []


class _RunReport:
    def __init__(self, frontend: str, backend: str) -> None:
        self.frontend = frontend
        self.backend = backend
        self.rows: list[dict[str, Any]] = []

    def add_row(self, **kwargs: Any) -> None:
        kwargs.setdefault("ts", _dt.datetime.now(_dt.UTC).isoformat())
        self.rows.append(kwargs)

    def materialize(self) -> None:
        _ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
        lines = [
            f"# Synesthesia E2E browser run — {_dt.datetime.now(_dt.UTC).isoformat()}",
            "",
            f"Frontend: `{self.frontend}`  ·  Backend: `{self.backend}`",
            "",
            "## Per-test rows",
            "",
        ]
        by_test: dict[str, list[dict[str, Any]]] = {}
        for r in self.rows:
            by_test.setdefault(str(r.get("test", "(other)")), []).append(r)
        for test, rs in by_test.items():
            lines.append(f"### {test}")
            lines.append("")
            for r in rs:
                pretty = json.dumps({k: v for k, v in r.items() if k != "test"}, default=str)
                lines.append(f"- {pretty}")
            lines.append("")
        _REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")


@pytest.fixture(scope="session")
def run_report(frontend_url: str, api_url: str) -> Iterator[_RunReport]:
    rr = _RunReport(frontend_url, api_url)
    yield rr
    rr.materialize()


# ----------------------------------------------------------------------------
# Browser / Context / Page fixtures with fail-fast error capture
# ----------------------------------------------------------------------------


@pytest.fixture(scope="session")
def playwright_instance() -> Iterator[Any]:
    if sync_playwright is None:
        pytest.skip("playwright not installed; skipping browser E2E tests")
    with sync_playwright() as pw:
        yield pw


@pytest.fixture(scope="session")
def browser(playwright_instance: Any) -> Iterator[Browser]:
    headless = os.environ.get("E2E_HEADLESS", "1") != "0"
    b = _launch_chromium(playwright_instance, headless=headless)
    try:
        yield b
    finally:
        b.close()


def _attach_error_listeners(
    target_page: Page,
    js_errors: list[str],
    console_errors: list[str],
    allowed: list[str],
) -> None:
    target_page.on("pageerror", lambda exc: js_errors.append(f"pageerror: {exc}"))

    def _on_console(msg: Any) -> None:
        if msg.type != "error":
            return
        text = msg.text
        if any(s in text for s in _NOISE_CONSOLE_SUBSTRINGS):
            return
        if any(sub in text for sub in allowed):
            return
        console_errors.append(text)

    target_page.on("console", _on_console)


@pytest.fixture
def browser_context_factory(
    browser: Browser,
    request: pytest.FixtureRequest,
    allow_console_errors: list[str],
) -> Iterator[Callable[..., BrowserContext]]:
    created: list[BrowserContext] = []
    js_errors: list[str] = []
    console_errors: list[str] = []
    tracked_pages: list[Page] = []

    def _factory(**context_kwargs: Any) -> BrowserContext:
        kwargs: dict[str, Any] = {"viewport": {"width": 1440, "height": 900}}
        kwargs.update(context_kwargs)
        ctx = browser.new_context(**kwargs)
        created.append(ctx)

        def _on_page(pg: Page) -> None:
            tracked_pages.append(pg)
            _attach_error_listeners(pg, js_errors, console_errors, allow_console_errors)

        ctx.on("page", _on_page)
        for existing in ctx.pages:
            _on_page(existing)
        return ctx

    request.node._e2e_tracked_pages = tracked_pages  # type: ignore[attr-defined]
    yield _factory

    if js_errors or console_errors:
        _SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        for idx, pg in enumerate(tracked_pages):
            try:
                if not pg.is_closed():
                    path = _SCREENSHOT_DIR / f"{request.node.name}_ctx_error_{idx}.png"
                    pg.screenshot(path=str(path), full_page=True)
            except Exception:
                pass

    for ctx in created:
        try:
            ctx.close()
        except Exception:
            pass

    if js_errors:
        raise AssertionError(f"page raised JS errors: {js_errors}")
    if console_errors:
        raise AssertionError(f"console.error during test: {console_errors}")


def _ffmpeg_available() -> bool:
    """Return True if Playwright's expected ffmpeg revision is installed."""
    try:
        import playwright as _pw

        browsers_json = Path(_pw.__file__).parent / "driver" / "package" / "browsers.json"
        data = json.loads(browsers_json.read_text(encoding="utf-8"))
        rev = next((b["revision"] for b in data.get("browsers", []) if b.get("name") == "ffmpeg"), None)
        if not rev:
            return False
        base = (
            Path(os.environ["LOCALAPPDATA"]) / "ms-playwright"
            if os.environ.get("LOCALAPPDATA")
            else Path.home() / ".cache" / "ms-playwright"
        )
        exe = "ffmpeg-win64.exe" if sys.platform.startswith("win") else "ffmpeg-linux"
        return (base / f"ffmpeg-{rev}" / exe).exists()
    except Exception:
        return False


@pytest.fixture
def context(browser: Browser) -> Iterator[BrowserContext]:
    kwargs: dict[str, Any] = {"viewport": {"width": 1440, "height": 900}}
    if _ffmpeg_available() or os.environ.get("E2E_RECORD_VIDEO") == "1":
        _VIDEO_DIR.mkdir(parents=True, exist_ok=True)
        kwargs["record_video_dir"] = str(_VIDEO_DIR)
        kwargs["record_video_size"] = {"width": 1440, "height": 900}
    ctx = browser.new_context(**kwargs)
    try:
        yield ctx
    finally:
        ctx.close()


@pytest.fixture
def page(
    context: BrowserContext,
    request: pytest.FixtureRequest,
    allow_console_errors: list[str],
) -> Iterator[Page]:
    p = context.new_page()
    js_errors: list[str] = []
    console_errors: list[str] = []
    request.node._js_errors = js_errors  # type: ignore[attr-defined]
    request.node._console_errors = console_errors  # type: ignore[attr-defined]

    _attach_error_listeners(p, js_errors, console_errors, allow_console_errors)
    yield p

    if js_errors:
        raise AssertionError(f"page raised JS errors: {js_errors}")
    if console_errors:
        raise AssertionError(f"console.error during test: {console_errors}")


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[Any]) -> Iterator[None]:
    outcome = yield
    rep = outcome.get_result()
    if rep.when in ("call", "teardown") and rep.failed:
        _SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        pg = item.funcargs.get("page") if hasattr(item, "funcargs") else None
        if pg is None:
            pages = getattr(item, "_e2e_tracked_pages", None)
            if pages:
                pg = pages[-1]
        if pg is not None:
            try:
                if not pg.is_closed():
                    suffix = "fail" if rep.when == "call" else "teardown_fail"
                    path = _SCREENSHOT_DIR / f"{item.name}_{suffix}.png"
                    pg.screenshot(path=str(path), full_page=True)
                    rep.sections.append(("captured screenshot", str(path)))
            except Exception:
                pass
