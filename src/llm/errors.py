"""Errors shared by the LLM providers."""

from __future__ import annotations

import requests


class LLMQuotaError(requests.HTTPError):
    """A hosted provider refused a call because a rate or daily quota is used up.

    A HTTPError subclass so existing handlers still see it, but distinct so
    callers can tell "the provider has no capacity" from "this job is bad":
    the first must not be counted against the job or answered with a
    degraded result.
    """
