"""Build the StateGraph: nodes + edges + persistent checkpointer.

Checkpointer durability
-----------------------
Previously this module used :class:`InMemorySaver`, which means a worker
restart mid-analysis would lose all intermediate graph state. We now use the
``langgraph-checkpoint-mongodb`` saver against the same Mongo instance the
rest of the app already talks to, so a crashed worker can resume from the
last completed node.

The MongoDB checkpointer ships only a sync class (:class:`MongoDBSaver`) in
``langgraph-checkpoint-mongodb`` 0.4.x, but the saver implements both ``put``
and ``aput`` — LangGraph's async runtime uses the async variants, which the
saver dispatches via ``run_in_executor``. This is acceptable: checkpoint
writes are tiny next to the ML/LLM work in each node.

Vault refs:
  - 04-LangGraph-Core/02-State-Nodes-Edges.md
  - 04-LangGraph-Core/03-Routing-Retries-Recovery.md
  - 04-LangGraph-Core/04-Checkpoints-Human-In-The-Loop.md
"""

from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path
from typing import Any

from langgraph.graph import END, START, StateGraph

from backend.graph.nodes import (
    features_node,
    has_errors_route,
    ingest_node,
    instrument_node,
    roman_analysis_node,
    should_retry,
    stems_node,
    theory_node,
    validate_audio_node,
)
from backend.graph.state import AnalysisState

logger = logging.getLogger(__name__)


def build_graph(checkpointer):
    """Build + compile the StateGraph with the given checkpointer.

    Pipeline:
        ingest -> features -> roman -> [theory, instrument, stems] (parallel) -> END
    """
    g = StateGraph(AnalysisState)

    g.add_node("ingest", ingest_node)
    g.add_node("validate_audio", validate_audio_node)
    g.add_node("features", features_node)
    g.add_node("roman", roman_analysis_node)
    g.add_node("theory", theory_node)
    g.add_node("instrument", instrument_node)
    g.add_node("stems", stems_node)

    g.add_edge(START, "ingest")

    # Plan 3 live-test bug fix: a bad input (rejected YouTube URL, etc.)
    # would set ``state["errors"]`` in ``ingest_node``; the downstream nodes
    # short-circuit on pre-existing errors but ``should_retry`` then looped
    # back to features without ever incrementing the retry counter,
    # producing LangGraph's 10007-iteration recursion error. We now route
    # error states straight to END after each pre-features stage.
    g.add_conditional_edges(
        "ingest",
        has_errors_route,
        {"fail": END, "ok": "validate_audio"},
    )
    g.add_conditional_edges(
        "validate_audio",
        has_errors_route,
        {"fail": END, "ok": "features"},
    )

    g.add_conditional_edges(
        "features",
        should_retry,
        {
            "retry": "features",
            "fail": END,
            "ok": "roman",
        },
    )

    # Fan-out from roman; fan-in to END. Stems run in parallel with the
    # LLM nodes; if demucs is unavailable the node returns {} and the join
    # simply lacks the ``stems`` key.
    g.add_edge("roman", "theory")
    g.add_edge("roman", "instrument")
    g.add_edge("roman", "stems")
    g.add_edge("theory", END)
    g.add_edge("instrument", END)
    g.add_edge("stems", END)

    return g.compile(checkpointer=checkpointer)


# Module-level singleton built on first access. Locked because LangGraph
# may be invoked from concurrent contexts (FastAPI request handlers in the
# API process, multiple Taskiq workers in the worker process).
_compiled_graph: Any = None
_checkpointer: Any = None
_sqlite_conn: Any = None
_compiled_backend: str | None = None
_compiled_db_path: str | None = None
_graph_lock = threading.Lock()
_async_graph_lock: asyncio.Lock | None = None
_async_graph_loop_id: int | None = None


def _get_async_lock() -> asyncio.Lock:
    global _async_graph_lock, _async_graph_loop_id
    loop_id = id(asyncio.get_running_loop())
    if _async_graph_lock is None or _async_graph_loop_id != loop_id:
        _async_graph_lock = asyncio.Lock()
        _async_graph_loop_id = loop_id
    return _async_graph_lock


def _build_mongo_checkpointer():
    """Construct a MongoDBSaver from app settings.

    Uses a sync pymongo client (the only kind the checkpointer accepts in
    0.4.x). This is a separate connection from the async motor client the
    rest of the app uses; that's fine — pymongo manages its own pool.
    """
    from langgraph.checkpoint.mongodb import MongoDBSaver
    from pymongo import MongoClient

    from backend.config import get_settings

    s = get_settings()
    client = MongoClient(s.mongo_uri)
    saver = MongoDBSaver(client, db_name=s.mongo_db_name)
    logger.info("LangGraph checkpointer: MongoDBSaver(db=%s)", s.mongo_db_name)
    return saver


