"""Tests for UnAware Local LLM Auto-Detection & Provider Integration (Milestone 4).

Covers:
- Configuration validation & key exemption for "unaware" provider.
- HTTP probe mechanics (models endpoint, health fallback, timeout/connection handling).
- Strict priority hierarchy:
    1) Command-Bridge Prefix Stability Shim (:8001)
    2) Cortex Strata Engine (:8082)
    3) Colibri Engine (:8000)
    4) llama-server (:9931) with dynamic model detection
    5) Ollama fallback (:11434)
- Fallback behavior when all endpoints are offline.
- Base URL override precedence over auto-detection.
- get_chat_model("unaware") instantiation and ChatOpenAI configuration.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import httpx
from langchain_openai import ChatOpenAI
import pytest

from backend.chains.llm_factory import (
    LOCAL_ENDPOINTS,
    _build_provider_llm,
    auto_detect_local_llm_endpoint,
    build_chat_llm,
    build_llm,
    get_chat_model,
    probe_endpoint,
)
from backend.config import Settings, get_settings


# ---------------------------------------------------------------------------
# Settings & Key Exemption
# ---------------------------------------------------------------------------


class TestConfigLocalProvider:
    def test_unaware_provider_exempt_from_api_keys(self):
        """'unaware' runs on local sovereign infrastructure and requires no cloud API key."""
        s = Settings(llm_provider="unaware")
        assert s.llm_provider == "unaware"
        assert s.auto_detect_local_llm is True
        assert s.llm_base_url == ""

    def test_unaware_fallback_provider_exempt_from_api_keys(self):
        """'unaware' as a fallback provider also does not trigger key validation errors."""
        s = Settings(llm_provider="ollama", llm_fallback_provider="unaware")
        assert s.llm_fallback_provider == "unaware"

    def test_cloud_providers_still_require_keys(self):
        """Ensure standard cloud providers still enforce fail-fast key checks."""
        with pytest.raises(ValueError, match="OPENAI_API_KEY is empty"):
            Settings(llm_provider="openai", openai_api_key="")

        with pytest.raises(ValueError, match="ANTHROPIC_API_KEY is empty"):
            Settings(llm_provider="anthropic", anthropic_api_key="")

    def test_settings_base_url_and_autodetect_override(self):
        s = Settings(
            llm_provider="unaware",
            llm_base_url="http://127.0.0.1:8001/v1",
            auto_detect_local_llm=False,
        )
        assert s.llm_base_url == "http://127.0.0.1:8001/v1"
        assert s.auto_detect_local_llm is False


# ---------------------------------------------------------------------------
# Probe Mechanics
# ---------------------------------------------------------------------------


class TestProbeEndpoint:
    def test_probe_endpoint_success_with_models(self):
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {
            "data": [
                {"id": "qwen3.8-flash-next-coder-iq1_m"},
                {"id": "secondary-model"},
            ]
        }

        with patch("httpx.get", return_value=fake_resp) as mock_get:
            alive, models = probe_endpoint("http://127.0.0.1:8001/v1", timeout=0.5, api_key="sk-test")
            assert alive is True
            assert models == ["qwen3.8-flash-next-coder-iq1_m", "secondary-model"]
            mock_get.assert_called_once()
            args, kwargs = mock_get.call_args
            assert args[0] == "http://127.0.0.1:8001/v1/models"
            assert kwargs["headers"]["Authorization"] == "Bearer sk-test"

    def test_probe_endpoint_fallback_to_health_when_models_404(self):
        def _fake_get(url, **kw):
            resp = MagicMock()
            if "/models" in url:
                resp.status_code = 404
            else:
                resp.status_code = 200
            return resp

        with patch("httpx.get", side_effect=_fake_get) as mock_get:
            alive, models = probe_endpoint("http://127.0.0.1:8001/v1")
            assert alive is True
            assert models == []
            assert mock_get.call_count == 2
            first_url = mock_get.call_args_list[0][0][0]
            second_url = mock_get.call_args_list[1][0][0]
            assert first_url == "http://127.0.0.1:8001/v1/models"
            assert second_url == "http://127.0.0.1:8001/health"

    def test_probe_endpoint_fails_when_both_models_and_health_fail(self):
        fake_resp = MagicMock()
        fake_resp.status_code = 404
        with patch("httpx.get", return_value=fake_resp) as mock_get:
            alive, models = probe_endpoint("http://127.0.0.1:8001/v1")
            assert alive is False
            assert models == []
            assert mock_get.call_count == 2
            assert mock_get.call_args_list[0][0][0] == "http://127.0.0.1:8001/v1/models"
            assert mock_get.call_args_list[1][0][0] == "http://127.0.0.1:8001/health"

    def test_probe_endpoint_connection_refused(self):
        with patch("httpx.get", side_effect=httpx.ConnectError("Connection refused")):
            alive, models = probe_endpoint("http://127.0.0.1:8001/v1")
            assert alive is False
            assert models == []

    def test_probe_endpoint_timeout(self):
        with patch("httpx.get", side_effect=httpx.TimeoutException("Read timed out")):
            alive, models = probe_endpoint("http://127.0.0.1:8001/v1", timeout=0.1)
            assert alive is False
            assert models == []


# ---------------------------------------------------------------------------
# Priority Hierarchy Auto-Detection
# ---------------------------------------------------------------------------


class TestAutoDetectHierarchy:
    def test_priority_1_command_bridge_8001_selected_first(self):
        """When all endpoints respond, Port 8001 (Prefix Stability Shim) must take top priority."""
        def _fake_probe(base_url, timeout=0.5, api_key=""):
            return True, ["qwen3.8-flash-next-coder-iq1_m"]

        with patch("backend.chains.llm_factory.probe_endpoint", side_effect=_fake_probe):
            endpoint = auto_detect_local_llm_endpoint()
            assert endpoint == (
                "http://127.0.0.1:8001/v1",
                "qwen3.8-flash-next-coder-iq1_m",
                "sk-9router-local",
            )

    def test_priority_2_strata_8082_when_8001_offline(self):
        """When 8001 is offline, 8082 (Cortex Strata) must take priority."""
        def _fake_probe(base_url, timeout=0.5, api_key=""):
            if ":8001" in base_url:
                return False, []
            return True, ["qwen3.8-flash-next-coder-iq1_m"]

        with patch("backend.chains.llm_factory.probe_endpoint", side_effect=_fake_probe):
            endpoint = auto_detect_local_llm_endpoint()
            assert endpoint == (
                "http://127.0.0.1:8082/v1",
                "qwen3.8-flash-next-coder-iq1_m",
                "sk-9router-local",
            )

    def test_priority_3_colibri_8000_when_8001_and_8082_offline(self):
        """When 8001 and 8082 are offline, 8000 (Colibri) is selected."""
        def _fake_probe(base_url, timeout=0.5, api_key=""):
            if ":8001" in base_url or ":8082" in base_url:
                return False, []
            return True, []

        with patch("backend.chains.llm_factory.probe_endpoint", side_effect=_fake_probe):
            endpoint = auto_detect_local_llm_endpoint()
            assert endpoint == (
                "http://127.0.0.1:8000/v1",
                "qwen3-coder-30b-a3b-colibri",
                "local",
            )

    def test_priority_4_llama_server_9931_dynamic_model_detection(self):
        """llama-server dynamically extracts active model from /v1/models response."""
        def _fake_probe(base_url, timeout=0.5, api_key=""):
            if ":9931" in base_url:
                return True, ["custom-deepseek-coder-v2"]
            return False, []

        with patch("backend.chains.llm_factory.probe_endpoint", side_effect=_fake_probe):
            endpoint = auto_detect_local_llm_endpoint()
            assert endpoint == (
                "http://127.0.0.1:9931/v1",
                "custom-deepseek-coder-v2",
                "local",
            )

    def test_priority_4_llama_server_9931_fallback_model(self):
        """llama-server falls back to qwen3-coder-30b-a3b-colibri if models list is empty."""
        def _fake_probe(base_url, timeout=0.5, api_key=""):
            if ":9931" in base_url:
                return True, []
            return False, []

        with patch("backend.chains.llm_factory.probe_endpoint", side_effect=_fake_probe):
            endpoint = auto_detect_local_llm_endpoint()
            assert endpoint == (
                "http://127.0.0.1:9931/v1",
                "qwen3-coder-30b-a3b-colibri",
                "local",
            )

    def test_priority_5_ollama_11434_fallback(self):
        """When proprietary/UnAware local engines are down, Ollama 11434 is selected."""
        def _fake_probe(base_url, timeout=0.5, api_key=""):
            if ":11434" in base_url:
                return True, ["qwen3:8b"]
            return False, []

        with patch("backend.chains.llm_factory.probe_endpoint", side_effect=_fake_probe):
            endpoint = auto_detect_local_llm_endpoint()
            assert endpoint == (
                "http://127.0.0.1:11434/v1",
                "qwen3:8b",
                "not-needed",
            )

    def test_all_endpoints_offline_returns_none(self):
        with patch("backend.chains.llm_factory.probe_endpoint", return_value=(False, [])):
            endpoint = auto_detect_local_llm_endpoint()
            assert endpoint is None


# ---------------------------------------------------------------------------
# get_chat_model & Wire-Up Verification
# ---------------------------------------------------------------------------


class TestGetChatModel:
    def test_get_chat_model_unaware_with_autodetect(self, monkeypatch):
        monkeypatch.setattr(
            "backend.chains.llm_factory.auto_detect_local_llm_endpoint",
            lambda: ("http://127.0.0.1:8001/v1", "qwen3.8-flash-next-coder-iq1_m", "sk-9router-local"),
        )
        fake_settings = MagicMock()
        fake_settings.llm_provider = "unaware"
        fake_settings.model_name = ""
        fake_settings.llm_base_url = ""
        fake_settings.auto_detect_local_llm = True
        monkeypatch.setattr("backend.chains.llm_factory.get_settings", lambda: fake_settings)

        model = get_chat_model("unaware")
        assert isinstance(model, ChatOpenAI)
        assert model.model_name == "qwen3.8-flash-next-coder-iq1_m"
        assert model.openai_api_base == "http://127.0.0.1:8001/v1"
        assert model.openai_api_key.get_secret_value() == "sk-9router-local"

    def test_get_chat_model_explicit_model_override(self, monkeypatch):
        monkeypatch.setattr(
            "backend.chains.llm_factory.auto_detect_local_llm_endpoint",
            lambda: ("http://127.0.0.1:8001/v1", "qwen3.8-flash-next-coder-iq1_m", "sk-9router-local"),
        )
        fake_settings = MagicMock()
        fake_settings.llm_provider = "unaware"
        fake_settings.model_name = ""
        fake_settings.llm_base_url = ""
        fake_settings.auto_detect_local_llm = True
        monkeypatch.setattr("backend.chains.llm_factory.get_settings", lambda: fake_settings)

        model = get_chat_model("unaware", model="qwen3-coder-30b-custom")
        assert model.model_name == "qwen3-coder-30b-custom"

    def test_llm_base_url_override_precedes_autodetect(self, monkeypatch):
        """Manual llm_base_url override must take precedence over auto-detection."""
        # auto-detect would point to 8001
        monkeypatch.setattr(
            "backend.chains.llm_factory.auto_detect_local_llm_endpoint",
            lambda: ("http://127.0.0.1:8001/v1", "qwen3.8-flash-next-coder-iq1_m", "sk-9router-local"),
        )
        fake_settings = MagicMock()
        fake_settings.llm_provider = "unaware"
        fake_settings.model_name = ""
        fake_settings.llm_base_url = "http://127.0.0.1:9099/v1"
        fake_settings.auto_detect_local_llm = True
        monkeypatch.setattr("backend.chains.llm_factory.get_settings", lambda: fake_settings)

        model = get_chat_model("unaware")
        assert isinstance(model, ChatOpenAI)
        assert model.openai_api_base == "http://127.0.0.1:9099/v1"

    def test_get_chat_model_unaware_all_offline_default_fallback(self, monkeypatch):
        """When all endpoints offline and no override, fallback cleanly to 8001 default."""
        monkeypatch.setattr(
            "backend.chains.llm_factory.auto_detect_local_llm_endpoint",
            lambda: None,
        )
        fake_settings = MagicMock()
        fake_settings.llm_provider = "unaware"
        fake_settings.model_name = ""
        fake_settings.llm_base_url = ""
        fake_settings.auto_detect_local_llm = True
        monkeypatch.setattr("backend.chains.llm_factory.get_settings", lambda: fake_settings)

        model = get_chat_model("unaware")
        assert isinstance(model, ChatOpenAI)
        assert model.openai_api_base == "http://127.0.0.1:8001/v1"
        assert model.model_name == "qwen3.8-flash-next-coder-iq1_m"
        assert model.openai_api_key.get_secret_value() == "sk-9router-local"

    def test_build_provider_llm_supports_unaware(self, monkeypatch):
        fake_settings = MagicMock()
        fake_settings.llm_base_url = "http://127.0.0.1:8082/v1"
        fake_settings.model_name = ""
        fake_settings.auto_detect_local_llm = False
        monkeypatch.setattr("backend.chains.llm_factory.get_settings", lambda: fake_settings)

        model = _build_provider_llm("unaware", model="", temperature=0.3)
        assert isinstance(model, ChatOpenAI)
        assert model.openai_api_base == "http://127.0.0.1:8082/v1"

    def test_build_chat_llm_with_unaware(self, monkeypatch):
        fake_settings = MagicMock()
        fake_settings.llm_provider = "unaware"
        fake_settings.model_name = "qwen3.8-flash-next-coder-iq1_m"
        fake_settings.llm_fallback_provider = ""
        fake_settings.llm_fallback_model = ""
        fake_settings.llm_base_url = "http://127.0.0.1:8001/v1"
        fake_settings.auto_detect_local_llm = False
        monkeypatch.setattr("backend.chains.llm_factory.get_settings", lambda: fake_settings)

        runnable = build_chat_llm(temperature=0.7, provider="unaware")
        assert runnable is not None

    def test_build_provider_llm_unaware_preserves_dynamic_detected_model(self, monkeypatch):
        monkeypatch.setattr(
            "backend.chains.llm_factory.auto_detect_local_llm_endpoint",
            lambda: ("http://127.0.0.1:9931/v1", "custom-llama-model", "local"),
        )
        fake_settings = MagicMock()
        fake_settings.llm_provider = "unaware"
        fake_settings.model_name = ""
        fake_settings.llm_base_url = ""
        fake_settings.auto_detect_local_llm = True
        monkeypatch.setattr("backend.chains.llm_factory.get_settings", lambda: fake_settings)

        model = _build_provider_llm("unaware", model="", temperature=0.2)
        assert isinstance(model, ChatOpenAI)
        assert model.model_name == "custom-llama-model"
        assert model.openai_api_base == "http://127.0.0.1:9931/v1"
        assert model.openai_api_key.get_secret_value() == "local"

    def test_build_llm_unaware_uses_dynamic_detected_model(self, monkeypatch):
        monkeypatch.setattr(
            "backend.chains.llm_factory.auto_detect_local_llm_endpoint",
            lambda: ("http://127.0.0.1:9931/v1", "custom-llama-model", "local"),
        )
        fake_settings = MagicMock()
        fake_settings.llm_provider = "unaware"
        fake_settings.model_name = ""
        fake_settings.llm_fallback_provider = ""
        fake_settings.llm_fallback_model = ""
        fake_settings.llm_base_url = ""
        fake_settings.auto_detect_local_llm = True
        monkeypatch.setattr("backend.chains.llm_factory.get_settings", lambda: fake_settings)

        model = build_llm(temperature=0.2)
        assert isinstance(model, ChatOpenAI)
        assert model.model_name == "custom-llama-model"
        assert model.openai_api_base == "http://127.0.0.1:9931/v1"
        assert model.openai_api_key.get_secret_value() == "local"

    def test_build_chat_llm_unaware_uses_dynamic_detected_model(self, monkeypatch):
        monkeypatch.setattr(
            "backend.chains.llm_factory.auto_detect_local_llm_endpoint",
            lambda: ("http://127.0.0.1:9931/v1", "custom-llama-model", "local"),
        )
        fake_settings = MagicMock()
        fake_settings.llm_provider = "unaware"
        fake_settings.model_name = ""
        fake_settings.llm_fallback_provider = ""
        fake_settings.llm_fallback_model = ""
        fake_settings.llm_base_url = ""
        fake_settings.auto_detect_local_llm = True
        monkeypatch.setattr("backend.chains.llm_factory.get_settings", lambda: fake_settings)

        runnable = build_chat_llm(provider="unaware", temperature=0.7)
        assert isinstance(runnable, ChatOpenAI)
        assert runnable.model_name == "custom-llama-model"
        assert runnable.openai_api_base == "http://127.0.0.1:9931/v1"
