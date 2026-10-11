"""Fetch full job descriptions for catalog listings (platform-level)."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from datetime import datetime, timezone

from bs4 import BeautifulSoup

from src.config import get_config
from src.crawler.ats_detect import is_company_job_site
from src.crawler.http import get
from src.crawler.posted_date import extract_json_ld_date_posted, normalize_posted_date
from src.catalog_db import expire_catalog_jobs, get_catalog_jobs_needing_enrichment, update_catalog_job
from src.posting_age import catalog_seen_after


def _extract_text(html: str, url: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup.select("script, style, nav, header, footer, aside"):
        tag.decompose()

    selectors = []
    url_lower = url.lower()
    if "greenhouse.io" in url_lower:
        selectors = ["#content", ".content", "[data-qa='job-description']"]
    elif "lever.co" in url_lower:
        selectors = [".content", ".posting-page", ".section-wrapper"]
    elif "ashbyhq.com" in url_lower:
        selectors = ["[class*='jobDescription']", ".ashby-job-posting-description", "main"]
    elif "workable.com" in url_lower:
        selectors = ["[data-ui='job-description']", ".job-description", "main"]
    elif "smartrecruiters.com" in url_lower:
        selectors = [".job-description", "[itemprop='description']", "main"]
    elif "remotive.com" in url_lower:
        selectors = [".job-description", "article"]
    else:
        selectors = ["article", "main", ".job-description", ".description", "#job-description", ".content"]

    for sel in selectors:
        el = soup.select_one(sel)
        if el:
            text = el.get_text(separator="\n", strip=True)
            if len(text) > 200:
                return text[:15000]

    body = soup.find("body")
    if body:
        text = body.get_text(separator="\n", strip=True)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text[:15000]
    return ""


_GREENHOUSE_JOB_URL = re.compile(r"(?:job-)?boards\.greenhouse\.io/([^/?#]+)/jobs/(\d+)")


def _greenhouse_first_published(url: str) -> str:
    """Posting date from Greenhouse's job API.

    Greenhouse's job-boards pages don't embed a JSON-LD JobPosting, but the
    public board API reports ``first_published`` for every job.
    """
    m = _GREENHOUSE_JOB_URL.search(url)
    if not m:
        return ""
    board, job_id = m.groups()
    r = get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}")
    if r.status_code != 200:
        return ""
    return normalize_posted_date(r.json().get("first_published"))


def _company_posting_date(url: str, html: str) -> dict:
    """The company's own posting date for ``url``, as catalog fields.

    A re-listing board's page (Arbeitnow, RemoteOK, ...) publishes its own
    listing date in the same JSON-LD field, so the page's date only counts
    when the page is the company's own job page.
    """
    if not is_company_job_site(url):
        return {}
    posted = extract_json_ld_date_posted(html)
    if posted:
        return {"date_posted": posted, "date_posted_source": "job_page"}
    posted = _greenhouse_first_published(url)
    if posted:
        return {"date_posted": posted, "date_posted_source": "ats_api"}
    return {}


# A company's own ATS page (Lever, Greenhouse, ...) answers these only once
# the posting is taken down; other hosts may use them for bot blocking.
_CLOSED_STATUSES = (404, 410)

# Shorter than the crawler default: a batch of dead hosts at 15s each
# stalled the whole pipeline run.
FETCH_TIMEOUT_SECONDS = 8


def enrich_jobs(
    limit: int = 100,
    delay: float | None = None,
    user_id: int | None = None,
    log_fn: Callable[[str], None] = print,
) -> int:
    delay = delay if delay is not None else get_config().get("pipeline", {}).get("enrich_delay_seconds", 1.5)
    jobs = get_catalog_jobs_needing_enrichment(limit=limit, seen_after=catalog_seen_after())
    count = 0
    for job in jobs:
        url = job.get("url", "")
        if not url:
            continue
        fields: dict = {
            "date_posted_checked_at": datetime.now(timezone.utc).isoformat(),
        }
        if job.get("description_full") and not is_company_job_site(url):
            # Only here for a posting date, which a re-listing board's page
            # can't provide; mark it checked without fetching.
            update_catalog_job(job["id"], **fields)
            continue
        try:
            r = get(url, timeout=FETCH_TIMEOUT_SECONDS)
            if r.status_code != 200:
                update_catalog_job(job["id"], **fields)
                if r.status_code in _CLOSED_STATUSES and is_company_job_site(url):
                    expire_catalog_jobs([job["id"]])
                    log_fn(f"  [enrich] catalog {job['id']} closed ({r.status_code}): {url[:60]}")
                continue
            fields.update(_company_posting_date(url, r.text))
            if not job.get("description_full"):
                full = _extract_text(r.text, url) or job.get("description_short") or ""
                if full:
                    fields["description_full"] = full
                    fields["embed_content_hash"] = None  # re-embed on the new text
                    count += 1
            update_catalog_job(job["id"], **fields)
            time.sleep(delay)
        except Exception as e:
            # Record the attempt so the job rotates to the back of the queue.
            update_catalog_job(job["id"], **fields)
            log_fn(f"  [enrich] catalog {job['id']} {url[:60]}: {e}")
    log_fn(f"  Enriched {count} catalog job descriptions")
    return count
