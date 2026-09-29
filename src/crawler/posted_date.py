"""Parse and normalize the date a job was posted on its source site.

Sources report this date in many shapes: ISO-8601 with or without an offset,
Unix seconds or milliseconds (as numbers or strings), RFC 2822 from RSS feeds,
or a bare ``YYYY-MM-DD``. Everything is normalized to an ISO-8601 UTC string
at ingestion so the catalog holds one comparable format.

This module has no project imports so adapters, enrichment and the posting-age
filter can all depend on it.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from bs4 import BeautifulSoup

# Unix timestamps above this are milliseconds (1e11 s is the year 5138).
_MS_THRESHOLD = 1e11
_NUMERIC = re.compile(r"^\d{9,13}(?:\.\d+)?$")


def parse_posted_date(value: Any) -> datetime | None:
    """Return a timezone-aware UTC datetime, or None when unparseable."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)) or _NUMERIC.match(str(value).strip()):
        ts = float(value)
        if ts > _MS_THRESHOLD:
            ts /= 1000
        try:
            dt = datetime.fromtimestamp(ts, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    else:
        text = str(value).strip()
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                dt = parsedate_to_datetime(text)
            except (TypeError, ValueError):
                return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def normalize_posted_date(value: Any) -> str:
    """ISO-8601 UTC string for ``value``, or "" when it can't be parsed."""
    dt = parse_posted_date(value)
    return dt.isoformat() if dt else ""


def extract_json_ld_date_posted(html: str) -> str:
    """The schema.org JobPosting ``datePosted`` embedded in a posting page.

    Most ATS job pages (Greenhouse, Lever, Ashby, Workable, Workday, iCIMS,
    SmartRecruiters, ...) publish one for search engines; it's the site's own
    posting date, not when anything crawled it.
    """
    soup = BeautifulSoup(html, "lxml")
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except (TypeError, ValueError):
            continue
        for node in _json_ld_nodes(data):
            if _is_job_posting(node):
                posted = normalize_posted_date(node.get("datePosted"))
                if posted:
                    return posted
    return ""


def _json_ld_nodes(data: Any) -> list[dict]:
    if isinstance(data, list):
        return [n for item in data for n in _json_ld_nodes(item)]
    if isinstance(data, dict):
        return [data, *_json_ld_nodes(data.get("@graph") or [])]
    return []


def _is_job_posting(node: dict) -> bool:
    kind = node.get("@type")
    kinds = kind if isinstance(kind, list) else [kind]
    return "JobPosting" in kinds
