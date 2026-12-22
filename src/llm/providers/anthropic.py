"""Anthropic Claude LLM provider (Messages API over plain HTTP, like the others)."""

from __future__ import annotations

import time
from typing import Any

import requests
from pydantic import BaseModel

from src.llm.catalog import PROVIDER_MODELS
from src.llm.providers.retry import post_with_retry

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_MAX_TOKENS = 4096


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key: str):
        self.api_key = api_key

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self.api_key, "anthropic-version": ANTHROPIC_VERSION}

    def chat(
        self,
        model: str,
        messages: list[dict[str, str]],
        *,
        format_schema: type[BaseModel] | dict[str, Any] | None = None,
        options: dict[str, Any] | None = None,
    ) -> str:
        # The Messages API takes the system prompt as a top-level field, and
        # has no JSON mode: callers already ask for JSON in the prompt and
        # ``chat_json`` extracts and repairs it.
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        turns = [{"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"]

        body: dict[str, Any] = {
            "model": model,
            "max_tokens": (options or {}).get("num_predict", DEFAULT_MAX_TOKENS),
            "messages": turns,
        }
        if system:
            body["system"] = system
        if options and options.get("temperature") is not None:
            body["temperature"] = options["temperature"]

        resp = post_with_retry(ANTHROPIC_URL, headers=self._headers(), json=body)
        data = resp.json()
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")

    def list_models(self) -> list[str]:
        return list(PROVIDER_MODELS["anthropic"])

    def health_check(self, model: str) -> dict[str, Any]:
        try:
            start = time.perf_counter()
            resp = requests.post(
                ANTHROPIC_URL,
                headers=self._headers(),
                json={
                    "model": model,
                    "max_tokens": 16,
                    "messages": [{"role": "user", "content": "Reply with exactly: ok"}],
                },
                timeout=60,
            )
            resp.raise_for_status()
            latency_ms = int((time.perf_counter() - start) * 1000)
            content = "".join(b.get("text", "") for b in resp.json()["content"])[:200]
            return {"ok": True, "provider": self.name, "model": model, "latency_ms": latency_ms, "sample_response": content}
        except Exception as e:
            return {"ok": False, "provider": self.name, "model": model, "latency_ms": 0, "error": str(e)}
