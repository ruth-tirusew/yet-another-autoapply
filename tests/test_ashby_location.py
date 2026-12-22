"""Ashby's remote flag says how a role is worked, not who may apply."""

from __future__ import annotations

import pytest

from src.crawler.adapters.ashby import _location


@pytest.mark.parametrize(
    "item, loc, open_to_anyone",
    [
        # The Cyberhaven case: remote, but tied to India.
        (
            {"location": "Bangalore", "isRemote": True, "workplaceType": "Remote",
             "address": {"postalAddress": {"addressCountry": "India"}}},
            "Remote - Bangalore, India", False,
        ),
        ({"location": "Remote", "isRemote": True}, "Remote", True),
        ({"location": "", "isRemote": True}, "Remote", True),
        ({"location": "Worldwide", "isRemote": True}, "Remote", True),
        ({"location": "Remote - Africa", "isRemote": True}, "Remote", True),
        ({"location": "London", "secondaryLocations": [{"location": "Berlin"}], "isRemote": True},
         "Remote - London, Berlin", False),
        ({"location": "San Francisco, CA", "isRemote": False, "workplaceType": "OnSite"},
         "San Francisco, CA", False),
        # workplaceType alone marks a role remote when isRemote is absent.
        ({"location": "Lagos", "workplaceType": "Remote"}, "Remote - Lagos", False),
    ],
)
def test_location_keeps_the_place_and_reports_who_may_apply(item, loc, open_to_anyone):
    assert _location(item) == (loc, open_to_anyone)
