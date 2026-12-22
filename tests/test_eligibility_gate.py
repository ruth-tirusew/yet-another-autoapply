"""The model-backed eligibility gate that runs before a role is queued."""

from __future__ import annotations

from unittest import mock

from src.ats import CategoryScore, JobMatchResult
from src.matching import eligibility_check as gate
from tests.web_helpers import auth_client  # noqa: F401

JOB = {"id": 1, "title": "Backend Engineer", "company": "Acme", "location": "Remote", "description_full": "We hire in the US only. " * 30}


def _result(warnings=()):
    cs = CategoryScore(score=20, max=40, evidence="")
    return JobMatchResult(overall_score=85, skill_match=cs, experience_match=cs, role_fit=cs, recommendation="apply",
                          engine="grounded", warnings=list(warnings))


def _model_says(answer, evidence=""):
    return mock.patch.object(gate, "chat_json", return_value={"eligible": answer, "evidence": evidence})


def test_a_clear_no_blocks_the_role_with_the_evidence():
    with _model_says("no", "hired within the United States"):
        blocked, reason, _ = gate.gate_queue_candidate(JOB, "ET", _result())
    assert blocked and "Ethiopia" in reason and "hired within the United States" in reason


def test_unclear_queues_but_adds_one_visible_flag():
    with _model_says("unclear"):
        blocked, _, result = gate.gate_queue_candidate(JOB, "ET", _result())
    assert not blocked and result.warnings == [gate.UNCONFIRMED_WARNING]


def test_a_clear_yes_adds_nothing():
    with _model_says("yes", "open worldwide"):
        blocked, _, result = gate.gate_queue_candidate(JOB, "ET", _result())
    assert not blocked and result.warnings == []


def test_an_explicit_worldwide_location_needs_no_model_call():
    with _model_says("no") as chat_json:
        blocked, _, result = gate.gate_queue_candidate({**JOB, "location": "Remote (worldwide)"}, "ET", _result())
    chat_json.assert_not_called()
    assert not blocked and result.warnings == []


def test_a_failed_check_never_decides_the_roles_fate():
    with mock.patch.object(gate, "chat_json", side_effect=RuntimeError("provider down")):
        blocked, _, result = gate.gate_queue_candidate(JOB, "ET", _result())
    assert not blocked and result.warnings == [gate.UNVERIFIED_WARNING]


def test_malformed_model_output_is_treated_as_unclear():
    for bad in ({"eligible": "maybe"}, {}, {"eligible": None}):
        with mock.patch.object(gate, "chat_json", return_value=bad):
            assert gate.verify_eligibility(JOB, "ET").eligible == "unclear"


def test_running_the_gate_twice_does_not_stack_warnings():
    with _model_says("unclear"):
        _, _, once = gate.gate_queue_candidate(JOB, "ET", _result())
        _, _, twice = gate.gate_queue_candidate(JOB, "ET", once)
    assert twice.warnings == [gate.UNCONFIRMED_WARNING]


def test_the_prompt_names_the_candidates_country():
    with _model_says("yes") as chat_json:
        gate.verify_eligibility(JOB, "ET")
    assert "Ethiopia" in chat_json.call_args.args[0]


def test_verify_queued_jobs_skips_blocked_flags_unclear_and_confirms_the_rest(auth_client):
    from src.db import connect, get_job, upsert_job

    ids = {}
    for name, loc in (("blocked", "Remote"), ("unclear", "Remote"), ("open", "Remote (worldwide)")):
        upsert_job({"url": f"https://x.test/{name}", "title": name, "company": "Acme", "location": loc}, user_id=1)
        with connect() as conn:
            cid = conn.execute("SELECT id FROM catalog_jobs WHERE url=?", (f"https://x.test/{name}",)).fetchone()["id"]
            conn.execute("UPDATE user_jobs SET status='queued', match_score=85, match_details=? WHERE catalog_job_id=?", (_result().model_dump_json(), cid))
            ids[name] = conn.execute("SELECT id FROM user_jobs WHERE catalog_job_id=?", (cid,)).fetchone()["id"]

    def fake_verify(job, country_code, **_):
        return gate.EligibilityVerdict(eligible="no" if job["title"] == "blocked" else "unclear", evidence="US only")

    # which words count as "worldwide" comes from the loaded config; pin it so the test does not depend on it
    with mock.patch.object(gate, "verify_eligibility", side_effect=fake_verify), mock.patch.object(
        gate, "says_worldwide", side_effect=lambda loc: "worldwide" in (loc or "").lower()
    ), mock.patch.object(gate, "load_resume", return_value={"basics": {"location": {"countryCode": "ET"}}}):
        outcomes = {j["title"]: j["outcome"] for j in gate.verify_queued_jobs(1)}

    assert outcomes == {"blocked": "skipped", "unclear": "flagged", "open": "confirmed open"}
    assert get_job(ids["blocked"], 1)["status"] == "skipped"
    assert get_job(ids["unclear"], 1)["status"] == "queued"
    assert get_job(ids["open"], 1)["status"] == "queued"
