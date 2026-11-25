"""Unit tests for reactive Redis Pub/Sub SSE progress streaming and cancel endpoint."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sse_starlette.sse import ServerSentEvent

from backend.main import cancel_job, get_analysis_progress
from backend.services.cache import cache
from backend.services.job_store import HybridJobStore, get_job_store


class _MockRequest:
    def __init__(self, disconnect_after: int = 1):
        self._n = disconnect_after

    async def is_disconnected(self) -> bool:
        self._n -= 1
        return self._n <= 0


@pytest.fixture(autouse=True)
async def setup_env(mock_mongo):
    cache.memory_store.clear()
    cache._breaker_state = "closed"
    cache._breaker_open_until = 0.0
    yield
    cache.memory_store.clear()
    cache._breaker_state = "closed"
    cache._breaker_open_until = 0.0


class TestJobStorePublish:
    @pytest.mark.asyncio
    async def test_set_progress_calls_publish(self):
        store = HybridJobStore()
        with patch.object(store, "publish_progress", new_callable=AsyncMock) as mock_pub:
            await store.set_progress("job-test-pub", {"status": "processing", "percent": 50})
            mock_pub.assert_awaited_once_with("job-test-pub", json.dumps({"status": "processing", "percent": 50}))

    @pytest.mark.asyncio
    async def test_cache_response_calls_publish(self):
        store = HybridJobStore()
        payload = json.dumps({"status": "done", "job_id": "job-test-done"})
        with patch.object(store, "publish_progress", new_callable=AsyncMock) as mock_pub:
            await store.cache_response("job-test-done", payload)
            mock_pub.assert_awaited_once_with("job-test-done", payload)

    @pytest.mark.asyncio
    async def test_get_progress_non_dict_json_returns_none(self):
        store = HybridJobStore()
        from backend.services.job_store import _progress_key

        # Raw string JSON primitive
        await cache.set(_progress_key("job-non-dict-str"), json.dumps("just a string"))
        prog_str = await store.get_progress("job-non-dict-str")
        assert prog_str is None

        # Number JSON primitive
        await cache.set(_progress_key("job-non-dict-num"), json.dumps(12345))
        prog_num = await store.get_progress("job-non-dict-num")
        assert prog_num is None

        # Boolean JSON primitive
        await cache.set(_progress_key("job-non-dict-bool"), json.dumps(True))
        prog_bool = await store.get_progress("job-non-dict-bool")
        assert prog_bool is None


class TestCancelEndpoint:
    @pytest.mark.asyncio
    async def test_cancel_job_endpoint(self, mock_mongo):
        res = await cancel_job("test-cancel-123", principal=None, db=mock_mongo)
        assert res["job_id"] == "test-cancel-123"
        assert res["status"] == "cancelled"

        # Check that job_store has cancelled progress
        store = get_job_store()
        prog = await store.get_progress("test-cancel-123")
        assert prog is not None
        assert prog["status"] == "cancelled"


class TestSseProgressStream:
    @pytest.mark.asyncio
    async def test_sse_immediate_initial_chunk(self, mock_mongo):
        store = get_job_store()
        await store.set_progress("job-sse-init", {"status": "processing", "percent": 30, "stage": "audio"})

        # Trip breaker so it doesn't wait on real redis socket connection
        cache._breaker_state = "open"
        cache._breaker_open_until = 9999999999.0

        req = _MockRequest(disconnect_after=1)
        resp = await get_analysis_progress("job-sse-init", req, principal=None, db=mock_mongo)
        gen = resp.body_iterator

        first_event = await anext(gen)
        assert isinstance(first_event, ServerSentEvent)
        assert first_event.event == "chunk"
        payload = json.loads(first_event.data)
        assert payload["percent"] == 30
        assert payload["status"] == "processing"

    @pytest.mark.asyncio
    async def test_sse_immediate_done_chunk(self, mock_mongo):
        store = get_job_store()
        await store.cache_response("job-sse-done", json.dumps({"status": "done", "job_id": "job-sse-done"}))

        cache._breaker_state = "open"
        cache._breaker_open_until = 9999999999.0

        req = _MockRequest(disconnect_after=1)
        resp = await get_analysis_progress("job-sse-done", req, principal=None, db=mock_mongo)
        gen = resp.body_iterator

        first_event = await anext(gen)
        assert isinstance(first_event, ServerSentEvent)
        assert first_event.event == "done"
        payload = json.loads(first_event.data)
        assert payload["status"] == "done"

    @pytest.mark.asyncio
    async def test_sse_handles_non_dict_progress_without_attribute_error(self, mock_mongo):
        from backend.services.job_store import _progress_key

        # Raw non-dict string stored in progress key
        await cache.set(_progress_key("job-sse-non-dict"), json.dumps("raw-string-primitive"))

        cache._breaker_state = "open"
        cache._breaker_open_until = 9999999999.0

        req = _MockRequest(disconnect_after=1)
        resp = await get_analysis_progress("job-sse-non-dict", req, principal=None, db=mock_mongo)
        gen = resp.body_iterator

        # Iterating should not crash with AttributeError
        events = []
        try:
            async for ev in gen:
                events.append(ev)
        except StopAsyncIteration:
            pass
        assert isinstance(events, list)

    @pytest.mark.asyncio
    async def test_sse_pubsub_reactive_stream(self, mock_mongo):
        mock_pubsub = MagicMock()
        mock_pubsub.subscribe = AsyncMock()
        mock_pubsub.unsubscribe = AsyncMock()
        mock_pubsub.close = AsyncMock()

        messages = [
            {"type": "message", "data": json.dumps({"status": "processing", "percent": 65, "stage": "roman"})},
            {"type": "message", "data": json.dumps({"status": "done", "job_id": "job-pubsub-test"})},
        ]

        async def _mock_get_message(*args, **kwargs):
            if messages:
                return messages.pop(0)
            return None

        mock_pubsub.get_message = AsyncMock(side_effect=_mock_get_message)

        mock_redis = MagicMock()
        mock_redis.get = AsyncMock(return_value=None)
        mock_redis.set = AsyncMock(return_value=True)
        mock_redis.setex = AsyncMock(return_value=True)
        mock_redis.ping = AsyncMock(return_value=True)
        mock_redis.publish = AsyncMock(return_value=1)
        mock_redis.pubsub.return_value = mock_pubsub

        cache._breaker_state = "closed"
        cache._breaker_open_until = 0.0

        with patch.object(cache, "redis_client", mock_redis):
            req = _MockRequest(disconnect_after=10)
            resp = await get_analysis_progress("job-pubsub-test", req, principal=None, db=mock_mongo)
            gen = resp.body_iterator

            ev1 = await anext(gen)
            assert ev1.event == "chunk"
            assert json.loads(ev1.data)["stage"] == "roman"

            ev2 = await anext(gen)
            assert ev2.event == "done"
            assert json.loads(ev2.data)["status"] == "done"

            mock_pubsub.subscribe.assert_awaited_once_with("job:progress:job-pubsub-test")