def _build_sync_sqlite_checkpointer():
    """Construct a sync SqliteSaver for sync callers when database_backend=='sqlite'."""
    import sqlite3

    from langgraph.checkpoint.sqlite import SqliteSaver

    from backend.config import get_settings

    s = get_settings()
    if s.sqlite_db_path != ":memory:":
        Path(s.sqlite_db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(s.sqlite_db_path, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    saver = SqliteSaver(conn)
    saver.setup()
    logger.info("LangGraph checkpointer: SqliteSaver(path=%s)", s.sqlite_db_path)
    return saver, conn


async def _build_async_sqlite_checkpointer():
    """Construct an AsyncSqliteSaver with WAL mode for async SQLite persistence."""
    import aiosqlite
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    from backend.config import get_settings

    s = get_settings()
    if s.sqlite_db_path != ":memory:":
        Path(s.sqlite_db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = await aiosqlite.connect(s.sqlite_db_path)
    await conn.execute("PRAGMA journal_mode=WAL;")
    await conn.execute("PRAGMA synchronous=NORMAL;")
    await conn.execute("PRAGMA busy_timeout=5000;")
    await conn.commit()
    saver = AsyncSqliteSaver(conn)
    await saver.setup()
    logger.info("LangGraph checkpointer: AsyncSqliteSaver(path=%s)", s.sqlite_db_path)
    return saver, conn


def get_graph():
    """Return the compiled graph, building it (and the checkpointer) lazily.

    Safe to call from both API and worker processes. The first caller pays
    the build cost (~ms); the lock serializes concurrent first-callers.
    """
    global _compiled_graph, _checkpointer, _sqlite_conn, _compiled_backend, _compiled_db_path
    from backend.config import get_settings

    s = get_settings()
    backend_name = s.database_backend
    db_path = s.sqlite_db_path if backend_name == "sqlite" else s.mongo_uri

    if (
        _compiled_graph is None
        or _compiled_backend != backend_name
        or _compiled_db_path != db_path
    ):
        with _graph_lock:
            if (
                _compiled_graph is None
                or _compiled_backend != backend_name
                or _compiled_db_path != db_path
            ):
                if backend_name == "sqlite":
                    _checkpointer, _sqlite_conn = _build_sync_sqlite_checkpointer()
                else:
                    _checkpointer = _build_mongo_checkpointer()
                    _sqlite_conn = None
                _compiled_graph = build_graph(_checkpointer)
                _compiled_backend = backend_name
                _compiled_db_path = db_path
    return _compiled_graph


_default_get_graph = get_graph


async def aget_graph():
    """Async counterpart to :func:`get_graph` using AsyncSqliteSaver in SQLite mode."""
    global _compiled_graph, _checkpointer, _sqlite_conn, _compiled_backend, _compiled_db_path
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    from backend.config import get_settings

    s = get_settings()
    backend_name = s.database_backend
    if backend_name != "sqlite":
        return get_graph()

    db_path = s.sqlite_db_path
    needs_rebuild = (
        _compiled_graph is None
        or _compiled_backend != "sqlite"
        or _compiled_db_path != db_path
        or not isinstance(_checkpointer, AsyncSqliteSaver)
    )
    if needs_rebuild:
        async with _get_async_lock():
            needs_rebuild = (
                _compiled_graph is None
                or _compiled_backend != "sqlite"
                or _compiled_db_path != db_path
                or not isinstance(_checkpointer, AsyncSqliteSaver)
            )
            if needs_rebuild:
                if _sqlite_conn is not None:
                    try:
                        res = _sqlite_conn.close()
                        if asyncio.iscoroutine(res):
                            await res
                    except Exception:  # noqa: BLE001
                        pass
                _checkpointer, _sqlite_conn = await _build_async_sqlite_checkpointer()
                _compiled_graph = build_graph(_checkpointer)
                _compiled_backend = "sqlite"
                _compiled_db_path = db_path
    return _compiled_graph


def reset_graph_for_tests() -> None:
    """Drop the cached graph + checkpointer. For tests only."""
    global _compiled_graph, _checkpointer, _sqlite_conn, _compiled_backend, _compiled_db_path
    if _checkpointer is not None and hasattr(_checkpointer, "close"):
        try:
            _checkpointer.close()
        except Exception:  # noqa: BLE001 — cleanup path
            pass
    if _sqlite_conn is not None:
        try:
            res = _sqlite_conn.close()
            if asyncio.iscoroutine(res):
                res.close()
        except Exception:  # noqa: BLE001 — cleanup path
            pass
    _compiled_graph = None
    _checkpointer = None
    _sqlite_conn = None
    _compiled_backend = None
    _compiled_db_path = None
