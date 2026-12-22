"""Static model catalogs per provider."""

from __future__ import annotations

PROVIDER_MODELS: dict[str, list[str]] = {
    "ollama": [],
    "groq": [
        "openai/gpt-oss-20b",
        "openai/gpt-oss-120b",
        "qwen/qwen3.8-27b",
    ],
    "anthropic": [
        "claude-haiku-5-5",
        "claude-sonnet-5-5",
        "claude-opus-5-5",
    ],
    "gemini": [
        "gemini-3.5-flash",
        "gemini-3.5-flash-lite",
        "gemini-2.0-flash",
        "gemini-2.0-flash-lite",
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-2.5-pro",
    ],
}

CLOUD_PROVIDERS = frozenset({"groq", "gemini", "anthropic"})

# "auto" provider: tried in order; the next one takes over when one fails.
AUTO_CHAIN: list[tuple[str, str]] = [
    ("gemini", "gemini-3.5-flash"),
    ("groq", "openai/gpt-oss-120b"),
    ("groq", "openai/gpt-oss-20b"),
]

# Models scored side by side by ``cli.py compare-models``; no fallback between them.
COMPARE_MODELS: list[tuple[str, str]] = [
    *AUTO_CHAIN,
    ("groq", "qwen/qwen3.8-27b"),
]
