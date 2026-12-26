"""Tests for job location parsing and eligibility."""

import unittest

from src.crawler.filters import candidate_country_code, is_job_eligible, is_worldwide, normalize_job
from src.crawler.location import _unwrap_parens, candidate_matches_location, parse_job_location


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
        are not. A remote option beside a city is a restriction (it names no
        country the candidate could match), never Israel."""
        parsed = parse_job_location("Chicago, IL or Remote")
        self.assertNotIn("IL", parsed.allowed_country_codes)
        self.assertFalse(parsed.is_worldwide)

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
        self.assertFalse(parsed.is_worldwide)
        self.assertNotIn("IN", parsed.allowed_country_codes or ())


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


class DecoratedLocationTests(unittest.TestCase):
    """Boards wrap or append punctuation to a place: "-REMOTE, USA-", "(Europe*)".
    Those were parsed as unknown tokens, so country-restricted roles looked open
    to everyone and reached candidates they were closed to."""

    ETHIOPIA = "ET"

    def _eligible(self, location: str) -> bool:
        return candidate_matches_location(parse_job_location(location), self.ETHIOPIA)[0]

    def test_decorated_restrictions_exclude_an_ethiopian_candidate(self):
        for loc in (
            "-REMOTE, USA-",
            "100% Remote (Europe*)",
            "Remote - Europe*",
            "Remote - Americas",
            "Americas (Remote)",
            "Remote - LATAM",
        ):
            with self.subTest(location=loc):
                self.assertFalse(self._eligible(loc))

    def test_decoration_does_not_hide_the_country(self):
        self.assertEqual(parse_job_location("-REMOTE, USA-").allowed_country_codes, frozenset({"US"}))
        self.assertEqual(parse_job_location("Remote - USA +").allowed_country_codes, frozenset({"US"}))

    def test_americas_covers_north_and_latin_america_only(self):
        codes = parse_job_location("Remote - Americas").allowed_country_codes
        self.assertTrue({"US", "CA", "MX", "BR", "AR"} <= codes)
        self.assertFalse({"ET", "GB", "IN"} & codes)


    def test_a_location_wrapped_in_parentheses_keeps_its_restriction(self):
        """"(Remote - USA)" parsed as worldwide, and an Instacart role limited to
        four Canadian provinces was queued for a candidate in Ethiopia."""
        for loc in (
            "(Canada - Remote (ON, AB, BC, or NS Only))",
            "(Remote - USA)",
            "(Europe)",
            "(-REMOTE, USA-)",
        ):
            with self.subTest(location=loc):
                self.assertFalse(self._eligible(loc))
        self.assertEqual(
            parse_job_location("(Canada - Remote (ON, AB, BC, or NS Only))").allowed_country_codes,
            frozenset({"CA"}),
        )

    def test_wrapped_open_roles_and_partial_parentheses_are_unaffected(self):
        self.assertTrue(self._eligible("(Worldwide)"))
        self.assertTrue(self._eligible("(Remote)"))
        # the first parenthesis closes before the end, so nothing is unwrapped
        self.assertEqual(_unwrap_parens("(Remote) USA"), "(Remote) USA")
        self.assertEqual(_unwrap_parens("Remote (USA)"), "Remote (USA)")
        self.assertEqual(_unwrap_parens("((Remote - USA))"), "Remote - USA")

    def test_open_roles_stay_eligible(self):
        for loc in ("Worldwide", "Remote", "Anywhere", "Remote (EMEA)", "Remote, Ethiopia"):
            with self.subTest(location=loc):
                self.assertTrue(self._eligible(loc))


class UsOnlySignalTests(unittest.TestCase):
    """A Discord role at "San Francisco Bay Area or Remote (West Coast)" whose form asks
    "Are you legally authorized to work in the United States?" parsed as worldwide and
    was queued at 86 for a candidate in Ethiopia."""

    FORM = (
        "Apply\nAre you legally authorized to work in the United States for our company?\n*\n"
        "Are you currently located in the US?\n*"
    )

    def _eligible(self, location: str, description: str = "") -> bool:
        return candidate_matches_location(parse_job_location(location, description), "ET")[0]

    def test_us_regions_without_a_country_name_are_us_only(self):
        for loc in ("Remote (West Coast)", "East Coast or Remote", "San Francisco Bay Area or Remote (West Coast)"):
            with self.subTest(location=loc):
                self.assertEqual(parse_job_location(loc).allowed_country_codes, frozenset({"US"}))
                self.assertFalse(self._eligible(loc))

    def test_a_us_work_authorization_question_restricts_a_vague_location(self):
        self.assertFalse(self._eligible("Remote", self.FORM))
        self.assertFalse(self._eligible("", self.FORM))

    def test_explicit_worldwide_is_trusted_over_the_form_question(self):
        for loc in ("Worldwide", "Anywhere", "Global"):
            with self.subTest(location=loc):
                self.assertTrue(self._eligible(loc, self.FORM))

    def test_the_question_phrasing_variants_are_all_caught(self):
        for text in (
            "Are you authorized to work in the US?",
            "Are you eligible to work in the United States?",
            "Are you legally able to work in the U.S.?",
            "Are you currently based in the United States?",
        ):
            with self.subTest(text=text):
                self.assertFalse(self._eligible("Remote", text))


    def test_a_city_plus_remote_listing_is_restricted(self):
        """"Remote | Seattle, WA" names a place beside Remote, which the parser cannot turn
        into a country the candidate matches, so it is treated as restricted (like
        "São Paulo, Remote" in test_location_remote_plus_place)."""
        for loc in ("Remote | Seattle, WA", "Chicago, IL or Remote", "San Francisco, CA; Remote"):
            with self.subTest(location=loc):
                self.assertFalse(self._eligible(loc))

    def test_h1b_and_opt_sponsorship_questions_signal_a_us_role(self):
        question = "Will you now or in the future require sponsorship for employment visa status (e.g. OPT, H-1B visa status)?"
        self.assertFalse(self._eligible("Remote", question))
        self.assertFalse(self._eligible("Remote", "We do not sponsor H-1B visas."))
        self.assertTrue(self._eligible("Worldwide", question))
        # the ExtraHop role: a Seattle office plus Remote, whose form asks about H-1B/OPT sponsorship
        self.assertFalse(self._eligible("Remote | Seattle, WA", question))


    def test_authorized_to_work_for_any_employer_in_the_us_is_a_us_only_role(self):
        """PrizePicks: "You must be authorized to work for any employer in the U.S." and
        "open to qualified applicants from anywhere in the U.S." parsed as worldwide."""
        for text in (
            "You must be authorized to work for any employer in the U.S.\xa0 We are unable to sponsor a visa.",
            "While we are based in Atlanta, we are open to qualified applicants from anywhere in the U.S.",
            "Candidates from anywhere in the United States are welcome.",
        ):
            with self.subTest(text=text[:50]):
                self.assertFalse(self._eligible("Remote", text))

    def test_anywhere_in_other_regions_is_not_read_as_us(self):
        self.assertTrue(self._eligible("Remote", "We welcome applicants from anywhere in Africa or Europe."))

    def test_a_non_us_sponsorship_question_does_not_trigger_the_us_rule(self):
        self.assertTrue(self._eligible("Remote", "Do you require visa sponsorship to work in the UK?"))

    def test_a_plain_remote_posting_stays_open(self):
        self.assertTrue(self._eligible("Remote", "We build developer tools. Work from anywhere in your timezone."))


if __name__ == "__main__":
    unittest.main()
