"""Generic Ashby ATS adapter."""

from __future__ import annotations

import time

from jobcrawl.adapters.base import BaseAdapter
from jobcrawl.filters import is_relevant, location_allowed, normalize_job
from jobcrawl.http import FULL_DESCRIPTION_CHARS, clean, get


def _location(item: dict) -> tuple[str, bool]:
    """Where the role is, with remote-ness kept separate from the place.

    ``isRemote``/``workplaceType`` say how the role is worked, not who may
    apply: a remote role in Bangalore is still tied to India. Remote with no
    place (or a worldwide one) stays "Remote"; remote with a place becomes
    "Remote - <place>", so the eligibility check can judge the place.
    Returns ``(location, open_to_anyone)``.
    """
    parts = [item.get("location") or ""]
    for extra in item.get("secondaryLocations") or []:
        parts.append(extra.get("location", "") if isinstance(extra, dict) else str(extra))
    place = ", ".join(dict.fromkeys(p.strip() for p in parts if p and p.strip()))
    country = ((item.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or ""
    if country and country.lower() not in place.lower():
        place = f"{place}, {country}" if place else country
    # Ashby sets isRemote on hybrid roles too, so workplaceType decides when it is present.
    workplace = str(item.get("workplaceType") or "").lower()
    remote = workplace == "remote" if workplace else bool(item.get("isRemote"))
    if not remote:
        loc = place or "Remote"
        return loc, location_allowed(loc)
    if not place:
        return "Remote", True
    loc = f"Remote - {place}"
    return loc, location_allowed(loc)


class AshbyAdapter(BaseAdapter):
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
            print(f"  Ashby (all): {len(jobs)}")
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
            r = get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
            if r.status_code != 200:
                if not quiet:
                    print(f"  Ashby ({display}): 0")
                self.company_status[slug] = False
                return []
            for item in r.json().get("jobs", []):
                title = item.get("title", "")
                url = item.get("jobUrl") or item.get("applyUrl", "")
                if url:
                    self.company_urls.setdefault(slug, set()).add(url)
                if not is_relevant(title):
                    continue
                loc, open_to_anyone = _location(item)
                if not open_to_anyone:
                    continue
                job = normalize_job(
                    source=f"Ashby ({display})",
                    title=title,
                    company=display,
                    url=url,
                    location=loc,
                    date_posted=item.get("publishedAt", ""),
                    description=clean(item.get("descriptionPlain", "") or item.get("description", ""), FULL_DESCRIPTION_CHARS),
                    source_id=str(item.get("id", "")),
                    source_tier="native",
                    company_slug=slug,
                )
                if job:
                    jobs.append(job)
            time.sleep(0.5)
            self.company_status[slug] = True
        except Exception as e:
            print(f"  [Ashby/{slug}] {e}")
            self.company_status[slug] = False

        if not quiet:
            print(f"  Ashby ({display}): {len(jobs)}")
        elif jobs:
            print(f"  Ashby ({display}): {len(jobs)}")
        return jobs
