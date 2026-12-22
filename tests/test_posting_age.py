"""Tests for src/posting_age.py (rejecting long-open postings before any LLM stage)."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from src.catalog_db import (
    _demote_relayed_posting_dates,
    get_catalog_job,
    get_catalog_jobs_needing_enrichment,
    lower_catalog_first_seen,
    update_catalog_job,
    upsert_catalog_job,
)
from src.catalog_sync import sync_user_jobs
from src.config_store import save_collection
from src.crawler.filters import normalize_job
from src.db import connect, create_user, get_application_events, get_job, url_hash
from src.posting_age import catalog_seen_after, posting_age_days, reject_stale_postings
from tests.helpers import TempDBTestCase

NOW = datetime(2026, 9, 29, 12, 0, tzinfo=timezone.utc)


def _days_ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat()


class PostingAgeDaysTests(unittest.TestCase):
    def test_uses_site_date(self):
        job = {"date_posted": _days_ago(3), "first_seen": _days_ago(1)}
        self.assertAlmostEqual(posting_age_days(job, NOW), 3)

    def test_first_seen_is_a_lower_bound_when_site_date_is_later(self):
        # A site date later than our own first sighting (e.g. a refreshed
        # posting) can't make the job younger than we know it to be.
        job = {"date_posted": _days_ago(2), "first_seen": _days_ago(10)}
        self.assertAlmostEqual(posting_age_days(job, NOW), 10)

    def test_first_seen_used_when_site_date_missing(self):
        self.assertAlmostEqual(posting_age_days({"date_posted": "", "first_seen": _days_ago(4)}, NOW), 4)

    def test_no_dates(self):
        self.assertIsNone(posting_age_days({"date_posted": "", "first_seen": None}, NOW))


class RejectStalePostingsTests(TempDBTestCase):
    def setUp(self):
        super().setUp()
        rows = [
            # (catalog id, date_posted, first_seen, user status)
            (1, _days_ago(10), _days_ago(1), "new"),  # old on the site
            (2, _days_ago(2), _days_ago(1), "new"),  # fresh
            (3, "", _days_ago(9), "queued"),  # no site date, seen 9 days ago
            (4, "", "", "new"),  # no dates at all
            (5, _days_ago(30), _days_ago(30), "applied"),  # not gated
        ]
        self.uid = create_user("age@test.com", display_name="Age")["id"]
        with connect() as conn:
            for cid, posted, seen, status in rows:
                conn.execute(
                    "INSERT INTO catalog_jobs (id, url_hash, title, url, date_posted, first_seen, status)"
                    " VALUES (?, ?, 'Engineer', ?, ?, ?, 'active')",
                    (cid, f"h{cid}", f"https://example.com/{cid}", posted, seen or None),
                )
                conn.execute(
                    "INSERT INTO user_jobs (id, user_id, catalog_job_id, status) VALUES (?, ?, ?, ?)",
                    (cid, self.uid, cid, status),
                )

    def _status(self, job_id: int) -> str:
        return get_job(job_id, self.uid)["status"]

    def test_rejects_only_gated_jobs_older_than_limit(self):
        stats = reject_stale_postings(user_id=self.uid, max_age_days=7, now=NOW)

        self.assertEqual(stats, {"checked": 4, "rejected": 2, "undated": 1})
        self.assertEqual(self._status(1), "rejected")
        self.assertEqual(self._status(2), "new")
        self.assertEqual(self._status(3), "rejected")
        self.assertEqual(self._status(4), "new")
        self.assertEqual(self._status(5), "applied")

    def test_rejection_is_recorded(self):
        reject_stale_postings(user_id=self.uid, max_age_days=7, now=NOW)

        job = get_job(1, self.uid)
        self.assertEqual(job["classified_by"], "posting_age")
        self.assertIn("open 10 days", job["match_summary"])
        events = get_application_events(1, user_id=self.uid)
        self.assertEqual(events[0]["event_type"], "status_change")

    def test_zero_limit_disables(self):
        stats = reject_stale_postings(user_id=self.uid, max_age_days=0, now=NOW)
        self.assertEqual(stats["rejected"], 0)
        self.assertEqual(self._status(1), "new")

    def test_limit_read_from_config(self):
        with mock.patch("src.posting_age.get_config", return_value={"pipeline": {"max_posting_age_days": 5}}):
            stats = reject_stale_postings(user_id=self.uid, now=NOW)
        self.assertEqual(stats["rejected"], 2)


class AgeCutoffTests(TempDBTestCase):
    """Stages before matching skip catalog jobs that can only be rejected."""

    def setUp(self):
        super().setUp()
        self.uid = create_user("cutoff@test.com", display_name="Cutoff")["id"]
        now = datetime.now(timezone.utc)
        with connect() as conn:
            for cid, seen_days in ((1, 30), (2, 1), (3, 2)):
                conn.execute(
                    "INSERT INTO catalog_jobs (id, url_hash, title, url, first_seen, status)"
                    " VALUES (?, ?, 'Engineer', ?, ?, 'active')",
                    (cid, f"c{cid}", f"https://example.com/{cid}", (now - timedelta(days=seen_days)).isoformat()),
                )

    def _set_limit(self, days: int, user_id: int | None = None) -> None:
        save_collection("pipeline", {"max_posting_age_days": days}, user_id=user_id or self.uid)

    def test_sync_skips_jobs_first_seen_before_the_limit(self):
        self._set_limit(7)
        self.assertEqual(sync_user_jobs(user_id=self.uid), 2)
        with connect() as conn:
            synced = {r[0] for r in conn.execute("SELECT catalog_job_id FROM user_jobs")}
        self.assertEqual(synced, {2, 3})

    def test_enrich_skips_aged_jobs_and_serves_waiting_queue_first(self):
        self._set_limit(7)
        with connect() as conn:
            conn.execute(
                "INSERT INTO user_jobs (user_id, catalog_job_id, status) VALUES (?, 3, 'new')", (self.uid,)
            )
        ids = [j["id"] for j in get_catalog_jobs_needing_enrichment(limit=10, seen_after=catalog_seen_after())]
        self.assertEqual(ids, [3, 2])

    def test_enrich_serves_jobs_with_no_description_before_ones_that_only_need_a_date(self):
        """A job with no description can't be scored at all, while one that
        only lacks a posting date already can, so the former go first within
        the waiting queue (otherwise a small window is spent on dating)."""
        now = datetime.now(timezone.utc).isoformat()
        with connect() as conn:
            # 4 is newest and already has a description (only its date is unchecked);
            # 5 and 6 are in the queue with nothing to match on.
            conn.execute("UPDATE catalog_jobs SET description_full='Has a description of the role.'"
                         " WHERE id=3")
            for cid in (4, 5, 6):
                conn.execute(
                    "INSERT INTO catalog_jobs (id, url_hash, title, url, first_seen, status, description_full)"
                    " VALUES (?, ?, 'Engineer', ?, ?, 'active', ?)",
                    (cid, f"c{cid}", f"https://example.com/{cid}", now,
                     "Has a description of the role." if cid == 4 else ""),
                )
            for cid in (3, 4, 5, 6):
                conn.execute(
                    "INSERT INTO user_jobs (user_id, catalog_job_id, status) VALUES (?, ?, 'new')", (self.uid, cid)
                )
        ids = [j["id"] for j in get_catalog_jobs_needing_enrichment(limit=10, seen_after=catalog_seen_after())]
        described = {3, 4}
        first_described = min(ids.index(i) for i in described if i in ids)
        last_empty = max(ids.index(i) for i in (5, 6))
        self.assertLess(last_empty, first_described)

    def test_catalog_cutoff_uses_loosest_user_limit(self):
        other = create_user("other@test.com", display_name="Other")["id"]
        self._set_limit(7)
        self._set_limit(60, other)
        self.assertEqual(len(get_catalog_jobs_needing_enrichment(limit=10, seen_after=catalog_seen_after())), 3)

    def test_any_user_with_filter_off_disables_catalog_cutoff(self):
        other = create_user("off@test.com", display_name="Off")["id"]
        self._set_limit(7)
        self._set_limit(0, other)
        self.assertIsNone(catalog_seen_after())


class CatalogPostingDatesTests(TempDBTestCase):
    URL = "https://jobs.example.com/1"

    def _job(self, **extra):
        return {"source": "Job Board Aggregator", "title": "Engineer", "company": "Acme", "url": self.URL, **extra}

    def test_insert_keeps_earlier_source_first_seen(self):
        cid = upsert_catalog_job(self._job(first_seen="2026-09-01T00:00:00+00:00"))
        self.assertEqual(get_catalog_job(cid)["first_seen"], "2026-09-01T00:00:00+00:00")

    def test_update_only_moves_first_seen_earlier(self):
        cid = upsert_catalog_job(self._job(first_seen="2026-09-10T00:00:00+00:00"))
        upsert_catalog_job(self._job(first_seen="2026-09-20T00:00:00+00:00"))
        self.assertEqual(get_catalog_job(cid)["first_seen"], "2026-09-10T00:00:00+00:00")
        lower_catalog_first_seen({url_hash(self.URL): "2026-09-05T00:00:00+00:00"})
        self.assertEqual(get_catalog_job(cid)["first_seen"], "2026-09-05T00:00:00+00:00")

    def test_recrawl_without_date_keeps_enriched_date(self):
        cid = upsert_catalog_job(self._job(date_posted=""))
        update_catalog_job(cid, date_posted="2026-09-20T00:00:00+00:00")
        upsert_catalog_job(self._job(date_posted=""))
        self.assertEqual(get_catalog_job(cid)["date_posted"], "2026-09-20T00:00:00+00:00")


    def test_relisting_board_date_becomes_first_seen_not_posting_date(self):
        job = normalize_job(
            source="Arbeitnow", title="Engineer", company="Acme", url=self.URL,
            location="Remote", date_posted="2026-09-28T02:55:15+00:00",
        )
        self.assertEqual(job["date_posted"], "")
        cid = upsert_catalog_job(job)
        self.assertEqual(get_catalog_job(cid)["date_posted"], "")
        self.assertEqual(get_catalog_job(cid)["first_seen"], "2026-09-28T02:55:15+00:00")

    def test_native_board_date_is_the_posting_date(self):
        job = normalize_job(
            source="Greenhouse (Acme)", title="Engineer", company="Acme", url=self.URL,
            location="Remote", date_posted="2026-03-09T16:05:19-04:00", source_tier="native",
        )
        cid = upsert_catalog_job(job)
        row = get_catalog_job(cid)
        self.assertEqual(row["date_posted"], "2026-03-09T20:05:19+00:00")
        self.assertEqual(row["date_posted_source"], "ats_api")

    def test_migration_demotes_relayed_dates_and_keeps_trusted_ones(self):
        with connect() as conn:
            conn.executemany(
                "INSERT INTO catalog_jobs (id, url_hash, url, date_posted, first_seen, source_tier, date_posted_checked_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (1, "a", "https://www.arbeitnow.com/jobs/x", "1790679908", "2026-09-29T11:07:10", "aggregator", None),
                    (2, "b", "https://boards.greenhouse.io/acme/jobs/1", "2026-09-01T00:00:00+00:00", "2026-09-29", "native", None),
                    (3, "c", "https://jobs.ashbyhq.com/acme/1", "2026-09-02T00:00:00+00:00", "2026-09-29", "aggregator", "2026-09-29"),
                ],
            )
            _demote_relayed_posting_dates(conn)

        relayed = get_catalog_job(1)
        self.assertEqual(relayed["date_posted"], "")
        self.assertTrue(relayed["first_seen"].startswith("2026-09-29T11:05"))
        self.assertEqual(get_catalog_job(2)["date_posted_source"], "ats_api")
        self.assertEqual(get_catalog_job(3)["date_posted_source"], "job_page")
        self.assertEqual(get_catalog_job(3)["date_posted"], "2026-09-02T00:00:00+00:00")


class SiblingPostingDateTests(TempDBTestCase):
    def test_relisted_copy_rejected_using_company_board_date(self):
        uid = create_user("sib@test.com", display_name="Sib")["id"]
        with connect() as conn:
            conn.execute(
                "INSERT INTO catalog_jobs (id, url_hash, title, company, url, date_posted, first_seen, status)"
                " VALUES (1, 'native', 'Senior Staff Software Engineer - Delta', 'Databricks',"
                " 'https://boards.greenhouse.io/databricks/jobs/1', '2025-11-21T14:43:23+00:00', ?, 'active')",
                (_days_ago(1),),
            )
            conn.execute(
                "INSERT INTO catalog_jobs (id, url_hash, title, company, url, date_posted, first_seen, status)"
                " VALUES (2, 'relay', 'Senior Staff Software Engineer - Delta ', 'databricks',"
                " 'https://www.arbeitnow.com/jobs/x', '', ?, 'active')",
                (_days_ago(1),),
            )
            conn.execute("INSERT INTO user_jobs (id, user_id, catalog_job_id, status) VALUES (1, ?, 2, 'new')", (uid,))

        stats = reject_stale_postings(user_id=uid, max_age_days=7, now=NOW)

        self.assertEqual(stats["rejected"], 1)
        self.assertIn("since 2025-11-21", get_job(1, uid)["match_summary"])


if __name__ == "__main__":
    unittest.main()
