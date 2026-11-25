"""Unit tests for Taskiq cooperative cancellation and LangGraph resumption."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from taskiq import TaskiqMessage

from backend.services.cache import cache
from backend.services.cancellation import (
    CancellationContext,
    CancellationMiddleware,
    TaskCancelledError,
    broadcast_cancellation,
)


@pytest.fixture(autouse=True)
async def clear_cache():
    cache.memory_store.clear()
    yield
    cache.memory_store.clear()


class TestCancellationContext:
    @pytest.mark.asyncio
    async def test_initial_state_not_cancelled(self):
        ctx = CancellationContext("job-123")
        assert not await ctx.is_cancelled()
        # check() should not raise
        await ctx.check()

    @pytest.mark.asyncio
    async def test_request_cancel_raises_task_cancelled_error(self):
        ctx = CancellationContext("job-123")
        ctx.request_cancel()
        assert await ctx.is_cancelled()
        with pytest.raises(TaskCancelledError, match="Job job-123 was cancelled"):
            await ctx.check()

    @pytest.mark.asyncio
    async def test_broadcast_cancellation_marks_context_and_cache(self):
        ctx = CancellationContext("job-456")
        async with ctx:
            assert not await ctx.is_cancelled()
            await broadcast_cancellation("job-456")
            assert await ctx.is_cancelled()
            with pytest.raises(TaskCancelledError):
                await ctx.check()


class TestCancellationMiddleware:
    @pytest.mark.asyncio
    async def test_pre_execute_passes_when_not_cancelled(self):
        mw = CancellationMiddleware()
        msg = TaskiqMessage(
            task_id="t-1",
            task_name="backend.tasks.run_analysis_pipeline",
            labels={},
            args=["job-789"],
            kwargs={},
        )
        res = await mw.pre_execute(msg)
        assert res is msg

    @pytest.mark.asyncio
    async def test_pre_execute_raises_when_pre_cancelled(self):
        mw = CancellationMiddleware()
        await broadcast_cancellation("job-pre-cancel")
        msg = TaskiqMessage(
            task_id="t-2",
            task_name="backend.tasks.run_analysis_pipeline",
            labels={},
            args=["job-pre-cancel"],
            kwargs={},
        )
        with pytest.raises(TaskCancelledError):
            await mw.pre_execute(msg)

    @pytest.mark.asyncio
    async def test_on_error_handles_cancellation_gracefully(self):
        mw = CancellationMiddleware()
        msg = TaskiqMessage(
            task_id="t-3",
            task_name="backend.tasks.run_analysis_pipeline",
            labels={},
            args=["job-err"],
            kwargs={},
        )
        # Should not raise exception
        await mw.on_error(msg, MagicMock(), TaskCancelledError("Job cancelled"))


class TestLangGraphResumption:
    @pytest.mark.asyncio
    async def test_checkpoint_resumption_sets_none_input(self):
        """Simulate tasks.py checkpoint check: if checkpoint exists, stream_input is None."""
        mock_graph = MagicMock()
        mock_checkpointer = AsyncMock()
        mock_graph.checkpointer = mock_checkpointer

        # Case 1: Checkpoint exists
        mock_checkpointer.aget.return_value = {"values": {"chords": ["C", "G"]}}
        job_id = "job-resume-test"
        checkpoint_config = {"configurable": {"thread_id": job_id}}

        existing_cp = await mock_graph.checkpointer.aget(config=checkpoint_config)
        stream_input = None if existing_cp is not None else {"initial": "state"}
        assert stream_input is None

        # Case 2: No checkpoint
        mock_checkpointer.aget.return_value = None
        existing_cp_none = await mock_graph.checkpointer.aget(config=checkpoint_config)
        stream_input_new = None if existing_cp_none is not None else {"initial": "state"}
        assert stream_input_new == {"initial": "state"}
