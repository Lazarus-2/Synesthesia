"""Synesthesia CLI entrypoint providing single-command embedded dev mode.

Usage:
    synesthesia dev [--host 127.0.0.1] [--port 8001] [--sqlite-path ./storage/synesthesia.db]
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections.abc import Sequence
from pathlib import Path


def build_parser() -> argparse.ArgumentParser:
    """Construct the top-level ``synesthesia`` CLI parser."""
    parser = argparse.ArgumentParser(
        prog="synesthesia",
        description="Synesthesia AI music analysis & pedagogy platform CLI.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    dev_parser = subparsers.add_parser(
        "dev",
        help="Start Synesthesia in zero-config embedded SQLite WAL + DuckDB mode.",
    )
    dev_parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    dev_parser.add_argument("--port", type=int, default=8001, help="Bind port (default: 8001)")
    dev_parser.add_argument(
        "--sqlite-path",
        default="./storage/synesthesia.db",
        help="SQLite WAL database path (default: ./storage/synesthesia.db)",
    )
    dev_parser.add_argument(
        "--duckdb-path",
        default=":memory:",
        help="DuckDB analytics path (default: :memory:)",
    )
    dev_parser.add_argument(
        "--reload",
        action="store_true",
        help="Enable Uvicorn auto-reload for development",
    )
    dev_parser.add_argument(
        "--webtransport",
        action="store_true",
        help="Enable gated HTTP/3 WebTransport jam endpoint (requires hypercorn[h3])",
    )
    return parser


def configure_embedded_env(args: argparse.Namespace) -> dict[str, str]:
    """Configure environment variables for zero-daemon embedded mode and clear cached settings."""
    sqlite_path = str(Path(args.sqlite_path))
    if sqlite_path != ":memory:":
        Path(sqlite_path).parent.mkdir(parents=True, exist_ok=True)

    applied = {
        "DATABASE_BACKEND": "sqlite",
        "REDIS_ENABLED": "false",
        "ORCHESTRATOR_MODE": "local",
        "SQLITE_DB_PATH": sqlite_path,
        "DUCKDB_PATH": str(args.duckdb_path),
    }
    if getattr(args, "webtransport", False):
        applied["ENABLE_WEBTRANSPORT"] = "true"

    for key, value in applied.items():
        os.environ[key] = value

    from backend.config import get_settings

    get_settings.cache_clear()
    return applied


async def prepare_embedded_storage(sqlite_path: str) -> None:
    """Initialize SQLite WAL tables and JSON1 indexes before booting the API."""
    from backend.repositories.sqlite import init_sqlite_db

    await init_sqlite_db(sqlite_path)


def run_dev(args: argparse.Namespace) -> int:
    """Configure embedded mode, initialize SQLite WAL, and run the ASGI server."""
    applied = configure_embedded_env(args)
    asyncio.run(prepare_embedded_storage(applied["SQLITE_DB_PATH"]))

    from backend.config import get_settings

    settings = get_settings()
    settings.ensure_dirs()

    if getattr(args, "webtransport", False):
        try:
            from hypercorn.asyncio import serve as hypercorn_serve
            from hypercorn.config import Config as HypercornConfig
        except ImportError as exc:
            raise RuntimeError(
                "WebTransport requires 'hypercorn[h3]' installed in the environment."
            ) from exc

        from backend.main import asgi_entrypoint

        hc = HypercornConfig()
        hc.bind = [f"{args.host}:{args.port}"]
        asyncio.run(hypercorn_serve(asgi_entrypoint, hc))
        return 0

    import uvicorn

    uvicorn.run(
        "backend.main:app",
        host=args.host,
        port=args.port,
        reload=bool(args.reload),
        log_level=settings.log_level.lower(),
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint registered under ``[project.scripts]``."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.command == "dev":
        return run_dev(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
