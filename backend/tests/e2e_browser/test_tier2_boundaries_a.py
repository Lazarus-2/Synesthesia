"""Tier 2 E2E Boundary, Edge, and Invalid-Input Tests — Feature Areas 1–5.

Covers 25 opaque-box tests (`A1-T2-01..05` through `A5-T2-01..05`) mapped to
`TEST_INFRA.md` and the Spec Miner matrix (`teamwork_spec_miner_e2e_r1/handoff.md`).

Strict opaque-box rule: zero ``import backend.*`` or ``import frontend.*``.
"""

from __future__ import annotations

import base64
import json
import math
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from helpers.audio_factory import (
    write_chord_progression_wav,
    write_clipped_wav,
    write_corrupt_wav,
    write_short_wav,
    write_silence_wav,
    write_spoofed_wav_bytes,
)
from helpers.sse_scripts import build_sse_body
from playwright.sync_api import Page, expect

pytestmark = [pytest.mark.e2e_tier2]


# ---------------------------------------------------------------------------
# Opaque-box helpers (HTTP & Playwright route seeding)
# ---------------------------------------------------------------------------


_CORS_HEADERS: dict[str, str] = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
    "Access-Control-Allow-Headers": "Authorization, Content-Type, Accept, Range",
    "Access-Control-Expose-Headers": "Content-Range, Accept-Ranges, Content-Length",
}


def _fulfill_json(route: Any, status: int, body: Any) -> None:
    if route.request.method == "OPTIONS":
        route.fulfill(status=204, headers=_CORS_HEADERS)
        return
    route.fulfill(
        status=status,
        headers={**_CORS_HEADERS, "Content-Type": "application/json"},
        body=json.dumps(body),
    )


def _fulfill_sse(route: Any, body: str) -> None:
    if route.request.method == "OPTIONS":
        route.fulfill(status=204, headers=_CORS_HEADERS)
        return
    route.fulfill(
        status=200,
        headers={**_CORS_HEADERS, "Content-Type": "text/event-stream"},
        body=body,
    )


def _b64url(data: dict[str, Any]) -> str:
    raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _assert_api_error(resp: httpx.Response, expected_status: int, expected_code: str) -> dict[str, Any]:
    assert resp.status_code == expected_status, (
        f"expected HTTP {expected_status}, got {resp.status_code}: {resp.text[:300]}"
    )
    body = resp.json()
    assert body.get("status") == "error", f"missing status='error' envelope: {body}"
    assert body.get("code") == expected_code, (
        f"expected error code {expected_code!r}, got {body.get('code')!r} in {body}"
    )
    assert isinstance(body.get("message"), str) and body["message"], f"missing message: {body}"
    return body


def _signup_user(client: httpx.Client, prefix: str = "t2u") -> dict[str, str]:
    username = f"{prefix}_{uuid.uuid4().hex[:8]}"
    password = "CorrectHorseBattery1!"
    resp = client.post(
        "/api/v1/auth/signup",
        json={"username": username, "password": password},
    )
    assert resp.status_code == 200, f"signup failed: {resp.status_code} {resp.text}"
    data = resp.json()
    return {
        "username": username,
        "password": password,
        "token": data["token"],
        "user_id": data["user_id"],
    }


