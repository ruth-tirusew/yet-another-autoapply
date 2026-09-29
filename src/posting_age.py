"""Reject postings that have been open too long, before any LLM sees them.

A posting's age runs from the earliest date known for it: the company's own
posting date (``date_posted``), the company-reported date of another listing
of the same title at the same company, or the first time the job was seen
anywhere (``first_seen``, which includes a re-listing board's listing date).
A job first seen ten days ago has been open at least ten days whatever date the
site shows, so ``first_seen`` is a safe lower bound. A job with no date at all
is left alone.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from src.catalog_db import earliest_posting_dates
from src.config import get_config
from src.crawler.posted_date import parse_posted_date
from src.db import get_jobs_by_statuses, log_application_event, update_job
from src.tenant import resolve_user_id

DEFAULT_MAX_AGE_DAYS = 7

# Statuses whose next step is an LLM call: 'new' goes to matching and
# 'queued' to CV/cover-letter generation.
_GATED_STATUSES = ("new", "queued")


def posting_opened_at(job: dict, sibling_posted: str | None = None) -> datetime | None:
    """Earliest of the posting's own date, its first sighting, and the
    company-reported date of another listing of the same job."""
    candidates = (job.get("date_posted"), job.get("first_seen"), sibling_posted)
    dates = [d for d in map(parse_posted_date, candidates) if d]
    return min(dates) if dates else None


def _sibling_key(job: dict) -> tuple[str, str]:
    return ((job.get("title") or "").strip().lower(), (job.get("company") or "").strip().lower())


def posting_age_days(
    job: dict, now: datetime | None = None, sibling_posted: str | None = None
) -> float | None:
    opened = posting_opened_at(job, sibling_posted)
    if opened is None:
        return None
    now = now or datetime.now(timezone.utc)
    return (now - opened).total_seconds() / 86400


def max_posting_age_days() -> int:
    """Configured limit; 0 or less disables the filter."""
    return int(get_config().get("pipeline", {}).get("max_posting_age_days", DEFAULT_MAX_AGE_DAYS))


def reject_stale_postings(
    user_id: int | None = None,
    *,
    max_age_days: int | None = None,
    limit: int = 5000,
    now: datetime | None = None,
) -> dict[str, int]:
    uid = resolve_user_id(user_id)
    max_age = max_posting_age_days() if max_age_days is None else max_age_days
    stats = {"checked": 0, "rejected": 0, "undated": 0}
    if max_age <= 0:
        return stats

    now = now or datetime.now(timezone.utc)
    siblings = earliest_posting_dates()
    for job in get_jobs_by_statuses(list(_GATED_STATUSES), limit=limit, user_id=uid):
        stats["checked"] += 1
        sibling_posted = siblings.get(_sibling_key(job))
        age = posting_age_days(job, now, sibling_posted)
        if age is None:
            stats["undated"] += 1
            continue
        if age <= max_age:
            continue

        stats["rejected"] += 1
        opened = posting_opened_at(job, sibling_posted)
        reason = f"open {int(age)} days (since {opened.date().isoformat()}), limit {max_age}"
        update_job(
            job["id"],
            user_id=uid,
            match_summary=f"REJECT — {reason}",
            match_details=json.dumps({"recommendation": "reject", "reason": reason}),
            status="rejected",
            classified_by="posting_age",
        )
        log_application_event(
            job["id"],
            "status_change",
            {"from": job.get("status"), "to": "rejected", "reason": reason},
            user_id=uid,
        )
    return stats
