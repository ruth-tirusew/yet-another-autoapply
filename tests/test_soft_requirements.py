"""Attitude and personality statements are not requirements a CV can answer."""

from __future__ import annotations

from unittest import mock

import pytest

from src.matching import requirements as req_mod
from src.matching.models import Requirement, RequirementSet
from src.matching.requirements import _ExtractedRequirement, _normalize, is_soft_requirement, without_soft


@pytest.mark.parametrize(
    "text, terms, category",
    [
        ("Positive attitude, sense of humor and creativity", [], "skill"),
        ("Strong communication skills", [], "other"),
        ("Excellent written and verbal communication", [], "skill"),
        ("Pragmatic, proactive and happy to take ownership.", [], "skill"),
        ("Self-starter who thrives in a fast-paced environment", [], "other"),
        ("Passionate about building great products", [], "skill"),
    ],
)
def test_attitude_statements_are_soft(text, terms, category):
    assert is_soft_requirement(text, terms, category)


@pytest.mark.parametrize(
    "text, terms, category",
    [
        ("Passionate about distributed systems and Kafka", ["kafka"], "skill"),  # names a technology
        ("Data-driven decision making", [], "skill"),
        ("Take ownership of the service lifecycle", [], "responsibility"),  # what the role does
        ("Experience with Python and AWS", ["python", "aws"], "skill"),
        ("5+ years of backend engineering experience in production environments", [], "experience"),
        ("Bachelor's degree, with strong communication skills", [], "education"),
        ("Design and run ETL pipelines " + "that feed dashboards used for risk monitoring " * 6 + "with a passion for quality", [], "skill"),
    ],
)
def test_technical_or_long_requirements_are_kept(text, terms, category):
    assert not is_soft_requirement(text, terms, category)


def test_soft_requirements_never_take_a_slot_under_the_cap():
    items = [_ExtractedRequirement(text="Positive attitude and creativity", category="skill")]
    items += [_ExtractedRequirement(text=f"Experience with technology number {i}", category="skill", terms=[f"t{i}"]) for i in range(req_mod.MAX_REQUIREMENTS)]
    out = _normalize(items)
    assert len(out) == req_mod.MAX_REQUIREMENTS
    assert all("attitude" not in r.text.lower() for r in out)
    assert [r.id for r in out] == [f"r{i}" for i in range(1, req_mod.MAX_REQUIREMENTS + 1)]


def test_without_soft_drops_and_renumbers_and_leaves_clean_sets_alone():
    reqs = [
        Requirement(id="r1", text="Python", kind="must", terms=["python"]),
        Requirement(id="r2", text="Sense of humor", kind="must"),
        Requirement(id="r3", text="PostgreSQL", kind="must", terms=["postgresql"]),
    ]
    dirty = RequirementSet(requirements=reqs, seniority="senior")
    cleaned = without_soft(dirty)
    assert [(r.id, r.text) for r in cleaned.requirements] == [("r1", "Python"), ("r2", "PostgreSQL")]
    assert cleaned.seniority == "senior"

    clean = RequirementSet(requirements=[reqs[0], reqs[2]])
    assert without_soft(clean) is clean


def test_sets_cached_before_the_rule_are_cleaned_on_load():
    job = {"id": 5, "catalog_job_id": 5, "title": "Engineer", "description_full": "x" * 600}
    cached = RequirementSet(
        requirements=[Requirement(id="r1", text="Go", kind="must", terms=["go"]), Requirement(id="r2", text="Positive attitude", kind="must")]
    )
    with mock.patch.object(req_mod, "load_cached", return_value=cached), mock.patch.object(req_mod, "llm_extract") as llm:
        result = req_mod.extract_requirements(job)
    llm.assert_not_called()
    assert [r.text for r in result.requirements] == ["Go"]


def test_a_cached_set_made_only_of_soft_items_is_re_extracted():
    job = {"id": 5, "catalog_job_id": 5, "title": "Engineer", "description_full": "x" * 600}
    cached = RequirementSet(requirements=[Requirement(id="r1", text="Positive attitude", kind="must")])
    fresh = RequirementSet(requirements=[Requirement(id="r1", text="Go", kind="must", terms=["go"])])
    with mock.patch.object(req_mod, "load_cached", return_value=cached), mock.patch.object(
        req_mod, "llm_extract", return_value=fresh
    ) as llm, mock.patch.object(req_mod, "save_cached"):
        result = req_mod.extract_requirements(job)
    llm.assert_called_once()
    assert [r.text for r in result.requirements] == ["Go"]
