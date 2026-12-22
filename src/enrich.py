"""Fetch full job descriptions for catalog listings (platform-level)."""

from __future__ import annotations

import html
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


_CLOSED_STATUSES = (404, 410)
_WORKDAY_JOB_URL = re.compile(
    r"https?://(?P<host>(?P<tenant>[^./]+)\.wd\d+\.myworkdayjobs\.com)/"
    r"(?:[a-z]{2}-[A-Z]{2}/)?(?P<site>[^/]+)/job/(?P<rest>[^?#]+)"
)
_MIN_DESCRIPTION_CHARS = 200


def is_stub_description(text: str | None) -> bool:
    """True for text that isn't a posting: a JSON redirect/widget stub or a few words.

    Single-page-app job sites (Workday) answer a plain GET with a JSON redirect
    that scraping would otherwise store as the description and get scored.
    """
    text = (text or "").strip()
    return len(text) < _MIN_DESCRIPTION_CHARS or text.startswith(("{\"", "[{"))


def _workday_lookup(url: str) -> tuple[str, bool]:
    """(text, closed) from a Workday posting's public CXS JSON endpoint.

    ``closed`` is True when the endpoint says the posting is gone (404/410);
    text is "" when it is unavailable for any other reason.
    """
    m = _WORKDAY_JOB_URL.match(url)
    if not m:
        return "", False
    api = f"https://{m['host']}/wday/cxs/{m['tenant']}/{m['site']}/job/{m['rest']}"
    r = get(api, timeout=FETCH_TIMEOUT_SECONDS)
    if r.status_code in _CLOSED_STATUSES:
        return "", True
    if r.status_code != 200:
        return "", False
    info = (r.json() or {}).get("jobPostingInfo") or {}
    html = info.get("jobDescription") or ""
    text = BeautifulSoup(html, "lxml").get_text(separator="\n", strip=True)
    country = (info.get("country") or {}).get("descriptor")
    location = info.get("location")
    header = "\n".join(p for p in (f"Location: {location}" if location else "", f"Country: {country}" if country else "") if p)
    return (f"{header}\n\n{text}".strip()[:15000] if text else ""), False


def _workday_description(url: str) -> str:
    """Workday posting text ("" if unavailable or closed)."""
    return _workday_lookup(url)[0]


_GH_JID = re.compile(r"[?&]gh_jid=(\d+)")


def _greenhouse_lookup(url: str, company: str) -> tuple[str, bool]:
    """(text, closed) for a company-site link carrying ``gh_jid``.

    Those pages render the posting with JavaScript, so a plain fetch returns
    no description. Greenhouse's public board API has it, keyed by the board
    token, which for these listings is the company name squashed to a slug.
    """
    m = _GH_JID.search(url)
    token = re.sub(r"[^a-z0-9]", "", (company or "").lower())
    if not m or not token:
        return "", False
    r = get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs/{m.group(1)}", timeout=FETCH_TIMEOUT_SECONDS)
    if r.status_code in _CLOSED_STATUSES:
        return "", True
    if r.status_code != 200:
        return "", False
    data = r.json() or {}
    text = BeautifulSoup(html.unescape(data.get("content") or ""), "lxml").get_text(separator="\n", strip=True)
    location = (data.get("location") or {}).get("name")
    header = f"Location: {location}" if location else ""
    return (f"{header}\n\n{text}".strip()[:15000] if text else ""), False


_ASHBY_JOB_URL = re.compile(r"https?://jobs\.ashbyhq\.com/(?P<slug>[^/?#]+)/(?P<id>[0-9a-fA-F-]{36})")
_LEVER_JOB_URL = re.compile(r"https?://jobs(?:\.eu)?\.lever\.co/(?P<slug>[^/?#]+)/(?P<id>[0-9a-fA-F-]{36})")


