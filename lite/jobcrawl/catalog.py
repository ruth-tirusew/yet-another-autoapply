"""The job catalog in Postgres: upsert, expiry, and per-candidate eligibility."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import Any, Iterable

import psycopg

from jobcrawl.config import candidate_country
from jobcrawl.filters import is_job_eligible, normalize_url
from jobcrawl.posted_date import parse_posted_date

EMBED_TEXT_CHARS = 3000
MIN_DESCRIPTION_CHARS = 200  # shorter than this and there is nothing worth embedding


def url_hash(url: str) -> str:
    return hashlib.sha256(normalize_url(url).encode()).hexdigest()


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def fingerprint(title: str, company: str, location: str) -> str:
    """Same title, company and location from different sources: one job."""
    t, c = _norm(title), _norm(company)
    if not t or not c:
        return ""
    return hashlib.sha256(f"{t}|{c}|{_norm(location)}".encode()).hexdigest()[:32]


def embed_text(job: dict[str, Any]) -> str:
    parts = [job.get("title", ""), job.get("company", ""), job.get("location", ""), job.get("tags", "")]
    head = " | ".join(p for p in parts if p)
    return f"{head}\n{(job.get('description') or '')[:EMBED_TEXT_CHARS]}".strip()


def embed_hash(job: dict[str, Any]) -> str:
    return hashlib.sha256(embed_text(job).encode()).hexdigest()[:32]


def resume_for(country: str) -> dict:
    """The one field the eligibility rules read from a resume."""
    return {"basics": {"location": {"countryCode": country}}}


def check_eligibility(job: dict[str, Any], country: str | None = None) -> tuple[bool, str]:
    # The rules read ``description_full``; crawled and stored jobs call it ``description``.
    judged = {**job, "description_full": job.get("description_full") or job.get("description") or ""}
    return is_job_eligible(judged, resume_for(country or candidate_country()))


_UPSERT = """
insert into jobs (url_hash, url, source, source_id, ats_type, company_slug, title, company, location,
                  salary, tags, description, fingerprint, posted_at, first_seen, last_seen, status,
                  eligible, eligibility_reason, embed_hash)
values (%(url_hash)s, %(url)s, %(source)s, %(source_id)s, %(ats_type)s, %(company_slug)s, %(title)s,
        %(company)s, %(location)s, %(salary)s, %(tags)s, %(description)s, %(fingerprint)s, %(posted_at)s,
        coalesce(%(first_seen)s, now()), now(), 'active', %(eligible)s, %(reason)s, %(embed_hash)s)
on conflict (url_hash) do update set
    source       = excluded.source,
    ats_type     = case when excluded.ats_type <> '' then excluded.ats_type else jobs.ats_type end,
    company_slug = case when excluded.company_slug <> '' then excluded.company_slug else jobs.company_slug end,
    title        = excluded.title,
    company      = excluded.company,
    location     = excluded.location,
    salary       = excluded.salary,
    tags         = excluded.tags,
    description  = case when excluded.description <> '' then excluded.description else jobs.description end,
    fingerprint  = excluded.fingerprint,
    -- a company's own posting date wins; least() ignores NULL
    posted_at    = least(jobs.posted_at, excluded.posted_at),
    first_seen   = least(jobs.first_seen, excluded.first_seen),
    last_seen    = now(),
    status       = 'active',
    eligible     = excluded.eligible,
    eligibility_reason = excluded.eligibility_reason,
    -- re-embed only when the text that feeds the embedding changed
    embedding    = case when excluded.description <> '' and jobs.embed_hash is distinct from excluded.embed_hash
                        then null else jobs.embedding end,
    embed_hash   = case when excluded.description <> '' then excluded.embed_hash else jobs.embed_hash end
