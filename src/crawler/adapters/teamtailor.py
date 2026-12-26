"""Generic Teamtailor ATS adapter (public jobs RSS feed)."""

from __future__ import annotations

import time
import xml.etree.ElementTree as ET

from src.crawler.adapters.base import BaseAdapter
from src.crawler.filters import is_relevant, is_worldwide, normalize_job
from src.crawler.http import FULL_DESCRIPTION_CHARS, clean, get

_TT = "{https://teamtailor.com/locations}"


def _location(item: ET.Element) -> str:
    """Teamtailor lists each office as ``<tt:location>`` with name/city/country children;
    a fully remote role carries ``remoteStatus`` instead of (or beside) an office."""
    places: list[str] = []
    for loc in item.iter(f"{_TT}location"):
        parts = [
            (loc.findtext(f"{_TT}{tag}") or "").strip()
            for tag in ("name", "city", "country")
        ]
        place = ", ".join(dict.fromkeys(p for p in parts if p))
        if place:
            places.append(place)
    remote = (item.findtext("remoteStatus") or "").strip().lower()
    if remote == "fully" and not places:
        return "Remote"
    if remote == "fully":
        places.insert(0, "Remote")
    return " / ".join(places) or "Remote"


class TeamtailorAdapter(BaseAdapter):
    def fetch(self) -> list[dict]:
        companies = self._company_entries()
        if not companies:
            return []

        self.company_status: dict[str, bool] = {}
        self.company_urls: dict[str, set[str]] = {}
        jobs: list[dict] = []
        multi = len(companies) > 1
        for slug, display in companies:
            jobs.extend(self._fetch_company(slug, display, quiet=multi))
        if multi:
            print(f"  Teamtailor (all): {len(jobs)}")
        return jobs

    def _company_entries(self) -> list[tuple[str, str]]:
        entries: list[tuple[str, str]] = []
        for entry in self.config.get("companies") or []:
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
            r = get(f"https://{slug}.teamtailor.com/jobs.rss")
            if r.status_code != 200:
                if not quiet:
                    print(f"  Teamtailor ({display}): 0")
                self.company_status[slug] = False
                return []
            for item in ET.fromstring(r.content).iter("item"):
                title = (item.findtext("title") or "").strip()
                url = (item.findtext("link") or "").strip()
                if url:
                    self.company_urls.setdefault(slug, set()).add(url)
                if not is_relevant(title):
                    continue
                loc = _location(item)
                if not is_worldwide(loc):
                    continue
                job = normalize_job(
                    source=f"Teamtailor ({display})",
                    title=title,
                    company=display,
                    url=url,
                    location=loc,
                    date_posted=item.findtext("pubDate") or "",
                    description=clean(item.findtext("description") or "", FULL_DESCRIPTION_CHARS),
                    source_id=(item.findtext("guid") or "").strip(),
                    source_tier="native",
                    company_slug=slug,
                )
                if job:
                    jobs.append(job)
            time.sleep(0.5)
            self.company_status[slug] = True
        except Exception as e:
            print(f"  [Teamtailor/{slug}] {e}")
            self.company_status[slug] = False

        if jobs or not quiet:
            print(f"  Teamtailor ({display}): {len(jobs)}")
        return jobs
