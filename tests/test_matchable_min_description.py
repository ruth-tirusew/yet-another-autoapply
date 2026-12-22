"""A posting with no real job description must never be sent to the model."""

from __future__ import annotations

from src.db import connect, upsert_job
from src.matcher import MIN_DESCRIPTION_CHARS, count_matchable_new_jobs, select_matchable_jobs
from src.tenant import set_tenant_user_id
from tests.web_helpers import auth_client  # noqa: F401

BLURB = "About Acme. We build developer tools. " * 9  # ~340 chars of company boilerplate
POSTING = "Requirements: five years of Python and PostgreSQL experience. " * 12  # > 500 chars


def _seed(url: str, description: str) -> None:
    upsert_job({"url": url, "title": "Backend Engineer", "company": "Acme"}, user_id=1)
    with connect() as conn:
        conn.execute("UPDATE catalog_jobs SET description_full=? WHERE url=?", (description, url))


def test_blurb_only_postings_are_skipped_and_real_ones_selected(auth_client):
    assert len(BLURB) < MIN_DESCRIPTION_CHARS < len(POSTING)
    _seed("https://x.test/blurb", BLURB)
    _seed("https://x.test/real", POSTING)

    jobs, skipped = select_matchable_jobs(10, user_id=1)

    assert [j["url"] for j in jobs] == ["https://x.test/real"]
    assert skipped["skipped_no_desc"] == 1
    assert count_matchable_new_jobs(user_id=1) == 1  # the SQL count follows the same rule


def test_the_minimum_is_configurable(auth_client):
    from src.config_store import get_collection, save_collection
    from src.settings import reload_config

    set_tenant_user_id(1)  # get_config() reads the current tenant's settings

    _seed("https://x.test/blurb", BLURB)
    matching = get_collection("matching", user_id=1)
    save_collection("matching", {**matching, "min_description_chars": 100}, user_id=1)
    reload_config()  # get_config() is cached per tenant; the Settings page reloads after a save too

    jobs, _ = select_matchable_jobs(10, user_id=1)
    assert len(jobs) == 1 and count_matchable_new_jobs(user_id=1) == 1
