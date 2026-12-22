"""Crawl company boards within a wall-clock budget.

A serverless function cannot run the whole directory in one go, so each
invocation takes the pinned boards plus as many of the least recently checked
directory boards as fit, saves after every chunk, and stops with margin to
spare. Progress lives in ``boards.last_checked``, so the next invocation
carries on where this one stopped.
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

import psycopg

from jobcrawl import boards as boards_mod
from jobcrawl.adapters.ashby import AshbyAdapter
from jobcrawl.adapters.greenhouse import GreenhouseAdapter
from jobcrawl.adapters.lever import LeverAdapter
from jobcrawl.adapters.smartrecruiters import SmartRecruitersAdapter
from jobcrawl.adapters.workable import WorkableAdapter
from jobcrawl.catalog import expire_missing, mark_stale, upsert_job
from jobcrawl.config import candidate_country, crawl_budget_seconds, stale_days

ADAPTERS = {
    "greenhouse": GreenhouseAdapter,
    "lever": LeverAdapter,
    "ashby": AshbyAdapter,
    "workable": WorkableAdapter,
    "smartrecruiters": SmartRecruitersAdapter,
}

CHUNK = 48           # boards fetched and saved together
SAFETY_MARGIN = 25   # seconds a chunk is allowed to need before the budget ends


@dataclass
class BoardResult:
    vendor: str
    slug: str
    ok: bool
    jobs: list[dict] = field(default_factory=list)
    urls: set[str] = field(default_factory=set)


def fetch_board(board: dict) -> BoardResult:
    vendor, slug = board["vendor"], board["slug"]
    display = board.get("company") or slug.replace("-", " ").title()
    try:
        adapter = ADAPTERS[vendor]({"id": f"{vendor}-{slug}", "name": display, "company_slug": slug, "display_name": display})
        adapter.company_status, adapter.company_urls = {}, {}
        jobs = adapter._fetch_company(slug, display, quiet=True)
        return BoardResult(vendor, slug, adapter.company_status.get(slug, False), jobs, adapter.company_urls.get(slug, set()))
    except Exception:
        return BoardResult(vendor, slug, False)


def persist(conn: psycopg.Connection, result: BoardResult, country: str, totals: dict) -> None:
    with conn.transaction():
        new = sum(upsert_job(conn, job, ats_type=result.vendor, country=country) for job in result.jobs)
        if result.ok:
            totals["closed"] += expire_missing(conn, result.vendor, result.slug, result.urls)
        boards_mod.record(conn, result.vendor, result.slug, ok=result.ok, jobs=len(result.jobs))
    totals["boards"] += 1
    totals["failed"] += not result.ok
    totals["jobs_seen"] += len(result.jobs)
    totals["jobs_new"] += new


def effective_country(conn: psycopg.Connection) -> str:
    row = conn.execute("select country from profile where id = 1").fetchone()
    return (row["country"] if row and row["country"] else candidate_country()).upper()


def run_crawl(
    conn: psycopg.Connection,
    *,
    budget_seconds: int | None = None,
    workers: int = 12,
    chunk_size: int = CHUNK,
    fetch: Callable[[dict], BoardResult] = fetch_board,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    budget = crawl_budget_seconds() if budget_seconds is None else budget_seconds
    started = clock()
    deadline = started + budget
    country = effective_country(conn)
    totals = {"boards": 0, "failed": 0, "jobs_seen": 0, "jobs_new": 0, "closed": 0, "stale": 0, "stopped_early": False}
    run = conn.execute("insert into crawl_runs default values returning id, started_at").fetchone()
    run_id, run_started = run["id"], run["started_at"]

    def run_chunk(pool: ThreadPoolExecutor, chunk: list[dict]) -> None:
        for result in pool.map(fetch, chunk):
            persist(conn, result, country, totals)

    error = None
    try:
        with ThreadPoolExecutor(workers) as pool:
            pinned = boards_mod.pinned(conn)
            for i in range(0, len(pinned), chunk_size):
                run_chunk(pool, pinned[i : i + chunk_size])
            while deadline - clock() > SAFETY_MARGIN:
                batch = boards_mod.next_batch(conn, chunk_size, checked_before=run_started)
                if not batch:
                    break
                run_chunk(pool, batch)
            else:
                totals["stopped_early"] = True
        totals["stale"] = mark_stale(conn, stale_days())
    except Exception as e:  # keep what was saved, and record why the run ended
        error = f"{type(e).__name__}: {e}"
        raise
    finally:
        totals["seconds"] = round(clock() - started, 1)
        conn.execute(
            "update crawl_runs set finished_at = now(), stats = %s::jsonb, error = %s where id = %s",
            (json.dumps(totals), error, run_id),
        )
    return totals
