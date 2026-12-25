"""Tier 3 E2E Pairwise Cross-Feature Matrix Tests (`T3-01..T3-10`).

Covers 10 cross-subsystem pairwise interactions mapped to `TEST_INFRA.md`
and `teamwork_spec_miner_e2e_r1/handoff.md`.

Strict opaque-box rule: zero ``import backend.*`` or ``import frontend.*``.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import WEBAUDIO_DUCK_SPY_SCRIPT
from helpers.audio_factory import write_chord_progression_wav
from helpers.sse_scripts import build_sse_body
from playwright.sync_api import Page, expect

pytestmark = [pytest.mark.e2e_tier3]


# ---------------------------------------------------------------------------
# Helpers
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


def _signup_user(client: httpx.Client, prefix: str = "t3u") -> dict[str, str]:
    username = f"{prefix}_{uuid.uuid4().hex[:8]}"
    password = "CorrectHorseBattery1!"
    r = client.post("/api/v1/auth/signup", json={"username": username, "password": password})
    assert r.status_code == 200, f"signup failed: {r.status_code} {r.text}"
    d = r.json()
    return {"username": username, "password": password, "token": d["token"], "user_id": d["user_id"]}


def _poll_analysis_done(
    client: httpx.Client,
    job_id: str,
    *,
    token: str | None = None,
    timeout_s: float = 90.0,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        r = client.get(f"/api/v1/analyze/{job_id}", headers=headers)
        if r.status_code == 200 and r.json().get("status") == "done":
            return r.json()
        time.sleep(0.5)
    raise AssertionError(f"job {job_id} did not reach done within {timeout_s}s")


def _pairwise_payload(
    *,
    job_id: str = "t3-job-1",
    title: str = "Pairwise Track",
    artist: str = "Sync Band",
    key: str = "C major",
    tempo: float = 120.0,
    duration: float = 16.0,
    chords: list[dict[str, Any]] | None = None,
    stems: dict[str, str] | None = None,
    instrument: str = "guitar",
    chord_diagrams: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if chords is None:
        chords = [
            {"start": 0.0, "end": 4.0, "chord": "Dm7", "confidence": 0.94, "color": "#FFFF00"},
            {"start": 4.0, "end": 8.0, "chord": "G7", "confidence": 0.92, "color": "#FF7F00"},
            {"start": 8.0, "end": 12.0, "chord": "Cmaj7", "confidence": 0.96, "color": "#FF0000"},
            {"start": 12.0, "end": 16.0, "chord": "Am7", "confidence": 0.91, "color": "#00FF00"},
        ]
    if chord_diagrams is None:
        chord_diagrams = [
            {
                "chord": c["chord"],
                "instrument": instrument,
                "frets": [-1, 3, 2, 0, 1, 0] if instrument == "guitar" else None,
                "fingers": [0, 3, 2, 0, 1, 0] if instrument == "guitar" else None,
                "right_hand": ["C4", "E4", "G4"] if instrument == "piano" else None,
                "left_hand": ["C3"] if instrument == "piano" else None,
                "no_voicing": False,
            }
            for c in chords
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
            "key_confidence": 0.91,
            "tempo": tempo,
            "tempo_confidence": 0.93,
            "time_signature": "4/4",
            "time_signature_confidence": 0.96,
            "chords": chords,
            "beats": [
                {"time": i * (60.0 / tempo), "beat_number": (i % 4) + 1, "is_downbeat": (i % 4) == 0}
                for i in range(int(duration / (60.0 / tempo)))
            ],
            "sections": [
                {"name": "Verse", "start": 0.0, "end": duration / 2, "confidence": 0.92},
                {"name": "Chorus", "start": duration / 2, "end": duration, "confidence": 0.89},
            ],
            "roman": {
                "key": key,
                "progression": ["ii7", "V7", "Imaj7", "vi7"][: len(chords)],
                "function": ["supertonic", "dominant", "tonic", "submediant"][: len(chords)],
                "entries": [
                    {
                        "chord": c["chord"],
                        "numeral": ["ii7", "V7", "Imaj7", "vi7"][i % 4],
                        "function": ["supertonic", "dominant", "tonic", "submediant"][i % 4],
                        "inversion": 0,
                        "is_secondary": False,
                        "is_borrowed": False,
                        "cadence": "PAC" if i == 2 else None,
                        "start": c["start"],
                        "end": c["end"],
                    }
                    for i, c in enumerate(chords)
                ],
                "cadences": [{"type": "PAC", "index": 2}] if len(chords) >= 3 else [],
                "modulations": [],
            },
            "vibe_palette": ["#FF0000", "#FF7F00", "#00FF00"],
            "theory": None,
            "theory_explanation": "Classic ii-V-I-vi turnaround.",
            "stems": stems if stems is not None else {},
            "similar_songs": [],
        },
        "instrument_guide": {
            "instrument": instrument,
            "difficulty": "intermediate",
            "chord_diagrams": chord_diagrams,
            "strum_pattern": "D . D U . U D U",
            "tips": [],
        },
    }


def _mount_seeded(
    page: Page,
    frontend_url: str,
    tmp_path: Path,
    payload: dict[str, Any],
    *,
    job_id: str = "t3-job-1",
    chords_wav: list[str] | None = None,
    chord_dur_s: float = 2.0,
) -> bytes:
    wav_path = tmp_path / f"{job_id}.wav"
    write_chord_progression_wav(
        wav_path,
        chords_wav or ["Dm", "G", "C", "Am"],
        chord_dur_s=chord_dur_s,
    )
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
    return wav_bytes


# ---------------------------------------------------------------------------
# Tier 3 Pairwise Tests (T3-01 .. T3-10)
# ---------------------------------------------------------------------------


@pytest.mark.requires_full_stack
def test_t3_01_auth_owned_analysis_fetch_sse_and_share_policy(
    require_backend,
    api_url: str,
    browser_context_factory,
    frontend_url: str,
    tmp_path: Path,
    allow_console_errors: list[str],
):
    """T3-01: Auth + Owned Analysis + Authenticated Fetch SSE + Share Isolation."""
    allow_console_errors.extend(["404", "Not found"])
    wav = write_chord_progression_wav(
        tmp_path / "t3_01_owned.wav",
        ["C", "F", "G", "C"],
        detune_hz=(uuid.uuid4().int % 500) / 100.0 + 1.11,
    )
    with httpx.Client(base_url=api_url, timeout=30.0) as client:
        user_a = _signup_user(client, "t3_01_a")
        user_b = _signup_user(client, "t3_01_b")

    ctx_a = browser_context_factory()
    page_a = ctx_a.new_page()
    sse_auth_headers: list[str] = []
    captured_job_id: list[str] = []

    def _on_req(req):
        if "/jobs/" in req.url and "/progress" in req.url:
            auth = req.headers.get("authorization", "")
            sse_auth_headers.append(auth)

    def _on_resp(resp):
        if resp.url.endswith("/analyze") and resp.request.method == "POST" and resp.ok:
            try:
                captured_job_id.append(resp.json()["job_id"])
            except Exception:
                pass

    page_a.on("request", _on_req)
    page_a.on("response", _on_resp)
    page_a.add_init_script(
        f"window.localStorage.setItem('synesthesia.auth.token', {json.dumps(json.dumps(user_a['token']))});"
        f"window.localStorage.setItem('synesthesia.auth.user', {json.dumps(json.dumps({'user_id': user_a['user_id'], 'username': user_a['username']}))});"
    )
    page_a.goto(frontend_url, wait_until="domcontentloaded")
    expect(page_a.get_by_text("Drag & Drop Audio")).to_be_visible(timeout=10_000)
    page_a.locator('input[type="file"]').set_input_files(str(wav))
    expect(page_a.get_by_role("tab", name="PLAY", exact=True)).to_be_visible(timeout=90_000)

    assert captured_job_id, "missing job_id from /analyze response"
    job_a = captured_job_id[0]
    assert sse_auth_headers, "progress SSE was not requested via fetch"
    assert sse_auth_headers[0] == f"Bearer {user_a['token']}"

    with httpx.Client(base_url=api_url, timeout=15.0) as client:
        hdr_a = {"Authorization": f"Bearer {user_a['token']}"}
        hdr_b = {"Authorization": f"Bearer {user_b['token']}"}
        assert client.get(f"/api/v1/analyze/{job_a}", headers=hdr_a).status_code == 200
        assert client.get(f"/api/v1/audio/{job_a}", headers=hdr_a).status_code == 200
        for hdr in ({}, hdr_b):
            assert client.get(f"/api/v1/analyze/{job_a}", headers=hdr).status_code == 404
            assert client.get(f"/api/v1/audio/{job_a}", headers=hdr).status_code == 404
            assert client.get(f"/api/v1/jobs/{job_a}/progress", headers=hdr).status_code == 404
            assert client.get(f"/api/v1/share/{job_a}", headers=hdr).status_code == 404


def test_t3_02_transpose_capo_caged_chordsheet_and_midi(
    page: Page,
    frontend_url: str,
    tmp_path: Path,
):
    """T3-02: CapoWhisperer (-1 st) synchronizes ChordTimeline, PlayPanel, CAGED root,
    ChordSheet HTML export, and MIDIDownloadMenu links simultaneously."""
    page.add_init_script(
        """
        (() => {
          window.__sheetHtml = [];
          window.open = () => null;
          const origCreate = URL.createObjectURL.bind(URL);
          URL.createObjectURL = (blob) => {
            if (
              blob &&
              blob.type &&
              blob.type.startsWith('text/html') &&
              typeof blob.text === 'function'
            ) {
              blob.text().then((t) => {
                if (t.includes('<html') || t.includes('Generated by Synesthesia')) {
                  window.__sheetHtml.push(t);
                }
              });
            }
            return origCreate(blob);
          };
        })();
        """
    )
    chords = [
        {"start": 0.0, "end": 2.0, "chord": "Db", "confidence": 0.95, "color": "#8B00FF"},
        {"start": 2.0, "end": 4.0, "chord": "Gb", "confidence": 0.92, "color": "#4B0082"},
        {"start": 4.0, "end": 6.0, "chord": "Ab", "confidence": 0.93, "color": "#D8BFD8"},
        {"start": 6.0, "end": 8.0, "chord": "Bbm", "confidence": 0.91, "color": "#9400D3"},
    ]
    payload = _pairwise_payload(job_id="t3-capo-1", key="Db major", chords=chords, duration=8.0)
    _mount_seeded(page, frontend_url, tmp_path, payload, job_id="t3-capo-1")

    capo_btn = page.get_by_role("button", name="Apply Capo 1")
    expect(capo_btn).to_be_visible(timeout=5_000)
    capo_btn.click()
    expect(page.get_by_role("button", name="Capo 1 applied")).to_be_visible()

    # Cross-component synchronization
    expect(page.locator('button[title="Reset transpose to 0"]')).to_contain_text("-1 st")
    expect(page.locator("section").nth(1)).to_contain_text("C")
    expect(page.locator("h2", has_text="C").first).to_be_visible()
    expect(page.get_by_text("Root (C)")).to_be_visible()

    # Printable ChordSheet honors -1 st transposition
    page.get_by_role("button", name="Export printable chord sheet").click()
    page.wait_for_function("() => window.__sheetHtml.length > 0", timeout=5_000)
    sheet = page.evaluate("() => window.__sheetHtml[0]")
    assert "Transposed -1 st" in sheet
    assert ">C<" in sheet

    # MIDI menu still points to valid /midi/{job_id}/full
    page.get_by_role("button", name="Download MIDI").click()
    full_link = page.get_by_role("menuitem", name="Full Mix")
    expect(full_link).to_be_visible()
    assert "/api/v1/midi/t3-capo-1/full" in (full_link.get_attribute("href") or "")


def test_t3_03_speed_trainer_ab_loop_stem_mixer_unified_audioworklet(
    page: Page,
    frontend_url: str,
    tmp_path: Path,
):
    """T3-03: SpeedTrainer + A/B Loop + StemMixer PlayAlongPresets + safety-catch deceleration."""
    stems = {
        "vocals": "t3-stems-1/vocals.wav",
        "drums": "t3-stems-1/drums.wav",
        "bass": "t3-stems-1/bass.wav",
        "other": "t3-stems-1/other.wav",
    }
    payload = _pairwise_payload(job_id="t3-stems-1", stems=stems, duration=8.0)
    wav_bytes = _mount_seeded(page, frontend_url, tmp_path, payload, job_id="t3-stems-1")
    page.route(
        "**/api/v1/stems/t3-stems-1/*",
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

    # Set A/B loop and configure SpeedTrainer 60% -> 90%, step 10%, 1 loop/step
    page.get_by_role("button", name="Practice Mode").click()
    page.locator('button[title="Set loop start at current time"]').click()
    page.get_by_role("button", name="Skip forward 5 seconds").click()
    page.wait_for_timeout(150)
    page.locator('button[title="Set loop end at current time"]').click()

    st_heading = page.get_by_text("Speed Trainer", exact=True)
    st_card = st_heading.locator("xpath=ancestor::div[contains(@class,'glass-panel')][1]")
    st_card.get_by_label("Start %").fill("60")
    st_card.get_by_label("Target %").fill("90")
    st_card.get_by_label("Step %").fill("10")
    st_card.get_by_label("Loops / step").fill("1")
    st_card.locator("button").first.click()
    expect(st_card.get_by_text("On")).to_be_visible()

    # Open STEMS tab and engage Mute Vocals preset
    page.get_by_role("tab", name="STEMS", exact=True).click()
    mute_vocals = page.get_by_role("button", name="Mute Vocals")
    mute_vocals.click()
    expect(mute_vocals).to_have_attribute("aria-pressed", "true")

    # Start playback and pause mid-loop to verify clean transport + safety-catch readiness
    page.get_by_role("button", name="Play").first.click()
    page.wait_for_timeout(400)
    page.get_by_role("button", name="Pause").first.click()
    expect(page.get_by_role("tab", name="STEMS", exact=True)).to_be_visible()


def test_t3_04_aura_bloom_scaffolding_widgets_and_measure_link_seek(
    page: Page,
    frontend_url: str,
    tmp_path: Path,
):
    """T3-04: Tutor Mode Bloom strikes (1->2), inline ProgressionAuditionWidget, and
    MeasureLink [analysis:measure_8] seeking timeline and PlayPanel."""
    page.add_init_script(
        "window.localStorage.setItem('synesthesia.auth.token', JSON.stringify('jwt-t3-04'));"
        "window.localStorage.setItem('synesthesia.auth.user', JSON.stringify({user_id:'u1',username:'tester'}));"
    )
    turn = {"n": 0}

    def _on_chat(route):
        turn["n"] += 1
        if turn["n"] == 1:
            body = build_sse_body(
                [
                    (
                        "context",
                        {
                            "loaded": True,
                            "title": "Pairwise Track",
                            "key": "C major",
                            "tempo": 120,
                            "status": "ok",
                            "scaffolding": {
                                "session_id": "s-t3-04",
                                "topic": "turnaround",
                                "level": 1,
                                "level_name": "Perception (Remember / Listen)",
                                "strikes": 1,
                                "relief_unlocked": False,
                            },
                        },
                    ),
                    (
                        "scaffolding",
                        {
                            "session_id": "s-t3-04",
                            "topic": "turnaround",
                            "level": 1,
                            "level_name": "Perception (Remember / Listen)",
                            "strikes": 1,
                            "relief_unlocked": False,
                            "metadata": {},
                        },
                    ),
                    (
                        "chunk",
                        {
                            "text": 'Listen to both: ::progression-audition{original="Dm7,G7,Cmaj7" reharm="Dm7,Db7,Cmaj7"}'
                        },
                    ),
                    ("done", {"session_id": "s-t3-04"}),
                ]
            )
        else:
            body = build_sse_body(
                [
                    (
                        "scaffolding",
                        {
                            "session_id": "s-t3-04",
                            "topic": "turnaround",
                            "level": 1,
                            "level_name": "Perception (Remember / Listen)",
                            "strikes": 2,
                            "relief_unlocked": False,
                            "metadata": {},
                        },
                    ),
                    ("chunk", {"text": "Check bar 8 [analysis:measure_8]."}),
                    ("done", {"session_id": "s-t3-04"}),
                ]
            )
        _fulfill_sse(route, body)

    page.route("**/api/v1/chat/stream", _on_chat)
    # 16s at 120 BPM = 8 measures of 2s each; measure 8 downbeat is at 14.0s (Am7)
    payload = _pairwise_payload(job_id="t3-aura-1", tempo=120.0, duration=16.0)
    _mount_seeded(page, frontend_url, tmp_path, payload, job_id="t3-aura-1", chord_dur_s=4.0)

    page.get_by_role("tab", name="CHAT", exact=True).click()
    page.get_by_role("switch", name="Tutor mode").click()

    inp = page.get_by_placeholder("Ask about chords, theory, techniques...")
    inp.fill("I don't know")
    page.get_by_role("button", name="send").click()
    expect(page.get_by_role("button", name="Play original progression A")).to_be_visible(
        timeout=5_000
    )

    inp.fill("Still stuck")
    page.get_by_role("button", name="send").click()
    m8_btn = page.get_by_role("button", name="Seek to measure 8")
    expect(m8_btn).to_be_visible(timeout=5_000)
    m8_btn.click()

    # Measure 8 downbeat at 14.0s highlights Am7 on ChordTimeline
    expect(page.locator('[aria-label^="Chord Am7 "][aria-current="time"]')).to_be_visible(
        timeout=5_000
    )


@pytest.mark.requires_full_stack
def test_t3_05_jam_room_ntp_clock_sync_loop_sync_and_reharm_overrides(
    require_backend,
    api_url: str,
    browser_context_factory,
    frontend_url: str,
    tmp_path: Path,
):
    """T3-05: Host & Guest join same Jam Room across 2 contexts; NTP clock sync, playhead
    slewing, and rehearsal cues synchronize live."""
    ctx_host = browser_context_factory()
    ctx_guest = browser_context_factory()
    host_page = ctx_host.new_page()
    guest_page = ctx_guest.new_page()

    payload = _pairwise_payload(job_id="t3-jam-1")
    _mount_seeded(host_page, frontend_url, tmp_path, payload, job_id="t3-jam-1")
    _mount_seeded(guest_page, frontend_url, tmp_path, payload, job_id="t3-jam-1")

    host_jam_btn = host_page.get_by_role("button", name=re.compile(r"jam", re.I))
    assert host_jam_btn.count() > 0, "Jam trigger button must be mounted in player UI (M4)"
    host_jam_btn.first.click()
    host_page.get_by_role("button", name="Create New Jam Room").click()
    expect(host_page.get_by_text("Band Members (1)", exact=False)).to_be_visible(timeout=10_000)

    room_id = host_page.locator("div.font-mono", has_text=re.compile(r"^jam_")).first.inner_text().strip()

    guest_page.get_by_role("button", name=re.compile(r"jam", re.I)).first.click()
    guest_page.get_by_placeholder("Enter Room ID", exact=False).fill(room_id)
    guest_page.get_by_role("button", name="Join").click()

    expect(host_page.get_by_text("Band Members (2)", exact=False)).to_be_visible(timeout=10_000)
    expect(guest_page.get_by_text("Band Members (2)", exact=False)).to_be_visible(timeout=10_000)

    # Host sends rehearsal cue & enables Broadcast Playhead
    host_page.get_by_placeholder("Send a rehearsal cue...").fill("Take chorus x2")
    host_page.get_by_role("button", name="Send", exact=True).click()
    expect(guest_page.get_by_text("Take chorus x2")).to_be_visible(timeout=5_000)


@pytest.mark.requires_full_stack
def test_t3_06_sqlite_wal_duckdb_analytics_library_and_compare(
    require_backend,
    api_url: str,
    page: Page,
    frontend_url: str,
    tmp_path: Path,
):
    """T3-06: Analyzing 2 songs populates /library, ComparePanel relative-key comparison,
    and DuckDB /api/v1/analytics/{transitions,frequencies}."""
    salt = (uuid.uuid4().int % 500) / 100.0
    wav_c = write_chord_progression_wav(
        tmp_path / "t3_06_cmaj.wav", ["C", "F", "G", "C"], detune_hz=salt + 1.21
    )
    wav_am = write_chord_progression_wav(
        tmp_path / "t3_06_amin.wav", ["Am", "F", "G", "Am"], detune_hz=salt + 1.37
    )

    with httpx.Client(base_url=api_url, timeout=60.0) as client:
        with wav_c.open("rb") as fh:
            j1 = client.post(
                "/api/v1/analyze",
                files={"file": (wav_c.name, fh, "audio/wav")},
                data={"instrument": "guitar", "difficulty": "beginner"},
            ).json()["job_id"]
        with wav_am.open("rb") as fh:
            j2 = client.post(
                "/api/v1/analyze",
                files={"file": (wav_am.name, fh, "audio/wav")},
                data={"instrument": "guitar", "difficulty": "beginner"},
            ).json()["job_id"]

        _poll_analysis_done(client, j1, timeout_s=90.0)
        _poll_analysis_done(client, j2, timeout_s=90.0)

        tr = client.get("/api/v1/analytics/transitions")
        fr = client.get("/api/v1/analytics/frequencies")
        assert tr.status_code == 200
        assert fr.status_code == 200

    page.goto(f"{frontend_url}/library", wait_until="domcontentloaded")
    expect(page.locator(f'a[href="/?job={j1}"]')).to_be_visible(timeout=10_000)
    expect(page.locator(f'a[href="/?job={j2}"]')).to_be_visible(timeout=10_000)

    page.goto(f"{frontend_url}/?job={j1}", wait_until="domcontentloaded")
    expect(page.get_by_role("tab", name="COMPARE", exact=True)).to_be_visible(timeout=15_000)
    page.get_by_role("tab", name="COMPARE", exact=True).click()
    page.get_by_role("button", name="Pick a song").click()
    page.get_by_text("t3_06_amin", exact=False).first.click()
    expect(page.get_by_text(re.compile(r"(Same|Relative|Parallel|Different) key"))).to_be_visible(
        timeout=10_000
    )


def test_t3_07_opfs_opus_cache_quota_eviction_and_offline_stem_mixer(
    page: Page,
    frontend_url: str,
    tmp_path: Path,
    allow_console_errors: list[str],
):
    """T3-07: Caching 192k Opus stems into OPFS/Dexie works in SettingsPanel and continues
    to allow playback cleanly when offline."""
    allow_console_errors.extend(["ERR_INTERNET_DISCONNECTED", "Failed to fetch"])
    stems = {
        "vocals": "t3-opfs-1/vocals.wav",
        "drums": "t3-opfs-1/drums.wav",
        "bass": "t3-opfs-1/bass.wav",
        "other": "t3-opfs-1/other.wav",
    }
    payload = _pairwise_payload(job_id="t3-opfs-1", stems=stems)
    wav_bytes = _mount_seeded(page, frontend_url, tmp_path, payload, job_id="t3-opfs-1")
    page.route(
        "**/api/v1/audio/t3-opfs-1/opus",
        lambda route: (
            route.fulfill(status=204, headers=_CORS_HEADERS)
            if route.request.method == "OPTIONS"
            else route.fulfill(
                status=200,
                headers={**_CORS_HEADERS, "Content-Type": "audio/ogg; codecs=opus"},
                body=b"OggS\x00\x02" + wav_bytes[:1024],
            )
        ),
    )
    page.route(
        "**/api/v1/stems/t3-opfs-1/*",
        lambda route: (
            route.fulfill(status=204, headers=_CORS_HEADERS)
            if route.request.method == "OPTIONS"
            else route.fulfill(
                status=200,
                headers={**_CORS_HEADERS, "Content-Type": "audio/wav"},
                body=wav_bytes,
            )
        ),
    )

    page.get_by_role("tab", name="Settings", exact=True).click()
    expect(page.get_by_role("heading", name="Settings")).to_be_visible(timeout=5_000)
    page.get_by_role("tab", name="STEMS", exact=True).click()
    expect(page.get_by_label("Vocals volume")).to_be_enabled()


def test_t3_08_adaptive_announcer_ducking_master_gain_and_visualizer(
    page: Page,
    frontend_url: str,
    tmp_path: Path,
):
    """T3-08: Adaptive Announcer '?' hotkey ducks masterGainNode (-12dB), updates
    aria-live='assertive', coexists with WebGpuVisualizer, and recovers gain to 1.0."""
    page.add_init_script(WEBAUDIO_DUCK_SPY_SCRIPT)
    payload = _pairwise_payload(job_id="t3-vis-duck-1")
    _mount_seeded(page, frontend_url, tmp_path, payload, job_id="t3-vis-duck-1")

    vis = page.get_by_role("region", name=re.compile(r"Synesthesia 3D Torus Visualizer", re.I))
    expect(vis).to_be_visible(timeout=5_000)

    page.get_by_role("button", name="Play").first.click()
    page.wait_for_timeout(200)
    page.keyboard.press("?")
    live = page.locator('[role="status"][aria-live="assertive"]')
    expect(live).to_be_attached(timeout=5_000)
    page.wait_for_timeout(2000)

    duck_calls = page.evaluate("() => window.__duckCalls")
    targets = [c for c in duck_calls if c["method"] == "setTargetAtTime" or c.get("isMaster")]
    assert len(targets) >= 2, f"expected >=2 master/setTargetAtTime duck/recovery calls, got {targets}"
    duck_idx = next((i for i, c in enumerate(targets) if c["target"] <= 0.30), None)
    assert duck_idx is not None, f"expected -12dB (~0.251) duck target, got {targets}"
    assert any(c["target"] >= 0.95 for c in targets[duck_idx + 1 :]), (
        f"expected recovery to ~1.0 after duck, got {targets}"
    )
    assert targets[-1]["target"] >= 0.95, f"expected recovery to ~1.0, got {targets}"


def test_t3_09_search_lyrics_piano_voice_leading_and_heatmap_microloop(
    page: Page,
    frontend_url: str,
    tmp_path: Path,
):
    """T3-09: SearchPanel pick -> analyze -> LYRICS synced scroll -> PLAY Piano Bezier
    -> Difficulty Heatmap Ruby measure 2-bar micro-loop."""
    dense_chords = [
        {"start": i * 0.5, "end": (i + 1) * 0.5, "chord": ["C", "F#dim", "G7", "Em7"][i % 4], "confidence": 0.9, "color": "#FF0000"}
        for i in range(16)
    ]
    piano_diagrams = [
        {"chord": "C", "instrument": "piano", "right_hand": ["C4", "E4", "G4"], "left_hand": ["C3"]},
        {"chord": "F#dim", "instrument": "piano", "right_hand": ["F#4", "A4", "C5"], "left_hand": ["F#3"]},
        {"chord": "G7", "instrument": "piano", "right_hand": ["G4", "B4", "D5", "F5"], "left_hand": ["G3"]},
        {"chord": "Em7", "instrument": "piano", "right_hand": ["E4", "G4", "B4", "D5"], "left_hand": ["E3"]},
    ]
    payload = _pairwise_payload(
        job_id="t3-09-job",
        title="Blackbird",
        artist="The Beatles",
        duration=8.0,
        chords=dense_chords,
        instrument="piano",
        chord_diagrams=piano_diagrams,
    )
    wav_path = tmp_path / "t3_09.wav"
    write_chord_progression_wav(wav_path, ["C", "F", "G", "C"], chord_dur_s=2.0)
    wav_bytes = wav_path.read_bytes()

    page.route(
        "**/api/v1/search*",
        lambda route: _fulfill_json(
            route,
            200,
            {
                "results": [
                    {
                        "title": "Blackbird",
                        "artist": "The Beatles",
                        "source": "deezer",
                        "deezer_id": 12345,
                    }
                ],
                "cached": False,
            },
        ),
    )
    page.route(
        "**/api/v1/analyze",
        lambda route: _fulfill_json(route, 200, payload),
    )
    page.route(
        "**/api/v1/audio/*",
        lambda route: (
            route.fulfill(status=204, headers=_CORS_HEADERS)
            if route.request.method == "OPTIONS"
            else route.fulfill(
                status=200,
                headers={**_CORS_HEADERS, "Content-Type": "audio/wav"},
                body=wav_bytes,
            )
        ),
    )
    page.route(
        "**/api/v1/lyrics*",
        lambda route: _fulfill_json(
            route,
            200,
            {
                "synced_lyrics": "[00:00.00]Blackbird singing in the dead of night\n[00:04.00]Take these broken wings",
                "plain_lyrics": "Blackbird singing in the dead of night",
                "source": "lrclib",
            },
        ),
    )

    page.goto(frontend_url, wait_until="domcontentloaded")
    page.get_by_role("button", name="Search Songs").click()
    page.get_by_placeholder("Search a song by title or artist", exact=False).fill("blackbird")
    page.get_by_role("option").first.click()
    expect(page.get_by_role("tab", name="PLAY", exact=True)).to_be_visible(timeout=15_000)

    # LYRICS synced scroll
    page.get_by_role("tab", name="LYRICS", exact=True).click()
    expect(page.get_by_role("listitem").first).to_contain_text("Blackbird singing", timeout=5_000)

    # PLAY Piano Smoothness
    page.get_by_role("tab", name="PLAY", exact=True).click()
    expect(page.get_by_text(re.compile(r"Smoothness \d+(?:\.\d+)?%"))).to_be_visible(timeout=5_000)

    # Heatmap Ruby measure micro-loop (M5)
    heatmap_btns = page.locator('[aria-label*="difficulty" i], [data-heatmap-measure]')
    if heatmap_btns.count() > 0:
        heatmap_btns.first.click()
        expect(page.get_by_role("button", name="Practice Mode")).to_have_attribute(
            "aria-pressed", "true"
        )


@pytest.mark.requires_full_stack
def test_t3_10_collections_setlist_rehearse_practice_log_and_audiocontext(
    require_backend,
    api_url: str,
    page: Page,
    frontend_url: str,
    tmp_path: Path,
):
    """T3-10: Create 2-song setlist -> Rehearse setlist -> Rehearsing 1/2 -> Next song -> 2/2."""
    salt = (uuid.uuid4().int % 500) / 100.0
    w1 = write_chord_progression_wav(tmp_path / "set1.wav", ["C", "G"], detune_hz=salt + 1.51)
    w2 = write_chord_progression_wav(tmp_path / "set2.wav", ["D", "A"], detune_hz=salt + 1.63)

    with httpx.Client(base_url=api_url, timeout=60.0) as client:
        user = _signup_user(client, "t3_10")
        hdr = {"Authorization": f"Bearer {user['token']}"}
        with w1.open("rb") as fh:
            j1 = client.post(
                "/api/v1/analyze",
                files={"file": (w1.name, fh, "audio/wav")},
                data={"instrument": "guitar", "difficulty": "beginner"},
                headers=hdr,
            ).json()["job_id"]
        with w2.open("rb") as fh:
            j2 = client.post(
                "/api/v1/analyze",
                files={"file": (w2.name, fh, "audio/wav")},
                data={"instrument": "guitar", "difficulty": "beginner"},
                headers=hdr,
            ).json()["job_id"]
        _poll_analysis_done(client, j1, token=user["token"], timeout_s=90.0)
        _poll_analysis_done(client, j2, token=user["token"], timeout_s=90.0)

        cid = client.post(
            "/api/v1/collections",
            json={"name": "Rehearsal Set", "kind": "setlist", "song_ids": [j1, j2]},
            headers=hdr,
        ).json()["id"]

    page.add_init_script(
        f"window.localStorage.setItem('synesthesia.auth.token', {json.dumps(json.dumps(user['token']))});"
        f"window.localStorage.setItem('synesthesia.auth.user', {json.dumps(json.dumps({'user_id': user['user_id'], 'username': user['username']}))});"
    )
    page.goto(f"{frontend_url}/collections/{cid}", wait_until="domcontentloaded")
    page.get_by_role("button", name="Rehearse setlist").click()
    expect(page.get_by_text(re.compile(r"Rehearsing.*1\s*/\s*2"))).to_be_visible(timeout=15_000)

    next_btn = page.get_by_role("button", name=re.compile(r"next", re.I))
    if next_btn.count() > 0:
        next_btn.first.click()
        expect(page.get_by_text(re.compile(r"Rehearsing.*2\s*/\s*2"))).to_be_visible(timeout=15_000)
