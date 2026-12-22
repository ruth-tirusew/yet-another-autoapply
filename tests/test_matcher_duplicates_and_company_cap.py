"""One employer's repeated or numerous postings must not fill the match queue."""

from __future__ import annotations

from src.db import connect, get_job, upsert_job
from src.matcher import MAX_PER_COMPANY_PER_BATCH, select_matchable_jobs, skip_duplicate_postings
from tests.web_helpers import auth_client  # noqa: F401

POSTING = "Requirements: five years of Python and PostgreSQL experience. " * 12


def _seed(url: str, title: str, company: str, location: str = "Remote") -> None:
    upsert_job({"url": url, "title": title, "company": company, "location": location}, user_id=1)
    with connect() as conn:
        conn.execute("UPDATE catalog_jobs SET description_full=? WHERE url=?", (POSTING, url))


def _status_by_url(url: str) -> str:
    with connect() as conn:
        row = conn.execute(
            "SELECT uj.id FROM user_jobs uj JOIN catalog_jobs cj ON cj.id = uj.catalog_job_id "
            "WHERE cj.url = ? AND uj.user_id = 1",
            (url,),
        ).fetchone()
    return get_job(row["id"], user_id=1)["status"]


def test_same_company_title_and_location_keeps_one(auth_client):
    for i in range(4):
        _seed(f"https://x.test/dup/{i}", "Backend Engineer", "Bjak")
    _seed("https://x.test/other", "Backend Engineer", "Bjak", location="Berlin")

    assert skip_duplicate_postings(user_id=1) == 3

    statuses = [_status_by_url(f"https://x.test/dup/{i}") for i in range(4)]
    assert statuses.count("new") == 1 and statuses.count("skipped") == 3
    assert _status_by_url("https://x.test/other") == "new"  # a different location is not a duplicate


def test_a_company_cannot_fill_the_whole_batch(auth_client):
    for i in range(MAX_PER_COMPANY_PER_BATCH + 3):
        _seed(f"https://x.test/bjak/{i}", f"Role {i}", "Bjak")
    _seed("https://x.test/acme/1", "Backend Engineer", "Acme")

    jobs, _ = select_matchable_jobs(10, user_id=1)

    companies = [j["company"] for j in jobs]
    assert companies.count("Bjak") == MAX_PER_COMPANY_PER_BATCH
    assert "Acme" in companies


def test_capped_jobs_stay_new_for_a_later_batch(auth_client):
    for i in range(MAX_PER_COMPANY_PER_BATCH + 2):
        _seed(f"https://x.test/bjak/{i}", f"Role {i}", "Bjak")

    select_matchable_jobs(10, user_id=1)

    assert all(_status_by_url(f"https://x.test/bjak/{i}") == "new" for i in range(MAX_PER_COMPANY_PER_BATCH + 2))