def _ashby_board(slug: str) -> dict[str, dict] | None:
    """The board's postings keyed by id, or None if the board could not be read.

    Ashby's public API has no single-posting endpoint, so every job at one
    company shares one fetch of its board within a run.
    """
    cache = _ASHBY_BOARDS
    if slug not in cache:
        r = get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", timeout=FETCH_TIMEOUT_SECONDS)
        cache[slug] = {j.get("id"): j for j in (r.json() or {}).get("jobs", [])} if r.status_code == 200 else None
    return cache[slug]


_ASHBY_BOARDS: dict[str, dict[str, dict] | None] = {}


def _ashby_lookup(url: str) -> tuple[str, bool]:
    """(text, closed) for a jobs.ashbyhq.com link; those pages are JavaScript-rendered."""
    m = _ASHBY_JOB_URL.match(url)
    if not m:
        return "", False
    board = _ashby_board(m.group("slug"))
    if board is None:
        return "", False
    job = board.get(m.group("id").lower()) or board.get(m.group("id"))
    if job is None:
        return "", True  # the board loaded but no longer lists the posting
    text = (job.get("descriptionPlain") or "").strip()
    if not text:
        text = BeautifulSoup(html.unescape(job.get("descriptionHtml") or ""), "lxml").get_text(separator="\n", strip=True)
    location = job.get("location")
    header = f"Location: {location}" if location else ""
    return (f"{header}\n\n{text}".strip()[:15000] if text else ""), False


def _lever_lookup(url: str) -> tuple[str, bool]:
    """(text, closed) for a jobs.lever.co link."""
    m = _LEVER_JOB_URL.match(url)
    if not m:
        return "", False
    host = "api.eu.lever.co" if ".eu." in url else "api.lever.co"
    r = get(f"https://{host}/v0/postings/{m.group('slug')}/{m.group('id')}", timeout=FETCH_TIMEOUT_SECONDS)
    if r.status_code in _CLOSED_STATUSES:
        return "", True
    if r.status_code != 200:
        return "", False
    data = r.json() or {}
    parts = [data.get("descriptionPlain") or ""]
    for block in data.get("lists") or []:
        content = BeautifulSoup(html.unescape(block.get("content") or ""), "lxml").get_text(separator="\n", strip=True)
        parts.append(f"{block.get('text', '')}\n{content}")
    parts.append(data.get("additionalPlain") or "")
    text = "\n\n".join(p.strip() for p in parts if p and p.strip())
    return text[:15000], False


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
            if not job.get("description_full"):
                api_text, api_closed = _workday_lookup(url)
                if not api_text and not api_closed:
                    api_text, api_closed = _greenhouse_lookup(url, job.get("company", ""))
                if not api_text and not api_closed:
                    api_text, api_closed = _ashby_lookup(url)
                if not api_text and not api_closed:
                    api_text, api_closed = _lever_lookup(url)
                if api_closed:
                    update_catalog_job(job["id"], **fields)
                    expire_catalog_jobs([job["id"]])
                    log_fn(f"  [enrich] catalog {job['id']} closed (ATS API 404): {url[:60]}")
                    continue
                if not is_stub_description(api_text):
                    fields["description_full"] = api_text
                    fields["embed_content_hash"] = None
                    update_catalog_job(job["id"], **fields)
                    count += 1
                    time.sleep(delay)
                    continue
            r = get(url, timeout=FETCH_TIMEOUT_SECONDS)
            if r.status_code != 200:
                update_catalog_job(job["id"], **fields)
                if r.status_code in _CLOSED_STATUSES and is_company_job_site(url):
                    expire_catalog_jobs([job["id"]])
                    log_fn(f"  [enrich] catalog {job['id']} closed ({r.status_code}): {url[:60]}")
                continue
            fields.update(_company_posting_date(url, r.text))
            if not job.get("description_full"):
                full = _extract_text(r.text, url)
                if is_stub_description(full):
                    full = job.get("description_short") or ""
                    if is_stub_description(full):
                        full = ""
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
