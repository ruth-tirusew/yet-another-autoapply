"""Tests for src/scheduler.py (APScheduler-driven periodic pipeline runs)."""

from __future__ import annotations

import unittest
from unittest import mock


class SchedulerTests(unittest.TestCase):
    def test_registers_interval_job_with_configured_hours(self):
        from src import scheduler

        with mock.patch(
            "src.scheduler.get_config", return_value={"scheduler": {"crawl_interval_hours": 4}}
        ), mock.patch("src.scheduler.BlockingScheduler") as mocked_cls:
            mocked_instance = mocked_cls.return_value
            scheduler.start_scheduler()

        mocked_instance.add_job.assert_called_once()
        args, kwargs = mocked_instance.add_job.call_args
        self.assertEqual(args[1], "interval")
        self.assertEqual(kwargs["hours"], 4)
        self.assertEqual(kwargs["id"], "pipeline")
        mocked_instance.start.assert_called_once()

    def test_defaults_to_eight_hours_when_unconfigured(self):
        from src import scheduler

        with mock.patch("src.scheduler.get_config", return_value={}), mock.patch(
            "src.scheduler.BlockingScheduler"
        ) as mocked_cls:
            mocked_instance = mocked_cls.return_value
            scheduler.start_scheduler()

        _, kwargs = mocked_instance.add_job.call_args
        self.assertEqual(kwargs["hours"], 8)

    def test_job_closure_syncs_between_crawl_and_enrich(self):
        from src import scheduler

        with mock.patch(
            "src.scheduler.get_config", return_value={"scheduler": {}}
        ), mock.patch("src.scheduler.BlockingScheduler") as mocked_cls, mock.patch(
            "src.scheduler.run_platform_stages"
        ) as mocked_platform, mock.patch(
            "src.scheduler.run_user_stages"
        ) as mocked_user, mock.patch(
            "src.scheduler.run_sync_stage"
        ) as mocked_sync, mock.patch(
            "src.scheduler.set_tenant_user_id"
        ) as mocked_set_tenant:
            calls = mock.Mock()
            calls.attach_mock(mocked_platform, "platform")
            calls.attach_mock(mocked_sync, "sync")
            calls.attach_mock(mocked_user, "user")
            mocked_instance = mocked_cls.return_value
            scheduler.start_scheduler()
            job_fn = mocked_instance.add_job.call_args[0][0]
            job_fn()

        self.assertEqual(
            calls.mock_calls,
            [
                mock.call.platform(crawl=True, enrich=False, embed=False),
                mock.call.sync(user_id=1),
                mock.call.platform(crawl=False, enrich=True, embed=True),
                mock.call.user(
                    sync=False, prefilter=True, match=True, generate=False, export=False, user_id=1
                ),
            ],
        )
        mocked_set_tenant.assert_called_once_with(1)


if __name__ == "__main__":
    unittest.main()
