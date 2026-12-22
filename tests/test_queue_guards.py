"""Queue guards: untrusted judging and non-engineering titles never auto-queue."""

from __future__ import annotations

import unittest

from src.ats import (
    CategoryScore,
    JobMatchResult,
    is_non_engineering_title,
    is_unreliable_judging,
    should_queue,
)


def _result(**overrides) -> JobMatchResult:
    base = dict(
        overall_score=90,
        skill_match=CategoryScore(score=35, max=40, evidence=""),
        experience_match=CategoryScore(score=30, max=35, evidence=""),
        role_fit=CategoryScore(score=25, max=25, evidence=""),
        recommendation="apply",
    )
    base.update(overrides)
    return JobMatchResult(**base)


class UnreliableJudgingTests(unittest.TestCase):
    def test_clean_result_queues(self):
        self.assertEqual(should_queue(_result(), 70), (True, "queued"))

    def test_retrieval_fallback_is_not_queued(self):
        r = _result(warnings=["Requirement judging fell back to retrieval only (boom)."])
        ok, reason = should_queue(r, 70)
        self.assertFalse(ok)
        self.assertIn("Needs review", reason)

    def test_heuristic_extraction_is_not_queued(self):
        r = _result(warnings=["Requirements extracted without a model (bullet heuristics)."])
        self.assertFalse(should_queue(r, 70)[0])

    def test_thin_requirement_extraction_is_not_queued(self):
        r = _result(warnings=["Too few requirements extracted (2 < 4) to trust a grounded score."])
        queued, reason = should_queue(r, 70)
        self.assertFalse(queued)
        self.assertIn("Needs review", reason)

    def test_unrelated_warning_does_not_block(self):
        self.assertTrue(should_queue(_result(warnings=["Only 42% of required items covered"]), 70)[0])
        self.assertFalse(is_unreliable_judging([]))


class NonEngineeringTitleTests(unittest.TestCase):
    def test_flags_non_engineering(self):
        for title in ("Freelance Copywriter", "Freelance Writer", "Federal Account Manager Client Relationships",
                      "Sales Development Rep", "Clinical Implementation Manager",
                      "Senior Accountant", "Product Manager - Auth", "Head of Ecosystem",
                      "Product Designer", "Talent Partner"):
            self.assertTrue(is_non_engineering_title(title), title)

    def test_keeps_engineering(self):
        for title in ("Senior Software Engineer", "Technical Writer Engineer", "Sales Engineer",
                      "Backend Developer", "Platform Engineer (Remote)", "Head of Engineering",
                      "Senior Software Engineer, Payments"):
            self.assertFalse(is_non_engineering_title(title), title)


if __name__ == "__main__":
    unittest.main()