returning (xmax = 0) as inserted
"""


def _timestamp(value: Any) -> datetime | None:
    return parse_posted_date(value) if value else None


def upsert_job(conn: psycopg.Connection, job: dict[str, Any], *, ats_type: str = "", country: str | None = None) -> bool:
    """Insert or refresh one job; True when it is new."""
    eligible, reason = check_eligibility(job, country)
    row = conn.execute(
        _UPSERT,
        {
            "url_hash": url_hash(job["url"]),
            "url": job["url"],
            "source": job.get("source", ""),
            "source_id": job.get("source_id", ""),
            "ats_type": ats_type or job.get("ats_type", ""),
            "company_slug": job.get("company_slug", ""),
            "title": job["title"],
            "company": job.get("company", ""),
            "location": job.get("location", ""),
            "salary": job.get("salary", ""),
            "tags": job.get("tags", ""),
            "description": job.get("description", ""),
            "fingerprint": fingerprint(job["title"], job.get("company", ""), job.get("location", "")),
            "posted_at": _timestamp(job.get("date_posted")),
            "first_seen": _timestamp(job.get("first_seen")),
            "eligible": eligible,
            "reason": reason,
            "embed_hash": embed_hash(job) if job.get("description") else "",
        },
    ).fetchone()
    return bool(row["inserted"])


def expire_missing(conn: psycopg.Connection, ats_type: str, company_slug: str, current_urls: Iterable[str]) -> int:
    """Close a board's active jobs that its own listing no longer shows.

    Only call this after the board was fetched successfully: a failed request
    looks the same as "no open roles".
    """
    hashes = [url_hash(u) for u in current_urls]
    cur = conn.execute(
        """update jobs set status = 'closed'
           where ats_type = %s and company_slug = %s and status = 'active'
             and not (url_hash = any(%s))""",
        (ats_type, company_slug, hashes),
    )
    return cur.rowcount


def mark_stale(conn: psycopg.Connection, days: int) -> int:
    """Jobs no crawl has seen for ``days`` days are no longer worth ranking."""
    cur = conn.execute(
        "update jobs set status = 'stale' where status = 'active' and last_seen < now() - make_interval(days => %s)",
        (days,),
    )
    return cur.rowcount


def recompute_eligibility(conn: psycopg.Connection, country: str, *, batch: int = 500) -> dict[str, int]:
    """Re-judge every active job for ``country`` (after a profile change or a rule fix)."""
    changed = total = 0
    last_id = 0
    while True:
        rows = conn.execute(
            """select id, title, location, description, eligible from jobs
               where status = 'active' and id > %s order by id limit %s""",
            (last_id, batch),
        ).fetchall()
        if not rows:
            break
        updates = []
        for r in rows:
            ok, reason = check_eligibility(r, country)
            total += 1
            if ok != r["eligible"]:
                changed += 1
            updates.append((ok, reason, r["id"]))
        with conn.transaction():
            with conn.cursor() as cur:
                cur.executemany("update jobs set eligible = %s, eligibility_reason = %s where id = %s", updates)
        last_id = rows[-1]["id"]
    return {"checked": total, "changed": changed}


def stats(conn: psycopg.Connection) -> dict[str, Any]:
    row = conn.execute(
        """select count(*) filter (where status = 'active')                                         as active,
                  count(*) filter (where status = 'active' and eligible)                           as eligible,
                  count(*) filter (where status = 'active' and eligible and embedding is not null) as embedded,
                  count(*) filter (where status = 'active' and eligible and embedding is null
                                   and length(description) >= %s)                                  as awaiting_embedding,
                  count(*) filter (where status = 'closed')                                        as closed,
                  count(*) filter (where status = 'stale')                                         as stale,
                  max(last_seen)                                                                   as last_crawl
           from jobs""",
        (MIN_DESCRIPTION_CHARS,),
    ).fetchone()
    boards = conn.execute(
        """select count(*) as total, count(*) filter (where last_checked is not null) as checked,
                  count(*) filter (where fails >= 3) as failing from boards"""
    ).fetchone()
    return {**row, "boards": boards}
