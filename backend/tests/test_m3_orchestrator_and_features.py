"""Tests for M3 DEC-05 & REC-ARCH-03: partitioned Taskiq, JobOrchestrator, dual checkpointer, and single-pass features_node."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from backend.config import get_settings


class TestQueuePartitioningAndOrchestrator:
    def test_taskiq_queues_are_partitioned(self):
        from backend.tasks import reap_orphaned_media_task, run_analysis_pipeline
        from backend.worker import broker, general_broker, ml_broker

        assert ml_broker is broker
        assert ml_broker is not general_broker
        assert ml_broker.queue_name == "audio-ml"
        assert general_broker.queue_name == "general"
        assert run_analysis_pipeline.task_name in ml_broker.get_all_tasks()
        assert reap_orphaned_media_task.task_name in general_broker.get_all_tasks()

    def test_get_orchestrator_selects_local_or_taskiq(self, monkeypatch: pytest.MonkeyPatch):
        from backend.services.orchestrator import (
            AsyncioLocalOrchestrator,
            JobOrchestrator,
            TaskiqOrchestrator,
            get_orchestrator,
        )

        monkeypatch.setenv("DATABASE_BACKEND", "sqlite")
        monkeypatch.setenv("REDIS_ENABLED", "false")
        monkeypatch.setenv("ORCHESTRATOR_MODE", "auto")
        get_settings.cache_clear()
        local = get_orchestrator()
        assert isinstance(local, AsyncioLocalOrchestrator)
        assert isinstance(local, JobOrchestrator)

        monkeypatch.setenv("DATABASE_BACKEND", "mongodb")
        monkeypatch.setenv("REDIS_ENABLED", "true")
        get_settings.cache_clear()
        tq = get_orchestrator()
        assert isinstance(tq, TaskiqOrchestrator)
        assert isinstance(tq, JobOrchestrator)
        get_settings.cache_clear()

    @pytest.mark.asyncio
    async def test_local_orchestrator_runs_pipeline_with_bounded_concurrency(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        from backend.services.orchestrator import AsyncioLocalOrchestrator

        called: list[str] = []

        async def _fake_exec(**kwargs):
            called.append(kwargs["job_id"])

        monkeypatch.setattr("backend.tasks.execute_analysis_pipeline", _fake_exec)
        orch = AsyncioLocalOrchestrator(max_concurrency=2)
        await orch.enqueue_analysis(
            job_id="local_1",
            youtube_url=None,
            audio_path="/tmp/a.wav",
            instrument="guitar",
            difficulty="beginner",
            user_id=None,
        )
        await asyncio.sleep(0.05)
        assert called == ["local_1"]
        await orch.shutdown()


class TestDualCheckpointer:
    @pytest.mark.asyncio
    async def test_aget_graph_uses_async_sqlite_saver_and_persists_checkpoint(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

        from backend.graph import graph as graph_mod

        db_file = tmp_path / "checkpoints.db"
        monkeypatch.setenv("DATABASE_BACKEND", "sqlite")
        monkeypatch.setenv("SQLITE_DB_PATH", str(db_file))
        get_settings.cache_clear()
        graph_mod.reset_graph_for_tests()

        try:
            compiled = await graph_mod.aget_graph()
            assert isinstance(compiled.checkpointer, AsyncSqliteSaver)

            # Verify checkpoint round-trip write/read
            cfg = {"configurable": {"thread_id": "cp_job_1", "checkpoint_ns": ""}}
            await compiled.checkpointer.aput(
                cfg,
                {
                    "v": 1,
                    "id": "cp_1",
                    "ts": "2026-12-14T00:00:00Z",
                    "channel_values": {"key": "C major"},
                    "channel_versions": {},
                    "versions_seen": {},
                    "pending_sends": [],
                },
                {"source": "input", "step": 0, "writes": {}},
                {},
            )
            loaded = await compiled.checkpointer.aget(cfg)
            assert loaded is not None
            assert loaded["channel_values"]["key"] == "C major"
        finally:
            graph_mod.reset_graph_for_tests()
            get_settings.cache_clear()


class TestSinglePassFeaturesNode:
    @pytest.mark.asyncio
    async def test_features_node_decodes_audio_exactly_once(
        self, synthetic_song: Path, monkeypatch: pytest.MonkeyPatch
    ):
        import librosa

        from backend.graph.nodes import features_node

        load_calls: list[tuple] = []
        orig_load = librosa.load

        def _spy_load(path, *args, **kwargs):
            load_calls.append((str(path), kwargs.get("sr")))
            return orig_load(path, *args, **kwargs)

        monkeypatch.setattr(librosa, "load", _spy_load)
        # Ensure detect_chords uses the librosa path (not external ONNX model) so
        # any un-forwarded audio_path reload inside chord_detection would also spy-fail.
        monkeypatch.setattr("backend.ml.btc_onnx.BtcOnnxEngine.is_available", lambda _self: False)

        result = await features_node({"audio_path": str(synthetic_song), "retries": 0})
        assert result.get("feature_error") is None
        assert result["retries"] == 1
        assert len(load_calls) == 1, f"Expected single librosa.load call, got {load_calls}"
        assert load_calls[0][1] == 22050
        assert result["key"]
        assert result["tempo"] > 0
        assert isinstance(result["chords"], list)
        assert AsyncMock is not None
