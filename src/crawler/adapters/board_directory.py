"""Crawl a public directory of ATS company boards in rotating batches.

Target companies are crawled every run by TargetCompaniesAdapter; this adapter
reaches the companies nobody picked. Each run takes the boards checked longest
ago, so the whole directory is covered over several runs without one run
having to fetch ~10k boards.

Directory: LastRound AI "ATS Company Directory" (CC-BY-4.0), a CSV of
``ats_vendor, company_name, board_slug, last_crawled`` for Greenhouse, Lever
and Ashby. Slugs go stale, so a board that fails is retried a few times and
then rested for ``dead_retry_days``.
"""

from __future__ import annotations

import csv
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.crawler.adapters.ashby import AshbyAdapter
from src.crawler.adapters.base import BaseAdapter
from src.crawler.adapters.greenhouse import GreenhouseAdapter
from src.crawler.adapters.lever import LeverAdapter
from src.crawler.http import get
from src.db import connect
from src.settings import DATA_DIR

DIRECTORY_URL = (
    "https://datahub.io/lastroundai-hiring-data/lastroundai-hiring-data/_r/-/"
    "ats-directory/lastroundai-ats-company-directory-2026-08.csv"
)
DIRECTORY_PATH = DATA_DIR / "ats_directory.csv"
STATE_PATH = DATA_DIR / "ats_directory_state.json"

_ADAPTERS = {"greenhouse": GreenhouseAdapter, "lever": LeverAdapter, "ashby": AshbyAdapter}
_MAX_FAILS = 3


def download_directory(path: Path = DIRECTORY_PATH, url: str = DIRECTORY_URL) -> Path:
    r = get(url, timeout=60)
    r.raise_for_status()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(r.content)
    return path


def load_directory(path: Path = DIRECTORY_PATH) -> list[tuple[str, str, str]]:
    """``(vendor, slug, company_name)`` rows for the vendors we have adapters for."""
    if not path.exists():
        download_directory(path)
    with path.open(newline="", encoding="utf-8") as f:
        return [
            (r["ats_vendor"], r["board_slug"], r["company_name"])
            for r in csv.DictReader(f)
            if r.get("ats_vendor") in _ADAPTERS and r.get("board_slug")
        ]


def _target_keys() -> set[tuple[str, str]]:
    with connect() as conn:
        rows = conn.execute("SELECT ats_type, company_slug FROM target_companies").fetchall()
    return {(r["ats_type"], r["company_slug"]) for r in rows}


def _load_state(path: Path) -> dict[str, dict]:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _pick_batch(
    entries: list[tuple[str, str, str]],
    state: dict[str, dict],
    size: int,
    dead_retry_days: int,
    now: datetime,
) -> list[tuple[str, str, str]]:
    """Never-checked boards first, then the least recently checked; boards that
    keep failing sit out until ``dead_retry_days`` have passed."""
    rest_until = (now - timedelta(days=dead_retry_days)).isoformat()

    def key(e: tuple[str, str, str]) -> str:
        return f"{e[0]}/{e[1]}"

    live = []
    for e in entries:
        s = state.get(key(e), {})
        if s.get("fails", 0) >= _MAX_FAILS and s.get("checked", "") > rest_until:
            continue
        live.append(e)
    live.sort(key=lambda e: state.get(key(e), {}).get("checked", ""))
    return live[:size]


class BoardDirectoryAdapter(BaseAdapter):
    def fetch(self) -> list[dict]:
        batch_size = int(self.config.get("batch_size", 800))
        workers = int(self.config.get("workers", 12))
        dead_retry_days = int(self.config.get("dead_retry_days", 30))
        persist_state = bool(self.config.get("persist", True))
        label = self.config.get("source_label", self.name)

        targets = _target_keys()
        entries = [e for e in load_directory() if (e[0], e[1]) not in targets]
        state = _load_state(STATE_PATH)
        now = datetime.now(timezone.utc)
        batch = _pick_batch(entries, state, batch_size, dead_retry_days, now)

        def crawl(entry: tuple[str, str, str]) -> tuple[tuple[str, str, str], bool, list[dict]]:
            vendor, slug, name = entry
            adapter = _ADAPTERS[vendor]({
                "id": f"directory-{vendor}-{slug}",
                "name": name,
                "adapter": vendor,
                "company_slug": slug,
                "display_name": name,
            })
            jobs = adapter.fetch()
            ok = bool(getattr(adapter, "company_status", {}).get(slug, True))
            for job in jobs:
                job["source"] = f"Directory: {name}"
            return entry, ok, jobs

        jobs: list[dict] = []
        failed = 0
        with ThreadPoolExecutor(workers) as pool:
            for entry, ok, found in pool.map(crawl, batch):
                s = state.setdefault(f"{entry[0]}/{entry[1]}", {})
                s["checked"] = now.isoformat()
                s["fails"] = 0 if ok else s.get("fails", 0) + 1
                failed += not ok
                jobs.extend(found)

        if persist_state:
            STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            STATE_PATH.write_text(json.dumps(state))
        print(
            f"  {label}: {len(jobs)} jobs from {len(batch) - failed}/{len(batch)} boards "
            f"({len(entries)} in directory, {len(targets)} targets skipped)"
        )
        return jobs
