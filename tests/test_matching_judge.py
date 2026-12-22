"""Requirement judging: citation validation, fallbacks, and lexical verdicts."""

from __future__ import annotations

import unittest
from unittest import mock

from src.matching.judge import judge_requirements, lexical_verdicts
from src.matching.models import Requirement, ResumeChunk

REQUIREMENTS = [
    Requirement(id="r1", text="Experience with Kubernetes", kind="must"),
    Requirement(id="r2", text="Go programming", kind="nice"),
]

CHUNK = ResumeChunk(id="work-0", kind="work", ref="Backend @ Acme", text="Ran Kubernetes clusters")
RETRIEVED = {"r1": [(CHUNK, 0.8)], "r2": []}


def _response(verdicts):
    return {"verdicts": verdicts}


class JudgeTests(unittest.TestCase):
    def _judge(self, response):
        # Patched where judge.py looks the names up (it imports them at
        # module level), not where src.llm/src.config_store define them —
        # see the mock.patch docs on "where to patch".
        with mock.patch("src.matching.judge.chat_json", return_value=response), mock.patch(
            "src.matching.judge.get_merged_config", return_value={"quality_model": "test-model"}
        ):
            return judge_requirements(REQUIREMENTS, RETRIEVED)

    def test_cited_verdict_is_kept_with_its_evidence(self):
        verdicts = self._judge(
            _response(
                [
                    {
                        "id": "r1",
                        "verdict": "met",
                        "confidence": 0.9,
                        "evidence": [{"chunk_id": "work-0", "quote": "Ran Kubernetes clusters"}],
                        "note": "direct match",
                    },
                    {"id": "r2", "verdict": "missing", "confidence": 0.9, "evidence": []},
                ]
            )
        )
        by_id = {v.id: v for v in verdicts}
        self.assertEqual(by_id["r1"].verdict, "met")
        self.assertEqual(by_id["r1"].evidence[0].ref, "Backend @ Acme")
        self.assertEqual(by_id["r2"].verdict, "missing")

    def test_met_without_a_valid_citation_is_downgraded(self):
        verdicts = self._judge(
            _response([{"id": "r1", "verdict": "met", "confidence": 1.0, "evidence": []}])
        )
        by_id = {v.id: v for v in verdicts}
        self.assertEqual(by_id["r1"].verdict, "partial")
        self.assertIn("downgraded", by_id["r1"].note)

    def test_citation_of_a_chunk_that_was_never_shown_is_dropped(self):
        verdicts = self._judge(
            _response(
                [
                    {
                        "id": "r1",
                        "verdict": "met",
                        "evidence": [{"chunk_id": "work-99", "quote": "invented"}],
                    }
                ]
            )
        )
        by_id = {v.id: v for v in verdicts}
        self.assertEqual(by_id["r1"].evidence, [])
        self.assertEqual(by_id["r1"].verdict, "partial")

    def test_requirement_with_no_verdict_returned_defaults_to_missing(self):
        verdicts = self._judge(_response([{"id": "r1", "verdict": "met",
                                           "evidence": [{"chunk_id": "work-0", "quote": "k8s"}]}]))
        by_id = {v.id: v for v in verdicts}
        self.assertEqual(by_id["r2"].verdict, "missing")
        self.assertIn("no verdict", by_id["r2"].note)

    def test_unknown_verdict_string_is_treated_as_missing(self):
        verdicts = self._judge(_response([{"id": "r1", "verdict": "probably?"}]))
        self.assertEqual({v.id: v for v in verdicts}["r1"].verdict, "missing")

    def test_every_requirement_is_accounted_for(self):
        self.assertEqual(len(self._judge(_response([]))), len(REQUIREMENTS))


class LexicalVerdictTests(unittest.TestCase):
    def test_strong_retrieval_reads_as_met(self):
        verdicts = lexical_verdicts(REQUIREMENTS, {"r1": [(CHUNK, 0.9)], "r2": []})
        self.assertEqual(verdicts[0].verdict, "met")
        self.assertEqual(verdicts[0].evidence[0].chunk_id, "work-0")

    def test_weak_retrieval_reads_as_partial(self):
        self.assertEqual(lexical_verdicts(REQUIREMENTS, {"r1": [(CHUNK, 0.55)]})[0].verdict, "partial")
        self.assertEqual(lexical_verdicts(REQUIREMENTS, {"r1": [(CHUNK, 0.3)]})[0].verdict, "missing")

    def test_no_evidence_reads_as_missing(self):
        verdicts = lexical_verdicts(REQUIREMENTS, {"r1": [], "r2": []})
        self.assertTrue(all(v.verdict == "missing" for v in verdicts))
        self.assertTrue(all(v.evidence == [] for v in verdicts))


if __name__ == "__main__":
    unittest.main()


def test_judgement_tolerates_malformed_evidence_entries():
    from src.matching.judge import _JudgeResponse

    parsed = _JudgeResponse(
        verdicts=[
            {"id": "r1", "evidence": ["", "c3", {"chunk_id": "c4", "quote": "q"}]},
            {"id": "r2", "evidence": ""},
            {"id": "r3", "evidence": None},
        ]
    )
    assert [e.chunk_id for e in parsed.verdicts[0].evidence] == ["c3", "c4"]
    assert parsed.verdicts[1].evidence == [] and parsed.verdicts[2].evidence == []


def test_dedicated_judge_model_is_pinned_for_judge_calls_only():
    from src.llm.factory import get_pinned_model

    seen = []

    def fake_chat_json(*args, **kwargs):
        seen.append(get_pinned_model())
        return _response([])

    cfg = {
        "quality_model": "test-model",
        "matching": {"judge_provider": "anthropic", "judge_model": "claude-haiku-5-5"},
    }
    with mock.patch("src.matching.judge.chat_json", side_effect=fake_chat_json), mock.patch(
        "src.matching.judge.get_merged_config", return_value=cfg
    ):
        judge_requirements(REQUIREMENTS, RETRIEVED)

    assert seen == [("anthropic", "claude-haiku-5-5")]
    assert get_pinned_model() is None


def test_judge_output_budget_defaults_and_is_configurable():
    from src.matching.judge import JUDGE_NUM_PREDICT

    for matching, expected in (({}, JUDGE_NUM_PREDICT), ({"judge_num_predict": 3000}, 3000)):
        cfg = {"quality_model": "m", "matching": matching}
        with mock.patch("src.matching.judge.chat_json", return_value=_response([])) as chat_json, mock.patch(
            "src.matching.judge.get_merged_config", return_value=cfg
        ):
            judge_requirements(REQUIREMENTS, RETRIEVED)
        assert chat_json.call_args.kwargs["num_predict"] == expected


class LexicalThresholdTests(unittest.TestCase):
    def test_typical_similarity_is_not_enough_to_call_a_requirement_met(self):
        # A median technical chunk scores ~0.58 against almost any requirement.
        self.assertEqual(lexical_verdicts(REQUIREMENTS, {"r1": [(CHUNK, 0.58)]})[0].verdict, "partial")
        self.assertEqual(lexical_verdicts(REQUIREMENTS, {"r1": [(CHUNK, 0.72)]})[0].verdict, "met")
