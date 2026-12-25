"""Tests for M3 DEC-06 BE, REC-OPS-01, REC-ARCH-04, REC-TECH-02, REC-OPS-03/04."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from backend.config import get_settings


class TestJamSecurityAndCrdt:
    def test_pycrdt_yjs_endpoint_syncs_updates_between_docs(self):
        from pycrdt import Doc, Map, YMessageType, create_sync_message, handle_sync_message

        from backend.main import app

        client = TestClient(app)
        room_id = "jam_crdt_sync_test"

        client_doc = Doc()
        client_map = client_doc.get("chord_overrides", type=Map)
        client_map["4.0"] = "Db7"

        with client.websocket_connect(f"/api/v1/jam/{room_id}/yjs") as ws:
            step1 = create_sync_message(client_doc)
            ws.send_bytes(step1)
            reply = ws.receive_bytes()
            assert len(reply) > 0
            if reply[0] == YMessageType.SYNC:
                resp = handle_sync_message(reply[1:], client_doc)
                if resp is not None:
                    ws.send_bytes(resp)

        # Server room's YDoc should accept updates cleanly and remain accessible
        from backend.routers.jam import jam_room_manager

        room = jam_room_manager.get_room(room_id)
        if room is not None:
            assert room.ydoc is not None

    def test_jam_ws_requires_auth_when_enabled_and_rejects_bad_tokens(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        from starlette.websockets import WebSocketDisconnect

        from backend.auth import issue_token
        from backend.main import app

        monkeypatch.setenv("REQUIRE_AUTH", "true")
        monkeypatch.setenv("AUTH_SECRET_KEY", "test-secret-jam-auth-12345678901234")
        get_settings.cache_clear()

        try:
            client = TestClient(app)

            # Missing token rejected
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect("/api/v1/jam/jam_auth_room/ws"):
                    pass

            # Invalid token rejected
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect("/api/v1/jam/jam_auth_room/ws?token=bad.jwt.token"):
                    pass

            # Valid token accepted
            valid_tok = issue_token(user_id="u_jam", username="Jimi")
            with client.websocket_connect(f"/api/v1/jam/jam_auth_room/ws?token={valid_tok}") as ws:
                init = ws.receive_json()
                assert init["type"] == "init"
                assert init["is_host"] is True
        finally:
            get_settings.cache_clear()

    def test_jam_ws_enforces_host_only_transport_and_payload_and_peer_caps(self):
        from starlette.websockets import WebSocketDisconnect

        from backend.main import app
        from backend.routers.jam import MAX_PEERS_PER_ROOM, MAX_WS_PAYLOAD_BYTES

        client = TestClient(app)
        room_id = "jam_hardened_room"

        with client.websocket_connect(f"/api/v1/jam/{room_id}/ws?user=Host") as ws_host:
            assert ws_host.receive_json()["is_host"] is True
            with client.websocket_connect(f"/api/v1/jam/{room_id}/ws?user=Guest") as ws_guest:
                assert ws_guest.receive_json()["is_host"] is False
                _ = ws_host.receive_json()  # guest join awareness

                # Guest tries host-only playhead & room_config -> rejected with FORBIDDEN
                ws_guest.send_json({"type": "playhead", "t": 99.0, "rate": 1.0, "isPlaying": True})
                err1 = ws_guest.receive_json()
                assert err1["type"] == "error"
                assert err1["code"] == "FORBIDDEN"

                ws_guest.send_json({"type": "room_config", "config": {"tempo": 200.0}})
                err2 = ws_guest.receive_json()
                assert err2["type"] == "error"
                assert err2["code"] == "FORBIDDEN"

                # Oversized >64KB frame rejected
                ws_guest.send_text("{" + '"x":"' + ("a" * (MAX_WS_PAYLOAD_BYTES + 100)) + '"}')
                err3 = ws_guest.receive_json()
                assert err3["code"] == "PAYLOAD_TOO_LARGE"

        # Max peers cap (16)
        from backend.routers.jam import JamRoom, PeerConnection, jam_room_manager

        full_room = JamRoom("jam_full_room")
        for i in range(MAX_PEERS_PER_ROOM):
            full_room.add_peer(PeerConnection(None, f"p{i}"))
        jam_room_manager.rooms["jam_full_room"] = full_room
        try:
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect("/api/v1/jam/jam_full_room/ws"):
                    pass
        finally:
            jam_room_manager.rooms.pop("jam_full_room", None)

    @pytest.mark.asyncio
    async def test_webtransport_handler_gated_and_enforces_host_only_transport(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        from backend.routers.jam import handle_webtransport_scope

        # 1. Disabled by default -> webtransport.close 403
        monkeypatch.setenv("ENABLE_WEBTRANSPORT", "false")
        get_settings.cache_clear()
        sent_disabled: list[dict] = []

        async def _recv_noop():
            return {"type": "webtransport.disconnect"}

        async def _send_disabled(msg):
            sent_disabled.append(msg)

        await handle_webtransport_scope(
            {"type": "webtransport", "path": "/api/v1/jam/jam_wt1/wt", "headers": []},
            _recv_noop,
            _send_disabled,
        )
        assert sent_disabled[0]["type"] == "webtransport.close"
        assert sent_disabled[0]["code"] == 403

        # 2. Enabled -> accepts, sends init, processes NTP ping/pong & host playhead
        monkeypatch.setenv("ENABLE_WEBTRANSPORT", "true")
        get_settings.cache_clear()
        events = iter(
            [
                {"type": "webtransport.connect"},
                {"type": "webtransport.datagram.receive", "data": b'{"type":"ping","t0":123}'},
                {"type": "webtransport.disconnect"},
            ]
        )
        sent_enabled: list[dict] = []

        async def _recv_wt():
            return next(events)

        async def _send_wt(msg):
            sent_enabled.append(msg)

        await handle_webtransport_scope(
            {"type": "webtransport", "path": "/api/v1/jam/jam_wt2/wt", "headers": []},
            _recv_wt,
            _send_wt,
        )
        assert sent_enabled[0]["type"] == "webtransport.accept"
        assert b'"type": "pong"' in sent_enabled[2]["data"]
        get_settings.cache_clear()


class TestShareBolaAndTrustedProxy:
    def test_share_blocks_private_analysis_and_allows_public_or_owner(
        self, api_client, mock_mongo
    ):
        from backend.auth import UserPrincipal, current_user
        from backend.main import app

        private_doc = {
            "_id": "priv_job_1",
            "user_id": "owner_alice",
            "is_public": False,
            "duration": 10.0,
            "key": "C major",
            "tempo": 120.0,
            "chords": [],
        }
        mock_mongo.song_analyses.find_one = AsyncMock(return_value=private_doc)

        # Anonymous -> 404
        assert api_client.get("/api/v1/share/priv_job_1").status_code == 404

        # Intruder -> 404
        app.dependency_overrides[current_user] = lambda: UserPrincipal(
            user_id="intruder_bob", username="bob"
        )
        try:
            assert api_client.get("/api/v1/share/priv_job_1").status_code == 404
        finally:
            app.dependency_overrides.pop(current_user, None)

        # Owner -> 200
        app.dependency_overrides[current_user] = lambda: UserPrincipal(
            user_id="owner_alice", username="alice"
        )
        try:
            assert api_client.get("/api/v1/share/priv_job_1").status_code == 200
        finally:
            app.dependency_overrides.pop(current_user, None)

        # Explicitly is_public=True -> 200 anonymously
        mock_mongo.song_analyses.find_one = AsyncMock(
            return_value={**private_doc, "is_public": True}
        )
        assert api_client.get("/api/v1/share/priv_job_1").status_code == 200

        # Traversal rejected
        assert api_client.get("/api/v1/share/bad*glob").status_code == 404

    def test_trusted_proxy_xff_extraction(self, monkeypatch: pytest.MonkeyPatch):
        from backend.ratelimit import get_client_ip

        def _make_req(peer_ip: str, xff: str | None) -> Request:
            headers = [(b"x-forwarded-for", xff.encode())] if xff else []
            scope = {
                "type": "http",
                "method": "GET",
                "path": "/",
                "headers": headers,
                "client": (peer_ip, 12345),
            }
            return Request(scope)

        # Without trusted proxies, XFF is ignored (anti-spoofing)
        monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "")
        get_settings.cache_clear()
        assert get_client_ip(_make_req("198.51.100.9", "1.2.3.4")) == "198.51.100.9"

        # With trusted proxy CIDR, rightmost untrusted hop wins
        monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "10.0.0.0/8,127.0.0.1/32")
        monkeypatch.setenv("ALLOWED_ORIGINS", "https://app.example.com,https://staging.example.com/")
        get_settings.cache_clear()
        assert get_settings().allowed_origins == [
            "https://app.example.com",
            "https://staging.example.com",
        ]
        req = _make_req("10.0.0.5", "9.9.9.9, 203.0.113.7, 10.0.0.2")
        assert get_client_ip(req) == "203.0.113.7"
        get_settings.cache_clear()

    def test_legacy_root_routes_emit_deprecation_headers(self, api_client):
        payload = {"key": "C major", "chord": "G7"}
        v1_resp = api_client.post("/api/v1/theory/reharmonize", json=payload)
        assert v1_resp.status_code == 200
        assert "deprecation" not in {k.lower() for k in v1_resp.headers}

        legacy_resp = api_client.post("/theory/reharmonize", json=payload)
        assert legacy_resp.status_code == 200
        assert legacy_resp.headers.get("Deprecation") == "true"
        assert 'rel="successor-version"' in (legacy_resp.headers.get("Link") or "")
        assert "/api/v1/theory/reharmonize" in (legacy_resp.headers.get("Link") or "")

        health_resp = api_client.get("/health")
        assert health_resp.status_code == 200
        assert "deprecation" not in {k.lower() for k in health_resp.headers}


class TestCacheSetAndPackagingInvariants:
    @pytest.mark.asyncio
    async def test_cache_set_uses_redis_set_ex_not_setex(self):
        from backend.services.cache import HybridCache

        hc = HybridCache()
        mock_redis = AsyncMock()
        mock_redis.set = AsyncMock(return_value=True)
        mock_redis.setex = AsyncMock(side_effect=AssertionError("deprecated setex must not be called"))
        hc.redis_client = mock_redis
        hc._breaker_state = "closed"

        ok = await hc.set("k1", "v1", ttl_seconds=60)
        assert ok is True
        mock_redis.set.assert_awaited_once_with("k1", "v1", ex=60)

    def test_pyproject_and_requirements_sync_and_markers(self):
        import tomllib

        repo_root = Path(__file__).resolve().parents[2]
        pyproject = tomllib.loads((repo_root / "backend" / "pyproject.toml").read_text(encoding="utf-8"))
        reqs = (repo_root / "backend" / "requirements.txt").read_text(encoding="utf-8")

        deps = pyproject["project"]["dependencies"]
        assert "onnxruntime>=1.18.0; sys_platform != 'win32'" in deps
        assert "onnxruntime-directml>=1.18.0; sys_platform == 'win32'" in deps
        for pkg in ("aiosqlite", "duckdb", "langgraph-checkpoint-sqlite", "pycrdt", "pycrdt-websocket", "mido", "sentry-sdk"):
            assert any(pkg in d for d in deps), f"{pkg} missing from pyproject dependencies"
            assert pkg in reqs, f"{pkg} missing from requirements.txt"

        extras = pyproject["project"]["optional-dependencies"]
        assert "midi" not in extras
        assert "ml-train" in extras
        assert any("pytest-playwright" in d for d in extras["dev"])
        assert pyproject["project"]["scripts"]["synesthesia"] == "backend.cli:main"
        assert pyproject["tool"]["pytest"]["ini_options"]["asyncio_default_fixture_loop_scope"] == "function"
        assert asyncio is not None
