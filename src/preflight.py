"""Warn before a long local-LLM run if the machine is already short on memory.

A 4-9B local model plus a browser easily pushes a laptop into swap, at which
point every LLM call runs several times slower with no visible cause.
"""

from __future__ import annotations

from pathlib import Path

import requests

MIN_AVAILABLE_GB = 3.0
MAX_SWAP_USED_GB = 4.0
MEMINFO = Path("/proc/meminfo")


def _meminfo_gb() -> dict[str, float]:
    out: dict[str, float] = {}
    try:
        for line in MEMINFO.read_text().splitlines():
            key, _, rest = line.partition(":")
            out[key] = int(rest.split()[0]) / 1024 / 1024  # kB -> GB
    except (OSError, ValueError, IndexError):
        return {}
    return out


def _loaded_ollama_models(host: str) -> list[tuple[str, float]]:
    try:
        resp = requests.get(f"{host.rstrip('/')}/api/ps", timeout=2)
        resp.raise_for_status()
        return [(m["name"], m.get("size", 0) / 1e9) for m in resp.json().get("models", [])]
    except (requests.RequestException, ValueError, KeyError):
        return []


def memory_warnings(ollama_host: str = "http://localhost:11434") -> list[str]:
    """Human-readable warnings; empty when memory looks fine (or can't be read)."""
    info = _meminfo_gb()
    warnings: list[str] = []
    if info:
        available = info.get("MemAvailable", 0.0)
        swap_used = info.get("SwapTotal", 0.0) - info.get("SwapFree", 0.0)
        if available < MIN_AVAILABLE_GB:
            warnings.append(
                f"Only {available:.1f} GB of memory is available; local LLM calls will crawl "
                "if the system starts swapping. Close heavy apps (browser tabs, IDEs) first."
            )
        if swap_used > MAX_SWAP_USED_GB:
            warnings.append(f"{swap_used:.1f} GB of swap is already in use.")
    models = _loaded_ollama_models(ollama_host)
    if len(models) > 1:
        names = ", ".join(f"{name} ({size:.1f} GB)" for name, size in models)
        warnings.append(
            f"Ollama has {len(models)} models loaded at once ({names}); unload the ones you are "
            "not using (set keep_alive to 0 via the API, or restart ollama)."
        )
    return warnings


def print_memory_warnings(ollama_host: str = "http://localhost:11434") -> None:
    for warning in memory_warnings(ollama_host):
        print(f"  [warn] {warning}", flush=True)
