"""Tests for M3 REC-ARCH-01: SQLite repositories, single-writer lock, factories, and synesthesia dev CLI."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import get_settings


@pytest.fixture
def sqlite_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Configure embedded SQLite + local orchestrator + disabled Redis."""
    db_path = tmp_path / "embedded.db"
    monkeypatch.setenv("DATABASE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("DUCKDB_PATH", ":memory:")
    monkeypatch.setenv("REDIS_ENABLED", "false")
    monkeypatch.setenv("ORCHESTRATOR_MODE", "local")
    monkeypatch.setenv("AUTH_SECRET_KEY", "test-secret-key-for-sqlite-e2e-123456")
    get_settings.cache_clear()
    yield db_path
    get_settings.cache_clear()


class TestSqliteCollectionRepo:
    @pytest.mark.asyncio
    async def test_crud_and_ownership_isolation(self, tmp_path: Path):
        from backend.repositories.sqlite.collection_repo import SqliteCollectionRepository

        repo = SqliteCollectionRepository(db_path=str(tmp_path / "coll.db"))
        await repo.save(
            "col_1",
            {
                "_id": "col_1",
                "user_id": "user_a",
                "name": "Jazz Standards",
                "kind": "collection",
                "description": "Practice list",
                "song_ids": ["s1"],
            },
        )

        # Owner can read; other user gets None
        owned = await repo.get_owned("col_1", "user_a")
        assert owned is not None
        assert owned["name"] == "Jazz Standards"
        assert owned["song_ids"] == ["s1"]
        assert await repo.get_owned("col_1", "user_b") is None

        # Add & remove song
        assert await repo.add_song("col_1", "user_b", "s2") is False
        assert await repo.add_song("col_1", "user_a", "s2") is True
        assert await repo.add_song("col_1", "user_a", "s2") is True  # idempotent
        updated = await repo.get_owned("col_1", "user_a")
        assert updated is not None
        assert updated["song_ids"] == ["s1", "s2"]

        assert await repo.remove_song("col_1", "user_a", "s1") is True
        assert await repo.update("col_1", "user_a", {"name": "Bebop List"}) is True

        items, total = await repo.list_owned("user_a", skip=0, limit=10)
        assert total == 1
        assert items[0]["name"] == "Bebop List"
        assert items[0]["song_ids"] == ["s2"]

        assert await repo.delete("col_1", "user_b") is False
        assert await repo.delete("col_1", "user_a") is True
        assert await repo.get_owned("col_1", "user_a") is None


class TestSqliteChatSessionRepoAndLock:
    @pytest.mark.asyncio
    async def test_turns_and_scaffolding_persist_across_repo_instances(self, tmp_path: Path):
        from backend.repositories.sqlite.chat_session_repo import SqliteChatSessionRepository

        db_file = str(tmp_path / "chat.db")
        repo1 = SqliteChatSessionRepository(db_path=db_file)
        await repo1.append_turn("sess_1", "user", "What chord is this?", user_id="u1")
        await repo1.append_turn("sess_1", "assistant", "Listen closely.", user_id="u1")
        await repo1.save_scaffolding_state(
            "sess_1",
            {"session_id": "sess_1", "topic": "general", "level": 3, "strikes": 1, "relief_unlocked": False},
            user_id="u1",
            topic="general",
        )

        # Fresh instance simulates process restart
        repo2 = SqliteChatSessionRepository(db_path=db_file)
        exists, owner = await repo2.get_owner_id("sess_1")
        assert (exists, owner) == (True, "u1")
        turns = await repo2.recent_turns("sess_1", 10)
        assert [t["role"] for t in turns] == ["user", "assistant"]
        loaded = await repo2.get_scaffolding_state("sess_1", topic="general")
        assert loaded is not None
        assert loaded["level"] == 3
        assert loaded["strikes"] == 1

    @pytest.mark.asyncio
    async def test_concurrent_writes_guarded_without_sqlite_busy(self, tmp_path: Path):
        from backend.repositories.sqlite.analysis_repo import SqliteAnalysisRepository

        repo = SqliteAnalysisRepository(db_path=str(tmp_path / "busy.db"))

        async def _save_one(i: int) -> None:
            await repo.save(
                f"job_{i}",
                {
                    "_id": f"job_{i}",
                    "user_id": "u1",
                    "title": f"Song {i}",
                    "key": "C major",
                    "tempo": 120.0,
                    "chords": [{"chord": "C", "start": 0.0, "end": 1.0}],
                },
            )

        await asyncio.gather(*(_save_one(i) for i in range(20)))
        assert await repo.count_by_user("u1") == 20


class TestRepositoryFactoriesAndEndToEndSqlite:
    def test_factories_switch_on_database_backend(self, sqlite_env: Path):
        from backend.repositories import (
            SqliteAnalysisRepository,
            SqliteChatSessionRepository,
            SqliteCollectionRepository,
            SqliteJobStore,
            SqliteUserRepository,
            get_analysis_repo,
            get_chat_session_repo,
            get_collection_repo,
            get_job_store,
            get_user_repo,
        )

        assert isinstance(get_analysis_repo(), SqliteAnalysisRepository)
        assert isinstance(get_user_repo(), SqliteUserRepository)
        assert isinstance(get_collection_repo(), SqliteCollectionRepository)
        assert isinstance(get_chat_session_repo(), SqliteChatSessionRepository)
        assert isinstance(get_job_store(), SqliteJobStore)

    def test_embedded_sqlite_api_flow_without_mongo_or_redis(self, sqlite_env: Path):
        from backend.main import app
        from backend.ratelimit import limiter
        from backend.repositories.sqlite import init_sqlite_db

        asyncio.run(init_sqlite_db(str(sqlite_env)))
        limiter.enabled = False
        try:
            client = TestClient(app, raise_server_exceptions=False)

            # /health/ready reports sqlite ok and redis disabled-in-memory
            ready = client.get("/health/ready")
            assert ready.status_code == 200
            ready_body = ready.json()
            assert ready_body["status"] == "ok"
            assert ready_body["checks"]["sqlite"]["ok"] is True
            assert ready_body["checks"]["redis"]["mode"] == "disabled-in-memory"

            # Auth signup + login + collections CRUD + library against SQLite WAL
            signup = client.post(
                "/api/v1/auth/signup",
                json={"username": "sqlite_alice", "password": "strongpassword123"},
            )
            assert signup.status_code == 200
            token = signup.json()["token"]
            headers = {"Authorization": f"Bearer {token}"}

            col = client.post(
                "/api/v1/collections",
                json={"name": "SQLite Setlist", "kind": "setlist", "song_ids": []},
                headers=headers,
            )
            assert col.status_code == 200
            cid = col.json()["id"]

            listed = client.get("/api/v1/collections", headers=headers)
            assert listed.status_code == 200
            assert listed.json()["total"] == 1

            detail = client.get(f"/api/v1/collections/{cid}", headers=headers)
            assert detail.status_code == 200
            assert detail.json()["name"] == "SQLite Setlist"

            lib = client.get("/api/v1/library", headers=headers)
            assert lib.status_code == 200
            assert lib.json()["total"] == 0
        finally:
            limiter.enabled = True


class TestSynesthesiaDevCli:
    @pytest.fixture(autouse=True)
    def _isolate_cli_env(self):
        keys = (
            "DATABASE_BACKEND",
            "REDIS_ENABLED",
            "ORCHESTRATOR_MODE",
            "SQLITE_DB_PATH",
            "DUCKDB_PATH",
            "ENABLE_WEBTRANSPORT",
        )
        snapshot = {key: os.environ.get(key) for key in keys}
        try:
            yield
        finally:
            for key, prev in snapshot.items():
                if prev is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = prev
            get_settings.cache_clear()

    def test_cli_parses_dev_and_initializes_sqlite(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        from backend import cli

        db_target = tmp_path / "cli_dev.db"
        parser = cli.build_parser()
        args = parser.parse_args(["dev", "--port", "8099", "--sqlite-path", str(db_target)])
        assert args.command == "dev"
        assert args.port == 8099

        monkeypatch.delenv("DATABASE_BACKEND", raising=False)
        monkeypatch.delenv("REDIS_ENABLED", raising=False)
        applied = cli.configure_embedded_env(args)
        assert applied["DATABASE_BACKEND"] == "sqlite"
        assert applied["REDIS_ENABLED"] == "false"
        assert applied["ORCHESTRATOR_MODE"] == "local"
        assert os.environ["SQLITE_DB_PATH"] == str(db_target)

        asyncio.run(cli.prepare_embedded_storage(str(db_target)))
        assert db_target.exists()
        get_settings.cache_clear()

    def test_run_dev_invokes_uvicorn_with_configured_port(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        from backend import cli

        called: dict = {}

        def _fake_uvicorn_run(app_str: str, *, host: str, port: int, reload: bool, log_level: str):
            called["app"] = app_str
            called["host"] = host
            called["port"] = port
            called["reload"] = reload

        monkeypatch.setattr("uvicorn.run", _fake_uvicorn_run)
        db_target = tmp_path / "run_dev.db"
        rc = cli.main(["dev", "--host", "127.0.0.1", "--port", "8123", "--sqlite-path", str(db_target)])
        assert rc == 0
        assert called["app"] == "backend.main:app"
        assert called["port"] == 8123
        assert db_target.exists()
        get_settings.cache_clear()
        # Restore test-friendly json/settings cache
        assert json.dumps({"ok": True})
