"""Pure httpx/urllib opaque-box API client for Synesthesia E2E tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx


def _auth_headers(token: str | None = None, extra: dict[str, str] | None = None) -> dict[str, str]:
    headers: dict[str, str] = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if extra:
        headers.update(extra)
    return headers


def _parse_sse_lines(lines_iter: Any) -> list[dict[str, Any]]:
    """Parse SSE `event:` + `data:` blocks into a list of `{event, data}` dicts."""
    frames: list[dict[str, Any]] = []
    event_name: str | None = None
    data_lines: list[str] = []

    def _flush() -> dict[str, Any] | None:
        nonlocal event_name, data_lines
        if event_name is None and not data_lines:
            return None
        raw = "\n".join(data_lines).strip()
        parsed: Any = raw
        if raw and raw != "[DONE]":
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = raw
        frame = {"event": event_name or "message", "data": parsed}
        event_name = None
        data_lines = []
        return frame

    for raw_line in lines_iter:
        line = raw_line.rstrip("\r")
        if line == "":
            frame = _flush()
            if frame is not None:
                frames.append(frame)
                if frame["event"] in ("done", "error"):
                    break
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())

    trailing = _flush()
    if trailing is not None:
        frames.append(trailing)
    return frames


class E2EApiClient:
    """Opaque-box HTTP + SSE + WS URL client wrapping `httpx.Client`."""

    def __init__(self, base_url: str = "http://127.0.0.1:8001", timeout: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.client = httpx.Client(base_url=self.base_url, timeout=timeout, trust_env=False)

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> E2EApiClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    # ---- Health ----

    def health(self) -> httpx.Response:
        return self.client.get("/health")

    def health_ready(self) -> httpx.Response:
        return self.client.get("/health/ready")

    # ---- Auth & User ----

    def signup(self, username: str, password: str) -> httpx.Response:
        return self.client.post(
            "/api/v1/auth/signup",
            json={"username": username, "password": password},
        )

    def login(self, username: str, password: str) -> httpx.Response:
        return self.client.post(
            "/api/v1/auth/login",
            json={"username": username, "password": password},
        )

    def me(self, token: str | None = None) -> httpx.Response:
        return self.client.get("/api/v1/auth/me", headers=_auth_headers(token))

    def get_preferences(self, user_id: str, token: str) -> httpx.Response:
        return self.client.get(
            f"/api/v1/user/{user_id}/preferences",
            headers=_auth_headers(token),
        )

    def put_preferences(self, user_id: str, prefs: dict[str, Any], token: str) -> httpx.Response:
        return self.client.put(
            f"/api/v1/user/{user_id}/preferences",
            json=prefs,
            headers=_auth_headers(token),
        )

    def upsert_user(self, payload: dict[str, Any], token: str) -> httpx.Response:
        return self.client.post(
            "/api/v1/user",
            json=payload,
            headers=_auth_headers(token),
        )

    # ---- Analyze & Jobs ----

    def upload_analyze(
        self,
        wav_path: str | Path | None = None,
        youtube_url: str | None = None,
        instrument: str = "guitar",
        difficulty: str = "intermediate",
        token: str | None = None,
        filename_override: str | None = None,
        content_type: str | None = None,
    ) -> httpx.Response:
        data: dict[str, str] = {
            "instrument": instrument,
            "difficulty": difficulty,
        }
        if youtube_url is not None:
            data["youtube_url"] = youtube_url

        headers = _auth_headers(token)
        if wav_path is not None:
            p = Path(wav_path)
            fname = filename_override or p.name
            ctype = content_type or "audio/wav"
            with p.open("rb") as fh:
                return self.client.post(
                    "/api/v1/analyze",
                    data=data,
                    files={"file": (fname, fh, ctype)},
                    headers=headers,
                )
        return self.client.post("/api/v1/analyze", data=data, headers=headers)

    def get_analysis(
        self,
        job_id: str,
        instrument: str | None = None,
        token: str | None = None,
    ) -> httpx.Response:
        params = {"instrument": instrument} if instrument else None
        return self.client.get(
            f"/api/v1/analyze/{job_id}",
            params=params,
            headers=_auth_headers(token),
        )

    def cancel_job(self, job_id: str, token: str | None = None) -> httpx.Response:
        return self.client.post(
            f"/api/v1/jobs/{job_id}/cancel",
            headers=_auth_headers(token),
        )

    def stream_job_progress(
        self,
        job_id: str,
        token: str | None = None,
        timeout: float = 60.0,
    ) -> list[dict[str, Any]]:
        with self.client.stream(
            "GET",
            f"/api/v1/jobs/{job_id}/progress",
            headers=_auth_headers(token, {"Accept": "text/event-stream"}),
            timeout=timeout,
        ) as resp:
            resp.raise_for_status()
            return _parse_sse_lines(resp.iter_lines())

    # ---- Library, Share & Collections ----

    def get_library(
        self,
        limit: int = 24,
        offset: int = 0,
        token: str | None = None,
    ) -> httpx.Response:
        return self.client.get(
            "/api/v1/library",
            params={"limit": limit, "offset": offset},
            headers=_auth_headers(token),
        )

    def get_share(self, job_id: str, token: str | None = None) -> httpx.Response:
        return self.client.get(
            f"/api/v1/share/{job_id}",
            headers=_auth_headers(token),
        )

    def create_collection(
        self,
        name: str,
        kind: str = "collection",
        description: str = "",
        song_ids: list[str] | None = None,
        token: str | None = None,
    ) -> httpx.Response:
        return self.client.post(
            "/api/v1/collections",
            json={
                "name": name,
                "kind": kind,
                "description": description,
                "song_ids": song_ids or [],
            },
            headers=_auth_headers(token),
        )

    def list_collections(self, token: str) -> httpx.Response:
        return self.client.get("/api/v1/collections", headers=_auth_headers(token))

    def get_collection(self, cid: str, token: str) -> httpx.Response:
        return self.client.get(f"/api/v1/collections/{cid}", headers=_auth_headers(token))

    def update_collection(
        self,
        cid: str,
        payload: dict[str, Any],
        token: str,
    ) -> httpx.Response:
        return self.client.put(
            f"/api/v1/collections/{cid}",
            json=payload,
            headers=_auth_headers(token),
        )

    def delete_collection(self, cid: str, token: str) -> httpx.Response:
        return self.client.delete(f"/api/v1/collections/{cid}", headers=_auth_headers(token))

    def add_song_to_collection(self, cid: str, job_id: str, token: str) -> httpx.Response:
        return self.client.post(
            f"/api/v1/collections/{cid}/songs",
            json={"job_id": job_id},
            headers=_auth_headers(token),
        )

    def remove_song_from_collection(self, cid: str, job_id: str, token: str) -> httpx.Response:
        return self.client.delete(
            f"/api/v1/collections/{cid}/songs/{job_id}",
            headers=_auth_headers(token),
        )

    # ---- Search, Lyrics & Theory ----

    def search(self, q: str, limit: int = 10) -> httpx.Response:
        return self.client.get("/api/v1/search", params={"q": q, "limit": limit})

    def lyrics(
        self,
        track_name: str,
        artist_name: str,
        duration: float | None = None,
    ) -> httpx.Response:
        params: dict[str, Any] = {"track_name": track_name, "artist_name": artist_name}
        if duration is not None:
            params["duration"] = duration
        return self.client.get("/api/v1/lyrics", params=params)

    def reharmonize(
        self,
        key: str,
        chord: str,
        next_chord: str | None = None,
    ) -> httpx.Response:
        payload: dict[str, Any] = {"key": key, "chord": chord}
        if next_chord is not None:
            payload["next_chord"] = next_chord
        return self.client.post("/api/v1/theory/reharmonize", json=payload)

    # ---- Media ----

    def download_audio(
        self,
        job_id: str,
        opus: bool = False,
        token: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        suffix = "/opus" if opus else ""
        return self.client.get(
            f"/api/v1/audio/{job_id}{suffix}",
            headers=_auth_headers(token, headers),
        )

    def download_stem(
        self,
        job_id: str,
        stem: str,
        opus: bool = False,
        token: str | None = None,
    ) -> httpx.Response:
        suffix = "/opus" if opus else ""
        return self.client.get(
            f"/api/v1/stems/{job_id}/{stem}{suffix}",
            headers=_auth_headers(token),
        )

    def download_midi(
        self,
        job_id: str,
        stem: str = "full",
        token: str | None = None,
    ) -> httpx.Response:
        return self.client.get(
            f"/api/v1/midi/{job_id}/{stem}",
            headers=_auth_headers(token),
        )

    # ---- Chat ----

    def chat(self, payload: dict[str, Any], token: str | None = None) -> httpx.Response:
        return self.client.post("/api/v1/chat", json=payload, headers=_auth_headers(token))

    def chat_stream(self, payload: dict[str, Any], token: str | None = None) -> list[dict[str, Any]]:
        with self.client.stream(
            "POST",
            "/api/v1/chat/stream",
            json=payload,
            headers=_auth_headers(token, {"Accept": "text/event-stream"}),
            timeout=60.0,
        ) as resp:
            resp.raise_for_status()
            return _parse_sse_lines(resp.iter_lines())

    def chat_history(self, session_id: str, token: str | None = None) -> httpx.Response:
        return self.client.get(
            f"/api/v1/chat/history/{session_id}",
            headers=_auth_headers(token),
        )

    # ---- Jam ----

    def jam_create(
        self,
        song_id: str | None = None,
        initial_tempo: float = 120.0,
        token: str | None = None,
    ) -> httpx.Response:
        payload: dict[str, Any] = {"initial_tempo": initial_tempo}
        if song_id is not None:
            payload["song_id"] = song_id
        return self.client.post(
            "/api/v1/jam/create",
            json=payload,
            headers=_auth_headers(token),
        )

    def jam_info(self, room_id: str, token: str | None = None) -> httpx.Response:
        return self.client.get(
            f"/api/v1/jam/{room_id}/info",
            headers=_auth_headers(token),
        )

    def jam_ws_url(
        self,
        room_id: str,
        client_id: str,
        user: str,
        role: str = "Guitar",
        color: str = "#00f0ff",
    ) -> str:
        if self.base_url.startswith("https://"):
            ws_base = "wss://" + self.base_url[len("https://") :]
        elif self.base_url.startswith("http://"):
            ws_base = "ws://" + self.base_url[len("http://") :]
        else:
            ws_base = self.base_url
        qs = urlencode(
            {
                "client_id": client_id,
                "user": user,
                "role": role,
                "color": color,
            }
        )
        return f"{ws_base}/api/v1/jam/{room_id}/ws?{qs}"

    # ---- Analytics ----

    def analytics_transitions(self, token: str | None = None) -> httpx.Response:
        return self.client.get("/api/v1/analytics/transitions", headers=_auth_headers(token))

    def analytics_frequencies(self, token: str | None = None) -> httpx.Response:
        return self.client.get("/api/v1/analytics/frequencies", headers=_auth_headers(token))
