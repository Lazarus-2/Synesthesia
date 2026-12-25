"""Collaborative Jam Rooms router with pycrdt Yjs CRDT sync, hardened WebSocket
transport, optional ASGI WebTransport termination, NTP clock synchronization,
20Hz playhead datagrams, and host-only transport control enforcement
(DEC-06, REC-OPS-01).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Annotated, Any
from urllib.parse import parse_qs

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from pycrdt import Array as YArray
from pycrdt import Doc as YDoc
from pycrdt import Map as YMap
from pycrdt.websocket import WebsocketServer
from pydantic import BaseModel, Field

from backend.auth import UserPrincipal, current_user, decode_token
from backend.config import get_settings
from backend.ratelimit import limiter

logger = logging.getLogger(__name__)

router = APIRouter(tags=["jam"])

MAX_PEERS_PER_ROOM = 16
MAX_WS_PAYLOAD_BYTES = 65_536  # 64 KB frame cap
WS_RATE_LIMIT_PER_SEC = 60
_VALID_ROOM_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def _validate_room_id(room_id: str) -> None:
    if not _VALID_ROOM_ID_RE.fullmatch(room_id):
        raise HTTPException(status_code=400, detail="Invalid room_id")


def _authenticate_ws_token(
    *,
    authorization_header: str | None,
    query_token: str | None,
) -> tuple[bool, UserPrincipal | None]:
    """Validate optional/required JWT for WebSocket and WebTransport sessions.

    Returns ``(allowed, principal)``. Any explicitly supplied invalid/expired
    token is always rejected; missing tokens are rejected iff ``require_auth``
    is enabled.
    """
    token: str | None = None
    if authorization_header and authorization_header.lower().startswith("bearer "):
        token = authorization_header.split(" ", 1)[1].strip() or None
    elif query_token:
        token = query_token.strip() or None

    if token:
        try:
            return True, decode_token(token)
        except HTTPException:
            return False, None

    if get_settings().require_auth:
        return False, None
    return True, None


class _SlidingWindowRateLimiter:
    """Lightweight per-connection 1-second sliding-window message limiter."""

    def __init__(self, max_per_sec: int = WS_RATE_LIMIT_PER_SEC) -> None:
        self._max_per_sec = max_per_sec
        self._timestamps: deque[float] = deque()

    def allow(self, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        cutoff = ts - 1.0
        while self._timestamps and self._timestamps[0] < cutoff:
            self._timestamps.popleft()
        if len(self._timestamps) >= self._max_per_sec:
            return False
        self._timestamps.append(ts)
        return True


class PeerConnection:
    """Represents a connected peer in a collaborative jam room."""

    def __init__(
        self,
        websocket: Any,
        client_id: str,
        user_name: str = "Anonymous",
        role: str = "Guitar",
        color: str = "#ffd9ab",
        is_host: bool = False,
        user_id: str | None = None,
    ) -> None:
        self.websocket = websocket
        self.client_id = client_id
        self.user_name = user_name
        self.role = role
        self.color = color
        self.is_host = is_host
        self.user_id = user_id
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
    """In-memory room maintaining shared playback state, CRDT YDoc, loop
    bookmarks, reharmonizations, and peer presence.
    """

    def __init__(
        self,
        room_id: str,
        host_id: str | None = None,
        song_id: str | None = None,
        owner_user_id: str | None = None,
    ) -> None:
        self.room_id = room_id
        self.owner_user_id = owner_user_id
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

        # Shared pycrdt Yjs document backing `/jam/{room_id}/yjs`.
        self.ydoc: YDoc = YDoc()
        self.y_room_config: YMap = self.ydoc.get("room_config", type=YMap)
        self.y_loop_regions: YArray = self.ydoc.get("loop_regions", type=YArray)
        self.y_chord_overrides: YMap = self.ydoc.get("chord_overrides", type=YMap)
        self.y_awareness: YMap = self.ydoc.get("awareness", type=YMap)
        self._sync_config_to_ydoc()

    def _sync_config_to_ydoc(self) -> None:
        for k, v in self.room_config.items():
            if v is not None:
                self.y_room_config[k] = v

    def _sync_loops_to_ydoc(self) -> None:
        if len(self.y_loop_regions) > 0:
            del self.y_loop_regions[0 : len(self.y_loop_regions)]
        for region in self.loop_regions:
            self.y_loop_regions.append(region)

    def _sync_chords_to_ydoc(self) -> None:
        for k, v in self.chord_overrides.items():
            self.y_chord_overrides[str(k)] = str(v)

    def add_peer(self, peer: PeerConnection) -> None:
        if len(self.peers) >= MAX_PEERS_PER_ROOM and peer.client_id not in self.peers:
            raise ValueError("Room has reached maximum peer capacity")
        if peer.is_host or (not self.peers and not self.room_config.get("hostId")):
            peer.is_host = True
            self.room_config["hostId"] = peer.client_id
            self.y_room_config["hostId"] = peer.client_id
        self.peers[peer.client_id] = peer
        self.y_awareness[peer.client_id] = peer.to_dict()

    def remove_peer(self, client_id: str) -> None:
        if client_id in self.peers:
            del self.peers[client_id]
            if client_id in self.y_awareness:
                del self.y_awareness[client_id]
            if self.room_config.get("hostId") == client_id:
                if self.peers:
                    next_host = next(iter(self.peers.values()))
                    next_host.is_host = True
                    self.room_config["hostId"] = next_host.client_id
                    self.y_room_config["hostId"] = next_host.client_id
                else:
                    self.room_config["hostId"] = None

    async def broadcast(
        self, message: dict[str, Any], exclude_client_id: str | None = None
    ) -> None:
        dead_clients: list[str] = []
        for cid, peer in list(self.peers.items()):
            if exclude_client_id and cid == exclude_client_id:
                continue
            if peer.websocket is None:
                continue
            try:
                await peer.websocket.send_json(message)
            except Exception as e:
                logger.debug("JamRoom [%s] broadcast error for client %s: %s", self.room_id, cid, e)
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

    def __init__(self) -> None:
        self.rooms: dict[str, JamRoom] = {}
        self._lock = asyncio.Lock()

    def get_or_create_room(
        self,
        room_id: str,
        host_id: str | None = None,
        song_id: str | None = None,
        owner_user_id: str | None = None,
    ) -> JamRoom:
        if room_id not in self.rooms:
            self.rooms[room_id] = JamRoom(
                room_id=room_id,
                host_id=host_id,
                song_id=song_id,
                owner_user_id=owner_user_id,
            )
        return self.rooms[room_id]

    def get_room(self, room_id: str) -> JamRoom | None:
        return self.rooms.get(room_id)

    def remove_room_if_empty(self, room_id: str) -> None:
        room = self.rooms.get(room_id)
        if room and not room.peers:
            del self.rooms[room_id]


jam_room_manager = JamRoomManager()


# -----------------------------------------------------------------------------
# pycrdt-websocket Yjs Server Management (loop-scoped for testability)
# -----------------------------------------------------------------------------

_YJS_SERVERS: dict[int, WebsocketServer] = {}
_YJS_TASKS: dict[int, asyncio.Task[None]] = {}
_YJS_LOCKS: dict[int, asyncio.Lock] = {}


async def _get_yjs_server(room: JamRoom) -> WebsocketServer:
    """Return a started ``WebsocketServer`` bound to the current event loop."""
    loop_id = id(asyncio.get_running_loop())
    lock = _YJS_LOCKS.get(loop_id)
    if lock is None:
        lock = asyncio.Lock()
        _YJS_LOCKS[loop_id] = lock

    async with lock:
        server = _YJS_SERVERS.get(loop_id)
        if server is None or server._task_group is None:
            server = WebsocketServer(rooms_ready=True, auto_clean_rooms=False)
            task = asyncio.create_task(server.start())
            await server.started.wait()
            _YJS_SERVERS[loop_id] = server
            _YJS_TASKS[loop_id] = task

        yjs_room_key = f"/{room.room_id}"
        yroom = await server.get_room(yjs_room_key)
        # Share the JamRoom's authoritative YDoc instance with YRoom.
        yroom.ydoc = room.ydoc
        return server


async def shutdown_yjs_servers() -> None:
    """Stop any running pycrdt WebsocketServers on the current event loop."""
    loop_id = id(asyncio.get_running_loop())
    server = _YJS_SERVERS.pop(loop_id, None)
    task = _YJS_TASKS.pop(loop_id, None)
    if server is not None and server._task_group is not None:
        try:
            await server.stop()
        except Exception:  # noqa: BLE001
            pass
    if task is not None and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


class _FastAPIYjsChannel:
    """Adapts a FastAPI ``WebSocket`` to ``pycrdt.Channel`` with frame caps."""

    def __init__(self, websocket: WebSocket, path: str) -> None:
        self._ws = websocket
        self._path = path
        self._limiter = _SlidingWindowRateLimiter()

    @property
    def path(self) -> str:
        return self._path

    def __aiter__(self) -> _FastAPIYjsChannel:
        return self

    async def __anext__(self) -> bytes:
        return await self.recv()

    async def send(self, message: bytes) -> None:
        await self._ws.send_bytes(message)

    async def recv(self) -> bytes:
        while True:
            msg = await self._ws.receive()
            msg_type = msg.get("type")
            if msg_type == "websocket.disconnect":
                raise StopAsyncIteration()
            if msg_type == "websocket.receive":
                raw = msg.get("bytes")
                if raw is None:
                    text = msg.get("text")
                    raw = text.encode("utf-8") if text is not None else b""
                if len(raw) > MAX_WS_PAYLOAD_BYTES:
                    await self._ws.close(code=1009, reason="Payload exceeds 64 KB limit")
                    raise StopAsyncIteration()
                if not self._limiter.allow():
                    await self._ws.close(code=1008, reason="WebSocket rate limit exceeded")
                    raise StopAsyncIteration()
                return raw


# -----------------------------------------------------------------------------
# REST Endpoints
# -----------------------------------------------------------------------------


class CreateJamRoomRequest(BaseModel):
    song_id: str | None = Field(default=None, description="Optional associated song/analysis ID")
    initial_tempo: float = Field(default=120.0, ge=30.0, le=300.0)


class CreateJamRoomResponse(BaseModel):
    room_id: str
    ws_url: str
    yjs_url: str
    config: dict[str, Any]


@router.post("/jam/create", response_model=CreateJamRoomResponse)
@limiter.limit(lambda: get_settings().read_rate_limit)
async def create_jam_room(
    request: Request,
    req: CreateJamRoomRequest,
    principal: Annotated[UserPrincipal | None, Depends(current_user)] = None,
) -> CreateJamRoomResponse:
    """Create a new collaborative jam room."""
    room_id = f"jam_{uuid.uuid4().hex[:8]}"
    owner_id = principal.user_id if principal is not None else None
    room = jam_room_manager.get_or_create_room(
        room_id, song_id=req.song_id, owner_user_id=owner_id
    )
    room.room_config["tempo"] = req.initial_tempo
    room.y_room_config["tempo"] = req.initial_tempo
    return CreateJamRoomResponse(
        room_id=room_id,
        ws_url=f"/api/v1/jam/{room_id}/ws",
        yjs_url=f"/api/v1/jam/{room_id}/yjs",
        config=room.room_config,
    )


@router.get("/jam/{room_id}/info")
@limiter.limit(lambda: get_settings().read_rate_limit)
async def get_jam_room_info(
    request: Request,
    room_id: str,
    principal: Annotated[UserPrincipal | None, Depends(current_user)] = None,
) -> dict[str, Any]:
    """Retrieve current state and participant awareness for a room."""
    _ = principal
    _validate_room_id(room_id)
    room = jam_room_manager.get_room(room_id)
    if not room:
        return {"exists": False, "room_id": room_id, "state": None}
    return {"exists": True, "room_id": room_id, "state": room.get_state()}


# -----------------------------------------------------------------------------
# Shared Frame Processor (used by WebSocket + WebTransport handlers)
# -----------------------------------------------------------------------------


async def _process_jam_message(
    *,
    room: JamRoom,
    peer: PeerConnection,
    data: dict[str, Any],
    send_personal: Callable[[dict[str, Any]], Awaitable[None]],
) -> None:
    msg_type = data.get("type")

    # 1. High-resolution NTP Clock Synchronization
    if msg_type == "ping":
        t1 = time.time() * 1000.0
        t2 = time.time() * 1000.0
        await send_personal(
            {
                "type": "pong",
                "t0": data.get("t0", 0),
                "t1": t1,
                "t2": t2,
            }
        )
        return

    # 2. 20Hz Master Playhead Datagrams (host-only transport control)
    if msg_type == "playhead":
        if not peer.is_host:
            await send_personal(
                {
                    "type": "error",
                    "code": "FORBIDDEN",
                    "message": "Only the room host can control playhead transport.",
                }
            )
            return
        t = float(data["t"] if "t" in data else data.get("time", 0.0))
        rate = max(0.25, min(2.0, float(data.get("rate", 1.0))))
        is_playing = bool(
            data["isPlaying"] if "isPlaying" in data else data.get("playing", False)
        )
        room.room_config["masterPlayhead"] = t
        room.room_config["masterPlaybackRate"] = rate
        room.room_config["isPlaying"] = is_playing
        room.room_config["lastPlayheadUpdate"] = time.time() * 1000.0
        room._sync_config_to_ydoc()

        await room.broadcast(
            {
                "type": "playhead",
                "t": t,
                "time": t,
                "rate": rate,
                "isPlaying": is_playing,
                "playing": is_playing,
                "sender": peer.client_id,
                "server_time": time.time() * 1000.0,
            },
            exclude_client_id=peer.client_id,
        )
        return

    # 3. Synchronized Loop Regions
    if msg_type == "loop_regions":
        regions = data.get("regions", [])
        if isinstance(regions, list) and len(regions) <= 128:
            room.loop_regions = regions
            room._sync_loops_to_ydoc()
            await room.broadcast(
                {
                    "type": "loop_regions",
                    "regions": room.loop_regions,
                    "sender": peer.client_id,
                },
                exclude_client_id=peer.client_id,
            )
        return

    # 4. Synchronized Chord Overrides (Reharmonizations)
    if msg_type == "chord_overrides":
        overrides = data.get("overrides", {})
        if isinstance(overrides, dict):
            clean = {str(k)[:64]: str(v)[:64] for k, v in overrides.items()}
            room.chord_overrides.update(clean)
            room._sync_chords_to_ydoc()
            await room.broadcast(
                {
                    "type": "chord_overrides",
                    "overrides": room.chord_overrides,
                    "sender": peer.client_id,
                },
                exclude_client_id=peer.client_id,
            )
        return

    # 5. Presence & Instrument Awareness
    if msg_type == "awareness":
        peer.user_name = str(data.get("user", peer.user_name))[:64]
        peer.role = str(data.get("role", peer.role))[:32]
        peer.color = str(data.get("color", peer.color))[:32]
        if "is_muted" in data:
            peer.is_muted = bool(data["is_muted"])
        if "is_solo" in data:
            peer.is_solo = bool(data["is_solo"])
        peer.last_seen = time.time()
        room.y_awareness[peer.client_id] = peer.to_dict()

        await room.broadcast(
            {
                "type": "awareness",
                "peers": room.get_awareness(),
            }
        )
        return

    # 6. Room Configuration Updates (host-only control)
    if msg_type == "room_config":
        if not peer.is_host:
            await send_personal(
                {
                    "type": "error",
                    "code": "FORBIDDEN",
                    "message": "Only the room host can update room configuration.",
                }
            )
            return
        cfg = data.get("config", {})
        if isinstance(cfg, dict):
            allowed_keys = {"songId", "tempo", "masterPlaybackRate", "isPlaying", "masterPlayhead"}
            filtered = {k: v for k, v in cfg.items() if k in allowed_keys}
            room.room_config.update(filtered)
            room._sync_config_to_ydoc()
            await room.broadcast(
                {
                    "type": "room_config",
                    "config": room.room_config,
                    "sender": peer.client_id,
                },
                exclude_client_id=peer.client_id,
            )
        return

    # 7. In-Room Chat / Rehearsal Cues
    if msg_type == "chat":
        text = str(data.get("text", "")).strip()[:1000]
        if text:
            await room.broadcast(
                {
                    "type": "chat",
                    "sender": peer.client_id,
                    "user": peer.user_name,
                    "text": text,
                    "timestamp": time.time() * 1000.0,
                }
            )


# -----------------------------------------------------------------------------
# WebSocket Endpoints (JSON Control + pycrdt Yjs CRDT)
# -----------------------------------------------------------------------------


@router.websocket("/jam/{room_id}/yjs")
async def jam_yjs_websocket_endpoint(
    websocket: WebSocket,
    room_id: str,
    token: str | None = Query(default=None),
) -> None:
    """Binary pycrdt-websocket CRDT sync endpoint for a Jam Room (DEC-06)."""
    if not _VALID_ROOM_ID_RE.fullmatch(room_id):
        await websocket.close(code=1008, reason="Invalid room_id")
        return

    allowed, _principal = _authenticate_ws_token(
        authorization_header=websocket.headers.get("authorization"),
        query_token=token,
    )
    if not allowed:
        await websocket.close(code=1008, reason="Authentication required")
        return

    room = jam_room_manager.get_or_create_room(room_id)
    if len(room.peers) >= MAX_PEERS_PER_ROOM:
        await websocket.close(code=1008, reason="Room is full")
        return

    await websocket.accept()
    channel = _FastAPIYjsChannel(websocket, f"/{room_id}")
    try:
        server = await _get_yjs_server(room)
        await server.serve(channel)
    except WebSocketDisconnect:
        logger.debug("Yjs peer disconnected from room %s", room_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Yjs sync error in room %s: %s", room_id, exc)
    finally:
        jam_room_manager.remove_room_if_empty(room_id)


@router.websocket("/jam/{room_id}/ws")
async def jam_websocket_endpoint(
    websocket: WebSocket,
    room_id: str,
    client_id: str = Query(default=""),
    user: str = Query(default="Anonymous"),
    role: str = Query(default="Guitar"),
    color: str = Query(default="#ffd9ab"),
    token: str | None = Query(default=None),
) -> None:
    """Real-time bi-directional collaborative Jam Room WebSocket.

    Enforces:
    - JWT auth when ``REQUIRE_AUTH=true`` or whenever a Bearer/query token is supplied.
    - Max peer cap (16 peers per room).
    - 64 KB frame size cap and per-connection rate limiting.
    - Host-only transport control (``playhead``, ``room_config``).
    - NTP ``ping``/``pong``, 20Hz playhead broadcasts, loop regions, chord overrides.
    """
    if not _VALID_ROOM_ID_RE.fullmatch(room_id):
        await websocket.close(code=1008, reason="Invalid room_id")
        return

    allowed, principal = _authenticate_ws_token(
        authorization_header=websocket.headers.get("authorization"),
        query_token=token,
    )
    if not allowed:
        await websocket.close(code=1008, reason="Authentication required")
        return

    room = jam_room_manager.get_or_create_room(room_id)
    effective_client_id = client_id or f"peer_{uuid.uuid4().hex[:6]}"
    existing_peer = room.peers.get(effective_client_id)
    was_host = False
    if existing_peer is not None:
        if (
            principal is not None
            and existing_peer.user_id is not None
            and existing_peer.user_id == principal.user_id
        ):
            was_host = existing_peer.is_host
        else:
            await websocket.close(code=1008, reason="client_id already in use")
            return
    elif len(room.peers) >= MAX_PEERS_PER_ROOM:
        await websocket.close(code=1008, reason="Room is full")
        return

    await websocket.accept()
    is_host = was_host or (len(room.peers) == 0)

    peer = PeerConnection(
        websocket=websocket,
        client_id=effective_client_id,
        user_name=user[:64],
        role=role[:32],
        color=color[:32],
        is_host=is_host,
        user_id=principal.user_id if principal is not None else None,
    )
    room.add_peer(peer)

    await websocket.send_json(
        {
            "type": "init",
            "room_id": room_id,
            "client_id": effective_client_id,
            "is_host": peer.is_host,
            "state": room.get_state(),
        }
    )

    await room.broadcast(
        {
            "type": "awareness",
            "peers": room.get_awareness(),
            "event": "join",
            "peer": peer.to_dict(),
        },
        exclude_client_id=effective_client_id,
    )

    rate_limiter = _SlidingWindowRateLimiter()
    try:
        while True:
            msg = await websocket.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            raw_text = msg.get("text")
            raw_bytes = msg.get("bytes")
            if raw_text is not None:
                payload_bytes = raw_text.encode("utf-8")
            elif raw_bytes is not None:
                payload_bytes = raw_bytes
            else:
                continue

            if len(payload_bytes) > MAX_WS_PAYLOAD_BYTES:
                await websocket.send_json(
                    {
                        "type": "error",
                        "code": "PAYLOAD_TOO_LARGE",
                        "message": "Frame exceeds 64 KB limit.",
                    }
                )
                await websocket.close(code=1009, reason="Payload exceeds 64 KB limit")
                break

            if not rate_limiter.allow():
                await websocket.send_json(
                    {
                        "type": "error",
                        "code": "RATE_LIMITED",
                        "message": "Message rate limit exceeded.",
                    }
                )
                continue

            try:
                data = json.loads(payload_bytes.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                await websocket.send_json(
                    {
                        "type": "error",
                        "code": "INVALID_JSON",
                        "message": "Malformed JSON frame.",
                    }
                )
                continue

            if not isinstance(data, dict):
                continue

            await _process_jam_message(
                room=room,
                peer=peer,
                data=data,
                send_personal=websocket.send_json,
            )

    except WebSocketDisconnect:
        logger.info("Peer %s disconnected from room %s", effective_client_id, room_id)
    except Exception as e:
        logger.warning(
            "Error in websocket session %s (room %s): %s", effective_client_id, room_id, e
        )
    finally:
        if room.peers.get(effective_client_id) is peer:
            room.remove_peer(effective_client_id)
            await room.broadcast(
                {
                    "type": "awareness",
                    "peers": room.get_awareness(),
                    "event": "leave",
                    "peer_id": effective_client_id,
                }
            )
            jam_room_manager.remove_room_if_empty(room_id)


# -----------------------------------------------------------------------------
# Gated ASGI WebTransport Termination (ENABLE_WEBTRANSPORT=true / hypercorn[h3])
# -----------------------------------------------------------------------------

_WT_PATH_RE = re.compile(r"^(?:/api/v1)?/jam/([a-zA-Z0-9_-]{1,64})/(?:wt|transport)/?$")


class _WebTransportPeerSink:
    """Minimal send_json adapter for WebTransport peers inside JamRoom.broadcast."""

    def __init__(self, send: Callable[[dict[str, Any]], Awaitable[None]], stream_id: int | None = None) -> None:
        self._send = send
        self._stream_id = stream_id

    async def send_json(self, message: dict[str, Any]) -> None:
        payload = json.dumps(message).encode("utf-8")
        if self._stream_id is None:
            await self._send({"type": "webtransport.datagram.send", "data": payload})
        else:
            await self._send(
                {
                    "type": "webtransport.stream.send",
                    "stream": self._stream_id,
                    "data": payload,
                }
            )


async def handle_webtransport_scope(
    scope: dict[str, Any],
    receive: Callable[[], Awaitable[dict[str, Any]]],
    send: Callable[[dict[str, Any]], Awaitable[None]],
) -> None:
    """ASGI 3.0 handler for ``scope['type'] == 'webtransport'`` (Hypercorn HTTP/3).

    Gated behind ``settings.enable_webtransport``; enforces the same JWT auth,
    room validation, 16-peer cap, 64 KB frame cap, and host-only transport
    control as the WebSocket endpoint.
    """
    settings = get_settings()
    if not settings.enable_webtransport:
        await send({"type": "webtransport.close", "code": 403, "reason": "WebTransport disabled"})
        return

    path = str(scope.get("path") or "")
    match = _WT_PATH_RE.fullmatch(path)
    if not match:
        await send({"type": "webtransport.close", "code": 404, "reason": "Invalid jam path"})
        return
    room_id = match.group(1)

    raw_qs = (scope.get("query_string") or b"").decode("utf-8", errors="ignore")
    qs = parse_qs(raw_qs)
    token = (qs.get("token") or [None])[0]
    headers = {
        k.decode("latin-1").lower(): v.decode("latin-1")
        for k, v in (scope.get("headers") or [])
    }
    allowed, principal = _authenticate_ws_token(
        authorization_header=headers.get("authorization"),
        query_token=token,
    )
    if not allowed:
        await send({"type": "webtransport.close", "code": 401, "reason": "Authentication required"})
        return

    client_id = (qs.get("client_id") or [""])[0] or f"wt_{uuid.uuid4().hex[:6]}"
    user_name = (qs.get("user") or ["Anonymous"])[0][:64]
    role = (qs.get("role") or ["Guitar"])[0][:32]
    color = (qs.get("color") or ["#ffd9ab"])[0][:32]

    room = jam_room_manager.get_or_create_room(room_id)
    existing_peer = room.peers.get(client_id)
    was_host = False
    if existing_peer is not None:
        if (
            principal is not None
            and existing_peer.user_id is not None
            and existing_peer.user_id == principal.user_id
        ):
            was_host = existing_peer.is_host
        else:
            await send({"type": "webtransport.close", "code": 403, "reason": "client_id already in use"})
            return
    elif len(room.peers) >= MAX_PEERS_PER_ROOM:
        await send({"type": "webtransport.close", "code": 429, "reason": "Room is full"})
        return

    # Wait for session connect event if not yet read
    first_event = await receive()
    if first_event.get("type") != "webtransport.connect":
        return

    await send({"type": "webtransport.accept"})
    is_host = was_host or (len(room.peers) == 0)

    sink = _WebTransportPeerSink(send)
    peer = PeerConnection(
        websocket=sink,
        client_id=client_id,
        user_name=user_name,
        role=role,
        color=color,
        is_host=is_host,
        user_id=principal.user_id if principal is not None else None,
    )
    room.add_peer(peer)
    rate_limiter = _SlidingWindowRateLimiter()

    try:
        await sink.send_json(
            {
                "type": "init",
                "room_id": room_id,
                "client_id": client_id,
                "is_host": peer.is_host,
                "state": room.get_state(),
            }
        )
        while True:
            ev = await receive()
            ev_type = ev.get("type")
            if ev_type == "webtransport.disconnect":
                break
            if ev_type in ("webtransport.datagram.receive", "webtransport.stream.receive"):
                raw = ev.get("data") or b""
                if len(raw) > MAX_WS_PAYLOAD_BYTES:
                    await sink.send_json(
                        {
                            "type": "error",
                            "code": "PAYLOAD_TOO_LARGE",
                            "message": "Frame exceeds 64 KB limit.",
                        }
                    )
                    await send(
                        {"type": "webtransport.close", "code": 1009, "reason": "Payload too large"}
                    )
                    break
                if not rate_limiter.allow():
                    await sink.send_json(
                        {
                            "type": "error",
                            "code": "RATE_LIMITED",
                            "message": "Rate limit exceeded.",
                        }
                    )
                    continue
                try:
                    data = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if isinstance(data, dict):
                    stream_id = ev.get("stream")
                    reply_sink = (
                        _WebTransportPeerSink(send, stream_id=stream_id)
                        if stream_id is not None
                        else sink
                    )
                    await _process_jam_message(
                        room=room,
                        peer=peer,
                        data=data,
                        send_personal=reply_sink.send_json,
                    )
    finally:
        if room.peers.get(client_id) is peer:
            room.remove_peer(client_id)
            await room.broadcast(
                {
                    "type": "awareness",
                    "peers": room.get_awareness(),
                    "event": "leave",
                    "peer_id": client_id,
                }
            )
            jam_room_manager.remove_room_if_empty(room_id)
