"""reset_jobs_for_rescore: re-score after a CV change without touching acted-on jobs."""

from __future__ import annotations

from src.db import connect, get_job, reset_jobs_for_rescore, upsert_job
from tests.web_helpers import auth_client  # noqa: F401


def _seed(url: str, status: str, score: float | None = 80.0) -> int:
    upsert_job({"url": url, "title": url}, user_id=1)
    with connect() as conn:
        row = conn.execute("SELECT id FROM catalog_jobs WHERE url=?", (url,)).fetchone()
        conn.execute(
            "UPDATE user_jobs SET status=?, match_score=?, match_summary='old', classified_by='grounded' "
            "WHERE catalog_job_id=?",
            (status, score, row["id"]),
        )
        return conn.execute("SELECT id FROM user_jobs WHERE catalog_job_id=?", (row["id"],)).fetchone()["id"]


def test_scored_jobs_return_to_new_and_lose_their_scores(auth_client):
    scored = _seed("https://x.test/scored", "scored")
    assert reset_jobs_for_rescore(1) == 1
    job = get_job(scored, 1)
    assert job["status"] == "new" and job["match_score"] is None


def test_queued_only_with_flag_and_acted_on_jobs_never(auth_client):
    queued = _seed("https://x.test/queued", "queued")
    approved = _seed("https://x.test/approved", "approved")
    applied = _seed("https://x.test/applied", "applied")

    assert reset_jobs_for_rescore(1) == 0
    assert reset_jobs_for_rescore(1, include_queued=True, dry_run=True) == 1
    assert get_job(queued, 1)["status"] == "queued"

    assert reset_jobs_for_rescore(1, include_queued=True) == 1
    assert get_job(queued, 1)["status"] == "new"
    assert get_job(approved, 1)["status"] == "approved"
    assert get_job(applied, 1)["status"] == "applied"


def test_jobs_whose_posting_is_gone_are_not_reset(auth_client):
    expired = _seed("https://x.test/expired", "scored")
    with connect() as conn:
        conn.execute("UPDATE catalog_jobs SET status='expired' WHERE url='https://x.test/expired'")
    assert reset_jobs_for_rescore(1) == 0
    assert get_job(expired, 1)["status"] == "scored"
