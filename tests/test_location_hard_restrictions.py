"""Explicit US-person / based-in statements restrict a role even when the board says Worldwide."""

import unittest

from src.crawler.filters import is_job_eligible

ETHIOPIA = {"basics": {"location": {"countryCode": "ET"}}}
US = {"basics": {"location": {"countryCode": "US"}}}


def job(description, location="Worldwide", title="Software Engineer"):
    return {"title": title, "location": location, "description_full": description}


class HardRestrictionTests(unittest.TestCase):
    def test_hard_statements_exclude_a_non_us_candidate_despite_worldwide_tag(self):
        for text in (
            "Applicant must be a U.S. citizen, lawful permanent resident, or protected individual (ITAR).",
            "To conform to export regulations, you must be a U.S. Person.",
            "Must be able to obtain and maintain DHS EOD. DHS EOD requires U.S. Citizenship.",
            "Must be eligible to obtain and maintain a U.S. Secret security clearance.",
            "This role is remote and based in the U.S.",
            "Authorization to work in the USA",
            "This is a remote role open only to candidates who currently live in the United States.",
            "Fully remote in the United States or listed European countries.",
        ):
            with self.subTest(text=text):
                self.assertFalse(is_job_eligible(job(text), ETHIOPIA)[0])

    def test_us_candidate_is_unaffected(self):
        self.assertTrue(is_job_eligible(job("You must be a U.S. Person. ITAR applies."), US)[0])

    def test_based_in_bullet_restricts_to_that_country(self):
        text = "Requirements\n•   Based in Malaysia available to work remotely."
        self.assertFalse(is_job_eligible(job(text), ETHIOPIA)[0])

    def test_based_in_the_us_needs_a_requirement_lead_in(self):
        for text in (
            "If you are not based in the US, UK or Kenya, we will share a salary benchmark.",
            "If you are based in the U.S. please provide your zipcode.",
        ):
            with self.subTest(text=text):
                self.assertTrue(is_job_eligible(job(text), ETHIOPIA)[0])
        self.assertFalse(is_job_eligible(job("This position can be based in the US or Canada."), ETHIOPIA)[0])

    def test_company_blurb_is_not_a_restriction(self):
        text = "We are based in Berlin and hire people everywhere. Our customers are located in the US."
        self.assertTrue(is_job_eligible(job(text), ETHIOPIA)[0])

    def test_country_in_title_restricts(self):
        ok, why = is_job_eligible(job("Great role.", location="Remote", title="AI Engineer (France)"), ETHIOPIA)
        self.assertFalse(ok)
        self.assertIn("FR", why)

    def test_us_remote_in_title_restricts(self):
        self.assertFalse(is_job_eligible(job("Great role.", title="Senior Platform Engineer - US Remote"), ETHIOPIA)[0])
        self.assertTrue(is_job_eligible(job("Great role.", title="Senior Platform Engineer - US Remote"), US)[0])

    def test_residence_bullet_restricts(self):
        text = "Requirements\n\u2022 Residence in Poland, with a valid work authorization."
        self.assertFalse(is_job_eligible(job(text), ETHIOPIA)[0])

    def test_remote_in_title_is_not_a_country(self):
        self.assertTrue(is_job_eligible(job("Great role.", title="Backend Engineer (Remote)"), ETHIOPIA)[0])

    def test_plain_worldwide_job_still_eligible(self):
        self.assertTrue(is_job_eligible(job("Build APIs with Python and Postgres."), ETHIOPIA)[0])


if __name__ == "__main__":
    unittest.main()
