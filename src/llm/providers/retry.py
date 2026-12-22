"""Shared POST-with-retry for hosted LLM providers."""

from __future__ import annotations

import time
from typing import Any

import requests

from src.llm.errors import LLMQuotaError

MAX_ATTEMPTS = 6
# Longest single wait we accept. A larger Retry-After means a daily quota is
# exhausted; fail fast so the caller can record the error instead of hanging.
MAX_BACKOFF_SECONDS = 90.0


def _retry_after_seconds(resp: requests.Response, *, default: float) -> float:
    try:
        return float(resp.headers["retry-after"]) + 1.0
    except (KeyError, ValueError):
        return default


def _raise_for_status(resp: requests.Response) -> None:
    """``raise_for_status``, but a 429 is reported as the quota condition it is."""
    if resp.status_code == 429:
        raise LLMQuotaError(f"429 Too Many Requests: {resp.text[:200]}", response=resp)
    resp.raise_for_status()


def post_with_retry(
    url: str,
    *,
    headers: dict[str, str],
    json: dict[str, Any],
    timeout: float = 120,
) -> requests.Response:
    """POST, retrying rate limits (429), 5xx and transient network errors."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            resp = requests.post(url, headers=headers, json=json, timeout=timeout)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == MAX_ATTEMPTS:
                raise
            time.sleep(min(2.0**attempt, MAX_BACKOFF_SECONDS))
            continue
        if resp.status_code != 429 and resp.status_code < 500:
            resp.raise_for_status()
            return resp
        if attempt == MAX_ATTEMPTS:
            _raise_for_status(resp)
        wait = _retry_after_seconds(resp, default=min(2.0**attempt, MAX_BACKOFF_SECONDS))
        if wait > MAX_BACKOFF_SECONDS:
            _raise_for_status(resp)
        time.sleep(wait)
    raise AssertionError("unreachable")
