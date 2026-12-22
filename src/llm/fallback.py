"""Provider chain: hosted models tried in order until one answers."""

from __future__ import annotations

import logging
import time
from typing import Any, Callable

import requests
from pydantic import BaseModel

logger = logging.getLogger(__name__)

# Seconds a provider is skipped after failing. A 429 that survived the retry
# loop means the quota is spent, so back off much longer than for other errors.
QUOTA_COOLDOWN_SECONDS = 900.0
ERROR_COOLDOWN_SECONDS = 60.0

_cooldowns: dict[tuple[int, str, str], float] = {}


def _is_quota_error(err: Exception) -> bool:
    resp = getattr(err, "response", None)
    return isinstance(err, requests.HTTPError) and resp is not None and resp.status_code == 429


class FallbackProvider:
    """Tries each ``(name, build, model)`` step in order until one answers.

    The ``model`` argument to :meth:`chat` is ignored: each step carries the
    model that belongs to its own provider.
    """

    name = "auto"

    def __init__(self, user_id: int, steps: list[tuple[str, Callable[[], Any], str]]):
        self.user_id = user_id
        self.steps = steps

    def chat(
        self,
        model: str,
        messages: list[dict[str, str]],
        *,
        format_schema: type[BaseModel] | dict[str, Any] | None = None,
        options: dict[str, Any] | None = None,
    ) -> str:
        last_err: Exception | None = None
        for index, (name, build, step_model) in enumerate(self.steps):
            # Per model: Groq rate-limits each model separately.
            key = (self.user_id, name, step_model)
            is_last = index == len(self.steps) - 1
            # The last step is always tried: failing outright beats skipping everything.
            if not is_last and _cooldowns.get(key, 0.0) > time.monotonic():
                continue
            try:
                provider = build()
                ensure = getattr(provider, "ensure_model", None)
                if ensure:
                    ensure(step_model)
                # Providers may edit the message list in place (JSON hints), so give each its own copy.
                return provider.chat(
                    step_model,
                    [dict(m) for m in messages],
                    format_schema=format_schema,
                    options=options,
                )
            except Exception as err:
                last_err = err
                cooldown = QUOTA_COOLDOWN_SECONDS if _is_quota_error(err) else ERROR_COOLDOWN_SECONDS
                _cooldowns[key] = time.monotonic() + cooldown
                logger.warning("LLM provider %s/%s failed (%s); trying next", name, step_model, err)
        raise RuntimeError(f"All LLM providers failed; last error: {last_err}") from last_err

    def list_models(self) -> list[str]:
        return [f"{name}/{model}" for name, _, model in self.steps]

    def health_check(self, model: str) -> dict[str, Any]:
        name, build, step_model = self.steps[0]
        try:
            return build().health_check(step_model)
        except Exception as e:
            return {"ok": False, "provider": name, "model": step_model, "latency_ms": 0, "error": str(e)}
