"""Cited evidence must trace to the real CV, not to model-written resume text."""

from __future__ import annotations

from unittest import mock

from src.matching.citations import CvText
from src.matching.judge import judge_requirements
from src.matching.models import Requirement, ResumeChunk

CV = CvText(
    "Senior Backend Developer, Kifiya Financial Technologies. Designed and built a GL-to-Fineract "
    "reconciliation platform in Go and SvelteKit. Implemented mTLS and Cloudflare edge routing. "
    "Skills: Python, SQL, Go, Java, PostgreSQL, MongoDB, Redis, RabbitMQ, Docker."
)

REQS = [Requirement(id="r1", text="Production Go experience", kind="must")]
REAL = ResumeChunk(id="work-0", kind="work", ref="Backend @ Kifiya", text="Built a GL-to-Fineract reconciliation platform in Go")
FLUFF = ResumeChunk(
    id="summary", kind="summary", ref="Profile summary",
    text="Strong skills in data transformation, workflow automation, and system observability.",
)
RETRIEVED = {"r1": [(REAL, 0.9), (FLUFF, 0.8)]}


def _judge(verdict, evidence, cv_text=CV):
    reply = {"verdicts": [{"id": "r1", "verdict": verdict, "confidence": 0.9, "evidence": evidence, "note": "n"}]}
    with mock.patch("src.matching.judge.chat_json", return_value=reply), mock.patch(
        "src.matching.judge.get_merged_config", return_value={"quality_model": "m"}
    ):
        return judge_requirements(REQS, RETRIEVED, cv_text=cv_text)[0]


def test_supports_verbatim_paraphrase_and_rejects_invented_claims():
    assert CV.supports("Designed and built a GL-to-Fineract reconciliation platform in Go and SvelteKit")
    assert CV.supports("built a reconciliation platform for Fineract in Go and SvelteKit")  # paraphrase
    assert not CV.supports("Strong skills in data transformation, workflow automation, and system observability")
    assert not CV.supports("")
    assert CV.supports("RabbitMQ") and CV.supports("Go")  # short, but verbatim whole words in the CV
    assert not CV.supports("ongo")  # inside "MongoDB" is not a mention of it
    assert not CV.supports("Rust")
    assert not CV.supports("Kubernetes and Terraform")  # short and not in the CV; too few words to pass loosely


def test_met_with_verified_evidence_is_kept():
    v = _judge("met", [{"chunk_id": "work-0", "quote": "built a GL-to-Fineract reconciliation platform in Go"}])
    assert v.verdict == "met" and len(v.evidence) == 1


def test_met_resting_only_on_invented_text_drops_to_partial():
    v = _judge("met", [{"chunk_id": "summary", "quote": "Strong skills in data transformation, workflow automation, and system observability."}])
    assert v.verdict == "partial" and v.evidence == []
    assert "not found in your CV" in v.note


def test_partial_resting_only_on_invented_text_drops_to_missing():
    v = _judge("partial", [{"chunk_id": "summary", "quote": "Strong skills in data transformation, workflow automation, and system observability."}])
    assert v.verdict == "missing"


def test_mixed_evidence_keeps_the_verified_part_and_the_verdict():
    v = _judge(
        "met",
        [
            {"chunk_id": "work-0", "quote": "built a GL-to-Fineract reconciliation platform in Go"},
            {"chunk_id": "summary", "quote": "Strong skills in data transformation, workflow automation, and system observability."},
        ],
    )
    assert v.verdict == "met"
    assert [e.chunk_id for e in v.evidence] == ["work-0"]


def test_quote_missing_falls_back_to_chunk_text_which_is_also_checked():
    v = _judge("met", [{"chunk_id": "summary", "quote": ""}])  # quote defaults to the (invented) chunk text
    assert v.verdict == "partial"


def test_check_is_skipped_when_cv_text_is_unavailable():
    for unavailable in (None, CvText("")):
        v = _judge("met", [{"chunk_id": "summary", "quote": "Strong skills in data transformation, workflow automation."}], cv_text=unavailable)
        assert v.verdict == "met" and len(v.evidence) == 1
