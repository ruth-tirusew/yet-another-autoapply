"""Generic Lever ATS adapter."""

from __future__ import annotations

import time

from src.crawler.adapters.base import BaseAdapter
from src.crawler.filters import is_relevant, is_worldwide, normalize_job
from src.crawler.http import FULL_DESCRIPTION_CHARS, clean, get


def _block_content(content) -> str:
    """Lever sends a list block's content as an HTML string; older payloads used a list of items."""
    if isinstance(content, str):
        return content
    return "\n".join(li.get("text", "") for li in (content or []) if isinstance(li, dict))


class LeverAdapter(BaseAdapter):
    def fetch(self) -> list[dict]:
        companies = self._company_entries()
        if not companies:
            return []

        self.company_status: dict[str, bool] = {}
        # See GreenhouseAdapter.company_urls for why this tracks the full,
        # pre-filter listing rather than just the jobs kept for matching.
        self.company_urls: dict[str, set[str]] = {}
        jobs: list[dict] = []
        multi = len(companies) > 1
        for slug, display in companies:
            jobs.extend(self._fetch_company(slug, display, quiet=multi))
        if multi:
            print(f"  Lever (all): {len(jobs)}")
        return jobs

    def _company_entries(self) -> list[tuple[str, str]]:
        entries: list[tuple[str, str]] = []
        companies = self.config.get("companies") or []
        for entry in companies:
            if isinstance(entry, str):
                entries.append((entry, entry.replace("-", " ").title()))
            elif isinstance(entry, dict):
                slug = entry.get("slug") or entry.get("company_slug") or ""
                display = entry.get("display_name") or slug.replace("-", " ").title()
                if slug:
                    entries.append((slug, display))
        if not entries and self.config.get("company_slug"):
            slug = self.config["company_slug"]
            display = self.config.get("display_name", slug.replace("-", " ").title())
            entries.append((slug, display))
        return entries

    def _fetch_company(self, slug: str, display: str, *, quiet: bool = False) -> list[dict]:
        jobs: list[dict] = []
        try:
            r = get(f"https://api.lever.co/v0/postings/{slug}?mode=json")
            if r.status_code != 200:
                if not quiet:
                    print(f"  Lever ({display}): 0")
                self.company_status[slug] = False
                return []
            data = r.json()
            items = data if isinstance(data, list) else (data or {}).get("data", [])
            if not isinstance(items, list):
                # Lever answers some slugs with an error payload, not postings.
                self.company_status[slug] = False
                return []
            for item in items:
                if not isinstance(item, dict):
                    continue
                title = item.get("text", "") or item.get("title", "")
                url = item.get("hostedUrl") or item.get("applyUrl", "")
                if url:
                    self.company_urls.setdefault(slug, set()).add(url)
                if not is_relevant(title):
                    continue
                loc = ""
                categories = item.get("categories") or {}
                if isinstance(categories, dict):
                    loc = categories.get("location", "") or ""
                if not loc:
                    loc = item.get("workplaceType", "") or "Remote"
                if not is_worldwide(loc):
                    continue
                desc = ""
                lists = item.get("lists") or []
                if lists:
                    desc = "\n".join(
                        f"{block.get('text', '')}\n" + _block_content(block.get("content"))
                        for block in lists
                        if isinstance(block, dict)
                    )
                job = normalize_job(
                    source=f"Lever ({display})",
                    title=title,
                    company=display,
                    url=url,
                    location=loc or "Remote",
                    date_posted=item.get("createdAt", ""),
                    description=clean(desc, FULL_DESCRIPTION_CHARS),
                    source_id=str(item.get("id", "")),
                    source_tier="native",
                    company_slug=slug,
                )
                if job:
                    jobs.append(job)
            time.sleep(0.5)
            self.company_status[slug] = True
        except Exception as e:
            print(f"  [Lever/{slug}] {e}")
            self.company_status[slug] = False

        if not quiet:
            print(f"  Lever ({display}): {len(jobs)}")
        elif jobs:
            print(f"  Lever ({display}): {len(jobs)}")
        return jobs
