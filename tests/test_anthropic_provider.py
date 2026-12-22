"""AnthropicProvider request shape and factory wiring, with HTTP mocked (no real key needed)."""

from __future__ import annotations

from unittest import mock

import pytest

from src.llm.providers import anthropic as mod
from src.llm.providers.anthropic import AnthropicProvider
from tests.web_helpers import auth_client  # noqa: F401


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def test_chat_splits_system_prompt_and_sends_budget_and_temperature():
    reply = _Resp({"content": [{"type": "text", "text": '{"a":'}, {"type": "tool_use"}, {"type": "text", "text": "1}"}]})
    with mock.patch.object(mod, "post_with_retry", return_value=reply) as post:
        out = AnthropicProvider("sk-test").chat(
            "claude-haiku-5-5",
            [{"role": "system", "content": "be terse"}, {"role": "user", "content": "hi"}],
            options={"num_predict": 900, "temperature": 0.0},
        )

    assert out == '{"a":1}'
    (url,), kwargs = post.call_args
    assert url == mod.ANTHROPIC_URL
    assert kwargs["headers"]["x-api-key"] == "sk-test"
    assert kwargs["headers"]["anthropic-version"] == mod.ANTHROPIC_VERSION
    body = kwargs["json"]
    assert body["system"] == "be terse"
    assert body["messages"] == [{"role": "user", "content": "hi"}]
    assert body["max_tokens"] == 900 and body["temperature"] == 0.0 and body["model"] == "claude-haiku-5-5"


def test_chat_without_system_or_options_uses_defaults():
    with mock.patch.object(mod, "post_with_retry", return_value=_Resp({"content": []})) as post:
        assert AnthropicProvider("k").chat("m", [{"role": "user", "content": "x"}]) == ""
    body = post.call_args.kwargs["json"]
    assert "system" not in body and "temperature" not in body
    assert body["max_tokens"] == mod.DEFAULT_MAX_TOKENS


def test_health_check_reports_success_and_failure():
    ok = mock.Mock()
    ok.json.return_value = {"content": [{"type": "text", "text": "ok"}]}
    with mock.patch.object(mod.requests, "post", return_value=ok):
        result = AnthropicProvider("k").health_check("claude-haiku-5-5")
    assert result["ok"] is True and result["sample_response"] == "ok"

    with mock.patch.object(mod.requests, "post", side_effect=RuntimeError("401 bad key")):
        result = AnthropicProvider("k").health_check("claude-haiku-5-5")
    assert result["ok"] is False and "401 bad key" in result["error"]


def test_factory_requires_a_key_and_uses_the_env_key(auth_client, monkeypatch):
    from src.llm.factory import get_provider

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="Anthropic API key not configured"):
        get_provider(1, provider_name="anthropic")

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env")
    provider = get_provider(1, provider_name="anthropic")
    assert isinstance(provider, AnthropicProvider) and provider.api_key == "sk-env"
