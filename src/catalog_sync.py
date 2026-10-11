"""Sync shared catalog listings into per-user job queues."""

from __future__ import annotations

from src.catalog_db import sync_catalog_to_user
from src.posting_age import user_seen_after
from src.tenant import resolve_user_id


def sync_user_jobs(user_id: int | None = None, limit: int = 500) -> int:
    """Copy catalog listings into the user's queue, skipping ones already
    past the user's posting-age limit (they would only be rejected)."""
    uid = resolve_user_id(user_id)
    return sync_catalog_to_user(user_id=uid, limit=limit, seen_after=user_seen_after(uid))
