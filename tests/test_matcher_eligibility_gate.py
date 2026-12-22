"""match_job runs the eligibility gate on would-be candidates and obeys its verdict."""

from __future__ import annotations

from unittest import mock

import pytest

from src.ats import CategoryScore, JobMatchResult
from src.matching.models import RequirementVerdict
from src.tenant import set_tenant_user_id
from tests.web_helpers import auth_client  # noqa: F401

RESUME = {"basics": {"name": "T", "location": {"countryCode": "ET", "city": "Addis Ababa"}}, "work": [], "skills": [], "projects": []}


def _queueable_result() -> JobMatchResult:
    cs = CategoryScore(score=30, max=40, evidence="")
    verdicts = [RequirementVerdict(id=f"r{i}", text=f"req {i}", kind="must", category="skill", verdict="met") for i in range(6)]
    return JobMatchResult(overall_score=88, skill_match=cs, experience_match=CategoryScore(score=35, max=35, evidence=""),
                          role_fit=CategoryScore(score=25, max=25, evidence=""), recommendation="apply", engine="grounded",
                          requirements=verdicts, strengths=["a real strength"])


@pytest.fixture()
def job(auth_client):
    from src.config_store import get_collection, save_collection
    from src.db import connect, save_profile, upsert_job
    from src.settings import reload_config

    set_tenant_user_id(1)
    save_collection("matching", {**get_collection("matching", user_id=1), "scoring_mode": "grounded"}, user_id=1)
    reload_config()
    save_profile(RESUME, "cv.pdf", {}, None, user_id=1)
    upsert_job({"url": "https://x.test/j", "title": "Backend Engineer", "company": "Acme", "location": "Remote"}, user_id=1)
    with connect() as conn:
        conn.execute("UPDATE catalog_jobs SET description_full=?", ("Python and Go services. " * 40,))
        return conn.execute("SELECT id FROM user_jobs").fetchone()["id"]


def _run(job_id, gate_returns, **config):
    from src import matcher

    result = _queueable_result()
    gate = mock.Mock(side_effect=lambda j, cc, r: gate_returns(r))
    with mock.patch.object(matcher, "grounded_match", return_value=result), mock.patch.object(
        matcher, "gate_queue_candidate", gate
    ), mock.patch.object(matcher, "is_job_eligible", return_value=(True, "")):
        matcher.match_job(job_id, user_id=1)
    return gate


def test_a_would_be_candidate_goes_through_the_gate_and_is_queued_when_it_passes(job):
    from src.db import get_job

    gate = _run(job, lambda r: (False, "", r))
    gate.assert_called_once()
    assert gate.call_args.args[1] == "ET"  # the candidate's country comes from the resume
    assert get_job(job, 1)["status"] == "queued"


def test_a_blocked_role_is_skipped_with_the_gate_as_the_reason_and_not_queued(job):
    from src.db import get_job

    _run(job, lambda r: (True, "Not open to a candidate in Ethiopia: hired within the United States", r))
    saved = get_job(job, 1)
    assert saved["status"] == "skipped" and saved["classified_by"] == "eligibility_model"
    assert "Ethiopia" in saved["match_summary"] and "not queued" in saved["match_summary"]


def test_the_gate_can_be_switched_off(job):
    from src.config_store import get_collection, save_collection
    from src.db import get_job
    from src.settings import reload_config

    save_collection("matching", {**get_collection("matching", user_id=1), "verify_eligibility": False}, user_id=1)
    reload_config()
    gate = _run(job, lambda r: (True, "would block", r))
    gate.assert_not_called()
    assert get_job(job, 1)["status"] == "queued"


def test_a_role_that_would_not_be_queued_anyway_is_not_sent_to_the_model(job):
    from src import matcher

    weak = _queueable_result().model_copy(update={"overall_score": 40, "recommendation": "skip"})
    gate = mock.Mock()
    with mock.patch.object(matcher, "grounded_match", return_value=weak), mock.patch.object(
        matcher, "gate_queue_candidate", gate
    ), mock.patch.object(matcher, "is_job_eligible", return_value=(True, "")):
        matcher.match_job(job, user_id=1)
    gate.assert_not_called()  # no extra model call for roles that fail on score
