import requests

from src.llm import fallback
from src.llm.fallback import FallbackProvider


class _Ok:
    def __init__(self, text):
        self.text = text

    def chat(self, model, messages, **kw):
        return f"{self.text}:{model}"


def _boom(status):
    def build():
        class P:
            def chat(self, *a, **k):
                resp = requests.Response()
                resp.status_code = status
                raise requests.HTTPError("x", response=resp)

        return P()

    return build


def test_falls_through_to_next_provider_and_skips_exhausted_one():
    fallback._cooldowns.clear()
    calls = []

    def gem():
        calls.append("gemini")
        return _boom(429)()

    p = FallbackProvider(
        1,
        [("gemini", gem, "g"), ("groq", _boom(500), "q"), ("ollama", lambda: _Ok("local"), "qwen3:8b")],
    )
    assert p.chat("ignored", [{"role": "user", "content": "hi"}]) == "local:qwen3:8b"
    p.chat("ignored", [{"role": "user", "content": "hi"}])
    assert calls == ["gemini"]  # second call skipped the cooling-down provider


def test_raises_when_all_fail():
    fallback._cooldowns.clear()
    p = FallbackProvider(2, [("a", _boom(500), "m"), ("b", _boom(500), "m")])
    try:
        p.chat("x", [])
    except RuntimeError as e:
        assert "All LLM providers failed" in str(e)
    else:
        raise AssertionError
