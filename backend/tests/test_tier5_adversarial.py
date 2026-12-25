"""Tier-5 White-Box Adversarial & Regression Probes (SPEC.md §3.3)."""

from __future__ import annotations

import asyncio
import math
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from starlette.requests import Request
from starlette.websockets import WebSocketDisconnect

from backend.config import get_settings


def _midi_hz(m: int) -> float:
    return 440.0 * (2.0 ** ((m - 69) / 12.0))


def _synth_rich_chord(midis: tuple[int, ...], duration_s: float = 2.0, sr: int = 22050) -> np.ndarray:
    n = int(round(duration_s * sr))
    t = np.arange(n, dtype=np.float32) / float(sr)
    w = np.zeros(n, dtype=np.float32)
    for m in midis:
        f0 = _midi_hz(m)
        for k in range(1, 4):
            if f0 * k < sr * 0.45:
                w += (1.0 / (k**1.25)) * np.sin(2.0 * math.pi * f0 * k * t)
    env = np.minimum(1.0, t / 0.02) * np.minimum(1.0, (duration_s - t) / 0.02)
    w *= env.astype(np.float32)
    peak = float(np.max(np.abs(w)))
    return ((w / peak) * 0.5).astype(np.float32) if peak > 1e-6 else w


class TestTier5SecurityAndAuthz:
    def test_share_sqlite_bola_and_traversal_slugs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from backend.auth import UserPrincipal, current_user
        from backend.main import app
        from backend.ratelimit import limiter
        from backend.repositories.sqlite.analysis_repo import SqliteAnalysisRepository

        db_path = tmp_path / "share_t5.db"
        monkeypatch.setenv("DATABASE_BACKEND", "sqlite")
        monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
        monkeypatch.setenv("REDIS_ENABLED", "false")
        monkeypatch.setenv("ORCHESTRATOR_MODE", "local")
        get_settings.cache_clear()

        async def _seed() -> None:
            repo = SqliteAnalysisRepository(db_path=str(db_path))
            await repo.save(
                "priv_sqlite_t5",
                {
                    "_id": "priv_sqlite_t5",
                    "user_id": "owner_alice",
                    "is_public": False,
                    "duration": 10.0,
                    "key": "C major",
                    "tempo": 120.0,
                    "chords": [],
                },
            )
            await repo.save(
                "pub_sqlite_t5",
                {
                    "_id": "pub_sqlite_t5",
                    "user_id": "owner_alice",
                    "is_public": True,
                    "duration": 10.0,
                    "key": "G major",
                    "tempo": 100.0,
                    "chords": [],
                },
            )

        asyncio.run(_seed())
        limiter.enabled = False
        try:
            client = TestClient(app, raise_server_exceptions=False)
            assert client.get("/api/v1/share/priv_sqlite_t5").status_code == 404

            app.dependency_overrides[current_user] = lambda: UserPrincipal(
                user_id="intruder_bob", username="bob"
            )
            assert client.get("/api/v1/share/priv_sqlite_t5").status_code == 404

            app.dependency_overrides[current_user] = lambda: UserPrincipal(
                user_id="owner_alice", username="alice"
            )
            assert client.get("/api/v1/share/priv_sqlite_t5").status_code == 200
            app.dependency_overrides.pop(current_user, None)

            assert client.get("/api/v1/share/pub_sqlite_t5").status_code == 200

            for slug in ("..%2Fsecret", "bad*glob", "bad?q", "bad..id", "a" * 65):
                assert client.get(f"/api/v1/share/{slug}").status_code == 404
        finally:
            app.dependency_overrides.pop(current_user, None)
            limiter.enabled = True
            get_settings.cache_clear()

    def test_trusted_proxy_ignores_xff_from_untrusted_peer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from backend.ratelimit import get_client_ip

        monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "10.0.0.0/8, ::1/128")
        get_settings.cache_clear()
        try:
            scope = {
                "type": "http",
                "method": "GET",
                "path": "/",
                "headers": [(b"x-forwarded-for", b"127.0.0.1, 10.0.0.1")],
                "client": ("203.0.113.99", 54321),
            }
            assert get_client_ip(Request(scope)) == "203.0.113.99"
        finally:
            get_settings.cache_clear()

    def test_jam_ws_oversize_closes_with_1009(self) -> None:
        from backend.main import app
        from backend.routers.jam import MAX_WS_PAYLOAD_BYTES, jam_room_manager

        client = TestClient(app)
        room_id = "jam_t5_sec_1009"
        jam_room_manager.rooms.pop(room_id, None)
        try:
            with client.websocket_connect(f"/api/v1/jam/{room_id}/ws?client_id=host_alice&user=Alice") as ws_host:
                init_host = ws_host.receive_json()
                assert init_host["is_host"] is True

                # Oversized >64KB payload closes with WebSocket code 1009
                with client.websocket_connect(f"/api/v1/jam/{room_id}/ws?user=Bob") as ws_bob:
                    _ = ws_bob.receive_json()
                    ws_bob.send_text("{" + '"x":"' + ("a" * (MAX_WS_PAYLOAD_BYTES + 100)) + '"}')
                    err = ws_bob.receive_json()
                    assert err["code"] == "PAYLOAD_TOO_LARGE"
                    with pytest.raises(WebSocketDisconnect) as exc_info:
                        ws_bob.receive_text()
                    assert exc_info.value.code == 1009
        finally:
            jam_room_manager.rooms.pop(room_id, None)

    def test_jam_ws_blocks_host_id_impersonation(self) -> None:
        """Guest passing active host's client_id must NOT inherit is_host=True or control playhead."""
        from backend.main import app
        from backend.routers.jam import jam_room_manager

        client = TestClient(app)
        room_id = "jam_t5_sec_hijack"
        jam_room_manager.rooms.pop(room_id, None)
        try:
            with client.websocket_connect(f"/api/v1/jam/{room_id}/ws?client_id=host_alice&user=Alice") as ws_host:
                init_host = ws_host.receive_json()
                assert init_host["is_host"] is True

                with pytest.raises(WebSocketDisconnect):
                    with client.websocket_connect(
                        f"/api/v1/jam/{room_id}/ws?client_id=host_alice&user=Mallory"
                    ) as ws_evil:
                        init_evil = ws_evil.receive_json()
                        assert init_evil["is_host"] is False
                        ws_evil.send_json({"type": "playhead", "t": 77.7, "rate": 1.0, "isPlaying": True})
                        resp = ws_evil.receive_json()
                        assert resp.get("code") == "FORBIDDEN"
        finally:
            jam_room_manager.rooms.pop(room_id, None)

    def test_duckdb_read_only_rejects_writes_and_blocks_sqli(self, tmp_path: Path) -> None:
        from backend.repositories.sqlite.analysis_repo import SqliteAnalysisRepository
        from backend.services.duckdb_analytics import EmbeddedMusicologyAnalytics

        db_path = tmp_path / "duck_ro.db"

        async def _seed() -> None:
            repo = SqliteAnalysisRepository(db_path=str(db_path))
            await repo.save(
                "s1",
                {
                    "_id": "s1",
                    "user_id": "alice",
                    "key": "C major",
                    "tempo": 120.0,
                    "chords": [
                        {"chord": "C", "start": 0.0, "end": 1.0},
                        {"chord": "G", "start": 1.0, "end": 2.0},
                    ],
                },
            )

        asyncio.run(_seed())
        import duckdb

        eng = EmbeddedMusicologyAnalytics(duckdb_path=":memory:", sqlite_path=db_path)
        try:
            with pytest.raises(duckdb.InvalidInputException):
                eng.con.execute("DELETE FROM sqlite_db.analyses")
            assert eng.get_top_chords(limit=10, user_id="' OR '1'='1' --", scope_to_user=True) == []
        finally:
            eng.close()

    def test_local_llm_provider_end_to_end_chat_and_stream(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from backend.chains import aura_agent, llm_factory
        from backend.main import app
        from backend.ratelimit import limiter
        from backend.tests.test_aura_agent import ScriptedChatModel, _spy_tool

        monkeypatch.setenv("DATABASE_BACKEND", "sqlite")
        monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "chat_local_t5.db"))
        monkeypatch.setenv("REDIS_ENABLED", "false")
        monkeypatch.setenv("ORCHESTRATOR_MODE", "local")
        get_settings.cache_clear()

        seen_providers: list[str] = []

        def _spy_build_provider_llm(provider: str, model: str, temperature: float, api_key: str = ""):
            del model, temperature, api_key
            seen_providers.append(provider)
            return ScriptedChatModel(responses=[AIMessage(content="Local provider OK.")])

        limiter.enabled = False
        try:
            with (
                patch.object(llm_factory, "_build_provider_llm", side_effect=_spy_build_provider_llm),
                patch.object(aura_agent, "_tools_enabled", return_value=True),
                patch("backend.chains.aura_tools.TOOLS", [_spy_tool]),
            ):
                client = TestClient(app, raise_server_exceptions=False)
                r = client.post(
                    "/api/v1/chat",
                    json={"message": "Hi", "tutor_mode": False, "llm_provider": "local"},
                )
                assert r.status_code == 200
                assert "Local provider OK." in r.json()["reply"]

                with client.stream(
                    "POST",
                    "/api/v1/chat/stream",
                    json={"message": "Explain", "tutor_mode": True, "llm_provider": "local"},
                ) as s:
                    assert s.status_code == 200
                    body = "".join(s.iter_text())
                assert "event: scaffolding" in body
                assert "event: done" in body
                assert seen_providers and all(p == "ollama" for p in seen_providers)
        finally:
            limiter.enabled = True
            get_settings.cache_clear()


