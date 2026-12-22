"""'Remote' beside a place the parser cannot resolve is a restriction, not worldwide."""

from __future__ import annotations

import pytest

from src.crawler.location import parse_job_location


@pytest.mark.parametrize(
    "location",
    [
        "Remote - Tallinn, Tartu",
        "Remote / USA",
        "Remote - Germany - Munich | Hybrid",
        "São Paulo, Remote",
        "New York City / San Francisco / Los Angeles / Remote",
        "Remote (Europe-based candidates only)",
        "Remote (Atlanta, Washington DC, San Francisco,",
        "Remote - Boston, United States",
    ],
)
def test_remote_plus_a_place_is_not_worldwide(location):
    assert not parse_job_location(location, "").is_worldwide


@pytest.mark.parametrize(
    "location",
    [
        "Remote", "remote", "Remote job", "Remote Worker", "Worldwide", "Anywhere", "Remote - Worldwide",
        "Remote (Global)", "Work from home", "Remote, Worldwide", "Fully Remote", "Remote - Anywhere",
        "Remote / Anywhere", "Remote - Africa", "Remote (Anywhere)", "",
    ],
)
def test_nothing_but_generic_words_is_worldwide(location):
    assert parse_job_location(location, "").is_worldwide


def test_a_restricted_remote_role_names_no_countries_the_candidate_could_match():
    parsed = parse_job_location("Remote - Tallinn, Tartu", "")
    assert parsed.allowed_country_codes == frozenset()
