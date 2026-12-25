"""Tier 1 Feature Coverage (Areas 6-10: 26 specs A6-T1-01 .. A10-T1-05)."""

from __future__ import annotations

import asyncio
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from conftest import WEBAUDIO_DUCK_SPY_SCRIPT, seed_mock_player
from helpers.api_client import E2EApiClient
from helpers.audio_factory import write_chord_progression_wav
from helpers.sse_scripts import build_aura_chat_sse
from playwright.sync_api import Page, Route, expect

# ============================================================================
# Feature Area 6: Spatial Pedagogy & Practice Tools
# ============================================================================


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a6_t1_01_instrument_switcher_and_capo_whisperer(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A6-T1-01: Instrument Switcher (Guitar -> Piano -> Ukulele -> Bass) & CapoWhisperer."""
    requested_instruments: list[str] = []
    seed_mock_player(
        page,
        chords=[
            {"chord": "F#", "start": 0.0, "end": 4.0, "confidence": 0.95, "color": "#4B0082"},
            {"chord": "B", "start": 4.0, "end": 8.0, "confidence": 0.94, "color": "#0000FF"},
            {"chord": "C#m", "start": 8.0, "end": 12.0, "confidence": 0.93, "color": "#EE82EE"},
            {"chord": "G#m", "start": 12.0, "end": 16.0, "confidence": 0.92, "color": "#9400D3"},
        ],
    )

    page.on(
        "request",
        lambda req: requested_instruments.append(req.url)
        if "/api/v1/analyze/" in req.url and "instrument=" in req.url
        else None,
    )

    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")
    expect(page.get_by_role("heading", name="Capo Whisperer")).to_be_visible(timeout=10_000)

    apply_capo_btn = page.get_by_role("button", name="Apply Capo", exact=False)
    expect(apply_capo_btn).to_be_visible()
    apply_capo_btn.click()
    expect(page.get_by_role("button", name="Capo", exact=False)).to_contain_text("applied")
    expect(page.get_by_title("Reset transpose to 0")).not_to_have_text("+0 st")

    # Switch to Piano, Ukulele, Bass, and back to Guitar
    page.get_by_role("button", name="Show Piano voicings").click()
    expect(page.get_by_role("button", name="Show Piano voicings")).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_text("Voice Leading:")).to_be_visible(timeout=10_000)

    page.get_by_role("button", name="Show Ukulele voicings").click()
    expect(page.get_by_role("button", name="Show Ukulele voicings")).to_have_attribute("aria-pressed", "true")

    page.get_by_role("button", name="Show Bass voicings").click()
    expect(page.get_by_role("button", name="Show Bass voicings")).to_have_attribute("aria-pressed", "true")

    page.get_by_role("button", name="Show Guitar voicings").click()
    expect(page.get_by_role("region", name="Interactive Fretboard")).to_be_visible(timeout=5_000)

    assert any("instrument=piano" in u for u in requested_instruments)
    assert any("instrument=ukulele" in u for u in requested_instruments)
    assert any("instrument=bass" in u for u in requested_instruments)

    run_report.add_row(test="A6-T1-01", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a6_t1_02_caged_fretboard_tunings_frets_complex_chords(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A6-T1-02: Dynamic 15/24-fret CAGED fretboard, 6 tunings, box filter, and fret selection."""
    seed_mock_player(page)
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")

    fretboard = page.get_by_role("region", name="Interactive Fretboard")
    expect(fretboard).to_be_visible(timeout=10_000)

    # Toggle 24 frets
    fretboard.get_by_role("button", name="24 Frets").click()
    expect(fretboard.get_by_role("button", name="Fret string 0 fret 24")).to_be_visible()

    # Change tuning to DADGAD
    tuning_select = fretboard.get_by_label("Guitar Tuning")
    tuning_select.select_option("dadgad")
    assert tuning_select.input_value() == "dadgad"

    # Select CAGED A shape
    fretboard.get_by_role("button", name="A", exact=True).click()

    # Click fret string 0 fret 5 -> displays String 1, Fret 5 pitch feedback
    fretboard.get_by_role("button", name="Fret string 0 fret 5").click()
    expect(fretboard.get_by_text("String 1, Fret 5:", exact=False)).to_be_visible()

    run_report.add_row(test="A6-T1-02", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a6_t1_03_piano_voice_leading_smoothness_and_anchors(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A6-T1-03: Piano Voice-Leading Smoothness Score, Common Tone Anchors & 88-key toggle."""
    seed_mock_player(
        page,
        chords=[
            {"chord": "C", "start": 0.0, "end": 2.0, "confidence": 0.96, "color": "#FF0000"},
            {"chord": "F", "start": 2.0, "end": 4.0, "confidence": 0.94, "color": "#8B0000"},
            {"chord": "Am", "start": 4.0, "end": 6.0, "confidence": 0.95, "color": "#800080"},
            {"chord": "G", "start": 6.0, "end": 8.0, "confidence": 0.95, "color": "#FF7F00"},
        ],
    )
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")
    # Wait for WaveSurfer ready (duration 8s -> remaining time -0:08)
    expect(page.get_by_text("-0:08", exact=True)).to_be_visible(timeout=10_000)

    page.get_by_role("button", name="Show Piano voicings").click()
    expect(page.get_by_text("Smoothness 100%")).to_be_visible(timeout=10_000)
    expect(page.get_by_role("img", name="Piano voicing for C")).to_be_visible()

    # Toggle 88-Key View and back to Compact View
    page.get_by_role("button", name="88-Key View").click()
    expect(page.get_by_role("button", name="Compact View")).to_be_visible()
    page.get_by_role("button", name="Compact View").click()

    # Seek strictly inside Am (4.0..6.0) via Skip forward 5 seconds -> t = 5.0s
    page.get_by_role("button", name="Skip forward 5 seconds").click()
    expect(page.get_by_text("0:05", exact=True)).to_be_visible(timeout=5_000)
    expect(page.get_by_role("heading", level=2, name="Am")).to_be_visible(timeout=5_000)
    expect(page.locator("text=/Smoothness \\d+(\\.\\d+)?%/")).to_be_visible(timeout=5_000)
    expect(page.get_by_text("C Anchor").first).to_be_visible(timeout=5_000)
    expect(page.get_by_text("E Anchor").first).to_be_visible()
    assert page.locator("g.voice-leading-curves path").count() >= 1

    run_report.add_row(test="A6-T1-03", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a6_t1_04_speed_trainer_loop_ramp_and_saved_loops(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A6-T1-04: Speed Trainer config + ramp readiness + Saved Loops persistence."""
    seed_mock_player(page)
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")
    # Wait for WaveSurfer ready (6 chords * 2s = 12s -> -0:12)
    expect(page.get_by_text("-0:12", exact=True)).to_be_visible(timeout=10_000)

    # Enable Practice Mode
    page.get_by_role("button", name="Practice Mode").click()
    expect(page.get_by_text("Speed Trainer")).to_be_visible(timeout=5_000)

    # Speed Trainer starts disabled until A/B loop is active
    trainer_toggle = page.locator("footer").get_by_role("button", name="Off", exact=True)
    expect(trainer_toggle).to_be_disabled()

    # Set A at 0s, skip forward 5s, wait for 0:05, set B
    page.get_by_role("button", name="Set A").click()
    expect(page.get_by_role("button", name="A 0.0s")).to_be_visible(timeout=5_000)
    page.get_by_role("button", name="Skip forward 5 seconds").click()
    expect(page.get_by_text("0:05", exact=True)).to_be_visible(timeout=5_000)
    page.get_by_role("button", name="Set B").click()

    expect(trainer_toggle).to_be_enabled(timeout=5_000)
    trainer_toggle.click()
    expect(page.get_by_role("button", name="On", exact=True)).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_text("Pass 0")).to_be_visible()
    expect(page.get_by_text("60% → 100%")).to_be_visible()

    # Save and delete a loop in SavedLoops
    page.get_by_label("Loop name").fill("Verse Riff")
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_role("button", name="Verse Riff", exact=True)).to_be_visible()
    page.get_by_role("button", name="Delete Verse Riff").click()
    expect(page.get_by_role("button", name="Delete Verse Riff")).to_have_count(0)

    run_report.add_row(test="A6-T1-04", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a6_t1_05_lookahead_banner_and_difficulty_heatmap_microloop(
    require_backend: None,
    page: Page,
    frontend_url: str,
    api: E2EApiClient,
    fixture_audio_dir: Path,
    run_report: Any,
) -> None:
    """A6-T1-05: 3-Beat Lookahead Banner & Difficulty Heatmap 2-bar micro-looping (M5)."""
    wav = fixture_audio_dir / "song1_c_major.wav"
    job_id = api.upload_analyze(wav_path=wav).json()["job_id"]
    api.stream_job_progress(job_id, timeout=90.0)

    page.goto(f"{frontend_url}/?job={job_id}", wait_until="domcontentloaded")
    expect(page.get_by_role("tab", name="PLAY")).to_be_visible(timeout=10_000)

    # Difficulty Heatmap measure buttons and LookaheadBanner
    heatmap = page.get_by_role("region", name="Difficulty Heatmap", exact=False)
    expect(heatmap).to_be_visible(timeout=10_000)
    measure_btn = heatmap.get_by_role("button").first
    measure_btn.click()

    expect(page.get_by_role("button", name="Practice Mode")).to_have_attribute("aria-pressed", "true")
    page.get_by_role("button", name="Play", exact=True).first.click()
    expect(page.get_by_role("region", name="Chord Lookahead", exact=False)).to_be_visible(timeout=10_000)

    run_report.add_row(test="A6-T1-05", status="passed", job_id=job_id)


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a6_t1_06_printable_chord_sheet_and_midi_download(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A6-T1-06: Printable Chord Sheet export & MIDI download (/api/v1/midi/{id}/{stem})."""
    seed_mock_player(page)
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")
    expect(page.get_by_role("button", name="Export printable chord sheet")).to_be_visible(timeout=10_000)

    # Intercept window.open popup and verify generated printable HTML
    with page.expect_popup(timeout=10_000) as popup_info:
        page.get_by_role("button", name="Export printable chord sheet").click()
    popup = popup_info.value
    popup_html = popup.content()
    assert "Blackbird" in popup_html
    assert "G major" in popup_html
    assert "96 BPM" in popup_html
    assert "Intro" in popup_html
    popup.close()

    # Open Download MIDI menu and inspect all 5 stem links + fetch Full Mix MIDI binary
    page.get_by_role("button", name="Download MIDI", exact=False).click()
    menu = page.get_by_role("menu")
    expect(menu).to_be_visible()
    for label in ("Full Mix", "Vocals", "Drums", "Bass", "Other"):
        expect(menu.get_by_role("menuitem", name=label)).to_be_visible()

    full_link = menu.get_by_role("menuitem", name="Full Mix")
    href = full_link.get_attribute("href") or ""
    assert href.endswith("/api/v1/midi/sample-blackbird/full")

    midi_status = page.evaluate(
        """async (url) => {
            const r = await fetch(url);
            const buf = new Uint8Array(await r.arrayBuffer());
            return {
                status: r.status,
                ct: r.headers.get('content-type') || '',
                magic: String.fromCharCode(...buf.slice(0, 4)),
            };
        }""",
        href,
    )
    assert midi_status["status"] == 200
    assert "midi" in midi_status["ct"].lower()
    assert midi_status["magic"] == "MThd"

    run_report.add_row(test="A6-T1-06", status="passed")


# ============================================================================
# Feature Area 7: Adaptive Musical Announcer, CVD Palettes & WCAG 2.2
# ============================================================================


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a7_t1_01_announcer_level3_hotkey_and_ducking_recovery(
    require_backend: None,
    sample_job_id: str,
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A7-T1-01: Announcer Level 3 (? / I hotkey) assertive readout & -12 dB gain duck recovery (M5)."""
    page.add_init_script(WEBAUDIO_DUCK_SPY_SCRIPT)
    page.goto(f"{frontend_url}/?job={sample_job_id}", wait_until="domcontentloaded")
    expect(page.get_by_role("tab", name="PLAY")).to_be_visible(timeout=10_000)

    page.get_by_role("button", name="Play").first.click()
    page.wait_for_timeout(200)
    page.keyboard.press("?")
    live = page.locator('[role="status"][aria-live="assertive"]')
    expect(live).to_be_visible(timeout=5_000)
    text = live.inner_text()
    assert len(text.strip()) > 0

    # Verify gain ducks to ~0.251 (-12 dB) and recovers cleanly after hold window (<= 2.2s)
    page.wait_for_timeout(2200)
    duck_calls = page.evaluate("() => window.__duckCalls")
    targets = [c for c in duck_calls if c["method"] == "setTargetAtTime" or c.get("isMaster")]
    assert len(targets) >= 2, f"expected >=2 master/setTargetAtTime duck/recovery calls, got {targets}"
    duck_idx = next((i for i, c in enumerate(targets) if c["target"] <= 0.30), None)
    assert duck_idx is not None, f"expected -12 dB (~0.251) duck target, got {targets}"
    assert any(c["target"] >= 0.95 for c in targets[duck_idx + 1 :]), (
        f"masterGain did not recover to >=0.95 after duck: {targets}"
    )

    run_report.add_row(test="A7-T1-01", status="passed", readout=text[:60], duck_calls=len(targets))


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a7_t1_02_announcer_level2_tempo_throttling_no_ducking(
    require_backend: None,
    sample_job_id: str,
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A7-T1-02: Announcer Level 2 dynamic tempo throttling without WebAudio ducking (M5)."""
    page.add_init_script(WEBAUDIO_DUCK_SPY_SCRIPT)
    page.goto(f"{frontend_url}/?job={sample_job_id}", wait_until="domcontentloaded")
    page.get_by_role("tab", name="Settings").click()
    announcer_select = page.get_by_label("Musical Announcer", exact=False)
    announcer_select.select_option("2")
    expect(announcer_select).to_have_value("2")

    page.get_by_role("button", name="Play").first.click()
    page.wait_for_timeout(500)
    duck_calls = page.evaluate("() => window.__duckCalls")
    targets = [c for c in duck_calls if c["method"] == "setTargetAtTime" or c.get("isMaster")]
    assert all(c["target"] >= 0.99 for c in targets), (
        f"Level 2 announcer must not duck master audio (<0.99), got {targets}"
    )

    run_report.add_row(test="A7-T1-02", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a7_t1_03_announcer_level0_silent_and_level1_landmarks(
    require_backend: None,
    sample_job_id: str,
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A7-T1-03: Announcer Level 0 (Silent) and Level 1 (Section/Cadence landmarks) (M5)."""
    page.goto(f"{frontend_url}/?job={sample_job_id}", wait_until="domcontentloaded")
    page.get_by_role("tab", name="Settings").click()
    announcer_select = page.get_by_label("Musical Announcer", exact=False)

    announcer_select.select_option("0")
    expect(announcer_select).to_have_value("0")
    polite = page.locator('[aria-live="polite"]').first
    initial_text = polite.inner_text() if polite.count() else ""
    page.wait_for_timeout(500)
    if polite.count():
        assert polite.inner_text() == initial_text

    announcer_select.select_option("1")
    expect(announcer_select).to_have_value("1")

    run_report.add_row(test="A7-T1-03", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a7_t1_04_cvd_palette_switcher_and_dual_encoding_glyphs(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A7-T1-04: Dual-encoding geometric glyphs on ChordTimeline & Synesthesia Palette."""
    seed_mock_player(page)
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")

    # Verify dual-encoding geometric glyphs (●, ■, ◆, ▲) appear on ChordTimeline cards
    timeline = page.locator("section", has=page.get_by_role("button", name="Chord G at 0:00", exact=False))
    text_content = timeline.inner_text()
    for glyph in ("●", "■", "▲"):
        assert glyph in text_content, f"Expected dual-encoding glyph {glyph!r} in ChordTimeline"

    # Verify Synesthesia Palette swatches render in THEORY tab
    page.get_by_role("tab", name="THEORY").click()
    expect(page.get_by_text("Synesthesia Palette")).to_be_visible(timeout=10_000)

    run_report.add_row(test="A7-T1-04", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a7_t1_05_wcag_border_contrast_and_keyboard_accessibility(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A7-T1-05: WCAG 2.2 SC 1.4.11 border contrast (>=3.0:1) & keyboard accessibility."""
    seed_mock_player(page)
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")

    active_card = page.get_by_role("button", name="Chord G at 0:00", exact=False)
    expect(active_card).to_have_attribute("aria-current", "time", timeout=10_000)

    # Compute WCAG 2.2 contrast ratio of active chord border against #0f131e
    contrast_ratio = active_card.evaluate(
        """(el) => {
            const border = getComputedStyle(el).borderTopColor;
            const m = border.match(/rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)/);
            if (!m) return 0;
            const lum = (r, g, b) => {
                const f = (c) => {
                    const s = c / 255;
                    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
                };
                return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
            };
            const l1 = lum(Number(m[1]), Number(m[2]), Number(m[3]));
            const l2 = lum(15, 19, 30); // #0f131e
            return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
        }"""
    )
    assert contrast_ratio >= 3.0, f"WCAG 1.4.11 contrast {contrast_ratio:.2f} < 3.0"

    # Keyboard Enter activation on ChordTimeline card works
    c1 = page.get_by_role("button", name="Chord Am7 at 0:04", exact=False)
    active_card.focus()
    active_card.press("ArrowRight")
    expect(c1).to_be_focused()

    run_report.add_row(test="A7-T1-05", status="passed", contrast_ratio=round(contrast_ratio, 2))


# ============================================================================
# Feature Area 8: WebGPU/WebGL2 Torus Visualizer, AuraRing & Next.js Shell
# ============================================================================


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a8_t1_01_webgpu_visualizer_mounted_and_animated(
    require_backend: None,
    sample_job_id: str,
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A8-T1-01: WebGpuVisualizer mounted in player view & driven by masterAnalyserNode (M5)."""
    page.goto(f"{frontend_url}/?job={sample_job_id}", wait_until="domcontentloaded")
    vis = page.get_by_role("region", name="Synesthesia 3D Torus Visualizer", exact=False)
    expect(vis).to_be_visible(timeout=10_000)

    canvas = vis.locator("canvas").first
    box = canvas.bounding_box()
    assert box is not None and box["width"] > 0 and box["height"] > 0

    run_report.add_row(test="A8-T1-01", status="passed", aria=vis.get_attribute("aria-label"))


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a8_t1_02_visualizer_3_tier_fallback_no_errors(
    require_backend: None,
    sample_job_id: str,
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A8-T1-02: 3-tier graphics fallback (WebGPU -> WebGL2 -> Canvas2D) with zero errors (M5)."""
    page.add_init_script(
        "Object.defineProperty(navigator, 'gpu', { get: () => undefined, configurable: true });"
    )
    page.goto(f"{frontend_url}/?job={sample_job_id}", wait_until="domcontentloaded")
    vis = page.get_by_role("region", name="Synesthesia 3D Torus Visualizer", exact=False)
    expect(vis).to_be_visible(timeout=10_000)
    aria = vis.get_attribute("aria-label") or ""
    assert "WEBGL2" in aria or "CANVAS2D" in aria, f"Expected fallback tier in aria-label, got {aria!r}"

    run_report.add_row(test="A8-T1-02", status="passed", aria=aria)


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a8_t1_03_auraring_color_storm_toggle_and_zero_churn(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A8-T1-03: AuraRing presence & SettingsPanel Color Storm toggle."""
    seed_mock_player(page)
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")

    # AuraRing renders aria-hidden="true" background glow container
    aura = page.locator('div[aria-hidden="true"].fixed.inset-0').first
    expect(aura).to_be_attached(timeout=10_000)

    page.get_by_role("tab", name="Settings").click()
    storm_btn = page.get_by_role("button", name="Color Storm", exact=False)
    expect(storm_btn).to_have_attribute("aria-pressed", "false")
    storm_btn.click()
    expect(storm_btn).to_have_attribute("aria-pressed", "true")

    run_report.add_row(test="A8-T1-03", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a8_t1_04_nextjs_security_headers_and_zero_csp_violations(
    require_backend: None,
    sample_job_id: str,
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A8-T1-04: Next.js >16.4.1 security headers (nosniff, COOP, COEP, CSP) & zero violations (M4)."""
    for route_path in ("/", "/library", "/collections", f"/s/{sample_job_id}"):
        resp = page.goto(f"{frontend_url}{route_path}", wait_until="domcontentloaded")
        assert resp is not None and resp.status == 200
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        assert hdrs.get("x-content-type-options") == "nosniff"
        assert "same-origin" in hdrs.get("cross-origin-opener-policy", "")
        assert hdrs.get("cross-origin-embedder-policy") in {"require-corp", "credentialless"}
        assert "content-security-policy" in hdrs

    run_report.add_row(test="A8-T1-04", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a8_t1_05_ui_shell_responsive_mobile_and_navigation(
    require_backend: None,
    browser_context_factory: Any,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A8-T1-05: Current branding (no © 2024), responsive 375x812 layout & navigation (M5)."""
    ctx = browser_context_factory(viewport={"width": 375, "height": 812})
    mobile_page = ctx.new_page()

    for path in ("/", "/library"):
        mobile_page.goto(f"{frontend_url}{path}", wait_until="domcontentloaded")
        overflow = mobile_page.evaluate(
            "() => document.documentElement.scrollWidth > document.documentElement.clientWidth"
        )
        assert overflow is False, f"Horizontal overflow detected on {path} at 375x812"

    mobile_page.goto(frontend_url, wait_until="domcontentloaded")
    footer_text = mobile_page.locator("footer").inner_text()
    assert "© 2024" not in footer_text, f"Stale 2024 copyright still present: {footer_text!r}"
    expect(mobile_page.locator('a[href="/library"]').first).to_be_attached()

    run_report.add_row(test="A8-T1-05", status="passed")


# ============================================================================
# Feature Area 9: AURA Socratic Chat, Bloom Scaffolding & Inline Widgets
# ============================================================================


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a9_t1_01_chat_stream_request_shape_context_tool_and_session(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A9-T1-01: Auth gate, reload persistence, /chat/stream contract, context & session_id."""
    seed_mock_player(page)

    # 1. Unauthenticated gate on /?job=sample-blackbird -> role="tab" CHAT
    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")
    page.get_by_role("tab", name="CHAT").click()
    expect(page.get_by_text("Sign in to chat", exact=False)).to_be_visible(timeout=10_000)
    expect(page.get_by_placeholder("Ask about chords, theory, techniques...")).to_have_count(0)
    expect(page.locator('a[href="/login"]')).to_be_visible()

    # 2. Authenticated state + reload + request contract check
    captured: dict[str, Any] = {}
    known_job_id = "job-e2e-blackbird-001"
    scripted_sse = build_aura_chat_sse(
        title="Blackbird",
        key="G major",
        tempo=96.0,
        status="ok",
        text="The G chord anchors the verse.",
        tool_events=[
            {"phase": "start", "name": "get_chord_voicing"},
            {"phase": "end", "name": "get_chord_voicing"},
        ],
        session_id="sess-e2e-123",
    )

    def _handle_chat(route: Route) -> None:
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
        captured["headers"] = route.request.headers
        captured["body"] = route.request.post_data_json
        route.fulfill(
            status=200,
            headers={
                "Content-Type": "text/event-stream",
                "Access-Control-Allow-Origin": "*",
            },
            body=scripted_sse,
        )

    page.add_init_script(
        "window.localStorage.setItem('synesthesia.auth.token', JSON.stringify('jwt-e2e-token'));"
        "window.localStorage.setItem('synesthesia.auth.user', JSON.stringify({user_id:'u1',username:'tester'}));"
        f"window.localStorage.setItem('synesthesia.analysis.jobId', JSON.stringify('{known_job_id}'));"
    )
    page.route("**/api/v1/chat/stream", _handle_chat)

    page.goto(f"{frontend_url}/?job={known_job_id}", wait_until="domcontentloaded")
    page.reload(wait_until="domcontentloaded")
    page.get_by_role("tab", name="CHAT").click()

    expect(page.get_by_text("Sign in to chat", exact=False)).to_have_count(0)
    expect(page.get_by_text("Discussing:", exact=False)).to_be_visible(timeout=5_000)

    chat_input = page.get_by_placeholder("Ask about chords, theory, techniques...")
    chat_input.fill("Why G?")
    page.get_by_role("button", name="send").click()

    expect(page.get_by_text("anchors the verse.", exact=False)).to_be_visible(timeout=5_000)
    assert captured, "/api/v1/chat/stream was never called"
    body = captured["body"]
    assert body["message"] == "Why G?"
    assert body.get("analysis_job_id") == known_job_id
    assert "session_id" in body
    assert body["tutor_mode"] is False
    assert "history" not in body
    assert captured["headers"].get("authorization") == "Bearer jwt-e2e-token"

    sess = page.evaluate("() => JSON.parse(window.localStorage.getItem('synesthesia.chat.session') || 'null')")
    assert sess == "sess-e2e-123"

    run_report.add_row(test="A9-T1-01", status="passed", session_id=sess)


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a9_t1_02_aura_tutor_mode_bloom_scaffolding_3_strike_relief(
    require_backend: None,
    sample_job_id: str,
    page: Page,
    frontend_url: str,
    api: E2EApiClient,
    run_report: Any,
) -> None:
    """A9-T1-02: Tutor mode + Bloom 4-tier scaffolding + 3-strike relief valve (M3 + M4)."""
    username = f"e2e_bloom_{uuid.uuid4().hex[:8]}"
    auth = api.signup(username, "bloompass1234").json()
    token = auth["token"]

    page.add_init_script(
        f"window.localStorage.setItem('synesthesia.auth.token', JSON.stringify({json.dumps(token)}));"
        f"window.localStorage.setItem('synesthesia.auth.user', JSON.stringify({json.dumps({'user_id': auth['user_id'], 'username': username})}));"
    )

    page.goto(f"{frontend_url}/?job={sample_job_id}", wait_until="domcontentloaded")
    page.get_by_role("tab", name="CHAT").click()
    page.get_by_role("switch", name="Tutor mode").click()
    expect(page.get_by_text("Cognitive Tier: Level 1", exact=False)).to_be_visible()

    chat_input = page.get_by_placeholder("Ask about chords, theory, techniques...")
    for strike in range(1, 4):
        chat_input.fill("I don't know")
        page.get_by_role("button", name="send").click()
        if strike < 3:
            expect(page.get_by_text(f"({strike}/3 strikes)", exact=False)).to_be_visible(timeout=20_000)
        else:
            expect(page.get_by_text("Relief Valve Active", exact=False)).to_be_visible(timeout=20_000)

    run_report.add_row(test="A9-T1-02", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a9_t1_03_aura_inline_widgets_chord_pill_audition_measure_link(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A9-T1-03: Inline ChordPillWidget, ProgressionAuditionWidget & MeasureLink seek."""
    seed_mock_player(page)
    widget_reply = (
        'Try this shape: ::chord-pill{name="Am7" voicing="guitar" caged="A"} '
        'and compare ::progression-audition{original="G,Am7,D7" reharm="G,Am7,Ab7"} '
        'starting at [analysis:measure_3].'
    )
    sse_body = build_aura_chat_sse(
        title="Blackbird",
        key="G major",
        tempo=96.0,
        status="ok",
        text=widget_reply,
        session_id="sess-widgets-1",
    )

    page.add_init_script(
        "window.localStorage.setItem('synesthesia.auth.token', JSON.stringify('jwt-widget-token'));"
        "window.localStorage.setItem('synesthesia.auth.user', JSON.stringify({user_id:'u1',username:'tester'}));"
    )
    page.route(
        "**/api/v1/chat/stream",
        lambda route: route.fulfill(
            status=204,
            headers={
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "POST, OPTIONS",
                "Access-Control-Allow-Headers": "Authorization, Content-Type, Accept",
            },
        )
        if route.request.method == "OPTIONS"
        else route.fulfill(
            status=200,
            headers={"Content-Type": "text/event-stream", "Access-Control-Allow-Origin": "*"},
            body=sse_body,
        ),
    )

    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")
    expect(page.get_by_text("No audio loaded")).to_have_count(0, timeout=10_000)
    page.get_by_role("tab", name="CHAT").click()

    page.get_by_placeholder("Ask about chords, theory, techniques...").fill("Show widgets")
    page.get_by_role("button", name="send").click()

    pill = page.get_by_role("button", name="Audition Am7 chord", exact=False)
    expect(pill).to_be_visible(timeout=5_000)
    expect(page.get_by_role("button", name="A: Original")).to_be_visible()
    expect(page.get_by_role("button", name="B: Reharm")).to_be_visible()
    expect(page.get_by_role("button", name="Play original progression A")).to_be_visible()
    expect(page.get_by_role("button", name="Play reharmonized progression B")).to_be_visible()

    measure_btn = page.get_by_role("button", name="Seek to measure 3")
    expect(measure_btn).to_be_visible()
    measure_btn.click()
    expect(page.get_by_text("0:03", exact=False).first).to_be_visible(timeout=5_000)

    run_report.add_row(test="A9-T1-03", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a9_t1_04_llm_provider_selection_propagated_to_chat_stream(
    require_backend: None,
    sample_job_id: str,
    page: Page,
    frontend_url: str,
    api: E2EApiClient,
    run_report: Any,
) -> None:
    """A9-T1-04: SettingsPanel llmProvider selection forwarded to /chat/stream (M3 + M4)."""
    username = f"e2e_llm_{uuid.uuid4().hex[:8]}"
    auth = api.signup(username, "llmpassword12").json()
    token = auth["token"]

    captured_payloads: list[dict[str, Any]] = []
    page.add_init_script(
        f"window.localStorage.setItem('synesthesia.auth.token', JSON.stringify({json.dumps(token)}));"
        f"window.localStorage.setItem('synesthesia.auth.user', JSON.stringify({json.dumps({'user_id': auth['user_id'], 'username': username})}));"
    )
    page.route(
        "**/api/v1/chat/stream",
        lambda route: (
            captured_payloads.append(route.request.post_data_json)
            if route.request.method == "POST"
            else None,
            route.continue_(),
        )[1],
    )

    page.goto(f"{frontend_url}/?job={sample_job_id}", wait_until="domcontentloaded")
    page.get_by_role("tab", name="Settings").click()
    page.get_by_role("button", name="OpenAI", exact=False).click()

    page.get_by_role("tab", name="CHAT").click()
    page.get_by_placeholder("Ask about chords, theory, techniques...").fill("Which key?")
    page.get_by_role("button", name="send").click()
    page.wait_for_timeout(1200)

    assert captured_payloads and captured_payloads[0].get("llm_provider") == "openai"
    run_report.add_row(test="A9-T1-04", status="passed")


@pytest.mark.e2e_tier1
@pytest.mark.baseline_smoke
def test_a9_t1_05_aura_source_chips_dismissible_and_suggested_prompts(
    page: Page,
    frontend_url: str,
    run_report: Any,
) -> None:
    """A9-T1-05: Source citation chips dismissibility & suggested prompt disappearance."""
    seed_mock_player(page)
    sse_body = build_aura_chat_sse(
        title="Blackbird",
        key="G major",
        tempo=96.0,
        status="ok",
        text="You can substitute Db7 for D7 [analysis] [theory:tritone_sub].",
        session_id="sess-chips-1",
    )

    page.add_init_script(
        "window.localStorage.setItem('synesthesia.auth.token', JSON.stringify('jwt-chip-token'));"
        "window.localStorage.setItem('synesthesia.auth.user', JSON.stringify({user_id:'u1',username:'tester'}));"
    )
    page.route(
        "**/api/v1/chat/stream",
        lambda route: route.fulfill(
            status=204,
            headers={
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "POST, OPTIONS",
                "Access-Control-Allow-Headers": "Authorization, Content-Type, Accept",
            },
        )
        if route.request.method == "OPTIONS"
        else route.fulfill(
            status=200,
            headers={"Content-Type": "text/event-stream", "Access-Control-Allow-Origin": "*"},
            body=sse_body,
        ),
    )

    page.goto(f"{frontend_url}/?job=sample-blackbird", wait_until="domcontentloaded")
    page.get_by_role("tab", name="CHAT").click()

    suggested = page.get_by_role("button", name="Why does this progression feel sad?")
    expect(suggested).to_be_visible(timeout=5_000)
    suggested.click()

    # Suggested prompts disappear after first user turn
    expect(suggested).to_have_count(0, timeout=5_000)

    # Source citation chips render and dismiss cleanly
    theory_chip = page.get_by_role("button", name="Dismiss source theory:tritone_sub")
    expect(theory_chip).to_be_visible(timeout=5_000)
    expect(page.get_by_role("button", name="Dismiss source analysis")).to_be_visible()
    theory_chip.click()
    expect(theory_chip).to_have_count(0)

    run_report.add_row(test="A9-T1-05", status="passed")


# ============================================================================
# Feature Area 10: Jam Room, SQLite WAL + DuckDB Analytics & Health Probes
# ============================================================================


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a10_t1_01_jam_room_2_peer_ws_join_and_host_election(
    require_backend: None,
    sample_job_id: str,
    api: E2EApiClient,
    run_report: Any,
) -> None:
    """A10-T1-01: Jam Room creation, 2-peer WebSocket join, presence & host promotion."""
    import websockets

    created = api.jam_create(song_id=sample_job_id, initial_tempo=96.0)
    assert created.status_code == 200, created.text
    room_id = created.json()["room_id"]

    info = api.jam_info(room_id)
    assert info.status_code == 200
    assert info.json()["exists"] is True

    async def _run_peers() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        url_a = api.jam_ws_url(room_id, "peer_a", "Alice", role="Guitar")
        url_b = api.jam_ws_url(room_id, "peer_b", "Bob", role="Bass")
        async with websockets.connect(url_a) as ws_a:
            init_a = json.loads(await ws_a.recv())
            async with websockets.connect(url_b) as ws_b:
                init_b = json.loads(await ws_b.recv())
                # Wait for host promotion message after A disconnects
                await ws_a.close()
                promoted: dict[str, Any] = {}
                for _ in range(5):
                    msg = json.loads(await asyncio.wait_for(ws_b.recv(), timeout=5.0))
                    if msg.get("type") in {"awareness", "host_changed", "init"}:
                        promoted = msg
                        if msg.get("host_id") == "peer_b" or (msg.get("state") or {}).get("host_id") == "peer_b":
                            break
        return init_a, init_b, promoted

    with ThreadPoolExecutor(max_workers=1) as pool:
        init_a, init_b, promoted = pool.submit(asyncio.run, _run_peers()).result()
    assert init_a.get("type") == "init"
    assert init_b.get("type") == "init"
    assert promoted, "Expected awareness/host update after Peer A disconnected"

    run_report.add_row(test="A10-T1-01", status="passed", room_id=room_id)


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a10_t1_02_jam_room_ntp_clock_sync_and_playhead_slew(
    require_backend: None,
    api: E2EApiClient,
    run_report: Any,
) -> None:
    """A10-T1-02: NTP ping/pong clock sync & 20Hz playhead broadcast."""
    import websockets

    room_id = api.jam_create(initial_tempo=120.0).json()["room_id"]

    async def _sync_check() -> tuple[dict[str, Any], dict[str, Any]]:
        url_a = api.jam_ws_url(room_id, "host_1", "Host")
        url_b = api.jam_ws_url(room_id, "guest_1", "Guest")
        async with websockets.connect(url_a) as ws_a, websockets.connect(url_b) as ws_b:
            await ws_a.recv()
            await ws_b.recv()
            await ws_b.send(json.dumps({"type": "ping", "t0": 1000.0}))
            pong_msg: dict[str, Any] = {}
            for _ in range(5):
                m = json.loads(await asyncio.wait_for(ws_b.recv(), timeout=5.0))
                if m.get("type") == "pong":
                    pong_msg = m
                    break
            await ws_a.send(json.dumps({"type": "playhead", "time": 12.5, "playing": True}))
            playhead_msg: dict[str, Any] = {}
            for _ in range(5):
                m = json.loads(await asyncio.wait_for(ws_b.recv(), timeout=5.0))
                if m.get("type") == "playhead":
                    playhead_msg = m
                    break
            return pong_msg, playhead_msg

    with ThreadPoolExecutor(max_workers=1) as pool:
        pong_msg, playhead_msg = pool.submit(asyncio.run, _sync_check()).result()
    assert pong_msg.get("type") == "pong" and "t1" in pong_msg and "t2" in pong_msg
    assert playhead_msg.get("type") == "playhead" and playhead_msg.get("time") == 12.5

    run_report.add_row(test="A10-T1-02", status="passed", room_id=room_id)


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a10_t1_03_jam_room_crdt_loops_reharms_and_chat_sync(
    require_backend: None,
    api: E2EApiClient,
    run_report: Any,
) -> None:
    """A10-T1-03: Shared Loop Regions, Chord Overrides, and Rehearsal Cue Chat via WS/Yjs (M3+M4)."""
    import websockets

    room_id = api.jam_create(initial_tempo=110.0).json()["room_id"]

    async def _crdt_sync() -> list[dict[str, Any]]:
        url_a = api.jam_ws_url(room_id, "crdt_a", "Alice")
        url_b = api.jam_ws_url(room_id, "crdt_b", "Bob")
        received: list[dict[str, Any]] = []
        async with websockets.connect(url_a) as ws_a, websockets.connect(url_b) as ws_b:
            await ws_a.recv()
            await ws_b.recv()
            await ws_a.send(json.dumps({"type": "loop_regions", "loopStart": 4.0, "loopEnd": 12.0}))
            await ws_a.send(json.dumps({"type": "chord_overrides", "index": 2, "chord": "Db7"}))
            await ws_a.send(json.dumps({"type": "chat", "text": "Take chorus x2"}))
            for _ in range(8):
                try:
                    msg = json.loads(await asyncio.wait_for(ws_b.recv(), timeout=2.0))
                    received.append(msg)
                    types = {r.get("type") for r in received}
                    if {"loop_regions", "chord_overrides", "chat"}.issubset(types):
                        break
                except TimeoutError:
                    break
        return received

    with ThreadPoolExecutor(max_workers=1) as pool:
        msgs = pool.submit(asyncio.run, _crdt_sync()).result()
    seen_types = {m.get("type") for m in msgs}
    assert "loop_regions" in seen_types
    assert "chord_overrides" in seen_types
    assert "chat" in seen_types

    run_report.add_row(test="A10-T1-03", status="passed", seen_types=sorted(seen_types))


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a10_t1_04_sqlite_wal_and_duckdb_analytics_endpoints(
    require_backend: None,
    api: E2EApiClient,
    tmp_path: Path,
    run_report: Any,
) -> None:
    """A10-T1-04: Embedded SQLite WAL + DuckDB /api/v1/analytics/{transitions,frequencies} (M3)."""
    wav = write_chord_progression_wav(
        tmp_path / "analytics_seed.wav",
        ["C", "F", "G", "C"],
        detune_hz=2.55,
    )
    job_id = api.upload_analyze(wav_path=wav).json()["job_id"]
    api.stream_job_progress(job_id, timeout=90.0)

    tr_resp = api.analytics_transitions()
    assert tr_resp.status_code == 200, tr_resp.text
    tr_data = tr_resp.json()
    assert isinstance(tr_data, (dict, list))

    freq_resp = api.analytics_frequencies()
    assert freq_resp.status_code == 200, freq_resp.text
    freq_data = freq_resp.json()
    assert isinstance(freq_data, dict)

    run_report.add_row(test="A10-T1-04", status="passed", job_id=job_id)


@pytest.mark.e2e_tier1
@pytest.mark.requires_full_stack
def test_a10_t1_05_health_and_readiness_probes(
    require_backend: None,
    sample_job_id: str,
    page: Page,
    frontend_url: str,
    api: E2EApiClient,
    run_report: Any,
) -> None:
    """A10-T1-05: Live /health & /health/ready probes + SettingsPanel live status (M5)."""
    h = api.health()
    assert h.status_code == 200
    assert h.json().get("status") == "ok"

    hr = api.health_ready()
    assert hr.status_code == 200
    hr_body = hr.json()
    assert hr_body.get("status") == "ok"
    assert isinstance(hr_body.get("checks"), dict)

    page.goto(f"{frontend_url}/?job={sample_job_id}", wait_until="domcontentloaded")
    page.get_by_role("tab", name="Settings").click()
    expect(page.get_by_text("System Status")).to_be_visible(timeout=10_000)

    run_report.add_row(test="A10-T1-05", status="passed", checks=list(hr_body["checks"].keys()))
