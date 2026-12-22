"""A provider out of quota must not turn into a made-up score or a retired job."""

from __future__ import annotations

from types import SimpleNamespace
from unittest import mock

import pytest
import requests

from src.llm.errors import LLMQuotaError
from src.llm.providers import retry
from src.matching import requirements as req_mod
from src.matching.engine import grounded_match
from src.matching.models import Requirement, RequirementSet


def _response(status: int, headers: dict | None = None) -> requests.Response:
    resp = requests.Response()
    resp.status_code = status
    resp.headers.update(headers or {})
    resp._content = b'{"error": "rate limit"}'
    return resp


def test_a_429_with_a_long_wait_is_a_quota_error_immediately():
    # A Retry-After beyond the cap means a daily quota, so fail fast instead of sleeping.
    with mock.patch.object(retry.requests, "post", return_value=_response(429, {"retry-after": "5000"})) as post:
        with pytest.raises(LLMQuotaError):
            retry.post_with_retry("http://x", headers={}, json={})
    assert post.call_count == 1


def test_a_429_that_survives_every_retry_is_a_quota_error():
    with mock.patch.object(retry.requests, "post", return_value=_response(429, {"retry-after": "0"})), mock.patch.object(
        retry.time, "sleep"
    ):
        with pytest.raises(LLMQuotaError):
            retry.post_with_retry("http://x", headers={}, json={})


def test_a_quota_error_is_still_an_http_error_but_a_500_is_not_one():
    assert issubclass(LLMQuotaError, requests.HTTPError)
    with mock.patch.object(retry.requests, "post", return_value=_response(500)), mock.patch.object(retry.time, "sleep"):
        with pytest.raises(requests.HTTPError) as err:
            retry.post_with_retry("http://x", headers={}, json={})
    assert not isinstance(err.value, LLMQuotaError)


def _ctx():
    return SimpleNamespace(
        warnings=[], allow_llm=True, cv_text=None,
        retriever=SimpleNamespace(retrieve=lambda reqs, job_key="": {}, warning="", backend="lexical"),
        candidate_summary="", model="m", candidate_years=5.0, candidate_seniority="senior",
        threshold=70, role_fit_min=15, seniority_levels=["junior", "mid", "senior", "lead"],
    )


def _req_set():
    return RequirementSet(
        requirements=[Requirement(id=f"r{i}", text=f"requirement {i}", kind="must") for i in range(6)],
        seniority="senior", engine="llm",
    )


def test_the_judge_quota_error_is_not_answered_with_keyword_matching():
    with mock.patch("src.matching.engine.judge_mod.judge_requirements", side_effect=LLMQuotaError("429")):
        with pytest.raises(LLMQuotaError):
            grounded_match({"id": 1, "title": "Backend Engineer"}, {}, user_id=1, cfg={"matching": {}},
                           context=_ctx(), req_set=_req_set())


def test_any_other_judge_failure_still_degrades_to_keyword_matching_with_a_warning():
    with mock.patch("src.matching.engine.judge_mod.judge_requirements", side_effect=RuntimeError("boom")):
        result = grounded_match({"id": 1, "title": "Backend Engineer"}, {}, user_id=1, cfg={"matching": {}},
                                context=_ctx(), req_set=_req_set())
    assert any("fell back to retrieval only" in w for w in result.warnings)


def test_extraction_quota_error_propagates_but_other_errors_fall_back_to_heuristics():
    job = {"id": 9, "catalog_job_id": 9, "title": "Engineer", "description_full": "- Python\n- Go\n- SQL\n" * 10}
    with mock.patch.object(req_mod, "llm_extract", side_effect=LLMQuotaError("429")):
        with pytest.raises(LLMQuotaError):
            req_mod.extract_requirements(job, force=True)
    with mock.patch.object(req_mod, "llm_extract", side_effect=RuntimeError("boom")):
        assert req_mod.extract_requirements(job, force=True).engine == "heuristic"


def test_matcher_stops_on_quota_without_counting_an_attempt_or_touching_the_job(capsys):
    from src import matcher

    jobs = [{"id": 1, "title": "A"}, {"id": 2, "title": "B"}, {"id": 3, "title": "C"}]
    cfg = {"pipeline": {"match_workers": 1, "match_limit": 5}, "matching": {}}
    with mock.patch.object(matcher, "get_config", return_value=cfg), mock.patch.object(
        matcher, "reject_stale_postings", return_value={"rejected": 0}
    ), mock.patch.object(matcher, "select_matchable_jobs", return_value=(jobs, {"skipped_no_desc": 0, "skipped_vector": 0})), mock.patch.object(
        matcher, "match_job", side_effect=LLMQuotaError("429")
    ) as match_job, mock.patch.object(matcher, "_record_match_failure") as record_failure, mock.patch.object(
        matcher, "get_job", return_value=None
    ):
        stats = matcher.match_all(limit=5, user_id=1)

    assert stats["quota_stopped"] == 1 and stats["errors"] == 0 and stats["processed"] == 0
    assert match_job.call_count == 1  # the other two were never attempted
    record_failure.assert_not_called()  # no attempt counted: three would retire a good job
    assert "quota" in capsys.readouterr().out.lower()
