"""The required-coverage threshold is configurable, and stored results can be re-queued under it."""

from __future__ import annotations

import json

from src.matching.models import Requirement, RequirementSet, RequirementVerdict
from src.matching.scoring import build_result, derive_recommendation
from tests.web_helpers import auth_client  # noqa: F401


def _verdicts(met: int, partial: int, missing: int) -> list[RequirementVerdict]:
    out: list[RequirementVerdict] = []
    for i, verdict in enumerate(["met"] * met + ["partial"] * partial + ["missing"] * missing):
        out.append(RequirementVerdict(id=f"r{i}", text=f"requirement {i}", kind="must", category="skill", verdict=verdict))
    return out


def _role_fit(score=25):
    from src.ats import CategoryScore

    return CategoryScore(score=score, max=25, evidence="")


def test_coverage_threshold_decides_skip_versus_apply():
    verdicts = _verdicts(met=2, partial=4, missing=4)  # (2 + 4 * 0.5) / 10 = 40% coverage
    strict, why = derive_recommendation(overall=80, verdicts=verdicts, role_fit=_role_fit(), threshold=70, role_fit_min=15)
    relaxed, _ = derive_recommendation(
        overall=80, verdicts=verdicts, role_fit=_role_fit(), threshold=70, role_fit_min=15, must_coverage_min=0.4
    )
    assert strict == "skip" and "40%" in why and relaxed == "apply"


def test_build_result_passes_the_threshold_through():
    req_set = RequirementSet(requirements=[Requirement(id=f"r{i}", text=f"r{i}", kind="must") for i in range(10)], seniority="senior")
    kwargs = dict(verdicts=_verdicts(2, 4, 4), req_set=req_set, candidate_years=6.0, candidate_seniority="senior",
                  job_title="Backend Engineer", threshold=40, role_fit_min=15)
    assert build_result(**kwargs).recommendation == "skip"
    assert build_result(**kwargs, must_coverage_min=0.4).recommendation in ("apply", "maybe")


def test_the_default_threshold_is_unchanged_at_fifty_percent():
    verdicts = _verdicts(met=3, partial=4, missing=3)  # 50%
    rec, _ = derive_recommendation(overall=80, verdicts=verdicts, role_fit=_role_fit(), threshold=70, role_fit_min=15)
    assert rec == "apply"


def _store_scored_job(url: str, title: str, location: str, met: int, partial: int, missing: int) -> int:
    from src.ats import JobMatchResult
    from src.db import connect, upsert_job

    upsert_job({"url": url, "title": title, "company": "Acme", "location": location}, user_id=1)
    verdicts = _verdicts(met, partial, missing)
    result = JobMatchResult(
        overall_score=79, skill_match=_role_fit(20), experience_match=_role_fit(25), role_fit=_role_fit(25),
        recommendation="skip", engine="grounded", requirements=verdicts,
        warnings=["Only 40% of required items covered"],
    )
    with connect() as conn:
        conn.execute(
            "UPDATE user_jobs SET status='scored', match_score=79, match_details=? "
            "WHERE catalog_job_id=(SELECT id FROM catalog_jobs WHERE url=?)",
            (result.model_dump_json(), url),
        )
        return conn.execute(
            "SELECT uj.id FROM user_jobs uj JOIN catalog_jobs cj ON cj.id=uj.catalog_job_id WHERE cj.url=?", (url,)
        ).fetchone()["id"]


def _set_coverage_min(value: float) -> None:
    from src.config_store import get_collection, save_collection
    from src.settings import reload_config
    from src.tenant import set_tenant_user_id

    set_tenant_user_id(1)
    save_collection("matching", {**get_collection("matching", user_id=1), "must_coverage_min": value}, user_id=1)
    reload_config()


def test_requeue_applies_the_new_threshold_to_stored_results_without_model_calls(auth_client):
    from src.db import get_job
    from src.matching.requeue import requeue_scored_jobs

    near = _store_scored_job("https://x.test/near", "Backend Engineer", "Remote", 2, 4, 4)
    far = _store_scored_job("https://x.test/far", "Backend Engineer", "Remote", 1, 2, 7)

    _set_coverage_min(0.5)
    assert requeue_scored_jobs(1) == []  # nothing changes under the default rule

    _set_coverage_min(0.4)
    assert [c["id"] for c in requeue_scored_jobs(1, dry_run=True)] == [near]
    assert get_job(near, 1)["status"] == "scored"  # dry run writes nothing

    assert [c["id"] for c in requeue_scored_jobs(1)] == [near]
    queued = get_job(near, 1)
    assert queued["status"] == "queued"
    assert not any("required items covered" in w for w in json.loads(queued["match_details"])["warnings"])
    assert get_job(far, 1)["status"] == "scored"


def test_requeue_never_queues_a_role_the_candidate_cannot_take(auth_client):
    from src.db import get_job
    from src.matching.requeue import requeue_scored_jobs

    us_only = _store_scored_job("https://x.test/us", "Backend Engineer", "Remote - USA", 2, 4, 4)
    accountant = _store_scored_job("https://x.test/acc", "Senior Accountant", "Remote", 2, 4, 4)
    _set_coverage_min(0.4)

    assert requeue_scored_jobs(1) == []
    assert get_job(us_only, 1)["status"] == "scored" and get_job(accountant, 1)["status"] == "scored"