class TestTier5MlAndPipelineInvariants:
    def test_no_legacy_shims_dummy_weights_or_nc_btc_files(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        assert not (repo_root / "backend" / "ml" / "_basic_pitch_cli.py").exists()
        assert not (repo_root / "scripts" / "setup-midi.sh").exists()
        assert not (repo_root / "backend" / "ml" / "models" / "htdemucs_v4_int8.onnx").exists()

        demucs_model = repo_root / "backend" / "ml" / "models" / "htdemucs_fp16weights.onnx"
        assert demucs_model.exists()
        assert demucs_model.stat().st_size >= 10_000_000

    def test_btc_and_chord_detection_torch_free_inversions_and_silence(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from backend.ml.btc_onnx import BtcOnnxEngine
        from backend.ml.chord_detection import detect_chords

        # Verify in a clean subprocess so earlier tests (e.g. Demucs export)
        # that legitimately import torch cannot pollute this invariant.
        repo_root = Path(__file__).resolve().parents[2]
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; "
                "from backend.ml.btc_onnx import BtcOnnxEngine; "
                "from backend.ml.chord_detection import detect_chords; "
                "assert 'torch' not in sys.modules, 'torch was imported!'",
            ],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"torch imported cleanly check failed: {proc.stderr}"

        monkeypatch.setitem(sys.modules, "torch", None)  # type: ignore[arg-type]

        engine = BtcOnnxEngine()
        assert engine.is_available() is True

        for expected, bass_m, upper in (
            ("F/A", 33, (53, 57, 60)),
            ("Am/C", 36, (57, 60, 64)),
            ("G/B", 35, (55, 59, 62)),
        ):
            wav = _synth_rich_chord((bass_m,) + upper, duration_s=2.0)
            labels = [s.chord for s in engine.predict_chords(wav)]
            assert expected in labels, f"Expected {expected} in {labels}"

        silence = np.zeros(22050 * 2, dtype=np.float32)
        assert [s.chord for s in engine.predict_chords(silence)] == ["N.C."]
        assert [e.chord for e in detect_chords(y=silence, sr=22050)] == ["N.C."]
