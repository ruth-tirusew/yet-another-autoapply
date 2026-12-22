"""Regression tests for src/hiring_agent_bridge.py::resume_to_text.

Covers a real bug: the LLM-generated "generalized" resume variant
(src/coaching/generalize_profile.py::build_general_resume) sometimes returns
`skills` as a flat list of strings (e.g. ["Python", "Go"]) instead of JSON
Resume's expected [{"name": ..., "keywords": [...]}] shape. Feeding that
straight into hiring_agent's strict JSONResume(**resume) model raised a
Pydantic ValidationError, which made every match_job() call fail for any
posting scored against the general resume variant.
"""

from __future__ import annotations

import unittest
from datetime import date

from src.hiring_agent_bridge import (
    clamp_evaluation,
    computed_bonus,
    experience_facts,
    ground_evaluation,
    resolve_target_role,
    resume_to_text,
    unbullet_job_headers,
)


class ResumeToTextSkillsShapeTests(unittest.TestCase):
    def test_flat_string_skills_do_not_crash(self):
        resume = {
            "basics": {"name": "Test Candidate", "email": "test@example.com"},
            "skills": ["Python", "Go", "Kubernetes"],
        }
        text, github_text = resume_to_text(resume)
        self.assertIn("Test Candidate", text)

    def test_proper_skill_dicts_still_work(self):
        resume = {
            "basics": {"name": "Test Candidate"},
            "skills": [{"name": "Backend", "keywords": ["Python", "Go"]}],
        }
        text, _ = resume_to_text(resume)
        self.assertIn("Test Candidate", text)

    def test_missing_skills_field_still_works(self):
        resume = {"basics": {"name": "Test Candidate"}}
        text, _ = resume_to_text(resume)
        self.assertIn("Test Candidate", text)


if __name__ == "__main__":
    unittest.main()


class UnbulletJobHeadersTests(unittest.TestCase):
    def test_bulleted_job_header_becomes_plain_line(self):
        md = (
            "- Extended the Java core.\n"
            "- **Backend Developer · Rahove** Sep 2023 – Mar 2024 Addis Ababa\n"
            "- Built real-time features.\n"
        )
        out = unbullet_job_headers(md)
        self.assertIn("\n**Backend Developer · Rahove** Sep 2023 – Mar 2024", out)
        self.assertIn("- Extended the Java core.", out)
        self.assertIn("- Built real-time features.", out)

    def test_bullet_without_date_range_is_kept(self):
        md = "- **Reconciliation** closed a 20M ETB gap in 2024\n"
        self.assertEqual(unbullet_job_headers(md), md)


class ClampEvaluationTests(unittest.TestCase):
    def _evaluation(self, **scores):
        return {"scores": {k: {"score": v, "max": 99, "evidence": "x"} for k, v in scores.items()}}

    def test_scores_capped_at_rubric_max(self):
        out = clamp_evaluation(self._evaluation(production=40, technical_skills=-3))
        self.assertEqual(out["scores"]["production"], {"score": 35.0, "max": 35, "evidence": "x"})
        self.assertEqual(out["scores"]["technical_skills"]["score"], 0.0)

    def test_open_source_capped_when_all_repos_are_self_projects(self):
        github = {"projects": [{"project_type": "self_project"}] * 3}
        out = clamp_evaluation(self._evaluation(open_source=15), github)
        self.assertEqual(out["scores"]["open_source"]["score"], 8.0)

    def test_open_source_not_capped_with_real_contributions(self):
        github = {"projects": [{"project_type": "self_project"}, {"project_type": "open_source"}]}
        out = clamp_evaluation(self._evaluation(open_source=15), github)
        self.assertEqual(out["scores"]["open_source"]["score"], 15.0)


RESUME = {
    "basics": {
        "url": None,
        "profiles": [
            {"network": "GitHub", "url": "https://github.com/x"},
            {"network": "LinkedIn", "url": "https://linkedin.com/in/x"},
        ],
    },
    "work": [
        {"name": "Kifiya", "position": "Senior Backend Developer", "startDate": "2024-02", "endDate": "Present"},
        {"name": "Rahove", "position": "Backend Developer", "startDate": "2023-09", "endDate": "2024-03"},
        {"name": "Freelance / Contract Developer", "position": "Freelance", "startDate": "2021-06", "endDate": "Present"},
    ],
    "projects": [{"name": "Sleuth"}, {"name": "Reconciliation Engine"}],
}


