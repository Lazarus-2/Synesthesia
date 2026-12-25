"""Tests for M3 REC-FEAT-06: AURA Bloom 4-tier persistence & llm_provider override."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from backend.config import get_settings


class TestLlmProviderOverride:
    def test_chat_request_accepts_llm_provider(self):
        from backend.schemas import ChatRequest

        req = ChatRequest(message="Explain tritone sub", tutor_mode=True, llm_provider="groq")
        assert req.llm_provider == "groq"

    def test_build_aura_agent_forwards_llm_provider_override(self, monkeypatch: pytest.MonkeyPatch):
        from backend.chains import aura_agent
        from backend.tests.test_aura_agent import ScriptedChatModel, _spy_tool

        captured: dict = {}

        def _spy_build_agent_model(temperature=0.7, provider=None, model=None):
            captured["provider"] = provider
            captured["model"] = model
            return ScriptedChatModel(responses=[AIMessage(content="ok")])

        monkeypatch.setattr(aura_agent, "build_agent_model", _spy_build_agent_model)
        aura_agent.build_aura_agent(tools=[_spy_tool], tutor_mode=True, llm_provider="openai")
        assert captured["provider"] == "openai"

    def test_local_provider_alias_normalized_to_ollama(self, monkeypatch: pytest.MonkeyPatch):
        from langchain_openai import ChatOpenAI

        from backend.chains import llm_factory
        from backend.schemas import ChatRequest

        req = ChatRequest(message="Explain ii-V-I", tutor_mode=True, llm_provider="local")
        assert req.llm_provider == "local"

        fake_settings = type(
            "_S",
            (),
            {
                "llm_provider": "local",
                "llm_fallback_provider": "",
                "llm_fallback_model": "",
                "llm_base_url": "",
                "model_name": "",
                "auto_detect_local_llm": False,
                "openai_api_key": "",
                "anthropic_api_key": "",
                "gemini_api_key": "",
                "groq_api_key": "",
                "openrouter_api_key": "",
            },
        )()
        monkeypatch.setattr(llm_factory, "get_settings", lambda: fake_settings)

        assert llm_factory._get_api_key("local") == ""
        chat_model = llm_factory.get_chat_model("local")
        assert isinstance(chat_model, ChatOpenAI)
        assert chat_model.model_name == "qwen3:8b"

        agent_model = llm_factory.build_agent_model(provider="local")
        assert isinstance(agent_model, ChatOpenAI)

        chat_runnable = llm_factory.build_chat_llm(provider="local")
        assert chat_runnable is not None


class TestBloomScaffoldingPersistence:
    @pytest.mark.asyncio
    async def test_mongo_repo_persists_scaffolding_state(self, mock_mongo):
        from backend.repositories.chat_session_repo import ChatSessionRepo

        repo = ChatSessionRepo(mock_mongo)
        await repo.save_scaffolding_state(
            "s_mongo",
            {"level": 2, "strikes": 1, "relief_unlocked": False},
            user_id="u1",
        )
        mock_mongo.chat_sessions.update_one.assert_awaited_once()
        mock_mongo.chat_sessions.find_one = AsyncMock(
            return_value={
                "_id": "s_mongo",
                "scaffolding_states": {"general": {"level": 2, "strikes": 1, "relief_unlocked": False}},
            }
        )
        loaded = await repo.get_scaffolding_state("s_mongo")
        assert loaded == {"level": 2, "strikes": 1, "relief_unlocked": False}

    def test_multi_turn_bloom_and_relief_survive_restart_in_sqlite(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        from backend.chains import aura_agent
        from backend.main import app
        from backend.ratelimit import limiter
        from backend.tests.test_aura_agent import ScriptedChatModel, _spy_tool

        db_path = tmp_path / "aura_scaff.db"
        monkeypatch.setenv("DATABASE_BACKEND", "sqlite")
        monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
        monkeypatch.setenv("REDIS_ENABLED", "false")
        monkeypatch.setenv("ORCHESTRATOR_MODE", "local")
        get_settings.cache_clear()

        captured_providers: list[str | None] = []

        def _fake_build_agent(tools=None, tutor_mode=False, llm_provider=None):
            del tools, tutor_mode
            captured_providers.append(llm_provider)
            from langchain.agents import create_agent

            return create_agent(
                model=ScriptedChatModel(responses=[AIMessage(content="Keep listening.")]),
                tools=[_spy_tool],
                checkpointer=None,
            )

        monkeypatch.setattr(aura_agent, "_tools_enabled", lambda: True)
        monkeypatch.setattr(aura_agent, "build_aura_agent", _fake_build_agent)

        limiter.enabled = False
        try:
            client = TestClient(app, raise_server_exceptions=False)
            sid = "bloom-persist-sess"
            aura_agent.reset_scaffolding_state(sid)

            # Turn 1: incorrect/confusion -> strike 1
            r1 = client.post(
                "/api/v1/chat",
                json={
                    "message": "I don't know",
                    "session_id": sid,
                    "tutor_mode": True,
                    "llm_provider": "groq",
                },
            )
            assert r1.status_code == 200
            assert captured_providers[-1] == "groq"

            # Simulate server restart by clearing in-memory cache
            aura_agent.reset_scaffolding_state(sid)

            # Turn 2: confusion again -> loaded strike 1 + 1 = strike 2
            with client.stream(
                "POST",
                "/api/v1/chat/stream",
                json={"message": "I'm stuck, give me a hint", "session_id": sid, "tutor_mode": True},
            ) as r2:
                body2 = "".join(r2.iter_text())
            assert "event: scaffolding" in body2
            assert '"strikes": 2' in body2

            # Clear memory cache again -> Turn 3 confusion -> strike 3 unlocks relief valve!
            aura_agent.reset_scaffolding_state(sid)
            with client.stream(
                "POST",
                "/api/v1/chat/stream",
                json={"message": "no idea", "session_id": sid, "tutor_mode": True},
            ) as r3:
                body3 = "".join(r3.iter_text())
            assert '"strikes": 3' in body3
            assert '"relief_unlocked": true' in body3

            # Clear memory cache again -> Turn 4 correct answer -> advances Bloom Level 1 -> 2, resets strikes
            aura_agent.reset_scaffolding_state(sid)
            with client.stream(
                "POST",
                "/api/v1/chat/stream",
                json={"message": "Oh! Is it the tritone substitution?", "session_id": sid, "tutor_mode": True},
            ) as r4:
                body4 = "".join(r4.iter_text())

            scaff_lines = []
            current_event: str | None = None
            for line in body4.splitlines():
                stripped = line.strip()
                if not stripped:
                    current_event = None
                elif stripped.startswith("event:"):
                    current_event = stripped[len("event:") :].strip()
                elif stripped.startswith("data:") and current_event == "scaffolding":
                    scaff_lines.append(json.loads(stripped[len("data:") :].strip()))
            assert scaff_lines
            assert scaff_lines[0]["level"] == 2
            assert scaff_lines[0]["strikes"] == 0
            assert scaff_lines[0]["relief_unlocked"] is False
        finally:
            limiter.enabled = True
            get_settings.cache_clear()
