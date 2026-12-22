"""run_sync_stage must say when it is about to mass-reject an old catalog."""

from __future__ import annotations

from unittest import mock

from src import pipeline


def _run(age, stats):
    with mock.patch.object(pipeline, "catalog_age_days", return_value=age), mock.patch.object(
        pipeline, "sync_user_jobs", return_value=3
    ), mock.patch.object(pipeline, "reject_stale_postings", return_value=stats), mock.patch.object(
        pipeline, "max_posting_age_days", return_value=30
    ), mock.patch.object(pipeline, "get_config", return_value={"pipeline": {}}):
        return pipeline.run_sync_stage(1)


def test_stale_catalog_warns_before_syncing(capsys):
    assert _run(32.0, {"checked": 400, "rejected": 346, "undated": 0}) == 3
    out = capsys.readouterr().out
    assert "last crawled 32 days ago" in out
    assert "Rejected 346 of 400" in out


def test_fresh_catalog_and_no_rejections_stay_quiet(capsys):
    _run(0.5, {"checked": 10, "rejected": 0, "undated": 0})
    out = capsys.readouterr().out
    assert "[warn]" not in out and "Rejected" not in out
