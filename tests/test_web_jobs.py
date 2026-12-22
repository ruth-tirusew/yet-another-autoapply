"""HTTP-level tests for src/web/routes/jobs.py."""

from __future__ import annotations

from unittest import mock

from tests.web_helpers import auth_client  # noqa: F401


def test_job_detail_404_for_missing_job(auth_client):
    resp = auth_client.get("/job/999999")
    assert resp.status_code == 404
    assert "Job not found" in resp.text


def test_job_detail_renders_for_existing_job(auth_client):
    from src.db import upsert_job

    upsert_job({"url": "https://example.com/job/1", "title": "Backend Engineer"}, user_id=1)
    resp = auth_client.get("/job/1")
    assert resp.status_code == 200
    assert "Backend Engineer" in resp.text


def test_jobs_list_renders_and_filters_by_status(auth_client):
    from src.db import connect, upsert_job

    upsert_job({"url": "https://example.com/job/1", "title": "New Role"}, user_id=1)
    upsert_job({"url": "https://example.com/job/2", "title": "Queued Role"}, user_id=1)
    with connect() as conn:
        conn.execute("UPDATE user_jobs SET status='queued' WHERE catalog_job_id=2")

    resp = auth_client.get("/jobs")
    assert resp.status_code == 200
    assert "New Role" in resp.text
    assert "Queued Role" in resp.text

    filtered = auth_client.get("/jobs?status=queued")
    assert filtered.status_code == 200
    assert "Queued Role" in filtered.text
    assert "New Role" not in filtered.text


def test_match_without_resume_redirects_with_profile_error(auth_client):
    from src.db import upsert_job

    upsert_job(
        {"url": "https://example.com/job/1", "title": "Backend Engineer"},
        user_id=1,
    )
    resp = auth_client.post("/job/1/match", follow_redirects=False)
    assert resp.status_code == 303
    assert "score_error=profile" in resp.headers["location"]


def test_match_missing_job_returns_404(auth_client):
    resp = auth_client.post("/job/999999/match")
    assert resp.status_code == 404


def test_reject_and_skip_transition_status(auth_client):
    from src.db import connect, upsert_job

    upsert_job({"url": "https://example.com/job/1", "title": "Backend Engineer"}, user_id=1)
    upsert_job({"url": "https://example.com/job/2", "title": "Other Engineer"}, user_id=1)

    resp = auth_client.post("/job/1/reject", follow_redirects=False)
    assert resp.status_code == 303
    resp = auth_client.post("/job/2/skip", follow_redirects=False)
    assert resp.status_code == 303

    with connect() as conn:
        statuses = {
            row["catalog_job_id"]: row["status"]
            for row in conn.execute("SELECT catalog_job_id, status FROM user_jobs").fetchall()
        }
    assert statuses[1] == "rejected"
    assert statuses[2] == "skipped"


def test_approve_job_generation_failure_still_approves_but_flags_error(auth_client):
    """A tailor/cover-letter failure during approve must not look like a clean success:
    the job stays approved (that's the human's intent) but the redirect flags the
    failure, an audit event is logged, and auto-apply must not fire without materials.
    """
    from src.db import connect, get_application_events, upsert_job

    upsert_job({"url": "https://example.com/job/1", "title": "Backend Engineer"}, user_id=1)

    with mock.patch("src.tailor.tailor_cv", side_effect=RuntimeError("LLM unreachable")), mock.patch(
        "src.cover_letter.generate_cover_letter"
    ) as gen_cover, mock.patch("src.web.routes.jobs.apply_to_job") as apply_mock:
        resp = auth_client.post("/job/1/approve", follow_redirects=False)

    assert resp.status_code == 303
    assert "approve_error=1" in resp.headers["location"]
    gen_cover.assert_not_called()
    apply_mock.assert_not_called()

    with connect() as conn:
        status = conn.execute(
            "SELECT status FROM user_jobs WHERE catalog_job_id=1"
        ).fetchone()["status"]
    assert status == "approved"

    events = get_application_events(1)
    failed = [e for e in events if e["event_type"] == "generate_failed"]
    assert len(failed) == 1
    assert "LLM unreachable" in failed[0]["detail"]["message"]

    detail = auth_client.get("/job/1?approve_error=1")
    assert detail.status_code == 200
    assert "Generation failed" in detail.text
    assert "LLM unreachable" in detail.text


