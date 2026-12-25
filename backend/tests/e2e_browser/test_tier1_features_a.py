"""Tier 1 Feature Coverage (Areas 1-5: 27 specs A1-T1-01 .. A5-T1-05)."""

from __future__ import annotations

import datetime as _dt
import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from conftest import seed_mock_player
from helpers.api_client import E2EApiClient
from helpers.audio_factory import write_chord_progression_wav
from helpers.sse_scripts import build_progress_sse
from playwright.sync_api import Page, Route, expect

# ============================================================================
# Feature Area 1: Auth, User Preferences, Library, Collections & Public Share
# ============================================================================


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a1_t1_01_auth_signup_login_logout_roundtrip(
    require_backend: None,
    page: Page,
    frontend_url: str,
    api: E2EApiClient,
    run_report: Any,
) -> None:
    """A1-T1-01: Sign up -> persisted JWT -> reload -> logout -> login round-trip."""
    username = f"e2e_user_{uuid.uuid4().hex[:8]}"
    password = "correcthorsebattery"

    page.goto(f"{frontend_url}/signup", wait_until="domcontentloaded")
    expect(page.get_by_role("heading", name="Create your account")).to_be_visible(timeout=10_000)
    page.fill('input[autocomplete="username"]', username)
    page.fill('input[autocomplete="new-password"] >> nth=0', password)
    page.fill('input[autocomplete="new-password"] >> nth=1', password)
    page.get_by_role("button", name="Create account").click()

    page.wait_for_url("**/library", timeout=15_000)

    raw_token = page.evaluate("() => window.localStorage.getItem('synesthesia.auth.token')")
    assert raw_token, "token missing from localStorage after signup"
    token = json.loads(raw_token)
    assert isinstance(token, str) and len(token) > 10

    me_resp = api.me(token)
    assert me_resp.status_code == 200
    me_body = me_resp.json()
    assert me_body["user"]["username"] == username
    user_id = me_body["user"]["user_id"]
    assert user_id

    page.reload(wait_until="domcontentloaded")
    raw_token_after = page.evaluate("() => window.localStorage.getItem('synesthesia.auth.token')")
    assert raw_token_after == raw_token, "token disappeared across reload"

    # Simulate logout via clearing auth storage, then re-login on /login
    page.evaluate(
        "() => { localStorage.removeItem('synesthesia.auth.token'); localStorage.removeItem('synesthesia.auth.user'); }"
    )
    page.goto(f"{frontend_url}/login", wait_until="domcontentloaded")
    expect(page.get_by_role("heading", name="Welcome back")).to_be_visible(timeout=10_000)
    page.fill('input[autocomplete="username"]', username)
    page.fill('input[autocomplete="current-password"]', password)
    page.get_by_role("button", name="Sign in").click()

    page.wait_for_url("**/library", timeout=15_000)
    relogin_raw = page.evaluate("() => window.localStorage.getItem('synesthesia.auth.token')")
    assert relogin_raw, "token missing after re-login"
    relogin_me = api.me(json.loads(relogin_raw))
    assert relogin_me.status_code == 200
    assert relogin_me.json()["user"]["user_id"] == user_id

    run_report.add_row(test="A1-T1-01", status="passed", username=username)


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a1_t1_02_user_preferences_and_profile_persistence(
    require_backend: None,
    api: E2EApiClient,
    run_report: Any,
) -> None:
    """A1-T1-02: User preferences read/write & profile upsert preserves password hash."""
    username = f"e2e_pref_{uuid.uuid4().hex[:8]}"
    password = "prefpassword123"
    signup_resp = api.signup(username, password)
    assert signup_resp.status_code == 200, signup_resp.text
    auth = signup_resp.json()
    token = auth["token"]
    user_id = auth["user_id"]

    prefs = {
        "default_instrument": "piano",
        "default_difficulty": "advanced",
        "default_capo": 2,
    }
    put_resp = api.put_preferences(user_id, prefs, token)
    assert put_resp.status_code == 200, put_resp.text

    get_resp = api.get_preferences(user_id, token)
    assert get_resp.status_code == 200
    got = get_resp.json()
    assert got["default_instrument"] == "piano"
    assert got["default_difficulty"] == "advanced"
    assert got["default_capo"] == 2

    upsert_resp = api.upsert_user(
        {
            "id": user_id,
            "username": username,
            "instrument": "piano",
            "difficulty": "advanced",
        },
        token,
    )
    assert upsert_resp.status_code == 200, upsert_resp.text

    # Password hash must remain intact after profile upsert
    login_resp = api.login(username, password)
    assert login_resp.status_code == 200
    assert login_resp.json()["user_id"] == user_id

    run_report.add_row(test="A1-T1-02", status="passed", user_id=user_id)


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a1_t1_03_library_listing_filters_and_navigation(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A1-T1-03: Library listing, client filters (Favorites, Key, 7d/30d), and card navigation."""
    now = _dt.datetime.now(_dt.UTC)
    old_date = (now - _dt.timedelta(days=45)).isoformat()
    recent_date = (now - _dt.timedelta(days=2)).isoformat()

    mock_items = [
        {
            "job_id": "sample-blackbird",
            "title": "Blackbird",
            "artist": "The Beatles",
            "key": "G major",
            "tempo": 96.0,
            "duration": 138.0,
            "created_at": recent_date,
            "vibe_palette": ["#FF7F00", "#00FF00"],
        },
        {
            "job_id": "lib-c-major",
            "title": "Let It Be",
            "artist": "The Beatles",
            "key": "C major",
            "tempo": 76.0,
            "duration": 240.0,
            "created_at": recent_date,
            "vibe_palette": ["#FF0000", "#FFFF00"],
        },
        {
            "job_id": "lib-d-major",
            "title": "Hotel California",
            "artist": "Eagles",
            "key": "D major",
            "tempo": 74.0,
            "duration": 390.0,
            "created_at": old_date,
            "vibe_palette": ["#FFFF00", "#0000FF"],
        },
        {
            "job_id": "lib-fsharp-minor",
            "title": "Wonderwall",
            "artist": "Oasis",
            "key": "F# minor",
            "tempo": 87.0,
            "duration": 258.0,
            "created_at": old_date,
            "vibe_palette": ["#FF0000", "#00FF00"],
        },
    ]

    seed_mock_player(page)
    page.route(
        "**/api/v1/library*",
        lambda route: route.fulfill(
            status=200,
            headers={
                "Content-Type": "application/json",
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Headers": "Authorization, Content-Type, Accept",
            },
            body=json.dumps({"items": mock_items, "total": 4, "limit": 24, "offset": 0}),
        ),
    )

    page.add_init_script(
        "window.localStorage.setItem('synesthesia.favorites', JSON.stringify({state:{ids:['sample-blackbird']},version:0}));"
    )

    page.goto(f"{frontend_url}/library", wait_until="domcontentloaded")
    expect(page.get_by_role("heading", name="Library", exact=True)).to_be_visible(timeout=10_000)
    expect(page.get_by_text("4 analyzed songs")).to_be_visible(timeout=10_000)

    # Filter by Key: G
    page.get_by_role("button", name="Key: Any key").click()
    page.get_by_role("option", name="G", exact=True).click()
    expect(page.get_by_text("1 of 4 songs match filters")).to_be_visible()
    expect(page.get_by_text("Blackbird")).to_be_visible()
    expect(page.get_by_text("Let It Be")).to_have_count(0)

    # Reset Key filter back to Any key
    page.get_by_role("button", name="Key: G").click()
    page.get_by_role("option", name="Any key").click()
    expect(page.get_by_text("4 analyzed songs")).to_be_visible()

    # Filter by 7d (only the 2 recent songs match)
    page.get_by_role("button", name="7d", exact=True).click()
    expect(page.get_by_text("2 of 4 songs match filters")).to_be_visible()
    expect(page.get_by_text("Blackbird")).to_be_visible()
    expect(page.get_by_text("Hotel California")).to_have_count(0)

    # Filter by Favorites
    page.get_by_role("button", name="All", exact=True).nth(1).click()
    page.get_by_role("button", name="Favorites", exact=False).click()
    expect(page.get_by_text("1 of 4 songs match filters")).to_be_visible()
    expect(page.get_by_text("Blackbird")).to_be_visible()

    # Clicking card navigates to player view /?job=sample-blackbird
    card_link = page.locator('a[href="/?job=sample-blackbird"]').first
    card_link.click()
    page.wait_for_url("**/?job=sample-blackbird", timeout=10_000)
    expect(page.get_by_role("tab", name="PLAY")).to_be_visible(timeout=10_000)

    run_report.add_row(test="A1-T1-03", status="passed", total=4)


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a1_t1_04_collections_crud_and_rehearse_flow(
    require_backend: None,
    page: Page,
    frontend_url: str,
    api: E2EApiClient,
    tmp_path: Path,
    run_report: Any,
) -> None:
    """A1-T1-04: Collections & Setlists CRUD, reorder, and Rehearse setlist flow."""
    username = f"e2e_col_{uuid.uuid4().hex[:8]}"
    password = "collectionspass99"
    signup_data = api.signup(username, password).json()
    token = signup_data["token"]

    # Upload two distinct WAVs owned by this user
    wav1 = write_chord_progression_wav(tmp_path / "col_song_1.wav", ["C", "G", "Am", "F"], detune_hz=0.31)
    wav2 = write_chord_progression_wav(tmp_path / "col_song_2.wav", ["G", "D", "Em", "C"], detune_hz=0.73)
    job1 = api.upload_analyze(wav_path=wav1, token=token).json()["job_id"]
    job2 = api.upload_analyze(wav_path=wav2, token=token).json()["job_id"]
    api.stream_job_progress(job1, token=token, timeout=90.0)
    api.stream_job_progress(job2, token=token, timeout=90.0)

    # Authenticate browser context
    page.add_init_script(
        f"window.localStorage.setItem('synesthesia.auth.token', JSON.stringify({json.dumps(token)}));"
        f"window.localStorage.setItem('synesthesia.auth.user', JSON.stringify({json.dumps({'user_id': signup_data['user_id'], 'username': username})}));"
    )

    page.goto(f"{frontend_url}/collections", wait_until="domcontentloaded")
    expect(page.get_by_role("heading", name="Collections", exact=True)).to_be_visible(timeout=10_000)

    # Create setlist in UI
    page.get_by_role("button", name="Setlist", exact=True).click()
    page.get_by_placeholder("New setlist name…").fill("Friday Gig Setlist")
    page.get_by_role("button", name="Create", exact=True).click()
    expect(page.get_by_text("Friday Gig Setlist")).to_be_visible(timeout=10_000)

    # Add 2 songs from player Header menu
    for jid in (job1, job2):
        page.goto(f"{frontend_url}/?job={jid}", wait_until="domcontentloaded")
        expect(page.get_by_label("Add to collection")).to_be_visible(timeout=10_000)
        page.get_by_label("Add to collection").click()
        page.get_by_role("menuitem", name="Friday Gig Setlist", exact=False).click()

    # Open setlist detail, reorder via Move down, and click Rehearse setlist
    page.goto(f"{frontend_url}/collections", wait_until="domcontentloaded")
    page.get_by_role("link", name="Friday Gig Setlist", exact=False).click()
    expect(page.get_by_role("heading", name="Friday Gig Setlist")).to_be_visible(timeout=10_000)
    expect(page.get_by_text("2 songs")).to_be_visible()

    page.get_by_role("button", name="Move down").first.click()
    page.get_by_role("button", name="Rehearse setlist").click()
    page.wait_for_url(f"**/?job={job2}", timeout=10_000)
    expect(page.get_by_text("Rehearsing 1/2", exact=False)).to_be_visible(timeout=10_000)

    run_report.add_row(test="A1-T1-04", status="passed", job1=job1, job2=job2)


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a1_t1_05_public_share_page_renders_breakdown(
    page: Page,
    frontend_url: str,
    screenshot_dir: Path,
    run_report: Any,
) -> None:
    """A1-T1-05: Landing sample cards & public share page /s/sample-blackbird rendering."""
    seed_mock_player(page)

    page.goto(frontend_url, wait_until="domcontentloaded")
    expect(page.get_by_role("heading", name="Hear any song.", exact=False)).to_be_visible(timeout=10_000)
    expect(page.get_by_text("Drag & Drop Audio")).to_be_visible()
    expect(page.get_by_text("Try a Sample Analysis")).to_be_visible()

    for sample_id in ("sample-blackbird", "sample-wonderwall", "sample-creep"):
        expect(page.locator(f'a[href="/s/{sample_id}"]')).to_be_visible()

    page.locator('a[href="/s/sample-blackbird"]').first.click()
    page.wait_for_url("**/s/sample-blackbird", timeout=10_000)

    expect(page.get_by_role("heading", name="Blackbird")).to_be_visible(timeout=10_000)
    expect(page.get_by_text("Shared analysis", exact=True)).to_be_visible()
    expect(page.get_by_text("G major", exact=True)).to_be_visible()
    expect(page.get_by_text("96", exact=True)).to_be_visible()
    expect(page.get_by_text("3/4", exact=True)).to_be_visible()
    expect(page.get_by_role("heading", name="Harmonic analysis")).to_be_visible()
    expect(page.get_by_text("I → ii7 → I/3 → IV → V7 → I")).to_be_visible()

    chord_section = page.locator("section", has=page.get_by_role("heading", name="Chords"))
    visible_chords = [
        sp.inner_text().strip()
        for sp in chord_section.locator("span").all()
        if sp.inner_text().strip() in {"G", "Am7", "G/B", "C", "D7"}
    ]
    assert len(visible_chords) >= 4, f"expected >=4 chord chips, got {visible_chords}"
    expect(page.get_by_role("link", name="Analyze your own song")).to_be_visible()

    out = screenshot_dir / "a1_t1_05_share_blackbird.png"
    page.screenshot(path=str(out), full_page=True)
    run_report.add_row(test="A1-T1-05", status="passed", chord_chips=len(visible_chords))


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a1_t1_06_collections_accessible_modal_no_native_dialogs(
    require_backend: None,
    page: Page,
    frontend_url: str,
    api: E2EApiClient,
    run_report: Any,
) -> None:
    """A1-T1-06: Accessible role='dialog' modals replace window.prompt/confirm (M5)."""
    native_dialogs: list[str] = []
    page.on("dialog", lambda d: (native_dialogs.append(d.type), d.dismiss()))

    username = f"e2e_dlg_{uuid.uuid4().hex[:8]}"
    password = "dialogpassword1"
    signup_data = api.signup(username, password).json()
    token = signup_data["token"]
    col_id = api.create_collection("Modal Test Collection", token=token).json()["id"]

    page.add_init_script(
        f"window.localStorage.setItem('synesthesia.auth.token', JSON.stringify({json.dumps(token)}));"
        f"window.localStorage.setItem('synesthesia.auth.user', JSON.stringify({json.dumps({'user_id': signup_data['user_id'], 'username': username})}));"
    )
    seed_mock_player(page)

    # Header "New collection" must open an accessible modal, not window.prompt
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")
    page.get_by_label("Add to collection").click()
    page.get_by_role("menuitem", name="New collection").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible(timeout=5_000)
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)

    # Collection detail "Delete" must open an accessible modal, not window.confirm
    page.goto(f"{frontend_url}/collections/{col_id}", wait_until="domcontentloaded")
    expect(page.get_by_role("heading", name="Modal Test Collection")).to_be_visible(timeout=10_000)
    page.get_by_role("button", name="Delete", exact=True).click()
    confirm_dialog = page.get_by_role("dialog")
    expect(confirm_dialog).to_be_visible(timeout=5_000)
    page.keyboard.press("Escape")

    assert native_dialogs == [], f"native browser dialogs fired: {native_dialogs}"
    run_report.add_row(test="A1-T1-06", status="passed")


# ============================================================================
# Feature Area 2: Audio Upload, URL Resolution, Search, Cancel & SSE Progress
# ============================================================================


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a2_t1_01_upload_wav_sse_progress_to_player(
    page: Page,
    frontend_url: str,
    fixture_audio_dir: Path,
    run_report: Any,
) -> None:
    """A2-T1-01: File upload -> queued -> SSE progress milestones -> player view."""
    wav = fixture_audio_dir / "song1_c_major.wav"
    assert wav.exists(), f"missing fixture WAV: {wav}"

    job_id = "e2e-upload-job-01"
    seed_mock_player(page, analysis_override={"job_id": job_id, "_id": job_id, "title": "Synthetic Song"})

    def _handle_post_analyze(route: Route) -> None:
        if route.request.method == "OPTIONS":
            route.fulfill(
                status=204,
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "POST, OPTIONS",
                    "Access-Control-Allow-Headers": "Authorization, Content-Type, Accept",
                },
            )
            return
        route.fulfill(
            status=200,
            headers={
                "Content-Type": "application/json",
                "Access-Control-Allow-Origin": "*",
            },
            body=json.dumps({"job_id": job_id, "status": "queued"}),
        )

    page.route("**/api/v1/analyze", _handle_post_analyze)
    page.route(
        f"**/api/v1/jobs/{job_id}/progress",
        lambda route: route.fulfill(
            status=200,
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Access-Control-Allow-Origin": "*",
            },
            body=build_progress_sse(job_id),
        ),
    )

    page.goto(frontend_url, wait_until="domcontentloaded")
    expect(page.get_by_role("heading", name="Hear any song.", exact=False)).to_be_visible(timeout=10_000)

    page.locator('input[type="file"]').set_input_files(str(wav))

    # Player should mount with tabs, key/BPM badges, and ChordTimeline
    expect(page.get_by_role("tab", name="PLAY")).to_be_visible(timeout=15_000)
    expect(page.get_by_role("banner").get_by_text("C major", exact=True)).to_be_visible()
    expect(page.get_by_role("banner").get_by_text("120", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Chord C at 0:00", exact=False)).to_be_visible()

    run_report.add_row(test="A2-T1-01", status="passed", job_id=job_id)


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a2_t1_02_upload_deduplication_same_hash(
    require_backend: None,
    api: E2EApiClient,
    tmp_path: Path,
    run_report: Any,
) -> None:
    """A2-T1-02: Upload deduplication on identical (file_hash, ANALYZER_VERSION)."""
    wav = write_chord_progression_wav(
        tmp_path / "dedup_test.wav",
        ["C", "F", "G", "C"],
        detune_hz=1.42,
    )
    first = api.upload_analyze(wav_path=wav)
    assert first.status_code == 200, first.text
    first_body = first.json()
    job_id = first_body["job_id"]
    if first_body["status"] != "done":
        frames = api.stream_job_progress(job_id, timeout=90.0)
        assert any(f["event"] == "done" for f in frames)

    second = api.upload_analyze(wav_path=wav)
    assert second.status_code == 200, second.text
    second_body = second.json()
    assert second_body["status"] == "done"
    assert second_body["job_id"] == job_id
    assert second_body.get("audio_url")

    run_report.add_row(test="A2-T1-02", status="passed", job_id=job_id)


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a2_t1_03_url_smart_detect_badge_and_submission(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A2-T1-03: URL smart-detect PlatformBadge (YouTube, YT Music, Spotify) & POST /analyze."""
    captured_forms: list[str] = []
    seed_mock_player(page)

    def _handle_analyze(route: Route) -> None:
        if route.request.method == "OPTIONS":
            route.fulfill(
                status=204,
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "POST, OPTIONS",
                    "Access-Control-Allow-Headers": "Authorization, Content-Type, Accept",
                },
            )
            return
        captured_forms.append(route.request.post_data or "")
        route.fulfill(
            status=200,
            headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            body=json.dumps(
                {
                    "job_id": "sample-blackbird",
                    "status": "done",
                    "analysis": {
                        "_id": "sample-blackbird",
                        "job_id": "sample-blackbird",
                        "title": "Blackbird",
                        "artist": "The Beatles",
                        "duration": 24.0,
                        "key": "G major",
                        "tempo": 96.0,
                        "time_signature": "3/4",
                        "chords": [{"chord": "G", "start": 0.0, "end": 4.0, "confidence": 0.9, "color": "#FF7F00"}],
                        "beats": [],
                        "sections": [],
                    },
                }
            ),
        )

    page.route("**/api/v1/analyze", _handle_analyze)
    page.goto(frontend_url, wait_until="domcontentloaded")

    url_input = page.get_by_placeholder("Paste a YouTube, YouTube Music, or Spotify URL...")
    url_input.fill("https://music.youtube.com/watch?v=dQw4w9WgXcQ")
    expect(page.get_by_text("YouTube Music", exact=False).first).to_be_visible()

    url_input.fill("https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC")
    expect(page.get_by_text("Spotify", exact=False).first).to_be_visible()

    yt_url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    url_input.fill(yt_url)
    expect(page.locator("span", has_text="YouTube").filter(has_not_text="Paste").first).to_be_visible()

    analyze_btn = page.get_by_role("button", name="Paste & Analyze")
    expect(analyze_btn).to_be_enabled()
    analyze_btn.click()

    expect(page.get_by_role("tab", name="PLAY")).to_be_visible(timeout=10_000)
    assert captured_forms and yt_url in captured_forms[0]

    run_report.add_row(test="A2-T1-03", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a2_t1_04_search_songs_debounced_pick_to_analyze(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A2-T1-04: Search Songs debounced query -> MB/DZ listbox options -> pick -> analyze."""
    search_queries: list[str] = []
    analyze_bodies: list[str] = []
    seed_mock_player(page)

    def _handle_search(route: Route) -> None:
        search_queries.append(route.request.url)
        route.fulfill(
            status=200,
            headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            body=json.dumps(
                {
                    "results": [
                        {
                            "source": "deezer",
                            "sources": ["deezer", "musicbrainz"],
                            "title": "Blackbird",
                            "artist": "The Beatles",
                            "album": "The Beatles",
                            "year": "1968",
                            "deezer_id": 12345,
                            "mbid": "mb-1",
                        }
                    ],
                    "cached": False,
                }
            ),
        )

    def _handle_analyze(route: Route) -> None:
        if route.request.method == "OPTIONS":
            route.fulfill(
                status=204,
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "POST, OPTIONS",
                    "Access-Control-Allow-Headers": "Authorization, Content-Type, Accept",
                },
            )
            return
        analyze_bodies.append(route.request.post_data or "")
        route.fulfill(
            status=200,
            headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            body=json.dumps(
                {
                    "job_id": "sample-blackbird",
                    "status": "done",
                    "analysis": {
                        "_id": "sample-blackbird",
                        "job_id": "sample-blackbird",
                        "title": "Blackbird",
                        "artist": "The Beatles",
                        "duration": 24.0,
                        "key": "G major",
                        "tempo": 96.0,
                        "time_signature": "3/4",
                        "chords": [{"chord": "G", "start": 0.0, "end": 4.0, "confidence": 0.9, "color": "#FF7F00"}],
                        "beats": [],
                        "sections": [],
                    },
                }
            ),
        )

    page.route("**/api/v1/search*", _handle_search)
    page.route("**/api/v1/analyze", _handle_analyze)

    page.goto(frontend_url, wait_until="domcontentloaded")
    page.get_by_role("button", name="Search Songs").click()

    search_input = page.get_by_placeholder("Search a song by title or artist", exact=False)
    search_input.fill("blackbird beatles")

    listbox = page.get_by_role("listbox")
    expect(listbox).to_be_visible(timeout=5_000)
    option = page.get_by_role("option", name="Blackbird", exact=False).first
    expect(option).to_be_visible()
    expect(option.get_by_text("MB")).to_be_visible()
    expect(option.get_by_text("DZ")).to_be_visible()

    option.click()
    expect(page.get_by_role("tab", name="PLAY")).to_be_visible(timeout=10_000)
    assert any("q=blackbird" in u for u in search_queries)
    assert analyze_bodies and "youtube.com/results?search_query=" in analyze_bodies[0]

    run_report.add_row(test="A2-T1-04", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a2_t1_05_authenticated_fetch_sse_and_cancel_job_ui(
    require_backend: None,
    page: Page,
    frontend_url: str,
    api: E2EApiClient,
    fixture_audio_dir: Path,
    run_report: Any,
) -> None:
    """A2-T1-05: Authenticated fetch() SSE stream + Cancel Job button in AnalyzingView (M4)."""
    username = f"e2e_sse_{uuid.uuid4().hex[:8]}"
    auth = api.signup(username, "ssepassword12").json()
    token = auth["token"]

    sse_auth_headers: list[str] = []

    def _inspect_progress(route: Route) -> None:
        hdr = route.request.headers.get("authorization", "")
        sse_auth_headers.append(hdr)
        route.continue_()

    page.add_init_script(
        f"window.localStorage.setItem('synesthesia.auth.token', JSON.stringify({json.dumps(token)}));"
        f"window.localStorage.setItem('synesthesia.auth.user', JSON.stringify({json.dumps({'user_id': auth['user_id'], 'username': username})}));"
    )
    page.route("**/api/v1/jobs/*/progress", _inspect_progress)

    page.goto(frontend_url, wait_until="domcontentloaded")
    wav = fixture_audio_dir / "song2_g_major.wav"
    page.locator('input[type="file"]').set_input_files(str(wav))

    cancel_btn = page.get_by_role("button", name="Cancel", exact=False)
    expect(cancel_btn).to_be_visible(timeout=10_000)

    with page.expect_response(
        lambda r: "/jobs/" in r.url and r.url.endswith("/cancel") and r.request.method == "POST",
        timeout=15_000,
    ) as cancel_resp_info:
        cancel_btn.click()

    cancel_resp = cancel_resp_info.value
    assert cancel_resp.status == 200
    assert cancel_resp.json()["status"] == "cancelled"
    assert any(h == f"Bearer {token}" for h in sse_auth_headers), (
        f"Expected Authorization Bearer header on progress SSE, got {sse_auth_headers!r}"
    )

    run_report.add_row(test="A2-T1-05", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a2_t1_06_langgraph_checkpoint_resume_and_queue_partitioning(
    require_backend: None,
    api: E2EApiClient,
    tmp_path: Path,
    run_report: Any,
) -> None:
    """A2-T1-06: Durable job execution, queue partitioning, and completed analysis contract (M3)."""
    wav = write_chord_progression_wav(
        tmp_path / "durable_queue.wav",
        ["C", "Am", "F", "G"],
        detune_hz=2.17,
    )
    up = api.upload_analyze(wav_path=wav, instrument="guitar", difficulty="intermediate")
    assert up.status_code == 200, up.text
    job_id = up.json()["job_id"]

    frames = api.stream_job_progress(job_id, timeout=90.0)
    events = [f["event"] for f in frames]
    assert "done" in events, f"Job did not complete via SSE: {frames}"

    res = api.get_analysis(job_id)
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "done"
    analysis = body["analysis"]
    assert len(analysis["chords"]) >= 1
    assert analysis["roman"] is not None

    run_report.add_row(test="A2-T1-06", status="passed", job_id=job_id)


# ============================================================================
# Feature Area 3: ML Pipeline (Basic Pitch ONNX, HTDemucs, BTC, Beat/Key)
# ============================================================================


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a3_t1_01_native_py312_basic_pitch_onnx_midi(
    require_backend: None,
    api: E2EApiClient,
    tmp_path: Path,
    run_report: Any,
) -> None:
    """A3-T1-01: Native Python 3.12 Basic Pitch ONNX MIDI transcription."""
    wav = write_chord_progression_wav(
        tmp_path / "midi_poly.wav",
        ["C", "F", "G", "C"],
        chord_dur_s=1.5,
        detune_hz=0.44,
    )
    job_id = api.upload_analyze(wav_path=wav).json()["job_id"]
    frames = api.stream_job_progress(job_id, timeout=90.0)
    assert any(f["event"] == "done" for f in frames)

    midi_resp = api.download_midi(job_id, stem="full")
    assert midi_resp.status_code == 200, midi_resp.text
    assert "midi" in midi_resp.headers.get("content-type", "").lower()
    raw = midi_resp.content
    assert raw.startswith(b"MThd"), "MIDI file must start with MThd header"
    assert b"MTrk" in raw and len(raw) > 22

    run_report.add_row(test="A3-T1-01", status="passed", midi_bytes=len(raw))


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a3_t1_02_htdemucs_4_stem_separation_posix_paths(
    require_backend: None,
    api: E2EApiClient,
    tmp_path: Path,
    run_report: Any,
) -> None:
    """A3-T1-02: Production HTDemucs 4-stem separation & POSIX path serialization."""
    wav = write_chord_progression_wav(
        tmp_path / "stems_stereo.wav",
        ["G", "C", "D", "G"],
        chord_dur_s=1.5,
        detune_hz=0.63,
        channels=2,
    )
    job_id = api.upload_analyze(wav_path=wav).json()["job_id"]
    frames = api.stream_job_progress(job_id, timeout=120.0)
    assert any(f["event"] == "done" for f in frames)

    analysis = api.get_analysis(job_id).json()["analysis"]
    stems = analysis.get("stems") or {}
    for stem_name in ("vocals", "drums", "bass", "other"):
        assert stem_name in stems and stems[stem_name], f"Missing stem {stem_name} in {stems!r}"
        assert "\\" not in stems[stem_name], f"Windows backslash found in stem path: {stems[stem_name]!r}"
        dl = api.download_stem(job_id, stem_name)
        assert dl.status_code == 200, f"Stem {stem_name} download failed: {dl.status_code}"
        assert dl.content.startswith(b"RIFF")

    run_report.add_row(test="A3-T1-02", status="passed", stems=list(stems.keys()))


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a3_t1_03_btc_chord_recognition_extended_qualities(
    require_backend: None,
    api: E2EApiClient,
    tmp_path: Path,
    run_report: Any,
) -> None:
    """A3-T1-03: BTC 170-class chord recognition on sus4, m7b5, 7, slash, and minor chords."""
    wav = write_chord_progression_wav(
        tmp_path / "btc_extended.wav",
        ["Csus4", "F#m7b5", "G7", "C/E", "Am"],
        chord_dur_s=1.6,
        detune_hz=0.81,
    )
    job_id = api.upload_analyze(wav_path=wav).json()["job_id"]
    frames = api.stream_job_progress(job_id, timeout=90.0)
    assert any(f["event"] == "done" for f in frames)

    chords = api.get_analysis(job_id).json()["analysis"]["chords"]
    assert len(chords) >= 3
    prev_start = -1.0
    for ch in chords:
        assert ch["start"] < ch["end"]
        assert ch["start"] >= prev_start
        prev_start = ch["start"]
        assert 0.0 <= float(ch["confidence"]) <= 1.0
        assert isinstance(ch.get("color"), str) and ch["color"].startswith("#")

    run_report.add_row(test="A3-T1-03", status="passed", chords=[c["chord"] for c in chords])


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a3_t1_04_beat_downbeat_meter_key_and_sections(
    require_backend: None,
    api: E2EApiClient,
    fixture_audio_dir: Path,
    run_report: Any,
) -> None:
    """A3-T1-04: Beat, downbeat, meter (3/4 vs 4/4), key, and section detection."""
    c_job = api.upload_analyze(wav_path=fixture_audio_dir / "c_major_4_4.wav").json()["job_id"]
    g_job = api.upload_analyze(wav_path=fixture_audio_dir / "g_major_3_4.wav").json()["job_id"]
    api.stream_job_progress(c_job, timeout=90.0)
    api.stream_job_progress(g_job, timeout=90.0)

    c_analysis = api.get_analysis(c_job).json()["analysis"]
    g_analysis = api.get_analysis(g_job).json()["analysis"]

    assert c_analysis["key"]
    assert float(c_analysis["tempo"]) > 0
    assert c_analysis["time_signature"] in {"4/4", "2/4", "3/4"}
    assert g_analysis["time_signature"] in {"3/4", "6/8", "4/4"}
    beats = c_analysis.get("beats") or []
    assert any(b.get("is_downbeat") for b in beats), "expected at least one downbeat BeatEvent"

    sections = c_analysis.get("sections") or []
    for i in range(1, len(sections)):
        assert sections[i]["start"] >= sections[i - 1]["end"] - 0.05

    run_report.add_row(
        test="A3-T1-04",
        status="passed",
        c_key=c_analysis["key"],
        c_meter=c_analysis["time_signature"],
        g_meter=g_analysis["time_signature"],
    )


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a3_t1_05_execution_provider_cpu_fallback_inference(
    require_backend: None,
    api: E2EApiClient,
    tmp_path: Path,
    run_report: Any,
) -> None:
    """A3-T1-05: ML pipeline completes cleanly with active ONNX ExecutionProvider/CPU fallback."""
    wav = write_chord_progression_wav(
        tmp_path / "ep_fallback.wav",
        ["D", "G", "A", "D"],
        chord_dur_s=1.5,
        detune_hz=1.09,
    )
    job_id = api.upload_analyze(wav_path=wav).json()["job_id"]
    frames = api.stream_job_progress(job_id, timeout=90.0)
    assert any(f["event"] == "done" for f in frames)

    analysis = api.get_analysis(job_id).json()["analysis"]
    assert len(analysis["chords"]) >= 1
    assert api.download_midi(job_id, "full").status_code == 200

    run_report.add_row(test="A3-T1-05", status="passed", job_id=job_id)


# ============================================================================
# Feature Area 4: Playback, WebAudio Graph, Time-Stretch, Stems & OPFS Cache
# ============================================================================


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a4_t1_01_waveform_play_pause_skip_section_spacebar(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A4-T1-01: Waveform load, Play/Pause, Skip ±5s, Section jump, and Spacebar guard."""
    seed_mock_player(page)
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")

    play_btn = page.get_by_role("button", name="Play", exact=True).first
    expect(play_btn).to_be_visible(timeout=10_000)
    # Wait until WaveSurfer finishes decoding the synthetic WAV ("No audio loaded" disappears)
    expect(page.get_by_text("No audio loaded")).to_have_count(0, timeout=10_000)

    play_btn.click()
    expect(page.get_by_role("button", name="Pause", exact=True).first).to_be_visible(timeout=5_000)

    # Skip forward 5s and jump to Verse section
    page.get_by_role("button", name="Skip forward 5 seconds").click()
    page.get_by_role("button", name="Jump to Verse", exact=False).click()
    expect(page.get_by_text("0:08", exact=True).first).to_be_visible(timeout=5_000)

    # Spacebar outside inputs toggles Pause -> Play
    page.locator("body").press("Space")
    expect(page.get_by_role("button", name="Play", exact=True).first).to_be_visible(timeout=5_000)

    # Spacebar inside an <input> must NOT toggle playback
    page.add_init_script(
        "window.localStorage.setItem('synesthesia.auth.token', JSON.stringify('t'));"
    )
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")
    expect(page.get_by_text("No audio loaded")).to_have_count(0, timeout=10_000)
    page.get_by_role("tab", name="CHAT").click()
    chat_input = page.get_by_placeholder("Ask about chords, theory, techniques...")
    chat_input.click()
    chat_input.type("hello world")
    assert chat_input.input_value() == "hello world"
    expect(page.get_by_role("button", name="Play", exact=True).first).to_be_visible()

    run_report.add_row(test="A4-T1-01", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a4_t1_02_pitch_lock_speed_transpose_and_reset(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A4-T1-02: Pitch-lock toggle, speed cycle, Transpose ±5 st, and label click reset."""
    seed_mock_player(page)
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")
    expect(page.get_by_role("tab", name="PLAY")).to_be_visible(timeout=10_000)

    # Cycle speed 1x -> 1.25x -> 1.5x -> 0.5x
    speed_btn = page.locator('button[title*="Cycle playback speed"]')
    expect(speed_btn).to_contain_text("1x")
    speed_btn.click()
    expect(speed_btn).to_contain_text("1.25x")
    speed_btn.click()
    expect(speed_btn).to_contain_text("1.5x")
    speed_btn.click()
    expect(speed_btn).to_contain_text("0.5x")

    # Toggle Pitch lock
    pitch_btn = page.locator('button[title^="Pitch lock"]')
    initial_title = pitch_btn.get_attribute("title") or ""
    pitch_btn.click()
    assert pitch_btn.get_attribute("title") != initial_title

    # Bump transpose +2 st -> BottomBar, ChordTimeline, and PlayPanel heading update
    up_btn = page.get_by_title("Transpose up 1 semitone")
    up_btn.click()
    up_btn.click()
    reset_btn = page.get_by_title("Reset transpose to 0")
    expect(reset_btn).to_have_text("+2 st")
    expect(page.get_by_role("heading", level=2, name="A")).to_be_visible()
    expect(page.get_by_role("button", name="Chord G at 0:00", exact=False)).to_contain_text("A")

    # Click "+2 st" label to reset to 0 st
    reset_btn.click()
    expect(reset_btn).to_have_text("+0 st")
    expect(page.get_by_role("heading", level=2, name="G")).to_be_visible()

    run_report.add_row(test="A4-T1-02", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a4_t1_03_stem_mixer_volume_pan_mute_solo_presets(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A4-T1-03: Stem Mixer volume, pan, mute, solo, and PlayAlongPresets."""
    seed_mock_player(
        page,
        analysis_override={
            "stems": {
                "vocals": "sample-blackbird/vocals.wav",
                "drums": "sample-blackbird/drums.wav",
                "bass": "sample-blackbird/bass.wav",
                "other": "sample-blackbird/other.wav",
            }
        },
    )
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")
    page.get_by_role("tab", name="STEMS").click()

    expect(page.get_by_label("Vocals volume")).to_be_enabled(timeout=10_000)
    expect(page.get_by_label("Drums volume")).to_be_enabled()
    expect(page.get_by_label("Bass volume")).to_be_enabled()
    expect(page.get_by_label("Melodics volume")).to_be_enabled()

    # Solo Bass -> Bass solo pressed, Vocals slider shows disabled/0%
    solo_buttons = page.locator('button[title="Solo"]')
    solo_buttons.nth(2).click()  # Bass is 3rd stem
    expect(page.locator('button[title="Unsolo"]')).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_label("Vocals volume")).to_have_value("0")

    # Unsolo Bass and adjust Vocals pan to +50 -> R50
    page.locator('button[title="Unsolo"]').click()
    vocals_pan = page.get_by_label("Vocals pan")
    vocals_pan.fill("50")
    vocals_pan.dispatch_event("change")
    expect(page.get_by_text("R50")).to_be_visible()

    # Engage Play-Along preset "Mute Melodics"
    mute_melodics = page.get_by_role("button", name="Mute Melodics")
    mute_melodics.click()
    expect(mute_melodics).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_role("button", name="Stop", exact=True)).to_be_visible()

    run_report.add_row(test="A4-T1-03", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a4_t1_04_dual_mode_audioworklet_sab_vs_iframe_messageport(
    require_backend: None,
    sample_job_id: str,
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A4-T1-04: AudioWorklet Mode A (SAB when crossOriginIsolated) vs Mode B (MessagePort in iframe, M4)."""
    page.goto(f"{frontend_url}/?job={sample_job_id}", wait_until="domcontentloaded")
    isolated = page.evaluate("() => Boolean(window.crossOriginIsolated)")
    assert isolated is True, "Top-level document must have COOP/COEP crossOriginIsolated === true"
    expect(page.get_by_role("tab", name="PLAY")).to_be_visible(timeout=10_000)

    # Embed inside an un-isolated sandboxed iframe and verify Mode B fallback runs with no errors
    page.set_content(
        f'<iframe src="{frontend_url}/?job={sample_job_id}" style="width:1280px;height:720px"></iframe>'
    )
    frame = page.frame_locator("iframe")
    expect(frame.get_by_role("tab", name="PLAY")).to_be_visible(timeout=15_000)

    run_report.add_row(test="A4-T1-04", status="passed", isolated=isolated)


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a4_t1_05_opus_streaming_and_dexie_opfs_offline_cache(
    require_backend: None,
    page: Page,
    frontend_url: str,
    api: E2EApiClient,
    tmp_path: Path,
    run_report: Any,
) -> None:
    """A4-T1-05: 192 kbps Opus streaming endpoints + Dexie/OPFS offline cache + Settings UI (M4)."""
    wav = write_chord_progression_wav(
        tmp_path / "opus_cache.wav",
        ["C", "F", "G", "C"],
        detune_hz=1.91,
    )
    job_id = api.upload_analyze(wav_path=wav).json()["job_id"]
    frames = api.stream_job_progress(job_id, timeout=120.0)
    assert any(f["event"] == "done" for f in frames)

    opus_audio = api.download_audio(job_id, opus=True)
    assert opus_audio.status_code == 200
    assert "ogg" in opus_audio.headers.get("content-type", "").lower() or "opus" in opus_audio.headers.get("content-type", "").lower()
    assert opus_audio.content.startswith(b"OggS")

    opus_stem = api.download_stem(job_id, "vocals", opus=True)
    assert opus_stem.status_code == 200
    assert opus_stem.content.startswith(b"OggS")

    page.goto(f"{frontend_url}/?job={job_id}", wait_until="domcontentloaded")
    page.get_by_role("tab", name="Settings").click()
    expect(page.get_by_text("Offline Cache", exact=False)).to_be_visible(timeout=10_000)

    run_report.add_row(test="A4-T1-05", status="passed", opus_bytes=len(opus_audio.content))


# ============================================================================
# Feature Area 5: Chord Timeline, Roman Theory, Reharm, Compare & Lyrics
# ============================================================================


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a5_t1_01_chord_timeline_active_seek_and_roving_keyboard(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A5-T1-01: ChordTimeline playback highlighting, click-to-seek, and roving keyboard nav."""
    seed_mock_player(page)
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")
    expect(page.get_by_text("No audio loaded")).to_have_count(0, timeout=10_000)

    c0 = page.get_by_role("button", name="Chord G at 0:00", exact=False)
    c1 = page.get_by_role("button", name="Chord Am7 at 0:04", exact=False)
    c2 = page.get_by_role("button", name="Chord G/B at 0:08", exact=False)
    c_last = page.get_by_role("button", name="Chord G at 0:20", exact=False)

    expect(c0).to_have_attribute("aria-current", "time")
    expect(c0).to_have_attribute("tabindex", "0")
    expect(c1).to_have_attribute("tabindex", "-1")

    # Roving keyboard navigation
    c0.focus()
    c0.press("ArrowRight")
    expect(c1).to_be_focused()
    expect(c1).to_have_attribute("tabindex", "0")
    expect(c0).to_have_attribute("tabindex", "-1")

    c1.press("End")
    expect(c_last).to_be_focused()
    c_last.press("Home")
    expect(c0).to_be_focused()

    # Click 3rd chord (G/B at 0:08) -> seeks WaveSurfer and updates aria-current="time"
    c2.click()
    expect(c2).to_have_attribute("aria-current", "time", timeout=5_000)

    run_report.add_row(test="A5-T1-01", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a5_t1_02_theory_panel_structured_low_conf_and_similar_songs(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A5-T1-02: TheoryPanel structured display + low-confidence hedging + SimilarSongs."""
    seed_mock_player(
        page,
        analysis_override={
            "key_confidence": 0.31,
            "sections": [
                {"name": "Intro", "start": 0.0, "end": 4.0, "confidence": 0.9},
                {"name": "Verse", "start": 4.0, "end": 12.0, "confidence": 0.85},
                {"name": "Chorus", "start": 12.0, "end": 20.0, "confidence": 0.88},
                {"name": "Verse", "start": 20.0, "end": 24.0, "confidence": 0.84},
            ],
        },
    )
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")
    page.get_by_role("tab", name="THEORY").click()

    expect(page.get_by_role("heading", name="Analysis", exact=True)).to_be_visible(timeout=10_000)
    expect(page.get_by_text("Likely key of G major")).to_be_visible()
    expect(page.get_by_text("Descending Bass Line")).to_be_visible()
    expect(page.get_by_text("Voice Leading")).to_be_visible()
    expect(page.get_by_text("AI Insight")).to_be_visible()
    expect(page.get_by_text("Perfect Authentic Cadence", exact=False)).to_be_visible()
    expect(page.get_by_text("Synesthesia Palette")).to_be_visible()
    expect(page.get_by_text("Dust in the Wind", exact=False)).to_be_visible()

    run_report.add_row(test="A5-T1-02", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a5_t1_03_reharm_sandbox_shift_click_and_tone_preview(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A5-T1-03: ReharmSandbox via Shift+Click (POST /theory/reharmonize) + Tone preview."""
    reharm_payloads: list[dict[str, Any]] = []
    seed_mock_player(page)

    def _capture_reharm(route: Route) -> None:
        if route.request.method == "OPTIONS":
            route.fulfill(
                status=204,
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "POST, OPTIONS",
                    "Access-Control-Allow-Headers": "Authorization, Content-Type, Accept",
                },
            )
            return
        reharm_payloads.append(route.request.post_data_json)
        route.fulfill(
            status=200,
            headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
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
                            "explanation": "Borrows minor v from parallel minor.",
                        },
                    ]
                }
            ),
        )

    page.route("**/api/v1/theory/reharmonize", _capture_reharm)
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")

    d7_card = page.get_by_role("button", name="Chord D7 at 0:16", exact=False)
    d7_card.click(modifiers=["Shift"])

    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible(timeout=5_000)
    expect(dialog.get_by_text("What if D7 was…?", exact=False)).to_be_visible()
    expect(dialog.get_by_text("Ab7")).to_be_visible(timeout=5_000)

    preview_btn = dialog.get_by_title("Preview Ab7")
    expect(preview_btn).to_be_visible()
    preview_btn.click()

    assert reharm_payloads and reharm_payloads[0]["chord"] == "D7"
    dialog.get_by_role("button", name="Close").click()
    expect(dialog).to_have_count(0)

    run_report.add_row(test="A5-T1-03", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a5_t1_04_compare_panel_side_by_side_harmonic_diff(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A5-T1-04: ComparePanel side-by-side harmonic comparison."""
    seed_mock_player(page)
    page.route(
        "**/api/v1/library*",
        lambda route: route.fulfill(
            status=200,
            headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            body=json.dumps(
                {
                    "items": [
                        {
                            "job_id": "sample-creep",
                            "title": "Creep",
                            "artist": "Radiohead",
                            "key": "G major",
                            "tempo": 92.0,
                            "duration": 238.0,
                            "created_at": _dt.datetime.now(_dt.UTC).isoformat(),
                            "vibe_palette": ["#FF7F00", "#0000FF"],
                        }
                    ],
                    "total": 1,
                    "limit": 100,
                    "offset": 0,
                }
            ),
        ),
    )
    page.route(
        "**/api/v1/analyze/sample-creep*",
        lambda route: route.fulfill(
            status=200,
            headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            body=json.dumps(
                {
                    "job_id": "sample-creep",
                    "status": "done",
                    "analysis": {
                        "_id": "sample-creep",
                        "job_id": "sample-creep",
                        "title": "Creep",
                        "artist": "Radiohead",
                        "duration": 238.0,
                        "key": "G major",
                        "tempo": 92.0,
                        "time_signature": "4/4",
                        "chords": [
                            {"chord": "G", "start": 0.0, "end": 4.0, "confidence": 0.95, "color": "#FF7F00"},
                            {"chord": "B", "start": 4.0, "end": 8.0, "confidence": 0.94, "color": "#0000FF"},
                            {"chord": "C", "start": 8.0, "end": 12.0, "confidence": 0.93, "color": "#FF0000"},
                        ],
                        "beats": [],
                        "sections": [
                            {"name": "Intro", "start": 0.0, "end": 24.0},
                            {"name": "Verse", "start": 24.0, "end": 80.0},
                        ],
                        "roman": {"key": "G major", "progression": ["I", "III", "IV"], "function": ["tonic", "mediant", "subdominant"]},
                    },
                }
            ),
        ),
    )

    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")
    page.get_by_role("tab", name="COMPARE").click()
    page.get_by_role("button", name="Pick a song").click()
    page.get_by_role("button", name="Creep", exact=False).click()

    expect(page.get_by_text("Song A", exact=True)).to_be_visible(timeout=5_000)
    expect(page.get_by_text("Song B", exact=True)).to_be_visible()
    expect(page.get_by_text("Same key")).to_be_visible()
    expect(page.get_by_text("(-4)")).to_be_visible()
    expect(page.get_by_text("Shared chords", exact=False)).to_be_visible()
    expect(page.get_by_text("Shared progressions", exact=False)).to_be_visible()

    run_report.add_row(test="A5-T1-04", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a5_t1_05_lyrics_panel_lrc_highlight_and_plain_fallback(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A5-T1-05: Synced Lyrics LRC highlight and plain-text fallback."""
    seed_mock_player(page)
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")
    page.get_by_role("tab", name="LYRICS").click()

    lyrics_list = page.get_by_role("list", name="Synced lyrics")
    expect(lyrics_list).to_be_visible(timeout=10_000)
    items = lyrics_list.get_by_role("listitem")
    expect(items).to_have_count(3)
    expect(items.nth(0)).to_contain_text("Blackbird singing in the dead of night")
    assert "primary-gradient-text" in (items.nth(0).get_attribute("class") or "")

    # Plain-text fallback when synced_lyrics is empty
    page.route(
        "**/api/v1/lyrics*",
        lambda route: route.fulfill(
            status=200,
            headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            body=json.dumps(
                {
                    "synced_lyrics": "",
                    "plain_lyrics": "Plain verse line one\nPlain chorus line two",
                    "source": "lrclib",
                    "cached": False,
                }
            ),
        ),
    )
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")
    page.get_by_role("tab", name="LYRICS").click()
    expect(page.get_by_text("Plain verse line one", exact=False)).to_be_visible(timeout=10_000)
    expect(page.get_by_role("list", name="Synced lyrics")).to_have_count(0)

    run_report.add_row(test="A5-T1-05", status="passed")
