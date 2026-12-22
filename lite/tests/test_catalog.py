from conftest import make_job
from jobcrawl.catalog import (check_eligibility, expire_missing, mark_stale, recompute_eligibility, stats,
                              upsert_job, url_hash)


def row(conn, url):
    return conn.execute("select * from jobs where url_hash = %s", (url_hash(url),)).fetchone()


def test_upsert_is_idempotent_and_reports_new_once(conn):
    job = make_job()
    assert upsert_job(conn, job, ats_type="greenhouse") is True
    assert upsert_job(conn, job, ats_type="greenhouse") is False
    assert conn.execute("select count(*) as n from jobs").fetchone()["n"] == 1


def test_tracking_params_do_not_create_a_second_job(conn):
    upsert_job(conn, make_job(url="https://x.example/jobs/1?utm_source=a"))
    upsert_job(conn, make_job(url="https://x.example/jobs/1?utm_source=b"))
    assert conn.execute("select count(*) as n from jobs").fetchone()["n"] == 1


def test_ineligible_jobs_are_stored_but_flagged(conn):
    job = make_job(description="You must be a U.S. Person. " * 10, url="https://x.example/itar")
    upsert_job(conn, job, country="ET")
    r = row(conn, job["url"])
    assert r["eligible"] is False and r["eligibility_reason"]


def test_changed_description_clears_the_embedding_but_unchanged_keeps_it(conn):
    job = make_job()
    upsert_job(conn, job)
    conn.execute("update jobs set embedding = array_fill(0.1::real, ARRAY[64])::vector")
    upsert_job(conn, job)
    assert row(conn, job["url"])["embedding"] is not None
    upsert_job(conn, {**job, "description": job["description"] + " Now also Kubernetes."})
    assert row(conn, job["url"])["embedding"] is None


def test_a_listing_without_a_description_does_not_wipe_the_stored_one(conn):
    job = make_job()
    upsert_job(conn, job)
    upsert_job(conn, {**job, "description": ""})
    assert row(conn, job["url"])["description"] == job["description"]


def test_earliest_posting_date_wins(conn):
    job = make_job()
    upsert_job(conn, {**job, "date_posted": "2026-12-10T00:00:00+00:00"})
    upsert_job(conn, {**job, "date_posted": "2026-12-15T00:00:00+00:00"})
    assert row(conn, job["url"])["posted_at"].day == 10


def test_expire_missing_closes_only_that_boards_absent_jobs(conn):
    a, b, other = make_job(url="https://x.example/a"), make_job("Other", url="https://x.example/b"), make_job(
        "Else", company="Beta", url="https://y.example/c", slug="beta")
    for j in (a, b, other):
        upsert_job(conn, j, ats_type="greenhouse")
    assert expire_missing(conn, "greenhouse", "acme", [a["url"]]) == 1
    assert row(conn, a["url"])["status"] == "active"
    assert row(conn, b["url"])["status"] == "closed"
    assert row(conn, other["url"])["status"] == "active"


def test_mark_stale_uses_last_seen(conn):
    job = make_job()
    upsert_job(conn, job)
    conn.execute("update jobs set last_seen = now() - interval '40 days'")
    assert mark_stale(conn, 30) == 1
    assert row(conn, job["url"])["status"] == "stale"


def test_recompute_eligibility_follows_the_candidates_country(conn):
    job = make_job(description="You must be a U.S. Person. " * 10, url="https://x.example/itar")
    upsert_job(conn, job, country="ET")
    assert row(conn, job["url"])["eligible"] is False
    result = recompute_eligibility(conn, "US")
    assert result["changed"] == 1 and row(conn, job["url"])["eligible"] is True


def test_stats_counts_what_is_waiting_for_an_embedding(conn):
    upsert_job(conn, make_job())
    s = stats(conn)
    assert s["active"] == 1 and s["eligible"] == 1 and s["awaiting_embedding"] == 1 and s["embedded"] == 0


def test_check_eligibility_defaults_to_the_configured_country():
    assert check_eligibility(make_job(description="Plain role."))[0] is True


def test_eligibility_reads_the_description_not_just_the_location():
    restricted = make_job(description="Applicants must be a U.S. Person under ITAR. " * 5)
    assert check_eligibility(restricted, "ET")[0] is False
    assert check_eligibility({**restricted, "description": "", "description_full": restricted["description"]}, "ET")[0] is False
