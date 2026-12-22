"""Rank eligible, fresh jobs by similarity to the CV, using pgvector.

Each job is scored against the CV passages it resembles most (the mean of its
``topk`` best cosine similarities), so a job can match on one strong part of
the CV without the rest diluting it. At this scale (thousands of jobs, a
dozen passages) an exact scan beats an approximate index, so the HNSW index on
``jobs.embedding`` is there for the day the catalog or the CV grows.
"""

from __future__ import annotations

import psycopg

from jobcrawl.config import max_posting_age_days

_RANK = """
with scored as (
    select j.id, j.fingerprint, j.title, j.company, j.location, j.url, j.salary,
           j.posted_at, j.first_seen, s.sim
    from jobs j
    cross join lateral (
        select avg(t.sim) as sim from (
            select 1 - (j.embedding <=> c.embedding) as sim
            from profile_chunks c
            order by j.embedding <=> c.embedding
            limit %(topk)s
        ) t
    ) s
    where j.status = 'active' and j.eligible and j.embedding is not null
      and coalesce(j.posted_at, j.first_seen) >= now() - make_interval(days => %(age)s)
),
deduped as (
    select distinct on (coalesce(nullif(fingerprint, ''), id::text)) *
    from scored
    order by coalesce(nullif(fingerprint, ''), id::text), sim desc
)
select id, title, company, location, url, salary, posted_at, first_seen, round(sim::numeric, 4) as similarity
from deduped
where sim >= %(min_sim)s
order by sim desc
limit %(limit)s
"""


def rank_jobs(
    conn: psycopg.Connection,
    *,
    limit: int = 50,
    min_similarity: float = 0.0,
    topk: int = 3,
    max_age_days: int | None = None,
) -> list[dict]:
    return conn.execute(
        _RANK,
        {
            "topk": topk,
            "age": max_age_days if max_age_days is not None else max_posting_age_days(),
            "min_sim": min_similarity,
            "limit": limit,
        },
    ).fetchall()
