"""Adapter for Feashliaa/job-board-aggregator chunked job data.

The aggregator's generated chunks now live in a separate data repo
(Feashliaa/job-board-data), served over GitHub Pages, not in the
job-board-aggregator repo itself.
"""

from __future__ import annotations

import gzip
import json
import time
from datetime import datetime, timezone
from typing import Any

from src.catalog_db import get_catalog_url_hashes, lower_catalog_first_seen, touch_catalog_last_seen
from src.crawler.adapters.base import BaseAdapter
from src.crawler.filters import is_relevant, normalize_job
from src.crawler.http import get
from src.crawler.posted_date import normalize_posted_date
from src.db import url_hash
from src.posting_age import catalog_seen_after

DEFAULT_BASE_URL = "https://raw.githubusercontent.com/Riley-Dorrington/job-board-data/main/data/chunks"


def _format_company(slug: str) -> str:
    return slug.replace("-", " ").replace("_", " ").title()


def _chunk_window(chunks: list[str], max_chunks: int, rotate: bool) -> list[str]:
    if not chunks or max_chunks <= 0:
        return []
    if len(chunks) <= max_chunks:
        return chunks
    if not rotate:
        return chunks[:max_chunks]
    day = datetime.now(timezone.utc).timetuple().tm_yday
    start = day % len(chunks)
    selected: list[str] = []
    for i in range(max_chunks):
        selected.append(chunks[(start + i) % len(chunks)])
    return selected


class JobBoardAggregatorAdapter(BaseAdapter):
    def fetch(self) -> list[dict]:
        jobs: list[dict] = []
        seen: set[str] = set()
        label = self.config.get("source_label", self.name)
        base_url = (self.config.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
        remote_only = self.config.get("remote_only", True)
        exclude_recruiters = self.config.get("exclude_recruiters", True)
        max_chunks = int(self.config.get("max_chunks", 6))
        max_jobs = int(self.config.get("max_jobs", 500))
        chunk_rotation = self.config.get("chunk_rotation", True)
        skip_existing = self.config.get("skip_existing", True)
        # Catalog-wide, not scoped to one user's synced queue: this is a
        # "has the crawl already ingested this URL" check, independent of
        # whether any particular user has it in their per-user job list yet.
        existing_hashes = get_catalog_url_hashes() if skip_existing else set()
        skipped_existing = 0
        skipped_stale = 0
        stale_before = catalog_seen_after()
        # skip_existing keeps an already-known URL out of `jobs`, so it
        # never reaches upsert_job and its last_seen would otherwise freeze
        # at whenever it was first crawled — see touch_catalog_last_seen.
        still_listed_hashes: set[str] = set()
        first_seen_by_hash: dict[str, str] = {}

        try:
            manifest = get(f"{base_url}/jobs_manifest.json", timeout=30).json()
        except Exception as e:
            print(f"  [{label}] manifest fetch failed: {e}")
            return jobs

        chunks = manifest.get("chunks") or []
        if not isinstance(chunks, list):
            print(f"  [{label}] invalid manifest")
            return jobs

        selected = _chunk_window(chunks, max_chunks, chunk_rotation)
        for chunk_name in selected:
            if len(jobs) >= max_jobs:
                break
            try:
                r = get(f"{base_url}/{chunk_name}", timeout=90)
                payload = json.loads(gzip.decompress(r.content))
            except Exception as e:
                print(f"  [{label}] {chunk_name}: {e}")
                continue

            if not isinstance(payload, list):
                continue

            for item in payload:
                if len(jobs) >= max_jobs:
                    break
                if not isinstance(item, dict):
                    continue
                job = self._map_item(
                    item,
                    label,
                    remote_only=remote_only,
                    exclude_recruiters=exclude_recruiters,
                )
                if not job:
                    continue
                # Older than the posting-age limit: it would only be rejected
                # after sync, and meanwhile it eats the max_jobs budget.
                if stale_before and (job.get("first_seen") or "") and job["first_seen"] < stale_before:
                    skipped_stale += 1
                    continue
                url = job["url"]
                uh = url_hash(url)
                if skip_existing and uh in existing_hashes:
                    skipped_existing += 1
                    still_listed_hashes.add(uh)
                    if job.get("first_seen"):
                        first_seen_by_hash[uh] = job["first_seen"]
                    continue
                if url in seen:
                    continue
                seen.add(url)
                jobs.append(job)
                if skip_existing:
                    existing_hashes.add(uh)

            time.sleep(0.5)

        if still_listed_hashes:
            touch_catalog_last_seen(list(still_listed_hashes))
        if first_seen_by_hash:
            lower_catalog_first_seen(first_seen_by_hash)

        suffix = f", {skipped_existing} already in DB" if skipped_existing else ""
        if skipped_stale:
            suffix += f", {skipped_stale} older than the posting-age limit"
        print(f"  {label}: {len(jobs)} new (from {len(selected)}/{len(chunks)} chunks{suffix})")
        return jobs

    def _map_item(
        self,
        item: dict[str, Any],
        label: str,
        *,
        remote_only: bool,
        exclude_recruiters: bool,
    ) -> dict | None:
        if remote_only and not item.get("remote"):
            return None
        if exclude_recruiters and item.get("is_recruiter"):
            return None

        title = str(item.get("title") or "").strip()
        if not title or not is_relevant(title):
            return None

        location = str(item.get("location") or "").strip()
        if item.get("remote") and not location:
            location = "Remote"

        company = _format_company(str(item.get("company") or ""))
        ats = str(item.get("ats") or "")
        skill = str(item.get("skill_level") or "")
        tags = ", ".join(part for part in (ats, skill) if part)

        salary = item.get("salary")
        salary_str = str(salary) if salary not in (None, "") else ""

        url = str(item.get("url") or "").strip()
        source_id = url.rsplit("/", 1)[-1] if url else ""

        job = normalize_job(
            source=label,
            title=title,
            company=company,
            url=url,
            location=location or "Remote",
            salary=salary_str,
            tags=tags,
            # The aggregator only records when it scraped the job, never when
            # the site posted it; enrichment fills the real date from the page.
            date_posted="",
            description="",
            source_id=source_id,
        )
        if job:
            # Not a posting date: when the aggregator first listed the job.
            # Used only as a lower bound on how long it has been open.
            job["first_seen"] = normalize_posted_date(item.get("first_seen"))
        return job
