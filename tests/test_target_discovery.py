"""Tests for catalog_db.discover_target_companies (native boards found via aggregator jobs)."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta

from src.catalog_db import (
    add_target_company,
    block_target_company,
    discover_target_companies,
    list_target_companies,
)
from src.crawler.ats_detect import board_slug
from src.db import connect, create_user
from tests.helpers import TempDBTestCase


class BoardSlugTests(unittest.TestCase):
    def test_extracts_slug_per_ats(self):
        cases = {
            "https://job-boards.greenhouse.io/Databricks/jobs/8155109": ("greenhouse", "databricks"),
            "https://boards.greenhouse.io/acme/jobs/1?gh_jid=1": ("greenhouse", "acme"),
            "https://jobs.ashbyhq.com/0g/f215ac30-02c2-4145-a7aa-17ed3f87ce1b": ("ashby", "0g"),
            "https://jobs.lever.co/plaid/abc-123": ("lever", "plaid"),
        }
        for url, expected in cases.items():
            with self.subTest(url=url):
                self.assertEqual(board_slug(url), expected)

    def test_non_board_urls(self):
        for url in ("https://boards.greenhouse.io/embed/job_app?for=acme", "https://www.arbeitnow.com/jobs/x", ""):
            with self.subTest(url=url):
                self.assertIsNone(board_slug(url))


class DiscoverTargetCompaniesTests(TempDBTestCase):
    def setUp(self):
        super().setUp()
        self.uid = create_user("disc@test.com", display_name="Disc")["id"]

    def _catalog(self, *urls: str, company: str = "Acme", status: str = "active") -> None:
        with connect() as conn:
            for url in urls:
                conn.execute(
                    "INSERT INTO catalog_jobs (url_hash, url, company, status) VALUES (?, ?, ?, ?)",
                    (url, url, company, status),
                )

    def _targets(self) -> dict[tuple[str, str], str]:
        return {(c["ats_type"], c["company_slug"]): c["origin"] for c in list_target_companies(self.uid)}

    def test_adds_boards_ranked_by_job_count_up_to_cap(self):
        self._catalog(*(f"https://jobs.ashbyhq.com/big/{i}" for i in range(3)), company="Big")
        self._catalog("https://jobs.lever.co/mid/1", "https://jobs.lever.co/mid/2", company="Mid")
        self._catalog("https://boards.greenhouse.io/small/jobs/1", company="Small")
        self._catalog("https://www.arbeitnow.com/jobs/x")

        result = discover_target_companies(self.uid, max_companies=2)

        self.assertEqual(result, {"added": 2, "pruned": 0})
        self.assertEqual(self._targets(), {("ashby", "big"): "discovered", ("lever", "mid"): "discovered"})
        names = {c["company_slug"]: c["display_name"] for c in list_target_companies(self.uid)}
        self.assertEqual(names["big"], "Big")

    def test_skips_blocked_and_leaves_manual_rows_alone(self):
        self._catalog("https://jobs.ashbyhq.com/blocked/1", "https://jobs.lever.co/mine/1")
        block_target_company(self.uid, "blocked", "ashby")
        add_target_company(self.uid, "mine", "lever", origin="manual")

        discover_target_companies(self.uid, max_companies=10)

        self.assertEqual(self._targets(), {("lever", "mine"): "manual"})

    def test_prunes_discovered_board_with_no_active_jobs_after_grace_period(self):
        add_target_company(self.uid, "gone", "greenhouse", origin="discovered")
        add_target_company(self.uid, "fresh", "greenhouse", origin="discovered")
        old = (datetime.utcnow() - timedelta(days=5)).isoformat()
        with connect() as conn:
            conn.execute("UPDATE target_companies SET created_at = ? WHERE company_slug = 'gone'", (old,))
        self._catalog("https://boards.greenhouse.io/gone/jobs/1", status="expired")

        result = discover_target_companies(self.uid, max_companies=10)

        self.assertEqual(result["pruned"], 1)
        self.assertEqual(self._targets(), {("greenhouse", "fresh"): "discovered"})

    def test_native_rows_count_toward_their_board(self):
        with connect() as conn:
            conn.execute(
                "INSERT INTO catalog_jobs (url_hash, url, company, company_slug, ats_type, source_tier, status)"
                " VALUES ('n', 'https://example.com/careers/1', 'Acme', 'acme', 'greenhouse', 'native', 'active')"
            )
        add_target_company(self.uid, "acme", "greenhouse", origin="discovered")
        old = (datetime.utcnow() - timedelta(days=5)).isoformat()
        with connect() as conn:
            conn.execute("UPDATE target_companies SET created_at = ?", (old,))

        self.assertEqual(discover_target_companies(self.uid)["pruned"], 0)


if __name__ == "__main__":
    unittest.main()