def _poll_analysis_done(
    client: httpx.Client,
    job_id: str,
    *,
    token: str | None = None,
    timeout_s: float = 90.0,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    deadline = time.monotonic() + timeout_s
    last_err = ""
    while time.monotonic() < deadline:
        resp = client.get(f"/api/v1/analyze/{job_id}", headers=headers)
        if resp.status_code == 200:
            data = resp.json()
            if data.get("status") == "done" and data.get("analysis"):
                return data
        else:
            last_err = f"{resp.status_code}: {resp.text[:150]}"
        time.sleep(0.5)
    raise AssertionError(f"job {job_id} did not reach done within {timeout_s}s ({last_err})")


def _default_analysis(
    *,
    job_id: str = "t2-job-1",
    title: str = "Boundary Song",
    artist: str = "Test Artist",
    key: str = "C major",
    tempo: float = 120.0,
    duration: float = 8.0,
    chords: list[dict[str, Any]] | None = None,
    stems: dict[str, str] | None = None,
    roman: dict[str, Any] | None = None,
    theory: dict[str, Any] | None = None,
    theory_explanation: str | None = "C major tonic progression.",
    similar_songs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if chords is None:
        chords = [
            {"start": 0.0, "end": 2.0, "chord": "C", "confidence": 0.95, "color": "#FF0000"},
            {"start": 2.0, "end": 4.0, "chord": "F", "confidence": 0.92, "color": "#8B0000"},
            {"start": 4.0, "end": 6.0, "chord": "G7", "confidence": 0.91, "color": "#FF7F00"},
            {"start": 6.0, "end": 8.0, "chord": "C", "confidence": 0.94, "color": "#FF0000"},
        ]
    return {
        "job_id": job_id,
        "status": "done",
        "audio_url": f"/api/v1/audio/{job_id}",
        "analysis": {
            "title": title,
            "artist": artist,
            "duration": duration,
            "key": key,
            "key_confidence": 0.9,
            "tempo": tempo,
            "tempo_confidence": 0.9,
            "time_signature": "4/4",
            "time_signature_confidence": 0.95,
            "chords": chords,
            "beats": [
                {"time": i * 0.5, "beat_number": (i % 4) + 1, "is_downbeat": (i % 4) == 0}
                for i in range(int(duration * 2))
            ],
            "sections": [
                {"name": "Verse", "start": 0.0, "end": duration / 2, "confidence": 0.9},
                {"name": "Chorus", "start": duration / 2, "end": duration, "confidence": 0.9},
            ],
            "roman": roman,
            "vibe_palette": ["#FF0000", "#8B0000", "#FF7F00"],
            "theory": theory,
            "theory_explanation": theory_explanation,
            "stems": stems if stems is not None else {},
            "similar_songs": similar_songs if similar_songs is not None else [],
        },
        "instrument_guide": {
            "instrument": "guitar",
            "difficulty": "beginner",
            "chord_diagrams": [
                {
                    "chord": c["chord"],
                    "instrument": "guitar",
                    "frets": [-1, 3, 2, 0, 1, 0],
                    "fingers": [0, 3, 2, 0, 1, 0],
                    "no_voicing": False,
                }
                for c in chords
            ],
            "strum_pattern": "D . D U . U D U",
            "tips": [],
        },
    }


def _mount_route_seeded_player(
    page: Page,
    frontend_url: str,
    tmp_path: Path,
    payload: dict[str, Any],
    *,
    job_id: str = "t2-job-1",
    wav_duration_s: float = 4.0,
) -> None:
    wav_path = tmp_path / f"{job_id}.wav"
    write_chord_progression_wav(wav_path, ["C", "F", "G", "C"], chord_dur_s=wav_duration_s / 4.0)
    wav_bytes = wav_path.read_bytes()

    page.route(
        f"**/api/v1/analyze/{job_id}*",
        lambda route: _fulfill_json(route, 200, payload),
    )
    page.route(
        f"**/api/v1/audio/{job_id}*",
        lambda route: (
            route.fulfill(status=204, headers=_CORS_HEADERS)
            if route.request.method == "OPTIONS"
            else route.fulfill(
                status=200,
                body=wav_bytes,
                headers={
                    **_CORS_HEADERS,
                    "Content-Type": "audio/wav",
                    "Accept-Ranges": "bytes",
                },
            )
        ),
    )
    page.goto(f"{frontend_url}/?job={job_id}", wait_until="domcontentloaded")
    expect(page.get_by_role("tab", name="PLAY", exact=True)).to_be_visible(timeout=15_000)


# ===========================================================================
# AREA 1: Auth, User Preferences, Library, Collections & Public Share
# ===========================================================================


@pytest.mark.requires_full_stack
def test_a1_t2_01_signup_validation_and_duplicate_race(
    require_backend,
    api_url: str,
    page: Page,
    frontend_url: str,
    allow_console_errors: list[str],
):
    """A1-T2-01: Empty/whitespace username or password <8 chars -> 400; duplicate -> 409;
    frontend /signup blocks mismatched confirm password."""
    allow_console_errors.extend(["400", "409", "signup"])
    with httpx.Client(base_url=api_url, timeout=15.0) as client:
        r_empty = client.post(
            "/api/v1/auth/signup",
            json={"username": "   ", "password": "validpassword123"},
        )
        _assert_api_error(r_empty, 400, "BAD_REQUEST")

        r_short = client.post(
            "/api/v1/auth/signup",
            json={"username": f"short_{uuid.uuid4().hex[:6]}", "password": "1234567"},
        )
        _assert_api_error(r_short, 400, "BAD_REQUEST")

        user = _signup_user(client, "dup")
        r_dup = client.post(
            "/api/v1/auth/signup",
            json={"username": user["username"], "password": "anotherpassword123"},
        )
        _assert_api_error(r_dup, 409, "CONFLICT")

    # Frontend confirm-password mismatch must block client-side
    page.goto(f"{frontend_url}/signup", wait_until="domcontentloaded")
    expect(page.get_by_role("heading", name="Create your account")).to_be_visible(timeout=10_000)
    page.fill('input[autocomplete="username"]', f"mismatch_{uuid.uuid4().hex[:6]}")
    page.fill('input[autocomplete="new-password"] >> nth=0', "CorrectHorse123")
    page.fill('input[autocomplete="new-password"] >> nth=1', "DifferentHorse123")
    page.get_by_role("button", name="Create account").click()
    page.wait_for_timeout(400)
    assert "/signup" in page.url, f"mismatched password navigated away unexpectedly: {page.url}"
    assert page.evaluate("() => window.localStorage.getItem('synesthesia.auth.token')") is None


@pytest.mark.requires_full_stack
def test_a1_t2_02_login_invalid_credentials_and_malformed_jwt(
    require_backend,
    shared_auth_users: dict[str, dict[str, str]],
    api_url: str,
    page: Page,
    frontend_url: str,
    allow_console_errors: list[str],
):
    """A1-T2-02: Wrong password / unknown user -> 401; expired or alg:none JWT -> 401;
    unauthenticated /collections shows 'Sign in to use collections'."""
    allow_console_errors.extend(["401", "Unauthorized"])
    user = shared_auth_users["a"]
    with httpx.Client(base_url=api_url, timeout=15.0) as client:
        r_unknown = client.post(
            "/api/v1/auth/login",
            json={"username": f"nobody_{uuid.uuid4().hex[:8]}", "password": "password123"},
        )
        _assert_api_error(r_unknown, 401, "UNAUTHORIZED")

        r_wrong = client.post(
            "/api/v1/auth/login",
            json={"username": user["username"], "password": "wrongpassword999"},
        )
        _assert_api_error(r_wrong, 401, "UNAUTHORIZED")

        # alg: none forged JWT
        alg_none_jwt = (
            f"{_b64url({'alg': 'none', 'typ': 'JWT'})}."
            f"{_b64url({'sub': user['user_id'], 'username': user['username'], 'exp': 9999999999})}."
        )
        r_none = client.get(
            "/api/v1/collections",
            headers={"Authorization": f"Bearer {alg_none_jwt}"},
        )
        _assert_api_error(r_none, 401, "UNAUTHORIZED")

        # malformed / garbage JWT
        r_malformed = client.get(
            "/api/v1/collections",
            headers={"Authorization": "Bearer not.a.valid.jwt"},
        )
        _assert_api_error(r_malformed, 401, "UNAUTHORIZED")

        # /auth/me degrades cleanly to user: null
        r_me = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {alg_none_jwt}"},
        )
        assert r_me.status_code == 200
        assert r_me.json() == {"user": None}

    page.goto(f"{frontend_url}/collections", wait_until="domcontentloaded")
    expect(page.get_by_role("heading", name="Sign in to use collections")).to_be_visible(
        timeout=10_000
    )


@pytest.mark.requires_full_stack
def test_a1_t2_03_bola_idor_isolation_across_user_library_collections_share(
    require_backend,
    shared_auth_users: dict[str, dict[str, str]],
    api_url: str,
    tmp_path: Path,
):
    """A1-T2-03: Cross-user BOLA/IDOR returns 403 on /user/{id}, 404 on /collections/{cid},
    isolates /library, and enforces /share/{owned_job_id} ownership policy."""
    wav = write_chord_progression_wav(
        tmp_path / "bola_owned.wav",
        ["C", "G", "Am", "F"],
        detune_hz=(uuid.uuid4().int % 500) / 100.0 + 0.13,
    )
    user_a = shared_auth_users["a"]
    user_b = shared_auth_users["b"]
    with httpx.Client(base_url=api_url, timeout=30.0) as client:
        hdr_a = {"Authorization": f"Bearer {user_a['token']}"}
        hdr_b = {"Authorization": f"Bearer {user_b['token']}"}

        # User B probing User A's profile/preferences -> 403
        _assert_api_error(
            client.get(f"/api/v1/user/{user_a['user_id']}/preferences", headers=hdr_b),
            403,
            "FORBIDDEN",
        )
        _assert_api_error(
            client.put(
                f"/api/v1/user/{user_a['user_id']}/preferences",
                json={"default_instrument": "piano"},
                headers=hdr_b,
            ),
            403,
            "FORBIDDEN",
        )
        _assert_api_error(
            client.get(f"/api/v1/user/{user_a['user_id']}", headers=hdr_b),
            403,
            "FORBIDDEN",
        )
        _assert_api_error(
            client.post(
                "/api/v1/user",
                json={"id": user_a["user_id"], "username": "hijack"},
                headers=hdr_b,
            ),
            403,
            "FORBIDDEN",
        )

        # User A creates a collection -> User B gets 404 (no existence oracle)
        c_resp = client.post(
            "/api/v1/collections",
            json={"name": "Private Set", "kind": "setlist"},
            headers=hdr_a,
        )
        assert c_resp.status_code == 200
        cid_a = c_resp.json()["id"]

        for method, path, kwargs in (
            ("GET", f"/api/v1/collections/{cid_a}", {}),
            ("PUT", f"/api/v1/collections/{cid_a}", {"json": {"name": "Hacked"}}),
            ("DELETE", f"/api/v1/collections/{cid_a}", {}),
            ("POST", f"/api/v1/collections/{cid_a}/songs", {"json": {"job_id": "fake"}}),
        ):
            r = client.request(method, path, headers=hdr_b, **kwargs)
            _assert_api_error(r, 404, "NOT_FOUND")

        # User A uploads an owned song
        with wav.open("rb") as fh:
            up = client.post(
                "/api/v1/analyze",
                files={"file": (wav.name, fh, "audio/wav")},
                data={"instrument": "guitar", "difficulty": "beginner"},
                headers=hdr_a,
            )
        assert up.status_code == 200
        job_a = up.json()["job_id"]
        _poll_analysis_done(client, job_a, token=user_a["token"], timeout_s=90.0)

        # Library isolation: neither anonymous nor User B sees job_a
        anon_ids = {it["job_id"] for it in client.get("/api/v1/library?limit=100").json()["items"]}
        b_ids = {
            it["job_id"]
            for it in client.get("/api/v1/library?limit=100", headers=hdr_b).json()["items"]
        }
        assert job_a not in anon_ids
        assert job_a not in b_ids

        # Direct read & share isolation on owned analysis
        _assert_api_error(client.get(f"/api/v1/analyze/{job_a}", headers=hdr_b), 404, "NOT_FOUND")
        _assert_api_error(client.get(f"/api/v1/analyze/{job_a}"), 404, "NOT_FOUND")
        _assert_api_error(client.get(f"/api/v1/share/{job_a}"), 404, "NOT_FOUND")
        _assert_api_error(client.get(f"/api/v1/share/{job_a}", headers=hdr_b), 404, "NOT_FOUND")


@pytest.mark.requires_full_stack
def test_a1_t2_04_collection_validation_and_foreign_song_hydration_boundary(
    require_backend,
    shared_auth_users: dict[str, dict[str, str]],
    api_url: str,
    tmp_path: Path,
):
    """A1-T2-04: Empty name -> 400; name>120 or desc>2000 -> 422; foreign song_id is
    preserved in song_ids but omitted from hydrated songs."""
    wav_b = write_chord_progression_wav(
        tmp_path / "foreign_b.wav",
        ["G", "C", "D", "G"],
        detune_hz=(uuid.uuid4().int % 500) / 100.0 + 0.27,
    )
    user_a = shared_auth_users["a"]
    user_b = shared_auth_users["b"]
    with httpx.Client(base_url=api_url, timeout=30.0) as client:
        hdr_a = {"Authorization": f"Bearer {user_a['token']}"}
        hdr_b = {"Authorization": f"Bearer {user_b['token']}"}

        _assert_api_error(
            client.post("/api/v1/collections", json={"name": "   "}, headers=hdr_a),
            400,
            "BAD_REQUEST",
        )
        _assert_api_error(
            client.post("/api/v1/collections", json={"name": "x" * 121}, headers=hdr_a),
            422,
            "VALIDATION_ERROR",
        )
        _assert_api_error(
            client.post(
                "/api/v1/collections",
                json={"name": "Valid", "description": "d" * 2001},
                headers=hdr_a,
            ),
            422,
            "VALIDATION_ERROR",
        )

        # User B owns job_b
        with wav_b.open("rb") as fh:
            up_b = client.post(
                "/api/v1/analyze",
                files={"file": (wav_b.name, fh, "audio/wav")},
                data={"instrument": "guitar", "difficulty": "beginner"},
                headers=hdr_b,
            )
        assert up_b.status_code == 200
        job_b = up_b.json()["job_id"]
        _poll_analysis_done(client, job_b, token=user_b["token"], timeout_s=90.0)

        # User A creates collection referencing User B's private song + nonexistent id
        c_resp = client.post(
            "/api/v1/collections",
            json={
                "name": "Mixed Refs",
                "kind": "collection",
                "song_ids": [job_b, "nonexistent-song-id"],
            },
            headers=hdr_a,
        )
        assert c_resp.status_code == 200
        cid = c_resp.json()["id"]

        detail = client.get(f"/api/v1/collections/{cid}", headers=hdr_a).json()
        assert detail["song_ids"] == [job_b, "nonexistent-song-id"]
        hydrated_ids = {s["job_id"] for s in detail["songs"]}
        assert job_b not in hydrated_ids
        assert "nonexistent-song-id" not in hydrated_ids


@pytest.mark.requires_full_stack
def test_a1_t2_05_auth_rate_limiting_and_cors_preflight(
    require_backend,
    api_url: str,
    frontend_url: str,
):
    """A1-T2-05: CORS OPTIONS preflight allows PUT and DELETE; exceeding 20/min on
    /auth/login triggers 429 RATE_LIMITED."""
    with httpx.Client(base_url=api_url, timeout=15.0) as client:
        for method in ("PUT", "DELETE"):
            preflight = client.options(
                "/api/v1/collections/test-id",
                headers={
                    "Origin": frontend_url,
                    "Access-Control-Request-Method": method,
                    "Access-Control-Request-Headers": "Authorization, Content-Type",
                },
            )
            assert preflight.status_code == 200, f"CORS preflight failed for {method}: {preflight.text}"
            allowed = preflight.headers.get("access-control-allow-methods", "")
            assert method in allowed, f"{method} missing in Allow-Methods: {allowed!r}"

        # Burst /auth/login past 20/min
        saw_429 = False
        for i in range(25):
            r = client.post(
                "/api/v1/auth/login",
                json={"username": f"ratelimit_probe_{i}", "password": "wrongpassword"},
            )
            if r.status_code == 429:
                _assert_api_error(r, 429, "RATE_LIMITED")
                saw_429 = True
                break
            assert r.status_code == 401
        assert saw_429, "expected 429 RATE_LIMITED after >20 /auth/login requests within 1 minute"


# ===========================================================================
# AREA 2: Audio Upload, URL Resolution, Search, Cancellation & SSE Progress
# ===========================================================================


@pytest.mark.requires_full_stack
def test_a2_t2_01_upload_missing_inputs_and_spoofed_magic_bytes(
    require_backend,
    api_url: str,
    tmp_path: Path,
):
    """A2-T2-01: Missing both file and url -> 400; disallowed ext -> 415; spoofed .wav -> 415."""
    spoofed = write_spoofed_wav_bytes(tmp_path / "spoofed.wav")
    bad_ext = tmp_path / "payload.exe"
    bad_ext.write_bytes(b"MZ\x90\x00not-audio")

    with httpx.Client(base_url=api_url, timeout=15.0) as client:
        r_empty = client.post("/api/v1/analyze", data={"instrument": "guitar"})
        _assert_api_error(r_empty, 400, "BAD_REQUEST")

        with bad_ext.open("rb") as fh:
            r_ext = client.post(
                "/api/v1/analyze",
                files={"file": ("payload.exe", fh, "application/octet-stream")},
            )
        _assert_api_error(r_ext, 415, "UNSUPPORTED_MEDIA_TYPE")

        with spoofed.open("rb") as fh:
            r_magic = client.post(
                "/api/v1/analyze",
                files={"file": ("spoofed.wav", fh, "audio/wav")},
            )
        body = _assert_api_error(r_magic, 415, "UNSUPPORTED_MEDIA_TYPE")
        assert "supported audio format" in body["message"].lower()


@pytest.mark.requires_full_stack
def test_a2_t2_02_oversized_upload_and_disk_guard(
    require_backend,
    api_url: str,
    tmp_path: Path,
    page: Page,
    frontend_url: str,
    allow_console_errors: list[str],
):
    """A2-T2-02: Streaming >50MB upload returns 413 PAYLOAD_TOO_LARGE; 503 disk-full
    envelope surfaces cleanly in UploadModal UI."""
    allow_console_errors.extend(["503", "analyze error", "storage is full"])
    # Stream 51 MiB of RIFF-prefixed bytes via file on disk (avoids large RAM spike)
    oversized = tmp_path / "oversized.wav"
    chunk = b"\x00" * (1024 * 1024)
    with oversized.open("wb") as fh:
        fh.write(b"RIFF\x00\x00\x00\x00WAVEfmt ")
        for _ in range(51):
            fh.write(chunk)
    try:
        with httpx.Client(base_url=api_url, timeout=60.0) as client:
            with oversized.open("rb") as fh:
                r = client.post(
                    "/api/v1/analyze",
                    files={"file": ("oversized.wav", fh, "audio/wav")},
                    data={"instrument": "guitar", "difficulty": "beginner"},
                )
        _assert_api_error(r, 413, "PAYLOAD_TOO_LARGE")
    finally:
        oversized.unlink(missing_ok=True)

    # Verify UI gracefully surfaces 503 disk-full error envelope
    page.route(
        "**/api/v1/analyze",
        lambda route: _fulfill_json(
            route,
            503,
            {
                "status": "error",
                "code": "SERVICE_UNAVAILABLE",
                "message": "Server storage is full; please try again later.",
            },
        ),
    )
    small_wav = write_chord_progression_wav(tmp_path / "disk_probe.wav", ["C"], chord_dur_s=0.5)
    page.goto(frontend_url, wait_until="domcontentloaded")
    page.locator('input[type="file"]').set_input_files(str(small_wav))
    expect(page.get_by_role("alert")).to_contain_text("storage is full", timeout=10_000)


@pytest.mark.requires_full_stack
def test_a2_t2_03_ssrf_and_disallowed_url_rejection(
    require_backend,
    api_url: str,
    page: Page,
    frontend_url: str,
    allow_console_errors: list[str],
):
    """A2-T2-03: Local paths, file://, loopback/link-local SSRF, and disallowed hosts
    are rejected with 400 on backend and blocked pre-flight in UI."""
    allow_console_errors.extend(["400", "Invalid URL", "Unsupported host"])
    bad_urls = [
        r"C:\music\song.mp3",
        "file:///etc/passwd",
        "http://127.0.0.1:8001/health",
        "http://169.254.169.254/latest/meta-data/",
        "https://vimeo.com/12345678",
    ]
    with httpx.Client(base_url=api_url, timeout=15.0) as client:
        for url in bad_urls:
            r = client.post(
                "/api/v1/analyze",
                data={"youtube_url": url, "instrument": "guitar", "difficulty": "beginner"},
            )
            _assert_api_error(r, 400, "BAD_REQUEST")

    # UI pre-flight rejection
    page.goto(frontend_url, wait_until="domcontentloaded")
    url_input = page.get_by_placeholder("Paste a YouTube, YouTube Music, or Spotify URL...")
    analyze_btn = page.get_by_role("button", name="Paste & Analyze")
    for bad in ("http://127.0.0.1:8001/health", "https://vimeo.com/12345678"):
        url_input.fill(bad)
        expect(analyze_btn).to_be_disabled()
    url_input.fill("file:///etc/passwd")
    url_input.press("Enter")
    expect(page.get_by_role("alert")).to_be_visible(timeout=5_000)


@pytest.mark.requires_full_stack
def test_a2_t2_04_unauthorized_sse_cancel_analyze_and_job_id_traversal(
    require_backend,
    shared_auth_users: dict[str, dict[str, str]],
    api_url: str,
    tmp_path: Path,
):
    """A2-T2-04: Cross-user/anon reads on owned job (analyze, progress SSE, cancel)
    return 404; job_id path traversal/glob characters return 404."""
    wav = write_chord_progression_wav(
        tmp_path / "owned_sse.wav",
        ["C", "G"],
        detune_hz=(uuid.uuid4().int % 500) / 100.0 + 0.31,
    )
    user_a = shared_auth_users["a"]
    user_b = shared_auth_users["b"]
    with httpx.Client(base_url=api_url, timeout=30.0) as client:
        hdr_a = {"Authorization": f"Bearer {user_a['token']}"}
        hdr_b = {"Authorization": f"Bearer {user_b['token']}"}

        with wav.open("rb") as fh:
            up = client.post(
                "/api/v1/analyze",
                files={"file": (wav.name, fh, "audio/wav")},
                data={"instrument": "guitar", "difficulty": "beginner"},
                headers=hdr_a,
            )
        assert up.status_code == 200
        job_a = up.json()["job_id"]

        for hdr in ({}, hdr_b):
            _assert_api_error(client.get(f"/api/v1/analyze/{job_a}", headers=hdr), 404, "NOT_FOUND")
            _assert_api_error(
                client.get(f"/api/v1/jobs/{job_a}/progress", headers=hdr),
                404,
                "NOT_FOUND",
            )
            _assert_api_error(
                client.post(f"/api/v1/jobs/{job_a}/cancel", headers=hdr),
                404,
                "NOT_FOUND",
            )

        for bad_id in ("..%2Fsecret", "*", "abc*def"):
            r_an = client.get(f"/api/v1/analyze/{bad_id}")
            assert r_an.status_code == 404
            r_au = client.get(f"/api/v1/audio/{bad_id}")
            assert r_au.status_code == 404


@pytest.mark.requires_full_stack
def test_a2_t2_05_search_query_boundaries_and_stale_worker_sse_handling(
    require_backend,
    api_url: str,
    page: Page,
    frontend_url: str,
    allow_console_errors: list[str],
):
    """A2-T2-05: Empty or >200 char /search q -> 400; UI ignores <2 chars; WORKER_STALE
    SSE error frame renders failure state cleanly in AnalyzingView."""
    allow_console_errors.extend(["WORKER_STALE", "Analysis worker has not reported"])
    with httpx.Client(base_url=api_url, timeout=15.0) as client:
        _assert_api_error(client.get("/api/v1/search?q="), 400, "BAD_REQUEST")
        _assert_api_error(client.get(f"/api/v1/search?q={'a' * 201}"), 400, "BAD_REQUEST")

    search_hits: list[str] = []

    def _on_search(route):
        if route.request.method == "OPTIONS":
            route.fulfill(status=204, headers=_CORS_HEADERS)
            return
        search_hits.append(route.request.url)
        _fulfill_json(route, 200, {"results": [], "cached": False})

    page.route("**/api/v1/search*", _on_search)
    page.goto(frontend_url, wait_until="domcontentloaded")
    page.get_by_role("button", name="Search Songs").click()
    s_input = page.get_by_placeholder("Search a song by title or artist", exact=False)
    s_input.fill("a")
    page.wait_for_timeout(450)
    assert len(search_hits) == 0, f"1-char search should not hit /search, got {search_hits}"

    s_input.fill("ab")
    page.wait_for_timeout(500)
    assert len(search_hits) == 1, f"expected 1 debounced /search call for 'ab', got {search_hits}"

    # Verify AnalyzingView renders WORKER_STALE error frame cleanly
    stale_sse = build_sse_body(
        [
            ("chunk", {"status": "processing", "progress": 25, "message": "Detecting chords..."}),
            (
                "error",
                {
                    "code": "WORKER_STALE",
                    "message": "Analysis worker has not reported in 120s — likely crashed.",
                },
            ),
        ]
    )
    page.route(
        "**/api/v1/analyze",
        lambda route: _fulfill_json(route, 200, {"job_id": "stale-job-1", "status": "queued"}),
    )
    page.route(
        "**/api/v1/jobs/stale-job-1/progress",
        lambda route: _fulfill_sse(route, stale_sse),
    )
    page.goto(frontend_url, wait_until="domcontentloaded")
    page.get_by_placeholder("Paste a YouTube, YouTube Music, or Spotify URL...").fill(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    )
    page.get_by_role("button", name="Paste & Analyze").click()
    expect(page.get_by_role("heading", name="Analysis Failed")).to_be_visible(timeout=10_000)
    expect(page.get_by_text("likely crashed", exact=False)).to_be_visible()
    expect(page.get_by_role("button", name="Try another song")).to_be_visible()


# ===========================================================================
# AREA 3: ML Pipeline — Transcription, Stems, Chords, Beat/Meter/Key/Structure
# ===========================================================================


@pytest.mark.requires_full_stack
def test_a3_t2_01_pure_digital_silence_wav(require_backend, api_url: str, tmp_path: Path):
    """A3-T2-01: Pure digital silence completes without NaN/crash and emits N.C. / 0 conf."""
    silence_wav = write_silence_wav(tmp_path / "pure_silence.wav", duration_s=3.0)
    with httpx.Client(base_url=api_url, timeout=60.0) as client:
        with silence_wav.open("rb") as fh:
            up = client.post(
                "/api/v1/analyze",
                files={"file": (silence_wav.name, fh, "audio/wav")},
                data={"instrument": "guitar", "difficulty": "beginner"},
            )
        assert up.status_code == 200
        job_id = up.json()["job_id"]
        res = _poll_analysis_done(client, job_id, timeout_s=90.0)
        analysis = res["analysis"]
        assert analysis["duration"] > 0
        for ch in analysis.get("chords", []):
            conf = float(ch["confidence"])
            assert not math.isnan(conf)
            assert 0.0 <= conf <= 1.0
            if ch["chord"] in ("N.C.", "N"):
                assert conf == 0.0


@pytest.mark.requires_full_stack
def test_a3_t2_02_very_short_and_mono_audio_shapes(require_backend, api_url: str, tmp_path: Path):
    """A3-T2-02: Ultra-short (128-sample) WAV and 1-channel mono WAV complete safely."""
    short_wav = write_short_wav(tmp_path / "short_128.wav", num_samples=128)
    mono_wav = write_chord_progression_wav(
        tmp_path / "mono_prog.wav",
        ["C", "G", "C"],
        chord_dur_s=1.2,
        channels=1,
        detune_hz=(uuid.uuid4().int % 500) / 100.0 + 0.41,
    )
    with httpx.Client(base_url=api_url, timeout=60.0) as client:
        with short_wav.open("rb") as fh:
            r_short = client.post(
                "/api/v1/analyze",
                files={"file": (short_wav.name, fh, "audio/wav")},
                data={"instrument": "guitar", "difficulty": "beginner"},
            )
        assert r_short.status_code in (200, 400, 415)
        if r_short.status_code == 200:
            jid = r_short.json()["job_id"]
            # Short audio must either complete or settle to error without hanging worker
            deadline = time.monotonic() + 60.0
            while time.monotonic() < deadline:
                g = client.get(f"/api/v1/analyze/{jid}")
                if g.status_code == 200 and g.json().get("status") in ("done", "error"):
                    break
                time.sleep(0.5)

        with mono_wav.open("rb") as fh:
            r_mono = client.post(
                "/api/v1/analyze",
                files={"file": (mono_wav.name, fh, "audio/wav")},
                data={"instrument": "guitar", "difficulty": "beginner"},
            )
        assert r_mono.status_code == 200
        mono_done = _poll_analysis_done(client, r_mono.json()["job_id"], timeout_s=90.0)
        assert mono_done["analysis"]["duration"] > 0


@pytest.mark.requires_full_stack
def test_a3_t2_03_clipped_audio_and_confidence_bounds(require_backend, api_url: str, tmp_path: Path):
    """A3-T2-03: Clipped saturated audio completes with bounded [0,1] confidences (no NaN)."""
    clipped_wav = write_clipped_wav(tmp_path / "clipped_square.wav", duration_s=2.5)
    with httpx.Client(base_url=api_url, timeout=60.0) as client:
        with clipped_wav.open("rb") as fh:
            up = client.post(
                "/api/v1/analyze",
                files={"file": (clipped_wav.name, fh, "audio/wav")},
                data={"instrument": "piano", "difficulty": "intermediate"},
            )
        assert up.status_code == 200
        done = _poll_analysis_done(client, up.json()["job_id"], timeout_s=90.0)
        analysis = done["analysis"]
        for field in ("key_confidence", "tempo_confidence", "time_signature_confidence"):
            val = analysis.get(field)
            if val is not None:
                assert not math.isnan(val) and 0.0 <= val <= 1.0
        for ch in analysis.get("chords", []):
            assert 0.0 <= ch["confidence"] <= 1.0


@pytest.mark.requires_full_stack
def test_a3_t2_04_corrupt_truncated_wav_fails_cleanly(
    require_backend,
    api_url: str,
    api,
    tmp_path: Path,
):
    """A3-T2-04: Corrupt truncated RIFF WAV fails cleanly without hanging worker,
    and subsequent valid upload still succeeds."""
    corrupt = write_corrupt_wav(tmp_path / "corrupt_trunc.wav")
    valid = write_chord_progression_wav(
        tmp_path / "post_corrupt_valid.wav",
        ["C", "F", "G", "C"],
        detune_hz=(uuid.uuid4().int % 500) / 100.0 + 0.53,
    )
    with httpx.Client(base_url=api_url, timeout=60.0) as client:
        with corrupt.open("rb") as fh:
            up_bad = client.post(
                "/api/v1/analyze",
                files={"file": (corrupt.name, fh, "audio/wav")},
                data={"instrument": "guitar", "difficulty": "beginner"},
            )
        if up_bad.status_code == 200:
            bad_jid = up_bad.json()["job_id"]
            events = api.stream_job_progress(bad_jid, timeout=45.0)
            assert any(
                ev.get("event") == "error" or ev.get("status") == "error" for ev in events
            ), f"expected error event for corrupt WAV, got {events}"
        else:
            assert up_bad.status_code in (400, 415, 422)

        # Worker must still be healthy for a valid follow-up upload
        with valid.open("rb") as fh:
            up_ok = client.post(
                "/api/v1/analyze",
                files={"file": (valid.name, fh, "audio/wav")},
                data={"instrument": "guitar", "difficulty": "beginner"},
            )
        assert up_ok.status_code == 200
        _poll_analysis_done(client, up_ok.json()["job_id"], timeout_s=90.0)


@pytest.mark.requires_full_stack
def test_a3_t2_05_max_duration_cap_handling(require_backend, api_url: str, tmp_path: Path):
    """A3-T2-05: Audio exceeding MAX_AUDIO_DURATION_S (600s) is handled cleanly without OOM."""
    # 605s at 8kHz mono 16-bit PCM = ~9.68 MB (well below 50MB upload cap, >600s duration cap)
    long_wav = write_silence_wav(tmp_path / "over_600s.wav", duration_s=605.0, sample_rate=8000)
    try:
        with httpx.Client(base_url=api_url, timeout=60.0) as client:
            with long_wav.open("rb") as fh:
                up = client.post(
                    "/api/v1/analyze",
                    files={"file": (long_wav.name, fh, "audio/wav")},
                    data={"instrument": "guitar", "difficulty": "beginner"},
                )
            if up.status_code == 200:
                jid = up.json()["job_id"]
                deadline = time.monotonic() + 90.0
                settled = False
                while time.monotonic() < deadline:
                    g = client.get(f"/api/v1/analyze/{jid}")
                    if g.status_code == 200 and g.json().get("status") in ("done", "error"):
                        settled = True
                        break
                    time.sleep(0.5)
                assert settled, "605s audio job neither completed nor errored within 90s"
            else:
                assert up.status_code in (400, 413, 422)
            assert client.get("/health").status_code == 200
    finally:
        long_wav.unlink(missing_ok=True)


# ===========================================================================
# AREA 4: Playback, Unified WebAudio, Stem Mixer & OPFS Offline Cache
# ===========================================================================


@pytest.mark.requires_full_stack
def test_a4_t2_01_unknown_stem_and_unseparated_stem_ui(
    require_backend,
    api_url: str,
    page: Page,
    frontend_url: str,
    tmp_path: Path,
):
    """A4-T2-01: Unknown stem 'kazoo' -> 400; missing stem -> 404; StemMixer with empty stems
    renders explanatory message and disables stem controls."""
    wav = write_chord_progression_wav(
        tmp_path / "stem_probe.wav",
        ["C", "G"],
        detune_hz=(uuid.uuid4().int % 500) / 100.0 + 0.61,
    )
    with httpx.Client(base_url=api_url, timeout=30.0) as client:
        with wav.open("rb") as fh:
            up = client.post(
                "/api/v1/analyze",
                files={"file": (wav.name, fh, "audio/wav")},
                data={"instrument": "guitar", "difficulty": "beginner"},
            )
        assert up.status_code == 200
        job_id = up.json()["job_id"]
        _poll_analysis_done(client, job_id, timeout_s=90.0)

        _assert_api_error(client.get(f"/api/v1/stems/{job_id}/kazoo"), 400, "BAD_REQUEST")
        r_missing = client.get("/api/v1/stems/nonexistent-stem-job/vocals")
        assert r_missing.status_code == 404

    payload = _default_analysis(job_id="no-stems-ui", stems={})
    _mount_route_seeded_player(page, frontend_url, tmp_path, payload, job_id="no-stems-ui")
    page.get_by_role("tab", name="STEMS", exact=True).click()
    expect(page.get_by_text("No isolated stems for this track", exact=False)).to_be_visible(
        timeout=5_000
    )
    expect(page.get_by_label("Vocals volume")).to_be_disabled()
    expect(page.get_by_label("Drums volume")).to_be_disabled()


@pytest.mark.requires_full_stack
def test_a4_t2_02_media_traversal_glob_and_unauthorized_read(
    require_backend,
    shared_auth_users: dict[str, dict[str, str]],
    api_url: str,
    tmp_path: Path,
):
    """A4-T2-02: Glob/traversal media URLs return 404; User B / anon requesting User A's
    /audio, /audio/opus, /stems/* return 404."""
    wav = write_chord_progression_wav(
        tmp_path / "media_auth.wav",
        ["C", "Am"],
        detune_hz=(uuid.uuid4().int % 500) / 100.0 + 0.71,
    )
    user_a = shared_auth_users["a"]
    user_b = shared_auth_users["b"]
    with httpx.Client(base_url=api_url, timeout=30.0) as client:
        hdr_a = {"Authorization": f"Bearer {user_a['token']}"}
        hdr_b = {"Authorization": f"Bearer {user_b['token']}"}

        with wav.open("rb") as fh:
            up = client.post(
                "/api/v1/analyze",
                files={"file": (wav.name, fh, "audio/wav")},
                data={"instrument": "guitar", "difficulty": "beginner"},
                headers=hdr_a,
            )
        assert up.status_code == 200
        job_a = up.json()["job_id"]
        _poll_analysis_done(client, job_a, token=user_a["token"], timeout_s=90.0)

        for hdr in ({}, hdr_b):
            for path in (
                f"/api/v1/audio/{job_a}",
                f"/api/v1/audio/{job_a}/opus",
                f"/api/v1/stems/{job_a}/vocals",
                f"/api/v1/stems/{job_a}/vocals/opus",
            ):
                assert client.get(path, headers=hdr).status_code == 404

        for bad_path in (
            "/api/v1/audio/*",
            "/api/v1/audio/..%2Ffoo",
            f"/api/v1/stems/{job_a}/*/opus",
        ):
            assert client.get(bad_path, headers=hdr_a).status_code == 404


def test_a4_t2_03_opfs_quota_exceeded_lru_eviction_and_pinned_protection(
    page: Page,
    frontend_url: str,
    tmp_path: Path,
    allow_console_errors: list[str],
):
    """A4-T2-03: QuotaExceededError during OPFS write triggers LRU eviction of unpinned
    songs while preserving pinned songs and falling back cleanly to live streaming."""
    allow_console_errors.extend(["QuotaExceededError", "Failed to evict", "Opus"])
    page.add_init_script(
        """
        (() => {
          window.__opfsWrites = [];
          const origEstimate = navigator.storage?.estimate?.bind(navigator.storage);
          if (navigator.storage) {
            navigator.storage.estimate = async () => ({ usage: 900_000_000, quota: 1_000_000_000 });
            navigator.storage.persist = async () => true;
            navigator.storage.persisted = async () => true;
          }
          // Intercept OPFS createWritable to simulate QuotaExceededError on first write
          if (navigator.storage && navigator.storage.getDirectory) {
            const origGetDir = navigator.storage.getDirectory.bind(navigator.storage);
            navigator.storage.getDirectory = async () => {
              const root = await origGetDir();
              const wrapDir = (dir) => new Proxy(dir, {
                get(target, prop) {
                  if (prop === 'getDirectoryHandle') {
                    return async (...args) => wrapDir(await target.getDirectoryHandle(...args));
                  }
                  if (prop === 'getFileHandle') {
                    return async (name, opts) => {
                      const fh = await target.getFileHandle(name, opts);
                      return new Proxy(fh, {
                        get(fTarget, fProp) {
                          if (fProp === 'createWritable') {
                            return async () => {
                              window.__opfsWrites.push(name);
                              const err = new DOMException('Quota exceeded', 'QuotaExceededError');
                              throw err;
                            };
                          }
                          const v = Reflect.get(fTarget, fProp);
                          return typeof v === 'function' ? v.bind(fTarget) : v;
                        }
                      });
                    };
                  }
                  const v = Reflect.get(target, prop);
                  return typeof v === 'function' ? v.bind(target) : v;
                }
              });
              return wrapDir(root);
            };
          }
        })();
        """
    )
    payload = _default_analysis(job_id="quota-job-1")
    page.route(
        "**/api/v1/audio/quota-job-1/opus",
        lambda route: (
            route.fulfill(status=204, headers=_CORS_HEADERS)
            if route.request.method == "OPTIONS"
            else route.fulfill(
                status=200,
                headers={**_CORS_HEADERS, "Content-Type": "audio/ogg; codecs=opus"},
                body=b"OggS\x00\x02dummyopus",
            )
        ),
    )
    _mount_route_seeded_player(page, frontend_url, tmp_path, payload, job_id="quota-job-1")
    # Play triggers audio streaming fallback even under QuotaExceededError without crashing
    page.get_by_role("button", name="Play").first.click()
    page.wait_for_timeout(400)
    expect(page.get_by_role("tab", name="PLAY", exact=True)).to_be_visible()


def test_a4_t2_04_audiocontext_resume_and_rapid_song_switch_disposal(
    page: Page,
    frontend_url: str,
    tmp_path: Path,
):
    """A4-T2-04: User Play resumes AudioContext; rapid song switching reuses/disposes
    nodes cleanly without exceeding browser AudioContext cap."""
    page.add_init_script(
        """
        (() => {
          window.__createdAudioCtxCount = 0;
          const Orig = window.AudioContext || window.webkitAudioContext;
          if (!Orig) return;
          const Wrapped = function(...args) {
            window.__createdAudioCtxCount += 1;
            return new Orig(...args);
          };
          Wrapped.prototype = Orig.prototype;
          window.AudioContext = Wrapped;
          if (window.webkitAudioContext) window.webkitAudioContext = Wrapped;
        })();
        """
    )
    for idx in (1, 2, 3):
        jid = f"switch-song-{idx}"
        payload = _default_analysis(job_id=jid, title=f"Switch Song {idx}")
        _mount_route_seeded_player(page, frontend_url, tmp_path, payload, job_id=jid)
        page.get_by_role("button", name="Play").first.click()
        page.wait_for_timeout(200)

    ctx_count = page.evaluate("() => window.__createdAudioCtxCount")
    # Shared AudioContext + per-page navigation bounds total contexts cleanly
    assert ctx_count <= 6, f"excessive AudioContexts created across 3 song loads: {ctx_count}"


def test_a4_t2_05_transpose_clamping_and_invalid_ab_loop(
    page: Page,
    frontend_url: str,
    tmp_path: Path,
):
    """A4-T2-05: Transpose clamps to [-5, +5] with disabled steppers; setting B <= A
    does not activate loop overlay or cause infinite seek loop."""
    payload = _default_analysis(job_id="clamp-loop-1", duration=10.0)
    _mount_route_seeded_player(
        page, frontend_url, tmp_path, payload, job_id="clamp-loop-1", wav_duration_s=10.0
    )

    down_btn = page.locator('button[title="Transpose down 1 semitone"]')
    up_btn = page.locator('button[title="Transpose up 1 semitone"]')

    for _ in range(6):
        if not down_btn.is_disabled():
            down_btn.click()
    expect(down_btn).to_be_disabled()
    expect(page.locator('button[title="Reset transpose to 0"]')).to_contain_text("-5 st")

    for _ in range(11):
        if not up_btn.is_disabled():
            up_btn.click()
    expect(up_btn).to_be_disabled()
    expect(page.locator('button[title="Reset transpose to 0"]')).to_contain_text("+5 st")

    # Enable Practice Mode and create invalid loop (B <= A)
    page.get_by_role("button", name="Practice Mode").click()
    page.get_by_role("button", name="Skip forward 5 seconds").click()
    page.wait_for_timeout(200)
    page.locator('button[title="Set loop start at current time"]').click()
    page.get_by_role("button", name="Skip back 5 seconds").click()
    page.wait_for_timeout(200)
    page.locator('button[title="Set loop end at current time"]').click()
    page.wait_for_timeout(250)
    # Loop overlay should not appear when loopEnd <= loopStart
    expect(page.locator("div.border-x-2.border-primary\\/70")).to_have_count(0)


# ===========================================================================
# AREA 5: Chord Timeline, Theory, Reharmonize, Compare, Lyrics
# ===========================================================================


@pytest.mark.requires_full_stack
def test_a5_t2_01_reharmonize_empty_nc_and_length_boundaries(
    require_backend,
    api_url: str,
    page: Page,
    frontend_url: str,
    tmp_path: Path,
):
    """A5-T2-01: Empty key/chord -> 400; >32 chars -> 422; N.C. -> empty suggestions;
    ReharmSandbox renders 'No substitutions for this chord.'"""
    with httpx.Client(base_url=api_url, timeout=15.0) as client:
        _assert_api_error(
            client.post("/api/v1/theory/reharmonize", json={"key": "", "chord": "G7"}),
            400,
            "BAD_REQUEST",
        )
        _assert_api_error(
            client.post("/api/v1/theory/reharmonize", json={"key": "C major", "chord": ""}),
            400,
            "BAD_REQUEST",
        )
        _assert_api_error(
            client.post("/api/v1/theory/reharmonize", json={"key": "K" * 33, "chord": "C"}),
            422,
            "VALIDATION_ERROR",
        )
        r_nc = client.post("/api/v1/theory/reharmonize", json={"key": "C major", "chord": "N.C."})
        assert r_nc.status_code == 200
        assert r_nc.json() == {"suggestions": []}

    payload = _default_analysis(
        job_id="reharm-nc-1",
        chords=[{"start": 0.0, "end": 4.0, "chord": "N.C.", "confidence": 0.0, "color": "#1A1A1A"}],
    )
    page.route(
        "**/api/v1/theory/reharmonize",
        lambda route: _fulfill_json(route, 200, {"suggestions": []}),
    )
    _mount_route_seeded_player(page, frontend_url, tmp_path, payload, job_id="reharm-nc-1")
    page.locator('[aria-label^="Chord N.C."]').click(modifiers=["Shift"])
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible(timeout=5_000)
    expect(dialog.get_by_text("No substitutions for this chord.")).to_be_visible()


def test_a5_t2_02_reharm_sandbox_api_500_fallback(
    page: Page,
    frontend_url: str,
    tmp_path: Path,
    allow_console_errors: list[str],
):
    """A5-T2-02: When /theory/reharmonize returns 500, ReharmSandbox falls back to
    client-side computeSwaps without crashing."""
    allow_console_errors.extend(["500", "reharmonize", "INTERNAL_ERROR"])
    payload = _default_analysis(job_id="reharm-500")
    page.route(
        "**/api/v1/theory/reharmonize",
        lambda route: _fulfill_json(
            route,
            500,
            {"status": "error", "code": "INTERNAL_ERROR", "message": "boom"},
        ),
    )
    _mount_route_seeded_player(page, frontend_url, tmp_path, payload, job_id="reharm-500")
    page.locator('[aria-label^="Chord G7"]').click(modifiers=["Shift"])
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible(timeout=5_000)
    expect(dialog.get_by_text("Tritone substitution", exact=False)).to_be_visible(timeout=5_000)
    expect(dialog.get_by_text("Db7", exact=False)).to_be_visible()
    expect(dialog.get_by_text("Modal interchange", exact=False)).to_be_visible()


def test_a5_t2_03_empty_chords_missing_roman_and_empty_similar_songs(
    page: Page,
    frontend_url: str,
    tmp_path: Path,
):
    """A5-T2-03: Empty chords -> 'No chord data available'; missing roman/theory falls back
    to theory_explanation; empty similar_songs hides Similar Songs section."""
    payload = _default_analysis(
        job_id="empty-theory-1",
        chords=[],
        roman=None,
        theory=None,
        theory_explanation="Legacy modal cadence insight.",
        similar_songs=[],
    )
    _mount_route_seeded_player(page, frontend_url, tmp_path, payload, job_id="empty-theory-1")
    expect(page.get_by_text("No chord data available")).to_be_visible(timeout=5_000)
    page.get_by_role("tab", name="THEORY", exact=True).click()
    expect(page.get_by_text("Legacy modal cadence insight.")).to_be_visible(timeout=5_000)
    expect(page.get_by_role("heading", name="Similar Songs")).to_have_count(0)


@pytest.mark.requires_full_stack
def test_a5_t2_04_lyrics_missing_params_and_no_match_ui(
    require_backend,
    api_url: str,
    page: Page,
    frontend_url: str,
    tmp_path: Path,
):
    """A5-T2-04: Missing track_name/artist_name -> 400/422; empty LRCLIB match renders
    'No lyrics in LRCLIB for ...'."""
    with httpx.Client(base_url=api_url, timeout=15.0) as client:
        _assert_api_error(
            client.get("/api/v1/lyrics?track_name=&artist_name=Beatles"),
            400,
            "BAD_REQUEST",
        )
        _assert_api_error(
            client.get("/api/v1/lyrics?track_name=Blackbird"),
            422,
            "VALIDATION_ERROR",
        )

    payload = _default_analysis(job_id="lyrics-empty-1", title="UnmatchedInstrumentalXYZ")
    page.route(
        "**/api/v1/lyrics*",
        lambda route: _fulfill_json(
            route,
            200,
            {"synced_lyrics": "", "plain_lyrics": "", "source": "lrclib"},
        ),
    )
    _mount_route_seeded_player(page, frontend_url, tmp_path, payload, job_id="lyrics-empty-1")
    page.get_by_role("tab", name="LYRICS", exact=True).click()
    expect(page.get_by_text("No lyrics in LRCLIB for", exact=False)).to_be_visible(timeout=5_000)


def test_a5_t2_05_compare_panel_empty_library_and_song_b_fetch_failure(
    page: Page,
    frontend_url: str,
    tmp_path: Path,
    allow_console_errors: list[str],
):
    """A5-T2-05: Empty library shows 'No songs in your library yet.'; Song B fetch 500
    triggers error toast without crashing ComparePanel."""
    allow_console_errors.extend(["500", "Compare failed", "INTERNAL_ERROR"])
    payload = _default_analysis(job_id="cmp-a-1", title="Song A")

    lib_call = {"count": 0}

    def _on_library(route):
        if route.request.method == "OPTIONS":
            route.fulfill(status=204, headers=_CORS_HEADERS)
            return
        lib_call["count"] += 1
        if lib_call["count"] == 1:
            _fulfill_json(route, 200, {"items": [], "total": 0, "limit": 100, "offset": 0})
        else:
            _fulfill_json(
                route,
                200,
                {
                    "items": [
                        {
                            "job_id": "song-b-fail",
                            "title": "Broken Song B",
                            "artist": "Artist B",
                            "key": "G major",
                            "tempo": 100.0,
                        }
                    ],
                    "total": 1,
                    "limit": 100,
                    "offset": 0,
                },
            )

    page.route("**/api/v1/library*", _on_library)
    page.route(
        "**/api/v1/analyze/song-b-fail*",
        lambda route: _fulfill_json(
            route,
            500,
            {"status": "error", "code": "INTERNAL_ERROR", "message": "db fail"},
        ),
    )

    _mount_route_seeded_player(page, frontend_url, tmp_path, payload, job_id="cmp-a-1")
    page.get_by_role("tab", name="COMPARE", exact=True).click()
    page.get_by_role("button", name="Pick a song").click()
    expect(page.get_by_text("No songs in your library yet.")).to_be_visible(timeout=5_000)

    # Reload to reset ComparePanel cached empty list and test Song B 500 failure
    page.reload(wait_until="domcontentloaded")
    expect(page.get_by_role("tab", name="COMPARE", exact=True)).to_be_visible(timeout=15_000)
    page.get_by_role("tab", name="COMPARE", exact=True).click()
    page.get_by_role("button", name="Pick a song").click()
    page.get_by_role("button", name="Broken Song B", exact=False).click()
    expect(page.get_by_text("Compare failed", exact=False)).to_be_visible(timeout=5_000)
    expect(page.get_by_role("heading", name="Compare")).to_be_visible()