class ExperienceFactsTests(unittest.TestCase):
    def test_salaried_years_exclude_freelance_and_merge_overlap(self):
        facts = experience_facts(RESUME, today=date(2026, 12, 22))
        self.assertIn("Salaried employment (merged, excludes freelance/contract): 3.2 years", facts)
        self.assertIn("including freelance/contract (merged): 5.5 years", facts)

    def test_no_dates_yields_nothing(self):
        self.assertEqual(experience_facts({"work": [{"name": "x"}]}), "")


class ResolveTargetRoleTests(unittest.TestCase):
    def test_precedence(self):
        self.assertEqual(resolve_target_role({"hiring_agent": {"target_role": "SRE"}}, RESUME), "SRE")
        self.assertEqual(resolve_target_role({}, {"basics": {"label": "Platform Eng"}}), "Platform Eng")
        self.assertEqual(resolve_target_role({}, RESUME), "Senior Backend Developer")
        self.assertEqual(resolve_target_role({}, {}), "")


class ComputedBonusTests(unittest.TestCase):
    def test_null_portfolio_url_earns_nothing_and_linkedin_is_one_point(self):
        self.assertEqual(computed_bonus(RESUME, "plain text")["total"], 1.0)

    def test_portfolio_url_earns_two(self):
        resume = {**RESUME, "basics": {**RESUME["basics"], "url": "https://me.dev"}}
        self.assertEqual(computed_bonus(resume, "")["total"], 3.0)

    def test_gsoc_only_when_in_input(self):
        self.assertEqual(computed_bonus(RESUME, "Google Summer of Code 2022")["total"], 6.0)


class GroundEvaluationTests(unittest.TestCase):
    def _evaluation(self):
        return {
            "scores": {
                "open_source": {
                    "score": 4.0,
                    "max": 20,
                    "evidence": "Only personal repos. Hacktoberfest is mentioned in the summary.",
                },
                "self_projects": {
                    "score": 12.0,
                    "max": 25,
                    "evidence": "Sleuth has 0 stars and 0 forks. The tests are thorough.",
                },
            },
            "bonus_points": {"total": 4.0, "breakdown": "+3 LinkedIn, +1 portfolio"},
            "deductions": {"total": 5.0, "reasons": "-5 points: no external open source contributions."},
            "key_strengths": ["Quantified impact", "Hacktoberfest participation"],
            "areas_for_improvement": ["Contribute to open source"],
        }

    def test_removes_ungrounded_claims_and_recomputes_bonus(self):
        github = {"projects": [{"name": "derba-fo", "project_type": "self_project"}]}
        out = ground_evaluation(self._evaluation(), RESUME, "resume text", github)
        self.assertEqual(out["scores"]["open_source"]["evidence"], "Only personal repos.")
        self.assertEqual(out["scores"]["self_projects"]["evidence"], "The tests are thorough.")
        self.assertEqual(out["key_strengths"], ["Quantified impact"])
        self.assertEqual(out["bonus_points"]["total"], 1.0)
        self.assertTrue(any("Hacktoberfest" in w for w in out["grounding_warnings"]))
        self.assertTrue(any("Sleuth" in w for w in out["grounding_warnings"]))

    def test_keeps_claims_the_input_supports(self):
        out = ground_evaluation(self._evaluation(), RESUME, "Hacktoberfest 2022", {})
        self.assertIn("Hacktoberfest", out["scores"]["open_source"]["evidence"])

    def test_open_source_deduction_dropped_when_all_repos_personal(self):
        github = {"projects": [{"name": "derba-fo", "project_type": "self_project"}]}
        out = ground_evaluation(self._evaluation(), RESUME, "resume text", github)
        self.assertEqual(out["deductions"]["total"], 0.0)

    def test_open_source_deduction_kept_with_real_contributions(self):
        github = {"projects": [{"name": "derba-fo", "project_type": "open_source"}]}
        out = ground_evaluation(self._evaluation(), RESUME, "resume text", github)
        self.assertEqual(out["deductions"]["total"], 5.0)

    def test_empty_evidence_gets_placeholder(self):
        ev = {"scores": {"open_source": {"score": 1, "max": 20, "evidence": "Hacktoberfest only."}},
              "deductions": {"total": 0, "reasons": ""}}
        out = ground_evaluation(ev, RESUME, "text", {})
        self.assertTrue(out["scores"]["open_source"]["evidence"])
