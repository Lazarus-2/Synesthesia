"""
Multi-provider LLM factory with native provider support and fallback chains.
Vault ref: 05-Production-Systems/02-Latency-Cost-Quality.md

Supports 7 providers (plus the ``'local'`` alias for ``'ollama'``):
  - 'openai':     Native ChatOpenAI (GPT-5.x family)
  - 'anthropic':  Native ChatAnthropic (Claude Sonnet 4 / Opus 4)
  - 'gemini':     Native ChatGoogleGenerativeAI (Gemini 3.x)
  - 'groq':       OpenAI-compat (Llama 3.3 on Groq LPU)
  - 'openrouter': OpenAI-compat (multi-model aggregator)
  - 'ollama':     OpenAI-compat (local Qwen3, Gemma4, etc.; alias: 'local')
  - 'unaware':    OpenAI-compat (local UnAware infrastructure via Command-Bridge, Cortex Strata, Colibri, llama-server)

Fallback observability (Plan 2 B5)
----------------------------------
``.with_fallbacks()`` silently swallows the primary's exception. We wrap the
returned Runnable so a fallback activation logs (and increments a metric
counter when one is available) instead of being invisible. Operators
currently can't tell the difference between a "primary worked" and
"fallback rescued us" path.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import Runnable, RunnableLambda

from backend.config import get_settings

logger = logging.getLogger(__name__)

# In-process counter for fallback activations, keyed by ``primary->fallback``.
# Exposed via :func:`get_fallback_stats` for admin endpoints and tests; no
# metrics dependency yet — we'll wire Prometheus / OTel in Plan 2 H1.
_fallback_activation_count: dict[str, int] = {}


def get_fallback_stats() -> dict[str, int]:
    """Return a snapshot of fallback activation counts keyed by ``primary->fallback``."""
    return dict(_fallback_activation_count)


def reset_fallback_stats() -> None:
    """Reset the in-process counter. For tests."""
    _fallback_activation_count.clear()


def _wrap_with_observable_fallback(
    primary: Runnable,
    fallback: Runnable,
    primary_name: str,
    fallback_name: str,
) -> Any:
    """Compose primary + fallback so each fallback activation is logged.

    Both ``primary`` and ``fallback`` may be any :class:`Runnable` — including
    ``RunnableSequence`` objects returned by ``.with_structured_output()`` or
    ``.bind_tools()`` — not just bare ``BaseChatModel`` instances.

    ``RunnableWithFallbacks`` silently catches the primary's exception and
    routes to the fallback. We need a side-effect on that error path. The
    portable way (across LangChain versions) is to wrap ``primary`` in a
    :class:`RunnableLambda` that catches, logs, and re-raises — then chain
    that wrapped primary into ``.with_fallbacks([fallback])`` so the normal
    routing kicks in.
    """

    def _on_primary_error(exc: BaseException) -> None:
        key = f"{primary_name}->{fallback_name}"
        _fallback_activation_count[key] = _fallback_activation_count.get(key, 0) + 1
        logger.warning(
            "LLM fallback activated: primary=%s fallback=%s reason=%s message=%r",
            primary_name,
            fallback_name,
            type(exc).__name__,
            str(exc)[:200],
        )

    async def _ainvoke_with_logging(inp, *, _primary=primary):
        try:
            return await _primary.ainvoke(inp)
        except Exception as e:
            _on_primary_error(e)
            raise

    def _invoke_with_logging(inp, *, _primary=primary):
        try:
            return _primary.invoke(inp)
        except Exception as e:
            _on_primary_error(e)
            raise

    logged_primary = RunnableLambda(_invoke_with_logging, afunc=_ainvoke_with_logging)
    return logged_primary.with_fallbacks([fallback])


def _bind_before_fallback(
    build_primary: Callable[[], BaseChatModel],
    build_fallback_or_none: Callable[[], BaseChatModel] | None,
    *,
    transform: Callable[[BaseChatModel], Runnable],
) -> Runnable:
    """Apply ``transform`` to each *bare* provider model, then compose fallbacks.

    ``RunnableWithFallbacks`` (what ``.with_fallbacks()`` returns) exposes
    neither ``.bind_tools`` nor ``.with_structured_output``. So provider-level
    bindings MUST happen on the bare ``BaseChatModel`` *before* composition.
    This helper builds the primary (and fallback, if configured), applies
    ``transform`` to each, and then wires them through the existing observable
    fallback path so fallback activations stay logged + counted.

    ``build_primary`` / ``build_fallback_or_none`` are zero-arg builders so the
    bare models are constructed lazily and exactly once each.
    """
    s = get_settings()
    primary_name = _normalize_provider(s.llm_provider)

    primary_bare = build_primary()
    primary_bound = transform(primary_bare)

    if build_fallback_or_none is None:
        return primary_bound

    fallback_name = _normalize_provider(s.llm_fallback_provider, default="")
    fallback_bare = build_fallback_or_none()
    fallback_bound = transform(fallback_bare)

    return _wrap_with_observable_fallback(
        primary_bound,
        fallback_bound,
        primary_name=primary_name,
        fallback_name=fallback_name,
    )


_PROVIDER_ALIASES: dict[str, str] = {
    "local": "ollama",
}


def _normalize_provider(provider: str | None, *, default: str = "ollama") -> str:
    """Normalize provider strings and frontend aliases (e.g. ``'local'`` -> ``'ollama'``)."""
    raw = (provider or default).strip().lower()
    if not raw:
        raw = default
    return _PROVIDER_ALIASES.get(raw, raw)


# Provider → default model mapping (May 2026)
_PROVIDER_DEFAULTS: dict[str, str] = {
    "openai": "gpt-5.3-instant",
    "anthropic": "claude-sonnet-4-20250514",
    # gemini-2.5-flash is the available flash model; gemini-3.1-flash 404s.
    "gemini": "gemini-2.5-flash",
    "groq": "llama-3.3-70b-versatile",
    # gpt-oss-20b:free reliably supports structured output; the llama 70B
    # free pool 429s frequently.
    "openrouter": "openai/gpt-oss-20b:free",
    "ollama": "qwen3:8b",
    "unaware": "qwen3.8-flash-next-coder-iq1_m",
}


# UnAware Local LLM Endpoints in strict priority order (Milestone 4 / R4):
# 1) Command-Bridge Prefix Stability Shim (:8001)
# 2) Cortex Strata Engine (:8082)
# 3) Colibri Engine (:8000)
# 4) llama-server (:9931)
# 5) Ollama fallback (:11434)
LOCAL_ENDPOINTS: list[dict[str, Any]] = [
    {
        "name": "Command-Bridge Prefix Stability Shim",
        "base_url": "http://127.0.0.1:8001/v1",
        "default_model": "qwen3.8-flash-next-coder-iq1_m",
        "api_key": "sk-9router-local",
        "detect_model": False,
    },
    {
        "name": "Cortex Strata Engine",
        "base_url": "http://127.0.0.1:8082/v1",
        "default_model": "qwen3.8-flash-next-coder-iq1_m",
        "api_key": "sk-9router-local",
        "detect_model": False,
    },
    {
        "name": "Colibri Engine",
        "base_url": "http://127.0.0.1:8000/v1",
        "default_model": "qwen3-coder-30b-a3b-colibri",
        "api_key": "local",
        "detect_model": False,
    },
    {
        "name": "llama-server",
        "base_url": "http://127.0.0.1:9931/v1",
        "default_model": "qwen3-coder-30b-a3b-colibri",
        "api_key": "local",
        "detect_model": True,
    },
    {
        "name": "Ollama fallback",
        "base_url": "http://127.0.0.1:11434/v1",
        "default_model": "qwen3:8b",
        "api_key": "not-needed",
        "detect_model": False,
    },
]


def probe_endpoint(
    base_url: str,
    timeout: float = 0.5,
    api_key: str = "",
) -> tuple[bool, list[str]]:
    """Probe an OpenAI-compatible HTTP endpoint.

    Returns (is_alive, model_ids).
    """
    import httpx

    headers: dict[str, str] = {}
    if api_key and api_key not in ("local", "not-needed"):
        headers["Authorization"] = f"Bearer {api_key}"

    models_url = f"{base_url.rstrip('/')}/models"
    try:
        resp = httpx.get(models_url, timeout=timeout, headers=headers)
        if 200 <= resp.status_code < 300:
            found_models: list[str] = []
            try:
                data = resp.json()
                if isinstance(data, dict) and "data" in data and isinstance(data["data"], list):
                    for item in data["data"]:
                        if isinstance(item, dict) and "id" in item and item["id"]:
                            found_models.append(str(item["id"]))
            except Exception:
                pass
            return True, found_models
    except Exception:
        pass

    # Secondary check on health/root if /models 404s but server is up
    try:
        root_url = base_url.rstrip("/")
        if root_url.endswith("/v1"):
            root_url = root_url[:-3]
        resp = httpx.get(f"{root_url}/health", timeout=timeout)
        if 200 <= resp.status_code < 300:
            return True, []
    except Exception:
        pass

    return False, []


def auto_detect_local_llm_endpoint(
    timeout: float = 0.5,
    endpoints: list[dict[str, Any]] | None = None,
) -> tuple[str, str, str] | None:
    """Probe local LLM endpoints in strict priority order:
    1) http://127.0.0.1:8001/v1 (Command-Bridge Prefix Stability Shim) -> model qwen3.8-flash-next-coder-iq1_m, key sk-9router-local
    2) http://127.0.0.1:8082/v1 (Cortex Strata Engine) -> model qwen3.8-flash-next-coder-iq1_m, key sk-9router-local
    3) http://127.0.0.1:8000/v1 (Colibri Engine) -> model qwen3-coder-30b-a3b-colibri, key local
    4) http://127.0.0.1:9931/v1 (llama-server) -> model detected via /v1/models (or fallback qwen3-coder-30b-a3b-colibri), key local
    5) http://127.0.0.1:11434/v1 (Ollama fallback) -> model qwen3:8b, key not-needed

    Returns:
        (base_url, model_name, api_key) of the first reachable endpoint, or None if none are reachable.
    """
    candidates = endpoints if endpoints is not None else LOCAL_ENDPOINTS
    for candidate in candidates:
        base_url = candidate["base_url"]
        default_model = candidate["default_model"]
        api_key = candidate["api_key"]
        detect_model = candidate.get("detect_model", False)

        alive, models = probe_endpoint(base_url, timeout=timeout, api_key=api_key)
        if alive:
            chosen_model = default_model
            if detect_model and models:
                chosen_model = models[0]
            logger.info(
                "Local LLM auto-detected: %s at %s (model=%s)",
                candidate.get("name", "endpoint"),
                base_url,
                chosen_model,
            )
            return base_url, chosen_model, api_key

    return None


# Bound every LLM call so a hung/slow provider can't wedge the worker's event
# loop indefinitely (a single blocking call stalls the whole pipeline). On
# timeout the primary raises and the configured fallback provider takes over.
_LLM_TIMEOUT_S = 60.0
_LLM_MAX_RETRIES = 2


def _build_provider_llm(
    provider: str,
    model: str,
    temperature: float,
    api_key: str = "",
) -> BaseChatModel:
    """Build a single LLM instance for the given provider.

    Uses native LangChain packages for OpenAI, Anthropic, and Gemini
    to get full feature support (native structured output, prompt caching,
    streaming tool use). Uses ChatOpenAI OpenAI-compat shim for Groq,
    OpenRouter, and Ollama.

    Every model is built with a request timeout + bounded retries so a stuck
    provider connection fails fast into the fallback rather than hanging.
    """
    provider = _normalize_provider(provider)
    resolved_model = model or _PROVIDER_DEFAULTS.get(provider, "qwen3:8b")

    if provider == "openai":
        from langchain_openai import ChatOpenAI

        if not api_key:
            raise ValueError(
                "OPENAI_API_KEY is required when LLM_PROVIDER=openai. Set it in your .env file."
            )
        return ChatOpenAI(
            model=resolved_model,
            temperature=temperature,
            api_key=api_key,
            timeout=_LLM_TIMEOUT_S,
            max_retries=_LLM_MAX_RETRIES,
        )

    elif provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        if not api_key:
            raise ValueError(
                "ANTHROPIC_API_KEY is required when LLM_PROVIDER=anthropic. "
                "Set it in your .env file."
            )
        return ChatAnthropic(
            model=resolved_model,
            temperature=temperature,
            api_key=api_key,
            timeout=_LLM_TIMEOUT_S,
            max_retries=_LLM_MAX_RETRIES,
        )

    elif provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        if not api_key:
            raise ValueError(
                "GEMINI_API_KEY is required when LLM_PROVIDER=gemini. Set it in your .env file."
            )
        return ChatGoogleGenerativeAI(
            model=resolved_model,
            temperature=temperature,
            google_api_key=api_key,
            timeout=_LLM_TIMEOUT_S,
            max_retries=_LLM_MAX_RETRIES,
        )

    elif provider == "groq":
        from langchain_openai import ChatOpenAI

        if not api_key:
            raise ValueError(
                "GROQ_API_KEY is required when LLM_PROVIDER=groq. Set it in your .env file."
            )
        return ChatOpenAI(
            model=resolved_model,
            temperature=temperature,
            api_key=api_key,
            base_url="https://api.groq.com/openai/v1",
            timeout=_LLM_TIMEOUT_S,
            max_retries=_LLM_MAX_RETRIES,
        )

    elif provider == "openrouter":
        from langchain_openai import ChatOpenAI

        if not api_key:
            raise ValueError(
                "OPENROUTER_API_KEY is required when LLM_PROVIDER=openrouter. "
                "Set it in your .env file."
            )
        return ChatOpenAI(
            model=resolved_model,
            temperature=temperature,
            api_key=api_key,
            base_url="https://openrouter.ai/api/v1",
            timeout=_LLM_TIMEOUT_S,
            max_retries=_LLM_MAX_RETRIES,
        )

    elif provider == "ollama":
        from langchain_openai import ChatOpenAI

        s = get_settings()
        base_url = s.llm_base_url or "http://localhost:11434/v1"
        return ChatOpenAI(
            model=resolved_model,
            temperature=temperature,
            api_key="not-needed",  # placeholder; Ollama doesn't auth
            base_url=base_url,
            timeout=_LLM_TIMEOUT_S,
            max_retries=_LLM_MAX_RETRIES,
        )

    elif provider == "unaware":
        from langchain_openai import ChatOpenAI

        s = get_settings()
        if s.llm_base_url:
            base_url = s.llm_base_url
            model_name = model or s.model_name or _PROVIDER_DEFAULTS.get("unaware", "qwen3.8-flash-next-coder-iq1_m")
            resolved_key = api_key or "sk-9router-local"
        else:
            detected = auto_detect_local_llm_endpoint() if s.auto_detect_local_llm else None
            if detected:
                det_url, det_model, det_key = detected
                base_url = det_url
                model_name = model or s.model_name or det_model
                resolved_key = api_key or det_key
            else:
                base_url = "http://127.0.0.1:8001/v1"
                model_name = model or s.model_name or _PROVIDER_DEFAULTS.get("unaware", "qwen3.8-flash-next-coder-iq1_m")
                resolved_key = api_key or "sk-9router-local"

        return ChatOpenAI(
            model=model_name,
            temperature=temperature,
            api_key=resolved_key,
            base_url=base_url,
            timeout=_LLM_TIMEOUT_S,
            max_retries=_LLM_MAX_RETRIES,
        )

    else:
        raise ValueError(
            f"Unknown LLM provider {provider!r}. "
            f"Supported: openai, anthropic, gemini, groq, openrouter, ollama (alias: local), unaware."
        )


def _get_api_key(provider: str) -> str:
    """Resolve the correct API key for a provider from settings."""
    provider = _normalize_provider(provider, default="")
    s = get_settings()
    key_map: dict[str, str] = {
        "openai": s.openai_api_key,
        "anthropic": s.anthropic_api_key,
        "gemini": s.gemini_api_key,
        "groq": s.groq_api_key,
        "openrouter": s.openrouter_api_key,
        "ollama": "",  # Ollama runs locally and doesn't auth
        "unaware": "",  # Local sovereign gateway, api_key resolved via candidate or override
    }
    return key_map.get(provider, "")


def _resolve_primary_and_fallback(
    temperature: float,
    provider: str | None = None,
    model: str | None = None,
) -> tuple[Callable[[], BaseChatModel], Callable[[], BaseChatModel] | None, str, str | None]:
    """Resolve provider/model/key config and emit logger.info lines ONCE.

    Returns a 4-tuple:
    - ``build_primary``  — zero-arg builder for the primary bare model
    - ``build_fallback`` — zero-arg builder for the fallback bare model, or ``None``
    - ``primary_name``   — resolved primary provider string
    - ``fallback_name``  — resolved fallback provider string, or ``None``

    Both :func:`build_llm` and :func:`_provider_builders` (which backs
    :func:`build_chat_llm` / :func:`build_structured_llm`) delegate here so
    provider resolution and logging happen in exactly one place.

    When ``provider``/``model`` are given they override ``s.llm_provider`` /
    ``s.model_name`` for the PRIMARY model only; the fallback continues to use
    the global ``LLM_FALLBACK_PROVIDER``/``LLM_FALLBACK_MODEL`` settings.  This
    lets the CHAT path honour ``CHAT_PROVIDER``/``CHAT_MODEL`` without touching
    the theory/instrument chains.
    """
    s = get_settings()
    resolved_provider = _normalize_provider(provider or s.llm_provider)
    resolved_model = model or s.model_name

    logger.info("Building LLM: provider=%s, model=%s", resolved_provider, resolved_model or "(default)")

    def _build_primary() -> BaseChatModel:
        return _build_provider_llm(
            provider=resolved_provider,
            model=resolved_model,
            temperature=temperature,
            api_key=_get_api_key(resolved_provider),
        )

    fallback_provider = _normalize_provider(s.llm_fallback_provider, default="")
    if fallback_provider and fallback_provider != resolved_provider:
        logger.info(
            "Fallback configured: provider=%s, model=%s",
            fallback_provider,
            s.llm_fallback_model or "(default)",
        )

        def _build_fallback() -> BaseChatModel:
            return _build_provider_llm(
                provider=fallback_provider,
                model=s.llm_fallback_model,
                temperature=temperature,
                api_key=_get_api_key(fallback_provider),
            )

        return _build_primary, _build_fallback, resolved_provider, fallback_provider

    return _build_primary, None, resolved_provider, None


def build_llm(
    temperature: float = 0.2,
    provider: str | None = None,
    model: str | None = None,
) -> BaseChatModel:
    """Build LLM with optional fallback chain.

    Returns a Runnable that:
    1. Tries the primary provider (LLM_PROVIDER or explicit *provider* override)
    2. Falls back to LLM_FALLBACK_PROVIDER on any exception

    Usage:
        llm = build_llm(temperature=0.3)
        result = llm.invoke("Hello")

    For structured output with a configured fallback, use
    ``build_structured_llm(MySchema)`` instead — it applies
    ``with_structured_output`` to each bare model before composing fallbacks.
    """
    build_primary, build_fallback, resolved_provider, fallback_provider = _resolve_primary_and_fallback(
        temperature, provider=provider, model=model
    )

    primary = build_primary()

    if build_fallback is not None and fallback_provider is not None:
        fallback = build_fallback()
        return _wrap_with_observable_fallback(
            primary,
            fallback,
            primary_name=resolved_provider,
            fallback_name=fallback_provider,
        )

    return primary


def _provider_builders(
    temperature: float,
    provider: str | None = None,
    model: str | None = None,
) -> tuple[Callable[[], BaseChatModel], Callable[[], BaseChatModel] | None]:
    """Return zero-arg builders for the primary and (optional) fallback models.

    Delegates to :func:`_resolve_primary_and_fallback` so provider resolution
    and logging are shared with :func:`build_llm`.
    """
    build_primary, build_fallback, _primary_name, _fallback_name = _resolve_primary_and_fallback(
        temperature, provider=provider, model=model
    )
    return build_primary, build_fallback


def build_chat_llm(
    temperature: float = 0.7,
    tools: list | None = None,
    provider: str | None = None,
    model: str | None = None,
) -> Runnable:
    """Plain-or-tool-bound chat LLM with provider fallback.

    When ``tools`` is given, ``bind_tools`` is applied to EACH bare provider
    model before ``.with_fallbacks()`` composes them — so the fallback model is
    tool-aware too. When ``tools`` is None the bare model passes through
    untouched.

    When ``provider``/``model`` are given they override the global
    ``LLM_PROVIDER``/``MODEL_NAME`` settings for the PRIMARY model so the chat
    path can honour ``CHAT_PROVIDER``/``CHAT_MODEL`` independently.
    """
    build_primary, build_fallback = _provider_builders(temperature, provider=provider, model=model)

    def _transform(model: BaseChatModel) -> Runnable:
        if tools is not None:
            return model.bind_tools(tools)
        return model

    return _bind_before_fallback(build_primary, build_fallback, transform=_transform)


def build_agent_model(
    temperature: float = 0.7,
    provider: str | None = None,
    model: str | None = None,
) -> BaseChatModel:
    """Return the bare primary chat model for ``langchain.agents.create_agent``.

    ``create_agent`` requires a real ``BaseChatModel``: it introspects
    ``model.profile``/``model_name`` and calls ``model.bind_tools(tools, ...)``
    itself. A pre-composed ``RunnableWithFallbacks`` (what ``build_chat_llm``
    returns) cannot be passed — it exposes no ``bind_tools``, so the agent
    factory raises ``'RunnableLambda' object has no attribute 'bind_tools'``;
    and even if it proxied the call through, the bound result would silently
    drop the fallback. So the agent uses the *bare primary* model here and lets
    ``create_agent`` bind the tools.

    Provider fallback for the chat path is preserved one layer up: when the
    agent run fails, ``stream_aura``/``run_aura`` degrade to ``chat_chain``,
    which goes through ``build_chat_llm`` and carries the full fallback chain.
    """
    build_primary, _build_fallback = _provider_builders(
        temperature, provider=provider, model=model
    )
    return build_primary()


def build_structured_llm(schema: Any, temperature: float = 0.2) -> Runnable:
    """Structured-output LLM with provider fallback.

    ``with_structured_output(schema)`` is applied to EACH bare provider model
    before ``.with_fallbacks()``. This is the fix for the P1 ``AttributeError``
    chains hit when a fallback provider is configured: ``RunnableWithFallbacks``
    has no ``with_structured_output``, so the binding must happen on the bare
    models first.

    ``method="function_calling"`` is used instead of the default
    (``json_schema``/``response_format``) because the default mode breaks on
    several providers: Groq returns 400 "does not support response_format",
    and some OpenRouter free models return a body with no ``choices`` (the
    OpenAI parse path then throws ``NoneType is not iterable``). Tool/function
    calling is supported by every provider we target (Gemini, Groq, OpenRouter,
    OpenAI), so it's the portable choice and keeps the verified Gemini path
    working too.
    """
    build_primary, build_fallback = _provider_builders(temperature)

    def _transform(model: BaseChatModel) -> Runnable:
        return model.with_structured_output(schema, method="function_calling")

    return _bind_before_fallback(build_primary, build_fallback, transform=_transform)


def get_chat_model(
    provider: str | None = None,
    model: str | None = None,
    temperature: float = 0.7,
    **kwargs: Any,
) -> BaseChatModel:
    """Instantiate and return a Chat model for the resolved provider.

    Wires 'unaware' provider and local auto-detection:
    - When provider == 'unaware', or when auto_detect_local_llm=True and a local
      endpoint is detected, returns LangChain's ChatOpenAI targeting the local endpoint.
    - If settings.llm_base_url is configured, prioritizes llm_base_url over auto-detection.
    - Otherwise delegates to _build_provider_llm.
    """
    s = get_settings()
    req_provider = (provider or "").lower()

    # Check if this request should use unaware / local endpoint
    is_unaware = (req_provider == "unaware") or (
        not req_provider and (s.llm_provider or "").lower() == "unaware"
    )

    if is_unaware or (not req_provider and s.auto_detect_local_llm):
        from langchain_openai import ChatOpenAI

        # 1. Check explicit llm_base_url override first
        if s.llm_base_url:
            resolved_base_url = s.llm_base_url
            resolved_model = model or s.model_name or "qwen3.8-flash-next-coder-iq1_m"
            resolved_api_key = kwargs.get("api_key") or "sk-9router-local"
            return ChatOpenAI(
                model=resolved_model,
                temperature=temperature,
                api_key=resolved_api_key,
                base_url=resolved_base_url,
                timeout=kwargs.get("timeout", _LLM_TIMEOUT_S),
                max_retries=kwargs.get("max_retries", _LLM_MAX_RETRIES),
            )

        # 2. Check auto-detection if enabled or if unaware
        detected = (
            auto_detect_local_llm_endpoint() if (s.auto_detect_local_llm or is_unaware) else None
        )
        if detected is not None:
            det_url, det_model, det_key = detected
            resolved_base_url = det_url
            resolved_model = model or s.model_name or det_model
            resolved_api_key = kwargs.get("api_key") or det_key
            return ChatOpenAI(
                model=resolved_model,
                temperature=temperature,
                api_key=resolved_api_key,
                base_url=resolved_base_url,
                timeout=kwargs.get("timeout", _LLM_TIMEOUT_S),
                max_retries=kwargs.get("max_retries", _LLM_MAX_RETRIES),
            )

        # 3. If explicitly unaware but no endpoint detected, use top candidate default
        if is_unaware:
            return ChatOpenAI(
                model=model or s.model_name or "qwen3.8-flash-next-coder-iq1_m",
                temperature=temperature,
                api_key=kwargs.get("api_key") or "sk-9router-local",
                base_url="http://127.0.0.1:8001/v1",
                timeout=kwargs.get("timeout", _LLM_TIMEOUT_S),
                max_retries=kwargs.get("max_retries", _LLM_MAX_RETRIES),
            )

    # Otherwise delegate to _build_provider_llm
    resolved_provider = _normalize_provider(req_provider or s.llm_provider)
    resolved_model = model or s.model_name
    api_key = kwargs.get("api_key") or _get_api_key(resolved_provider)
    return _build_provider_llm(
        provider=resolved_provider,
        model=resolved_model,
        temperature=temperature,
        api_key=api_key,
    )

