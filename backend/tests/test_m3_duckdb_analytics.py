"""Tests for M3 REC-ARCH-02: hardened DuckDB analytics & /api/v1/analytics/* endpoints."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import get_settings


@pytest.fixture
def sqlite_with_songs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "analytics.db"
    monkeypatch.setenv("DATABASE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("DUCKDB_PATH", ":memory:")
    monkeypatch.setenv("REDIS_ENABLED", "false")
    monkeypatch.setenv("ORCHESTRATOR_MODE", "local")
    monkeypatch.setenv("AUTH_SECRET_KEY", "test-secret-analytics-1234567890")
    get_settings.cache_clear()

    from backend.repositories.sqlite.analysis_repo import SqliteAnalysisRepository

    async def _seed() -> None:
        repo = SqliteAnalysisRepository(db_path=str(db_path))
        await repo.save(
            "pub_song",
            {
                "_id": "pub_song",
                "user_id": None,
                "title": "Public Jam",
                "key": "C major",
                "tempo": 120.0,
                "chords": [
                    {"chord": "C", "start": 0.0, "end": 1.0},
                    {"chord": "G", "start": 1.0, "end": 2.0},
                    {"chord": "Am", "start": 2.0, "end": 3.0},
                    {"chord": "F", "start": 3.0, "end": 4.0},
                ],
            },
        )
        await repo.save(
            "priv_song_alice",
            {
                "_id": "priv_song_alice",
                "user_id": "alice",
                "title": "Alice Secret",
                "key": "D minor",
                "tempo": 95.0,
                "chords": [
                    {"chord": "Dm", "start": 0.0, "end": 1.0},
                    {"chord": "A7", "start": 1.0, "end": 2.0},
                    {"chord": "Dm", "start": 2.0, "end": 3.0},
                ],
            },
        )

    asyncio.run(_seed())
    yield db_path
    get_settings.cache_clear()


class TestHardenedDuckDbAnalytics:
    def test_sqlite_read_only_attach_and_parameterized_queries(self, sqlite_with_songs: Path):
        from backend.services.duckdb_analytics import EmbeddedMusicologyAnalytics

        engine = EmbeddedMusicologyAnalytics(
            duckdb_path=":memory:", sqlite_path=sqlite_with_songs
        )
        try:
            assert engine._sqlite_attached is True
            assert engine.source_table == "sqlite_db.analyses"

            # Anonymous scope only sees public song (C -> G -> Am -> F)
            anon_trans = engine.get_harmonic_transition_matrix(
                limit=10, user_id=None, scope_to_user=True
            )
            pairs = {(t["source_chord"], t["target_chord"]) for t in anon_trans}
            assert ("C", "G") in pairs
            assert ("Dm", "A7") not in pairs

            # SQL injection attempt in user_id is safely bound as a ? parameter
            inj_trans = engine.get_harmonic_transition_matrix(
                limit=10, user_id="' OR '1'='1", scope_to_user=True
            )
            inj_pairs = {(t["source_chord"], t["target_chord"]) for t in inj_trans}
            assert ("Dm", "A7") not in inj_pairs

            # Owner scope sees both own and public songs
            alice_chords = engine.get_top_chords(limit=20, user_id="alice", scope_to_user=True)
            chord_names = {c["chord"] for c in alice_chords}
            assert {"C", "Dm", "A7"} <= chord_names

            # n-gram length parameterization
            ngrams = engine.get_progression_ngrams(n=3, limit=5, user_id="alice", scope_to_user=True)
            assert any("C -> G -> Am" == g["ngram"] for g in ngrams)
        finally:
            engine.close()


class TestAnalyticsEndpoints:
    def test_transitions_and_frequencies_endpoints_over_sqlite(self, sqlite_with_songs: Path):
        from backend.auth import issue_token
        from backend.main import app
        from backend.ratelimit import limiter

        limiter.enabled = False
        try:
            client = TestClient(app, raise_server_exceptions=False)

            # Anonymous sees only public transitions
            res_anon = client.get("/api/v1/analytics/transitions?limit=50")
            assert res_anon.status_code == 200
            body_anon = res_anon.json()
            assert body_anon["backend"] == "sqlite"
            anon_pairs = {(t["source_chord"], t["target_chord"]) for t in body_anon["transitions"]}
            assert ("C", "G") in anon_pairs
            assert ("Dm", "A7") not in anon_pairs

            # Authenticated Alice sees her own + public songs
            alice_token = issue_token(user_id="alice", username="alice")
            headers = {"Authorization": f"Bearer {alice_token}"}
            res_alice = client.get("/api/v1/analytics/transitions?limit=50", headers=headers)
            assert res_alice.status_code == 200
            alice_pairs = {
                (t["source_chord"], t["target_chord"]) for t in res_alice.json()["transitions"]
            }
            assert ("Dm", "A7") in alice_pairs
            assert ("C", "G") in alice_pairs

            freq = client.get("/api/v1/analytics/frequencies?limit=10&ngram=2", headers=headers)
            assert freq.status_code == 200
            fbody = freq.json()
            assert fbody["backend"] == "sqlite"
            assert fbody["tempo_statistics"]["count"] == 2
            assert any(k["key"] == "D minor" for k in fbody["key_distribution"])
            assert len(fbody["top_chords"]) >= 4
            assert len(fbody["progression_ngrams"]) >= 1
        finally:
            limiter.enabled = True
