"""
backend/routers/jam.py
Collaborative Jam Rooms router with high-resolution NTP clock synchronization,
20Hz playhead datagrams, synchronized loop regions, chord reharmonization overrides,
and multi-user instrument awareness.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

router = APIRouter(tags=["jam"])


class PeerConnection:
    """Represents a connected peer in a collaborative jam room."""

    def __init__(
        self,
        websocket: WebSocket,
        client_id: str,
        user_name: str = "Anonymous",
        role: str = "Guitar",
        color: str = "#ffd9ab",
        is_host: bool = False,
    ):
        self.websocket = websocket
        self.client_id = client_id
        self.user_name = user_name
        self.role = role
        self.color = color
        self.is_host = is_host
        self.is_muted = False
        self.is_solo = False
        self.last_seen = time.time()

    def to_dict(self) -> dict[str, Any]:
        return {
            "client_id": self.client_id,
            "user_name": self.user_name,
            "role": self.role,
            "color": self.color,
            "is_host": self.is_host,
            "is_muted": self.is_muted,
            "is_solo": self.is_solo,
            "last_seen": self.last_seen,
        }


class JamRoom:
    """In-memory room maintaining shared playback state, loop bookmarks,

    reharmonizations, and peer presence.
    """

    def __init__(self, room_id: str, host_id: str | None = None, song_id: str | None = None):
        self.room_id = room_id
        self.created_at = time.time()
        self.peers: dict[str, PeerConnection] = {}
        self.room_config: dict[str, Any] = {
            "songId": song_id,
            "tempo": 120.0,
            "masterPlaybackRate": 1.0,
            "isPlaying": False,
            "masterPlayhead": 0.0,
            "hostId": host_id,
            "lastPlayheadUpdate": time.time() * 1000.0,
        }
        self.loop_regions: list[dict[str, Any]] = []
        self.chord_overrides: dict[str, str] = {}
        self._lock = asyncio.Lock()

    def add_peer(self, peer: PeerConnection) -> None:
        if not self.peers and not self.room_config.get("hostId"):
            peer.is_host = True
            self.room_config["hostId"] = peer.client_id
        self.peers[peer.client_id] = peer

    def remove_peer(self, client_id: str) -> None:
        if client_id in self.peers:
            del self.peers[client_id]
            if self.room_config.get("hostId") == client_id:
                if self.peers:
                    next_host = next(iter(self.peers.values()))
                    next_host.is_host = True
                    self.room_config["hostId"] = next_host.client_id
                else:
                    self.room_config["hostId"] = None

    async def broadcast(self, message: dict[str, Any], exclude_client_id: str | None = None) -> None:
        dead_clients: list[str] = []
        for cid, peer in list(self.peers.items()):
            if exclude_client_id and cid == exclude_client_id:
                continue
            try:
                await peer.websocket.send_json(message)
            except Exception as e:
                logger.debug(f"JamRoom [{self.room_id}] broadcast error for client {cid}: {e}")
                dead_clients.append(cid)
        for cid in dead_clients:
            self.remove_peer(cid)

    def get_awareness(self) -> list[dict[str, Any]]:
        return [peer.to_dict() for peer in self.peers.values()]

    def get_state(self) -> dict[str, Any]:
        return {
            "room_id": self.room_id,
            "config": self.room_config,
            "loop_regions": self.loop_regions,
            "chord_overrides": self.chord_overrides,
            "peers": self.get_awareness(),
        }


class JamRoomManager:
    """Singleton in-memory manager for active jam rooms."""

    def __init__(self):
        self.rooms: dict[str, JamRoom] = {}
        self._lock = asyncio.Lock()

    def get_or_create_room(
        self,
        room_id: str,
        host_id: str | None = None,
        song_id: str | None = None,
    ) -> JamRoom:
        if room_id not in self.rooms:
            self.rooms[room_id] = JamRoom(room_id=room_id, host_id=host_id, song_id=song_id)
        return self.rooms[room_id]

    def get_room(self, room_id: str) -> JamRoom | None:
        return self.rooms.get(room_id)

    def remove_room_if_empty(self, room_id: str) -> None:
        room = self.rooms.get(room_id)
        if room and not room.peers:
            del self.rooms[room_id]


jam_room_manager = JamRoomManager()


# -----------------------------------------------------------------------------
# REST Endpoints
# -----------------------------------------------------------------------------

class CreateJamRoomRequest(BaseModel):
    song_id: str | None = Field(default=None, description="Optional associated song/analysis ID")
    initial_tempo: float = Field(default=120.0, ge=30.0, le=300.0)


class CreateJamRoomResponse(BaseModel):
    room_id: str
    ws_url: str
    config: dict[str, Any]


@router.post("/jam/create", response_model=CreateJamRoomResponse)
async def create_jam_room(req: CreateJamRoomRequest) -> CreateJamRoomResponse:
    """Create a new collaborative jam room."""
    room_id = f"jam_{uuid.uuid4().hex[:8]}"
    room = jam_room_manager.get_or_create_room(room_id, song_id=req.song_id)
    room.room_config["tempo"] = req.initial_tempo
    return CreateJamRoomResponse(
        room_id=room_id,
        ws_url=f"/jam/{room_id}/ws",
        config=room.room_config,
    )


@router.get("/jam/{room_id}/info")
async def get_jam_room_info(room_id: str) -> dict[str, Any]:
    """Retrieve current state and participant awareness for a room."""
    room = jam_room_manager.get_room(room_id)
    if not room:
        return {"exists": False, "room_id": room_id, "state": None}
    return {"exists": True, "room_id": room_id, "state": room.get_state()}


# -----------------------------------------------------------------------------
# WebSocket Real-Time Endpoint
# -----------------------------------------------------------------------------

@router.websocket("/jam/{room_id}/ws")
async def jam_websocket_endpoint(
    websocket: WebSocket,
    room_id: str,
    client_id: str = Query(default=""),
    user: str = Query(default="Anonymous"),
    role: str = Query(default="Guitar"),
    color: str = Query(default="#ffd9ab"),
):
    """Real-time bi-directional collaborative Jam Room WebSocket.

    Supports:
    - High-precision NTP ping/pong clock synchronization.
    - 20Hz playhead datagram distribution with timestamped offset tracking.
    - Loop region synchronization.
    - Chord override and reharmonization broadcast.
    - Participant presence and awareness updates.
    """
    await websocket.accept()
    effective_client_id = client_id or f"peer_{uuid.uuid4().hex[:6]}"

    room = jam_room_manager.get_or_create_room(room_id)
    is_host = (len(room.peers) == 0) or (room.room_config.get("hostId") == effective_client_id)

    peer = PeerConnection(
        websocket=websocket,
        client_id=effective_client_id,
        user_name=user,
        role=role,
        color=color,
        is_host=is_host,
    )
    room.add_peer(peer)

    # Send initial full state to newly joined peer
    await websocket.send_json({
        "type": "init",
        "room_id": room_id,
        "client_id": effective_client_id,
        "is_host": peer.is_host,
        "state": room.get_state(),
    })

    # Broadcast updated awareness to other peers
    await room.broadcast(
        {
            "type": "awareness",
            "peers": room.get_awareness(),
            "event": "join",
            "peer": peer.to_dict(),
        },
        exclude_client_id=effective_client_id,
    )

    try:
        while True:
            data = await websocket.receive_json()
            msg_type = data.get("type")

            # 1. High-resolution NTP Clock Synchronization
            if msg_type == "ping":
                t1 = time.time() * 1000.0  # Server arrival time in ms
                t2 = time.time() * 1000.0  # Server departure time in ms
                await websocket.send_json({
                    "type": "pong",
                    "t0": data.get("t0", 0),
                    "t1": t1,
                    "t2": t2,
                })

            # 2. 20Hz Master Playhead Datagrams
            elif msg_type == "playhead":
                t = float(data.get("t", 0.0))
                rate = float(data.get("rate", 1.0))
                is_playing = bool(data.get("isPlaying", False))
                room.room_config["masterPlayhead"] = t
                room.room_config["masterPlaybackRate"] = rate
                room.room_config["isPlaying"] = is_playing
                room.room_config["lastPlayheadUpdate"] = time.time() * 1000.0

                await room.broadcast(
                    {
                        "type": "playhead",
                        "t": t,
                        "rate": rate,
                        "isPlaying": is_playing,
                        "sender": effective_client_id,
                        "server_time": time.time() * 1000.0,
                    },
                    exclude_client_id=effective_client_id,
                )

            # 3. Synchronized Loop Regions
            elif msg_type == "loop_regions":
                regions = data.get("regions", [])
                if isinstance(regions, list):
                    room.loop_regions = regions
                    await room.broadcast(
                        {
                            "type": "loop_regions",
                            "regions": room.loop_regions,
                            "sender": effective_client_id,
                        },
                        exclude_client_id=effective_client_id,
                    )

            # 4. Synchronized Chord Overrides (Reharmonizations)
            elif msg_type == "chord_overrides":
                overrides = data.get("overrides", {})
                if isinstance(overrides, dict):
                    room.chord_overrides.update(overrides)
                    await room.broadcast(
                        {
                            "type": "chord_overrides",
                            "overrides": room.chord_overrides,
                            "sender": effective_client_id,
                        },
                        exclude_client_id=effective_client_id,
                    )

            # 5. Presence & Instrument Awareness
            elif msg_type == "awareness":
                peer.user_name = data.get("user", peer.user_name)
                peer.role = data.get("role", peer.role)
                peer.color = data.get("color", peer.color)
                if "is_muted" in data:
                    peer.is_muted = bool(data["is_muted"])
                if "is_solo" in data:
                    peer.is_solo = bool(data["is_solo"])
                peer.last_seen = time.time()

                await room.broadcast({
                    "type": "awareness",
                    "peers": room.get_awareness(),
                })

            # 6. Room Configuration Updates (e.g., songId, tempo changes)
            elif msg_type == "room_config":
                cfg = data.get("config", {})
                if isinstance(cfg, dict):
                    room.room_config.update(cfg)
                    await room.broadcast(
                        {
                            "type": "room_config",
                            "config": room.room_config,
                            "sender": effective_client_id,
                        },
                        exclude_client_id=effective_client_id,
                    )

            # 7. In-Room Chat / Rehearsal Cues
            elif msg_type == "chat":
                text = str(data.get("text", "")).strip()
                if text:
                    await room.broadcast({
                        "type": "chat",
                        "sender": effective_client_id,
                        "user": peer.user_name,
                        "text": text,
                        "timestamp": time.time() * 1000.0,
                    })

    except WebSocketDisconnect:
        logger.info(f"Peer {effective_client_id} disconnected from room {room_id}")
    except Exception as e:
        logger.warning(f"Error in websocket session {effective_client_id} (room {room_id}): {e}")
    finally:
        room.remove_peer(effective_client_id)
        # Notify remaining peers
        await room.broadcast({
            "type": "awareness",
            "peers": room.get_awareness(),
            "event": "leave",
            "peer_id": effective_client_id,
        })
        jam_room_manager.remove_room_if_empty(room_id)
