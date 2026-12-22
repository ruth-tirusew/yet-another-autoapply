"""Tests for src/enrich.py (full job-description fetch + ATS-specific extraction)."""

from __future__ import annotations

import unittest
from unittest import mock

from src.enrich import _extract_text
from tests.helpers import TempDBTestCase


class ExtractTextTests(unittest.TestCase):
    def test_greenhouse_selector_extraction(self):
        html = f"<html><body><div id='content'>{'A' * 250}</div></body></html>"
        text = _extract_text(html, "https://boards.greenhouse.io/acme/jobs/123")
        self.assertEqual(text, "A" * 250)

    def test_falls_back_to_body_when_no_selector_matches(self):
        html = "<html><body><script>ignored()</script><p>Job details go here.</p></body></html>"
        text = _extract_text(html, "https://example.com/job/1")
        self.assertIn("Job details go here.", text)
        self.assertNotIn("ignored()", text)

    def test_collapses_excess_blank_lines_in_fallback(self):
        html = "<html><body><p>One</p><p>\n\n\n\n</p><p>Two</p></body></html>"
        text = _extract_text(html, "https://example.com/job/2")
        self.assertNotIn("\n\n\n", text)


class EnrichJobsTests(TempDBTestCase):
    def setUp(self):
        super().setUp()
        from src.db import connect

        with connect() as conn:
            conn.execute(
                """
                INSERT INTO catalog_jobs (url_hash, title, url, description_short, status)
                VALUES ('needs-enrich', 'Engineer', 'https://boards.greenhouse.io/acme/jobs/1', 'short desc', 'active')
                """
            )

    def test_successful_fetch_updates_description_full(self):
        from src.enrich import enrich_jobs

        fake_response = mock.Mock(status_code=200, text="<html><body><div id='content'>" + "B" * 210 + "</div></body></html>")
        with mock.patch("src.enrich.get", return_value=fake_response):
            count = enrich_jobs(limit=10, delay=0)

        self.assertEqual(count, 1)
        from src.catalog_db import get_catalog_job

        updated = get_catalog_job(1)
        self.assertIn("B" * 210, updated["description_full"])

    def test_non_200_response_is_skipped(self):
        from src.enrich import enrich_jobs

        fake_response = mock.Mock(status_code=404, text="")
        with mock.patch("src.enrich.get", return_value=fake_response):
            count = enrich_jobs(limit=10, delay=0)
        self.assertEqual(count, 0)

    def test_site_posting_date_read_from_json_ld(self):
        from src.catalog_db import get_catalog_job
        from src.enrich import enrich_jobs

        html = (
            '<html><head><script type="application/ld+json">'
            '{"@type": "JobPosting", "datePosted": "2026-09-20"}</script></head>'
            "<body><div id='content'>" + "B" * 210 + "</div></body></html>"
        )
        with mock.patch("src.enrich.get", return_value=mock.Mock(status_code=200, text=html)):
            enrich_jobs(limit=10, delay=0)

        updated = get_catalog_job(1)
        self.assertEqual(updated["date_posted"], "2026-09-20T00:00:00+00:00")
        self.assertIn("B" * 210, updated["description_full"])

    def test_enriched_job_without_date_is_revisited_once_for_date_only(self):
        from src.catalog_db import get_catalog_job, get_catalog_jobs_needing_enrichment
        from src.db import connect
        from src.enrich import enrich_jobs

        with connect() as conn:
            conn.execute("UPDATE catalog_jobs SET description_full = 'kept', date_posted = '' WHERE id = 1")
        html = '<script type="application/ld+json">{"@type": "JobPosting", "datePosted": "2026-09-20"}</script>'
        with mock.patch("src.enrich.get", return_value=mock.Mock(status_code=200, text=html)):
            enrich_jobs(limit=10, delay=0)

        updated = get_catalog_job(1)
        self.assertEqual(updated["description_full"], "kept")
        self.assertEqual(updated["date_posted"], "2026-09-20T00:00:00+00:00")

        with connect() as conn:
            conn.execute("UPDATE catalog_jobs SET date_posted = '' WHERE id = 1")
        self.assertEqual(get_catalog_jobs_needing_enrichment(limit=10), [])

    def test_greenhouse_date_falls_back_to_job_api(self):
        from src.catalog_db import get_catalog_job
        from src.enrich import enrich_jobs

        page = mock.Mock(status_code=200, text="<html><body><div id='content'>" + "B" * 210 + "</div></body></html>")
        api = mock.Mock(status_code=200)
        api.json.return_value = {"first_published": "2026-03-09T16:05:19-04:00", "updated_at": "2026-09-04T10:59:17-04:00"}
        with mock.patch("src.enrich.get", side_effect=[page, api]) as fake_get:
            enrich_jobs(limit=10, delay=0)

        self.assertEqual(fake_get.call_args_list[1].args[0], "https://boards-api.greenhouse.io/v1/boards/acme/jobs/1")
        self.assertEqual(get_catalog_job(1)["date_posted"], "2026-03-09T20:05:19+00:00")

    def test_relisting_board_page_date_is_ignored(self):
        from src.catalog_db import get_catalog_job
        from src.db import connect
        from src.enrich import enrich_jobs

        with connect() as conn:
            conn.execute("UPDATE catalog_jobs SET url = 'https://www.arbeitnow.com/jobs/companies/acme/x' WHERE id = 1")
        html = (
            '<script type="application/ld+json">{"@type": "JobPosting", "datePosted": "2026-09-28"}</script>'
            "<article>" + "B" * 210 + "</article>"
        )
        with mock.patch("src.enrich.get", return_value=mock.Mock(status_code=200, text=html)):
            enrich_jobs(limit=10, delay=0)

        updated = get_catalog_job(1)
        self.assertEqual(updated["date_posted"] or "", "")
        self.assertIn("B" * 210, updated["description_full"])

    def test_exception_during_fetch_does_not_crash(self):
        from src.enrich import enrich_jobs

        with mock.patch("src.enrich.get", side_effect=ConnectionError("boom")):
            count = enrich_jobs(limit=10, delay=0)
        self.assertEqual(count, 0)

    def test_ats_404_expires_the_posting(self):
        from src.catalog_db import get_catalog_job
        from src.db import connect, create_user
        from src.enrich import enrich_jobs

        uid = create_user("closed@test.com", display_name="Closed")["id"]
        with connect() as conn:
            conn.execute("INSERT INTO user_jobs (user_id, catalog_job_id, status) VALUES (?, 1, 'new')", (uid,))
        with mock.patch("src.enrich.get", return_value=mock.Mock(status_code=404, text="")):
            enrich_jobs(limit=10, delay=0)

        self.assertEqual(get_catalog_job(1)["status"], "expired")
        with connect() as conn:
            row = conn.execute("SELECT status, classified_by FROM user_jobs WHERE catalog_job_id = 1").fetchone()
        self.assertEqual((row["status"], row["classified_by"]), ("stale", "closed"))

    def test_404_on_non_ats_host_is_not_treated_as_closed(self):
        from src.catalog_db import get_catalog_job
        from src.db import connect
        from src.enrich import enrich_jobs

        with connect() as conn:
            conn.execute("UPDATE catalog_jobs SET url = 'https://careers.example.com/job/1' WHERE id = 1")
        with mock.patch("src.enrich.get", return_value=mock.Mock(status_code=404, text="")):
            enrich_jobs(limit=10, delay=0)
        self.assertEqual(get_catalog_job(1)["status"], "active")

    def test_failed_fetch_rotates_to_back_of_queue(self):
        from src.catalog_db import get_catalog_jobs_needing_enrichment
        from src.db import connect, count_catalog_jobs_pending_enrichment
        from src.enrich import enrich_jobs

        with connect() as conn:
            conn.execute(
                """
                INSERT INTO catalog_jobs (url_hash, title, url, description_short, status)
                VALUES ('fresh', 'Fresh', 'https://example.com/fresh', 'short', 'active')
                """
            )
        with mock.patch("src.enrich.get", side_effect=TimeoutError("timed out")):
            enrich_jobs(limit=1, delay=0)

        # The timed-out job stays retryable but no longer blocks the window.
        self.assertEqual([j["id"] for j in get_catalog_jobs_needing_enrichment(limit=1)], [2])
        self.assertEqual(count_catalog_jobs_pending_enrichment(), 1)


if __name__ == "__main__":
    unittest.main()
