"""Sync shared catalog listings into per-user job queues."""

from __future__ import annotations

from datetime import datetime

from src.catalog_db import last_crawl_started_at, sync_catalog_to_user
from src.posting_age import user_seen_after
from src.tenant import resolve_user_id

SINCE_LAST_CRAWL = "last-crawl"
SINCE_ALL = "all"


def resolve_since(since: str) -> str | None:
    """Turn a ``--since`` value into a ``last_seen`` cutoff (``None`` = no cutoff).

    ``last-crawl`` keeps only postings the latest crawl still saw, ``all`` disables
    the filter, anything else must be an ISO date or timestamp.
    """
    if since == SINCE_ALL:
        return None
    if since == SINCE_LAST_CRAWL:
        return last_crawl_started_at()
    try:
        datetime.fromisoformat(since)
    except ValueError:
        raise ValueError(f"--since must be '{SINCE_LAST_CRAWL}', '{SINCE_ALL}' or an ISO date, got {since!r}")
    return since


def sync_user_jobs(user_id: int | None = None, limit: int = 500, since: str = SINCE_LAST_CRAWL) -> int:
    """Copy catalog listings into the user's queue, skipping ones already
    past the user's posting-age limit (they would only be rejected) and, by
    default, ones the latest crawl no longer saw (likely closed)."""
    uid = resolve_user_id(user_id)
    return sync_catalog_to_user(
        user_id=uid, limit=limit, seen_after=user_seen_after(uid), last_seen_since=resolve_since(since)
    )
