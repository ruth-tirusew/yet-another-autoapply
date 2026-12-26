"""Tests for the --since (last-crawl) filter on catalog -> user sync."""

from __future__ import annotations

from tests.helpers import TempDBTestCase


class SyncSinceTests(TempDBTestCase):
    def setUp(self):
        super().setUp()
        from src.db import connect, create_user

        self.user_id = create_user("since@test.com", display_name="Since")["id"]
        rows = [
            ("old1", "2026-12-21T12:00:00"),
            ("old2", "2026-12-21T13:30:00"),
            ("stray", "2026-12-23T10:00:00"),
            ("new1", "2026-12-24T07:15:00"),
            ("new2", "2026-12-24T07:19:00"),
        ]
        with connect() as conn:
            for url_hash, last_seen in rows:
                conn.execute(
                    "INSERT INTO catalog_jobs (url_hash, title, status, last_seen) VALUES (?, ?, 'active', ?)",
                    (url_hash, url_hash, last_seen),
                )

    def _synced_hashes(self):
        from src.db import connect

        with connect() as conn:
            return {
                r["url_hash"]
                for r in conn.execute(
                    "SELECT cj.url_hash FROM user_jobs uj JOIN catalog_jobs cj ON cj.id = uj.catalog_job_id"
                    " WHERE uj.user_id = ?",
                    (self.user_id,),
                )
            }

    def test_last_crawl_start_ignores_stragglers_and_older_crawls(self):
        from src.catalog_db import last_crawl_started_at

        self.assertEqual(last_crawl_started_at(), "2026-12-24T07:15:00")

    def test_default_syncs_only_postings_the_last_crawl_saw(self):
        from src.catalog_sync import sync_user_jobs

        self.assertEqual(sync_user_jobs(user_id=self.user_id), 2)
        self.assertEqual(self._synced_hashes(), {"new1", "new2"})

    def test_since_all_syncs_everything(self):
        from src.catalog_sync import sync_user_jobs

        self.assertEqual(sync_user_jobs(user_id=self.user_id, since="all"), 5)

    def test_since_date_is_a_last_seen_cutoff(self):
        from src.catalog_sync import sync_user_jobs

        self.assertEqual(sync_user_jobs(user_id=self.user_id, since="2026-12-23"), 3)

    def test_invalid_since_is_rejected(self):
        from src.catalog_sync import sync_user_jobs

        with self.assertRaises(ValueError):
            sync_user_jobs(user_id=self.user_id, since="yesterday-ish")

    def test_empty_catalog_default_syncs_nothing(self):
        from src.catalog_sync import sync_user_jobs
        from src.db import connect

        with connect() as conn:
            conn.execute("DELETE FROM catalog_jobs")
        self.assertEqual(sync_user_jobs(user_id=self.user_id), 0)
