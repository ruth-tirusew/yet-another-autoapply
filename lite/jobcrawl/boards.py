"""The board directory: which company boards exist and which to check next."""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

import psycopg

SUPPORTED_VENDORS = ("greenhouse", "lever", "ashby")
MAX_FAILS = 3  # a board that keeps failing rests for DEAD_RETRY_DAYS before it is retried


def seed(conn: psycopg.Connection, csv_path: Path) -> int:
    """Load ``ats_vendor, company_name, board_slug`` rows; existing boards keep their crawl state."""
    with csv_path.open(newline="", encoding="utf-8") as f:
        rows = [
            (r["ats_vendor"], r["board_slug"], r["company_name"])
            for r in csv.DictReader(f)
            if r.get("ats_vendor") in SUPPORTED_VENDORS and r.get("board_slug")
        ]
    with conn.transaction():
        with conn.cursor() as cur:
            cur.executemany(
                """insert into boards (vendor, slug, company) values (%s, %s, %s)
                   on conflict (vendor, slug) do update set company = excluded.company""",
                rows,
            )
    return len(rows)


def pin(conn: psycopg.Connection, vendor: str, slug: str, company: str = "") -> None:
    """Pinned boards are crawled on every run, ahead of the rotating directory."""
    conn.execute(
        """insert into boards (vendor, slug, company, pinned) values (%s, %s, %s, true)
           on conflict (vendor, slug) do update set pinned = true,
               company = case when excluded.company <> '' then excluded.company else boards.company end""",
        (vendor, slug, company or slug.replace("-", " ").title()),
    )


def pinned(conn: psycopg.Connection) -> list[dict]:
    return conn.execute("select vendor, slug, company from boards where pinned order by vendor, slug").fetchall()


def next_batch(
    conn: psycopg.Connection, size: int, *, checked_before: datetime, dead_retry_days: int = 30
) -> list[dict]:
    """Never-checked boards first, then the least recently checked; failing boards sit out.

    ``checked_before`` is when the current run started: a board this run already
    fetched is not handed out again, so a run ends once the directory is covered.
    """
    return conn.execute(
        """select vendor, slug, company from boards
           where not pinned
             and (last_checked is null or last_checked < %s)
             and (fails < %s or last_checked < now() - make_interval(days => %s))
           order by last_checked nulls first, vendor, slug
           limit %s""",
        (checked_before, MAX_FAILS, dead_retry_days, size),
    ).fetchall()


def record(conn: psycopg.Connection, vendor: str, slug: str, *, ok: bool, jobs: int) -> None:
    conn.execute(
        """update boards set last_checked = now(), last_jobs = %s,
               fails = case when %s then 0 else fails + 1 end
           where vendor = %s and slug = %s""",
        (jobs, ok, vendor, slug),
    )
