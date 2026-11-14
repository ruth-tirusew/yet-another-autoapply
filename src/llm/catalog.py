"""Static model catalogs per provider."""

from __future__ import annotations

PROVIDER_MODELS: dict[str, list[str]] = {
    "ollama": [],
    "groq": [
        "openai/gpt-oss-20b",
        "openai/gpt-oss-120b",
        "qwen/qwen3.8-27b",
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

CLOUD_PROVIDERS = frozenset({"groq", "gemini"})

# "auto" provider: tried in order; the next one takes over when one fails.
AUTO_CHAIN: list[tuple[str, str]] = [
    ("gemini", "gemini-3.5-flash"),
    ("groq", "openai/gpt-oss-120b"),
    ("groq", "openai/gpt-oss-20b"),
]
