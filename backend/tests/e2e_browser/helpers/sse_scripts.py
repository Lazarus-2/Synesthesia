"""Deterministic tagged SSE frame builders for UI smoke and offline E2E tests."""

from __future__ import annotations

import json
from typing import Any


def build_sse_body(events: list[tuple[str, dict[str, Any]]]) -> str:
    """Serialize `(event_name, data_dict)` tuples into tagged SSE frames."""
    blocks: list[str] = []
    for event_name, payload in events:
        blocks.append(f"event: {event_name}\ndata: {json.dumps(payload)}\n\n")
    return "".join(blocks)


def build_aura_chat_sse(
    title: str,
    key: str,
    tempo: float,
    status: str,
    text: str,
    scaffolding: dict[str, Any] | None = None,
    tool_events: list[dict[str, Any]] | None = None,
    session_id: str = "e2e_sess_1",
) -> str:
    """Build an AURA `/api/v1/chat/stream` SSE body matching the tagged protocol."""
    events: list[tuple[str, dict[str, Any]]] = []
    ctx_payload: dict[str, Any] = {
        "loaded": True,
        "title": title,
        "key": key,
        "tempo": tempo,
        "bpm": round(tempo),
        "status": status,
    }
    if scaffolding is not None:
        ctx_payload["scaffolding"] = scaffolding
    events.append(("context", ctx_payload))

    if scaffolding is not None:
        events.append(("scaffolding", scaffolding))

    for tool_ev in tool_events or []:
        events.append(("tool", tool_ev))

    midpoint = max(1, len(text) // 2)
    chunks = [text[:midpoint], text[midpoint:]] if len(text) > 1 else [text]
    for piece in chunks:
        if piece:
            events.append(("chunk", {"text": piece}))

    events.append(("done", {"text": text, "session_id": session_id}))
    return build_sse_body(events)


def build_progress_sse(
    job_id: str,
    steps: list[dict[str, Any]] | None = None,
    final_status: str = "done",
) -> str:
    """Build a `/api/v1/jobs/{job_id}/progress` SSE stream."""
    default_steps: list[dict[str, Any]] = [
        {"status": "processing", "progress": 10, "message": "Listening"},
        {"status": "processing", "progress": 35, "message": "Detecting chords"},
        {"status": "processing", "progress": 65, "message": "Analyzing theory"},
        {"status": "processing", "progress": 92, "message": "Generating your guide"},
    ]
    events: list[tuple[str, dict[str, Any]]] = []
    for step in steps if steps is not None else default_steps:
        events.append(("chunk", step))

    if final_status == "done":
        events.append(
            (
                "done",
                {
                    "job_id": job_id,
                    "status": "done",
                    "analysis": {
                        "_id": job_id,
                        "job_id": job_id,
                        "title": "Synthetic Song",
                        "artist": "Synesthesia E2E",
                        "duration": 6.0,
                        "key": "C major",
                        "key_confidence": 0.92,
                        "tempo": 120.0,
                        "tempo_confidence": 0.95,
                        "time_signature": "4/4",
                        "time_signature_confidence": 0.9,
                        "chords": [
                            {"chord": "C", "start": 0.0, "end": 1.5, "confidence": 0.95, "color": "#FF0000"},
                            {"chord": "F", "start": 1.5, "end": 3.0, "confidence": 0.93, "color": "#8B0000"},
                            {"chord": "G", "start": 3.0, "end": 4.5, "confidence": 0.94, "color": "#FF7F00"},
                            {"chord": "C", "start": 4.5, "end": 6.0, "confidence": 0.96, "color": "#FF0000"},
                        ],
                        "beats": [],
                        "sections": [
                            {"name": "Intro", "start": 0.0, "end": 3.0, "confidence": 0.9},
                            {"name": "Verse", "start": 3.0, "end": 6.0, "confidence": 0.85},
                        ],
                        "roman": {
                            "key": "C major",
                            "progression": ["I", "IV", "V", "I"],
                            "function": ["tonic", "subdominant", "dominant", "tonic"],
                            "entries": [
                                {"chord": "C", "numeral": "I", "function": "tonic", "start": 0.0},
                                {"chord": "F", "numeral": "IV", "function": "subdominant", "start": 1.5},
                                {"chord": "G", "numeral": "V", "function": "dominant", "start": 3.0, "cadence": "PAC"},
                                {"chord": "C", "numeral": "I", "function": "tonic", "start": 4.5},
                            ],
                            "cadences": [{"index": 3, "type": "PAC"}],
                        },
                        "vibe_palette": ["#FF0000", "#8B0000", "#FF7F00", "#FFFF00"],
                        "theory_explanation": "Classic I-IV-V-I cadence in C major.",
                    },
                    "instrument_guide": {
                        "instrument": "guitar",
                        "difficulty": "intermediate",
                        "chord_diagrams": [],
                    },
                },
            )
        )
    elif final_status == "cancelled":
        events.append(("error", {"code": "JOB_CANCELLED", "message": "Analysis cancelled by user."}))
    else:
        events.append(("error", {"code": "ANALYSIS_FAILED", "message": f"Analysis ended with {final_status}"}))

    return build_sse_body(events)
