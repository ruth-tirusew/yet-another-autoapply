"""Generic Ashby ATS adapter."""

from __future__ import annotations

import time

from src.crawler.adapters.base import BaseAdapter
from src.crawler.filters import is_relevant, is_worldwide, normalize_job, parse_job_location
from src.crawler.http import FULL_DESCRIPTION_CHARS, clean, get


def _location(item: dict, countries: frozenset[str] = frozenset()) -> tuple[str, bool]:
    """Where the role is, with remote-ness kept separate from the place.

    ``isRemote``/``workplaceType`` say how the role is worked, not who may
    apply: a remote role in Bangalore is still tied to India. Remote with no
    place (or a worldwide one) stays "Remote"; remote with a place becomes
    "Remote - <place>" and is reported as restricted. Returns
    ``(location, open_to_anyone)``; the place is judged on its own because the
    parser reads a "Remote - " prefix as worldwide when it cannot resolve the
    place that follows. A role whose places include one of ``countries`` (ISO
    codes) is kept too; the location text stays, so matching still judges each
    candidate against it.
    """
    parts = [item.get("location") or ""]
    for extra in item.get("secondaryLocations") or []:
        parts.append(extra.get("location", "") if isinstance(extra, dict) else str(extra))
    place = ", ".join(dict.fromkeys(p.strip() for p in parts if p and p.strip()))
    country = ((item.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or ""
    if country and country.lower() not in place.lower():
        place = f"{place}, {country}" if place else country
    remote = bool(item.get("isRemote")) or str(item.get("workplaceType") or "").lower() == "remote"
    if not remote:
        loc = place or "Remote"
        return loc, is_worldwide(loc)
    if not place or is_worldwide(place):
        return "Remote", True
    loc = f"Remote - {place}"
    allowed = parse_job_location(loc, "").allowed_country_codes or frozenset()
    return loc, bool(countries & allowed)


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
        countries = frozenset(c.upper() for c in self.config.get("countries", []))
        multi = len(companies) > 1
        for slug, display in companies:
            jobs.extend(self._fetch_company(slug, display, countries, quiet=multi))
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

    def _fetch_company(
        self, slug: str, display: str, countries: frozenset[str], *, quiet: bool = False
    ) -> list[dict]:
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
                loc, open_to_anyone = _location(item, countries)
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
                    keep_restricted=bool(countries),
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