def test_approve_job_success_redirects_without_error_flag(auth_client):
    from src.db import connect, upsert_job

    upsert_job({"url": "https://example.com/job/1", "title": "Backend Engineer"}, user_id=1)

    with mock.patch("src.tailor.tailor_cv"), mock.patch("src.cover_letter.generate_cover_letter"):
        resp = auth_client.post("/job/1/approve", follow_redirects=False)

    assert resp.status_code == 303
    assert resp.headers["location"] == "/job/1"

    with connect() as conn:
        status = conn.execute(
            "SELECT status FROM user_jobs WHERE catalog_job_id=1"
        ).fetchone()["status"]
    assert status == "approved"


def test_mark_applied_sets_status_and_logs_event(auth_client):
    from src.db import connect, get_application_events, upsert_job

    upsert_job({"url": "https://example.com/job/1", "title": "Backend Engineer"}, user_id=1)

    resp = auth_client.post("/job/1/mark-applied", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/job/1"

    with connect() as conn:
        row = conn.execute(
            "SELECT status, applied_at FROM user_jobs WHERE catalog_job_id=1"
        ).fetchone()
    assert row["status"] == "applied"
    assert row["applied_at"]

    events = [e["event_type"] for e in get_application_events(1)]
    assert "applied_manually" in events


def test_mark_applied_is_a_noop_once_already_applied(auth_client):
    from src.db import connect, upsert_job

    upsert_job({"url": "https://example.com/job/1", "title": "Backend Engineer"}, user_id=1)
    auth_client.post("/job/1/mark-applied", follow_redirects=False)

    with connect() as conn:
        first_applied_at = conn.execute(
            "SELECT applied_at FROM user_jobs WHERE catalog_job_id=1"
        ).fetchone()["applied_at"]

    resp = auth_client.post("/job/1/mark-applied", follow_redirects=False)
    assert resp.status_code == 303

    with connect() as conn:
        row = conn.execute(
            "SELECT status, applied_at FROM user_jobs WHERE catalog_job_id=1"
        ).fetchone()
    assert row["status"] == "applied"
    assert row["applied_at"] == first_applied_at


def test_clear_jobs_wipes_queue_and_redirects_with_count(auth_client):
    from src.db import connect, upsert_job

    upsert_job({"url": "https://example.com/job/1", "title": "Backend Engineer"}, user_id=1)
    upsert_job({"url": "https://example.com/job/2", "title": "Other Engineer"}, user_id=1)

    resp = auth_client.post("/jobs/clear", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/jobs?cleared=2"

    with connect() as conn:
        remaining = conn.execute("SELECT COUNT(*) FROM user_jobs WHERE user_id=1").fetchone()[0]
    assert remaining == 0

    listing = auth_client.get("/jobs?cleared=2")
    assert listing.status_code == 200
    assert "Cleared 2 jobs" in listing.text


def test_jobs_list_paginates_and_keeps_filters(auth_client):
    from src.db import upsert_job
    from src.web.routes.jobs import JOBS_PAGE_SIZE

    for i in range(JOBS_PAGE_SIZE + 5):
        upsert_job({"url": f"https://example.com/job/{i}", "title": f"Role {i:03d}"}, user_id=1)

    first = auth_client.get("/jobs?sort=title&dir=asc")
    assert first.text.count('href="/job/') == JOBS_PAGE_SIZE
    assert "Role 000" in first.text and "Role 054" not in first.text
    assert "page=2" in first.text and "sort=title" in first.text

    second = auth_client.get("/jobs?sort=title&dir=asc&page=2")
    assert "Role 054" in second.text and "Role 000" not in second.text

    clamped = auth_client.get("/jobs?page=999")
    assert clamped.status_code == 200 and 'aria-current="page"' in clamped.text


def _seed_jobs(statuses: dict[str, str]) -> None:
    """Insert one job per ``{title: status}`` entry for user 1."""
    from src.db import connect, upsert_job

    for i, (title, status) in enumerate(statuses.items()):
        upsert_job({"url": f"https://example.com/seed/{i}", "title": title}, user_id=1)
        with connect() as conn:
            conn.execute(
                "UPDATE user_jobs SET status=? WHERE catalog_job_id="
                "(SELECT id FROM catalog_jobs WHERE url=?)",
                (status, f"https://example.com/seed/{i}"),
            )


def test_jobs_list_hides_archived_statuses_by_default(auth_client):
    _seed_jobs({"Fresh Role": "new", "Queued Role": "queued", "Rejected Role": "rejected",
                "Skipped Role": "skipped", "Stale Role": "stale"})

    default = auth_client.get("/jobs").text
    assert "Fresh Role" in default and "Queued Role" in default
    for hidden in ("Rejected Role", "Skipped Role", "Stale Role"):
        assert hidden not in default
    assert "3 rejected, skipped or stale jobs are hidden" in default

    archived = auth_client.get("/jobs?status=archived").text
    for shown in ("Rejected Role", "Skipped Role", "Stale Role"):
        assert shown in archived
    assert "Fresh Role" not in archived and "Queued Role" not in archived

    everything = auth_client.get("/jobs?status=all").text
    for title in ("Fresh Role", "Queued Role", "Rejected Role", "Skipped Role", "Stale Role"):
        assert title in everything


def test_jobs_list_single_status_filter_still_reaches_archived_status(auth_client):
    _seed_jobs({"Fresh Role": "new", "Rejected Role": "rejected"})

    resp = auth_client.get("/jobs?status=rejected").text
    assert "Rejected Role" in resp and "Fresh Role" not in resp


def test_jobs_list_sorts_by_crawled_date(auth_client):
    from src.db import connect

    _seed_jobs({"Crawled Early": "new", "Crawled Late": "new", "Crawled Mid": "new"})
    stamps = {"Crawled Early": "2026-01-01T00:00:00", "Crawled Mid": "2026-06-01T00:00:00",
              "Crawled Late": "2026-12-01T00:00:00"}
    with connect() as conn:
        for title, stamp in stamps.items():
            conn.execute("UPDATE catalog_jobs SET first_seen=? WHERE title=?", (stamp, title))

    newest = auth_client.get("/jobs?sort=first_seen&dir=desc").text
    assert newest.index("Crawled Late") < newest.index("Crawled Mid") < newest.index("Crawled Early")

    oldest = auth_client.get("/jobs?sort=first_seen&dir=asc").text
    assert oldest.index("Crawled Early") < oldest.index("Crawled Mid") < oldest.index("Crawled Late")
    assert "Sort: Crawled date" in newest


def test_jobs_list_shows_each_jobs_location_and_sorts_by_it(auth_client):
    from src.db import upsert_job

    upsert_job({"url": "https://example.com/job/1", "title": "Role A", "company": "Acme", "location": "Remote - Bangalore, India"}, user_id=1)
    upsert_job({"url": "https://example.com/job/2", "title": "Role B", "company": "Acme", "location": "Anywhere in France"}, user_id=1)

    resp = auth_client.get("/jobs")
    assert resp.status_code == 200
    assert ">Location" in resp.text
    assert "Remote - Bangalore, India" in resp.text
    assert "Anywhere in France" in resp.text

    ordered = auth_client.get("/jobs?sort=location&dir=asc")
    assert ordered.status_code == 200
    assert ordered.text.index("Anywhere in France") < ordered.text.index("Remote - Bangalore, India")
