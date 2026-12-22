"""gpt-oss models spend their token budget thinking; keep that bounded."""

from __future__ import annotations

from unittest import mock

from src.llm.providers import groq as mod
from src.llm.providers.groq import GroqProvider


class _Resp:
    def json(self):
        return {"choices": [{"message": {"content": "{}"}}]}


def _payload(model: str, options: dict | None = None) -> dict:
    with mock.patch.object(mod, "post_with_retry", return_value=_Resp()) as post:
        GroqProvider("k").chat(model, [{"role": "user", "content": "hi"}], options=options)
    return post.call_args.kwargs["json"]


def test_gpt_oss_models_default_to_low_reasoning_effort():
    for model in ("openai/gpt-oss-20b", "openai/gpt-oss-120b"):
        assert _payload(model)["reasoning_effort"] == "low"


def test_the_effort_can_be_overridden_per_call():
    assert _payload("openai/gpt-oss-120b", {"reasoning_effort": "high"})["reasoning_effort"] == "high"


def test_other_models_do_not_get_the_parameter():
    assert "reasoning_effort" not in _payload("qwen/qwen3.8-27b")
