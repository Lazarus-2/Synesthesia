"""
backend/tests/test_jam.py
Unit and integration tests for Collaborative Jam Rooms router,
JamRoomManager, WebSocket NTP clock sync, and shared playback telemetry.
"""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.routers.jam import JamRoom, JamRoomManager, PeerConnection
from backend.routers.jam import router as jam_router

# Test app mounting jam_router exactly as done in backend.main
app = FastAPI()
app.include_router(jam_router, prefix="/api/v1")
app.include_router(jam_router)


def test_jam_room_manager_lifecycle():
    manager = JamRoomManager()
    room = manager.get_or_create_room("room_123", song_id="song_abc")

    assert room.room_id == "room_123"
    assert room.room_config["songId"] == "song_abc"
    assert manager.get_room("room_123") is room

    # Clean up empty room
    manager.remove_room_if_empty("room_123")
    assert manager.get_room("room_123") is None


def test_jam_room_host_reassignment():
    room = JamRoom("room_test")
    p1 = PeerConnection(None, "peer_1", user_name="Alice", is_host=True)
    p2 = PeerConnection(None, "peer_2", user_name="Bob", is_host=False)

    room.add_peer(p1)
    room.add_peer(p2)
    assert room.room_config["hostId"] == "peer_1"

    # Alice leaves -> Bob should automatically become host
    room.remove_peer("peer_1")
    assert "peer_1" not in room.peers
    assert room.room_config["hostId"] == "peer_2"
    assert p2.is_host is True


def test_jam_rest_endpoints():
    client = TestClient(app)

    # 1. Create a room
    create_res = client.post("/api/v1/jam/create", json={"song_id": "song_xyz", "initial_tempo": 130.0})
    assert create_res.status_code == 200
    data = create_res.json()
    room_id = data["room_id"]
    assert room_id.startswith("jam_")
    assert data["config"]["tempo"] == 130.0
    assert data["config"]["songId"] == "song_xyz"

    # 2. Query room info
    info_res = client.get(f"/api/v1/jam/{room_id}/info")
    assert info_res.status_code == 200
    info = info_res.json()
    assert info["exists"] is True
    assert info["room_id"] == room_id
    assert info["state"]["config"]["tempo"] == 130.0

    # 3. Query non-existent room info
    missing_res = client.get("/api/v1/jam/jam_nonexistent_xyz/info")
    assert missing_res.status_code == 200
    assert missing_res.json()["exists"] is False


def test_jam_websocket_ntp_and_broadcast():
    client = TestClient(app)

    room_id = "test_ws_room"

    # Connect Peer 1 (Alice)
    with client.websocket_connect(f"/jam/{room_id}/ws?user=Alice&role=Guitar&color=%23ffd9ab") as ws1:
        init1 = ws1.receive_json()
        assert init1["type"] == "init"
        assert init1["is_host"] is True
        client_id_1 = init1["client_id"]

        # NTP Clock Sync ping/pong
        ws1.send_json({"type": "ping", "t0": 1000.0})
        pong = ws1.receive_json()
        assert pong["type"] == "pong"
        assert pong["t0"] == 1000.0
        assert "t1" in pong
        assert "t2" in pong
        assert pong["t2"] >= pong["t1"]

        # Connect Peer 2 (Bob)
        with client.websocket_connect(f"/jam/{room_id}/ws?user=Bob&role=Bass&color=%236ee7b7") as ws2:
            init2 = ws2.receive_json()
            assert init2["type"] == "init"
            assert init2["is_host"] is False

            # Peer 1 receives awareness update about Bob joining
            peer_join_msg = ws1.receive_json()
            assert peer_join_msg["type"] == "awareness"

            # Peer 1 broadcasts 20Hz playhead update
            ws1.send_json({
                "type": "playhead",
                "t": 32.5,
                "rate": 1.0,
                "isPlaying": True,
            })

            # Peer 2 receives playhead update
            playhead_msg = ws2.receive_json()
            assert playhead_msg["type"] == "playhead"
            assert playhead_msg["t"] == 32.5
            assert playhead_msg["rate"] == 1.0
            assert playhead_msg["isPlaying"] is True
            assert playhead_msg["sender"] == client_id_1

            # Peer 2 broadcasts loop regions
            ws2.send_json({
                "type": "loop_regions",
                "regions": [{"id": "loop_1", "start": 16.0, "end": 24.0, "label": "Solo"}],
            })

            # Peer 1 receives loop regions
            loop_msg = ws1.receive_json()
            assert loop_msg["type"] == "loop_regions"
            assert len(loop_msg["regions"]) == 1
            assert loop_msg["regions"][0]["label"] == "Solo"

            # Peer 1 broadcasts chord override
            ws1.send_json({
                "type": "chord_overrides",
                "overrides": {"16.0": "Ebm9"},
            })

            # Peer 2 receives chord overrides
            chord_msg = ws2.receive_json()
            assert chord_msg["type"] == "chord_overrides"
            assert chord_msg["overrides"]["16.0"] == "Ebm9"

            # Peer 2 sends rehearsal cue / chat
            ws2.send_json({
                "type": "chat",
                "text": "Modulate up half step on repeat",
            })

            # Both peers receive chat
            chat1 = ws1.receive_json()
            chat2 = ws2.receive_json()
            assert chat1["type"] == "chat"
            assert chat1["text"] == "Modulate up half step on repeat"
            assert chat1["user"] == "Bob"
            assert chat2["text"] == "Modulate up half step on repeat"
