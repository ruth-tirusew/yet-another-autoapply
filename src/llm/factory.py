"""Resolve LLM provider for the current tenant user."""

from __future__ import annotations

import contextvars
import os
from collections.abc import Iterator
from contextlib import contextmanager

from src.config_store import get_merged_config
from src.db import get_llm_api_key
from src.llm.fallback import FallbackProvider
from src.llm.providers.anthropic import AnthropicProvider
from src.llm.providers.gemini import GeminiProvider
from src.llm.providers.groq import GroqProvider
from src.llm.providers.ollama import OllamaProvider
from src.tenant import get_tenant_user_id, resolve_user_id


_pinned: contextvars.ContextVar[tuple[str, str] | None] = contextvars.ContextVar(
    "llm_pinned_model", default=None
)


def get_pinned_model() -> tuple[str, str] | None:
    """``(provider, model)`` forced for the current context, if any."""
    return _pinned.get()


@contextmanager
def pinned_model(provider: str, model: str) -> Iterator[None]:
    """Force every LLM call in this context onto one provider/model, no fallback."""
    token = _pinned.set((provider, model))
    try:
        yield
    finally:
        _pinned.reset(token)


def _resolve_user_id(user_id: int | None = None) -> int:
    if user_id is not None:
        return user_id
    uid = get_tenant_user_id()
    if uid is not None:
        return uid
    return 1


def get_provider(user_id: int | None = None, *, provider_name: str | None = None):
    """Provider for the tenant; ``provider_name`` overrides ``llm_provider`` (e.g. for embeddings)."""
    uid = _resolve_user_id(user_id)
    cfg = get_merged_config(uid)
    pin = get_pinned_model()
    if provider_name is None and pin:
        provider_name = pin[0]
    provider_name = provider_name or cfg.get("llm_provider", "ollama")

    if provider_name == "auto":
        return _auto_provider(uid)

    if provider_name == "groq":
        key = get_llm_api_key(uid, "groq") or os.getenv("GROQ_API_KEY")
        if not key:
            raise RuntimeError("Groq API key not configured. Set GROQ_API_KEY in .env or add it in Settings → Models.")
        return GroqProvider(key)

    if provider_name == "gemini":
        key = get_llm_api_key(uid, "gemini") or os.getenv("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("Gemini API key not configured. Set GEMINI_API_KEY in .env or add it in Settings → Models.")
        return GeminiProvider(key)

    if provider_name == "anthropic":
        key = get_llm_api_key(uid, "anthropic") or os.getenv("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError("Anthropic API key not configured. Set ANTHROPIC_API_KEY in .env or add it in Settings → Models.")
        return AnthropicProvider(key)

    return OllamaProvider(
        host=cfg.get("ollama_host", "http://localhost:11434"),
        think=bool(cfg.get("ollama_think", False)),
    )


def _auto_provider(uid: int) -> FallbackProvider:
    from src.llm.catalog import AUTO_CHAIN

    steps = [
        (name, (lambda n=name: get_provider(uid, provider_name=n)), model)
        for name, model in AUTO_CHAIN
    ]
    return FallbackProvider(uid, steps)


def list_available_models(user_id: int | None = None) -> list[str]:
    from src.llm.catalog import PROVIDER_MODELS

    uid = _resolve_user_id(user_id)
    cfg = get_merged_config(uid)
    provider_name = cfg.get("llm_provider", "ollama")
    if provider_name == "auto":
        return get_provider(uid).list_models()
    if provider_name == "ollama":
        try:
            return get_provider(uid).list_models()
        except Exception:
            return []
    return list(PROVIDER_MODELS.get(provider_name, []))
