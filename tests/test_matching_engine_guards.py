"""Engine guards: thin requirement extraction must not yield a trusted score."""

from __future__ import annotations

from types import SimpleNamespace

from src.ats import should_queue
from src.matching.engine import grounded_match
from src.matching.models import Requirement, RequirementSet


def _context():
    retriever = SimpleNamespace(retrieve=lambda reqs, job_key="": {}, warning="", backend="lexical")
    return SimpleNamespace(
        warnings=[],
        allow_llm=False,
        retriever=retriever,
        candidate_summary="",
        model="",
        candidate_years=5.0,
        candidate_seniority="senior",
        threshold=70,
        role_fit_min=15,
        seniority_levels=["junior", "mid", "senior", "lead", "director"],
    )


def _req_set(n: int) -> RequirementSet:
    return RequirementSet(
        requirements=[Requirement(id=f"r{i}", text=f"requirement {i}", kind="must") for i in range(n)],
        seniority="senior",
        engine="llm",
    )


def _match(n_requirements: int, title: str, cfg: dict | None = None):
    return grounded_match(
        {"id": 1, "title": title},
        {},
        user_id=1,
        cfg=cfg or {"matching": {}},
        context=_context(),
        req_set=_req_set(n_requirements),
    )


def test_two_requirements_are_flagged_and_not_queued():
    result = _match(2, "Senior Backend Engineer")
    assert any("Too few requirements" in w for w in result.warnings)
    queued, _ = should_queue(result, 70)
    assert not queued


def test_enough_requirements_are_not_flagged():
    result = _match(6, "Senior Backend Engineer")
    assert not any("Too few requirements" in w for w in result.warnings)


def test_minimum_is_configurable():
    result = _match(2, "Senior Backend Engineer", cfg={"matching": {"min_requirements": 2}})
    assert not any("Too few requirements" in w for w in result.warnings)


def test_non_engineering_title_gets_zero_role_fit_and_skip():
    result = _match(8, "Senior Accountant")
    assert result.role_fit.score == 0
    assert result.recommendation == "skip"
