"""A worldwide-sounding word qualified by a place means "anywhere within it"."""

from __future__ import annotations

import pytest

from src.crawler.location import parse_job_location


@pytest.mark.parametrize(
    "location, codes",
    [
        ("Anywhere in France", {"FR"}),
        ("Anywhere in France, Belgium, Spain", {"FR", "BE", "ES"}),
        ("Anywhere in the US", {"US"}),
        ("Anywhere in the UK and Ireland", {"GB", "IE"}),
        ("Remote anywhere in Germany", {"DE"}),
    ],
)
def test_anywhere_in_a_place_is_restricted_to_it(location, codes):
    parsed = parse_job_location(location, "")
    assert not parsed.is_worldwide
    assert parsed.allowed_country_codes == frozenset(codes)


def test_anywhere_in_a_region_is_restricted_to_its_countries():
    parsed = parse_job_location("Anywhere in Europe", "")
    assert not parsed.is_worldwide
    assert {"FR", "DE", "ES"} <= parsed.allowed_country_codes


@pytest.mark.parametrize(
    "location",
    ["Anywhere", "Worldwide", "Global", "Anywhere in the world", "Worldwide (anywhere in the world)",
     "Remote - Anywhere"],
)
def test_genuinely_worldwide_stays_worldwide(location):
    parsed = parse_job_location(location, "")
    assert parsed.is_worldwide and parsed.allowed_country_codes is None
