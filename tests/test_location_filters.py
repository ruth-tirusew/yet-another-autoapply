"""Tests for job location parsing and eligibility."""

import unittest

from src.crawler.filters import candidate_country_code, is_job_eligible, is_worldwide, normalize_job
from src.crawler.location import candidate_matches_location, parse_job_location


class LocationParsingTests(unittest.TestCase):
    def test_remote_country_not_worldwide(self):
        for loc in (
            "Remote - Argentina",
            "Remote - Colombia",
            "Remote - Costa Rica",
            "Remote - Mexico",
        ):
            with self.subTest(location=loc):
                parsed = parse_job_location(loc)
                self.assertFalse(parsed.is_worldwide)
                self.assertIsNotNone(parsed.allowed_country_codes)
                self.assertFalse(is_worldwide(loc))

    def test_country_before_remote_not_worldwide(self):
        """"<Country> - Remote" / "<Country> (Remote)" is at least as common
        as "Remote - <Country>" on job boards, but was falling through to
        is_worldwide=True — silently dropping the restriction."""
        cases = {
            "United States (Remote)": {"US"},
            "United States - Remote": {"US"},
            "Canada - Remote (ON, AB, BC, or NS Only)": {"CA"},
            "Argentina - Remote": {"AR"},
            "Delhi, India - Remote": {"IN"},
        }
        for loc, expected in cases.items():
            with self.subTest(location=loc):
                parsed = parse_job_location(loc)
                self.assertFalse(parsed.is_worldwide)
                self.assertEqual(parsed.allowed_country_codes, frozenset(expected))
                self.assertFalse(is_worldwide(loc))

    def test_is_job_eligible_blocks_country_before_remote(self):
        job = {"location": "United States (Remote)", "description_full": ""}
        ok, reason = is_job_eligible(job, {"basics": {"location": {"countryCode": "ET"}}})
        self.assertFalse(ok)
        self.assertIn("Restricted", reason)

    def test_bare_remote_country_not_worldwide(self):
        """"Remote <Country>" with no punctuation at all ("Remote US",
        "Remote Canada", "Remote India", ...) is one of the most common
        shapes on job boards and was still falling through to worldwide
        even after the dash/paren fix above."""
        cases = {
            "Remote US": {"US"},
            "Remote UK": {"GB"},
            "Remote Canada": {"CA"},
            "Remote Germany": {"DE"},
            "Remote India": {"IN"},
            "Ohio Remote": {"US"},
            "Ukraine Anywhere": {"UA"},
        }
        for loc, expected in cases.items():
            with self.subTest(location=loc):
                parsed = parse_job_location(loc)
                self.assertFalse(parsed.is_worldwide)
                self.assertEqual(parsed.allowed_country_codes, frozenset(expected))

    def test_bare_city_and_region_words_resolve(self):
        """Bare cities from this catalog's own postings, and region words
        like "Europe"/"LATAM" that aren't in the original EMEA-only region
        table, should resolve instead of silently passing as worldwide."""
        cases = {
            "Milano (Remote)": {"IT"},
            "Movable Ink - Toronto (Remote)": {"CA"},
            "Krakow/Remote within Poland": {"PL"},
            "Europe (Remote)": None,  # just assert non-worldwide + ET excluded below
        }
        for loc in cases:
            with self.subTest(location=loc):
                parsed = parse_job_location(loc)
                self.assertFalse(parsed.is_worldwide)
        # Ethiopia is EMEA but not part of the pure "Europe" region.
        europe = parse_job_location("Europe (Remote)")
        self.assertNotIn("ET", europe.allowed_country_codes)

    def test_anywhere_with_explicit_country_is_restricted(self):
        parsed = parse_job_location("Anywhere, USA")
        self.assertFalse(parsed.is_worldwide)
        self.assertEqual(parsed.allowed_country_codes, frozenset({"US"}))

    def test_ambiguous_state_abbreviation_is_not_misread_as_a_country(self):
        """"Chicago, IL or Remote" must not resolve IL to Israel — full
        state names are safe to trust, bare two-letter ones next to a city
        are not."""
        parsed = parse_job_location("Chicago, IL or Remote")
        self.assertIsNone(parsed.allowed_country_codes)

    def test_worldwide_remote_still_passes(self):
        for loc in ("Worldwide Remote", "Remote - Worldwide", "Anywhere"):
            with self.subTest(location=loc):
                self.assertTrue(is_worldwide(loc))

    def test_bare_remote_is_worldwide(self):
        self.assertTrue(is_worldwide("Remote"))
        self.assertTrue(is_worldwide("Fully Remote"))

    def test_candidate_country_match(self):
        parsed = parse_job_location("Remote - Mexico")
        ok, _ = candidate_matches_location(parsed, "MX")
        self.assertTrue(ok)
        ok, reason = candidate_matches_location(parsed, "ET")
        self.assertFalse(ok)
        self.assertIn("Restricted", reason)

    def test_multi_country_remote(self):
        parsed = parse_job_location("Remote - Mexico, Colombia")
        self.assertEqual(parsed.allowed_country_codes, frozenset({"MX", "CO"}))
        self.assertTrue(candidate_matches_location(parsed, "MX")[0])
        self.assertFalse(candidate_matches_location(parsed, "ET")[0])

    def test_is_job_eligible_blocks_wrong_country(self):
        job = {
            "location": "Remote - Argentina",
            "description_full": "Backend engineer role.",
        }
        resume = {"basics": {"location": {"countryCode": "ET"}}}
        eligible, reason = is_job_eligible(job, resume)
        self.assertFalse(eligible)
        self.assertIn("Restricted", reason)

    def test_is_job_eligible_allows_matching_country(self):
        job = {"location": "Remote - Argentina", "description_full": ""}
        resume = {"basics": {"location": {"countryCode": "AR"}}}
        eligible, _ = is_job_eligible(job, resume)
        self.assertTrue(eligible)

    def test_normalize_job_drops_country_restricted(self):
        job = normalize_job(
            source="test",
            title="Backend Engineer",
            company="Acme",
            url="https://example.com/jobs/1",
            location="Remote - Colombia",
        )
        self.assertIsNone(job)

    def test_candidate_country_code(self):
        resume = {"basics": {"location": {"countryCode": "et"}}}
        self.assertEqual(candidate_country_code(resume), "ET")

    def test_remote_region_expands_to_country_codes(self):
        cases = {
            "Remote (North America)": {"US", "CA", "MX"},
            "Remote - EMEA": {"ET", "GB", "DE"},
            "Remote (APAC)": {"IN", "AU", "JP"},
        }
        for loc, expected_subset in cases.items():
            with self.subTest(location=loc):
                parsed = parse_job_location(loc)
                self.assertFalse(parsed.is_worldwide)
                self.assertTrue(expected_subset.issubset(parsed.allowed_country_codes))

    def test_ethiopian_candidate_matches_emea_remote(self):
        parsed = parse_job_location("Remote (EMEA)")
        ok, reason = candidate_matches_location(parsed, "ET")
        self.assertTrue(ok)
        self.assertEqual(reason, "")

    def test_ethiopian_candidate_does_not_match_apac_or_north_america(self):
        for loc in ("Remote (APAC)", "Remote (North America)", "Remote - Asia-Pacific"):
            with self.subTest(location=loc):
                parsed = parse_job_location(loc)
                ok, reason = candidate_matches_location(parsed, "ET")
                self.assertFalse(ok)
                self.assertIn("Restricted", reason)

    def test_multi_office_listing_is_not_worldwide(self):
        loc = (
            "Amsterdam, Netherlands; Belgrade, Serbia; Berlin, Germany; "
            "Limassol, Cyprus; London, United Kingdom; Madrid, Spain; "
            "Munich, Germany; Paphos, Cyprus; Prague, Czech Republic; "
            "Remote, Germany; Warsaw, Poland; Yerevan, Armenia"
        )
        parsed = parse_job_location(loc)
        self.assertFalse(parsed.is_worldwide)
        self.assertIn("DE", parsed.allowed_country_codes)
        self.assertIn("CY", parsed.allowed_country_codes)
        ok, reason = candidate_matches_location(parsed, "ET")
        self.assertFalse(ok)
        self.assertIn("Restricted", reason)
        self.assertTrue(candidate_matches_location(parsed, "DE")[0])

    def test_multi_office_listing_with_us_state_tail_not_misread(self):
        loc = "San Francisco, CA; Remote"
        parsed = parse_job_location(loc)
        self.assertTrue(parsed.is_worldwide)


    def test_bare_office_city_is_not_worldwide(self):
        for loc in ("Zürich", "Cheltenham", "London (Shoreditch)", "Hybrid", "In-Office"):
            with self.subTest(location=loc):
                parsed = parse_job_location(loc)
                self.assertFalse(parsed.is_worldwide)
                self.assertFalse(is_worldwide(loc))

    def test_remote_in_other_languages_still_worldwide(self):
        self.assertTrue(is_worldwide("Remoto"))

    def test_us_state_qualifiers_are_us_restricted(self):
        for loc in ("Remote (Any State)", "Remote-MO", "Remote - TX"):
            with self.subTest(location=loc):
                parsed = parse_job_location(loc)
                self.assertFalse(is_worldwide(loc))
                self.assertEqual(parsed.allowed_country_codes, frozenset({"US"}))

    def test_description_country_header_restricts_a_bare_location(self):
        parsed = parse_job_location(
            "Brazil Sao Paulo - Remote", "Location: Brazil Sao Paulo - Remote\nCountry: Brazil\n\nJob"
        )
        self.assertFalse(parsed.is_worldwide)
        self.assertEqual(parsed.allowed_country_codes, frozenset({"BR"}))
        self.assertFalse(is_worldwide("Remote", "Country: United States of America\nJob"))


if __name__ == "__main__":
    unittest.main()
