import json

from conftest import make_job
from jobcrawl import boards
from jobcrawl.catalog import url_hash
from jobcrawl.crawl import BoardResult, run_crawl


def seed_csv(tmp_path, n=5):
    p = tmp_path / "dir.csv"
    rows = ["ats_vendor,company_name,board_slug,last_crawled"]
    rows += [f"greenhouse,Co{i},co{i},2026-01-01" for i in range(n)]
    rows += ["workday,Skipped,skipped,2026-01-01"]  # unsupported vendor is ignored
    p.write_text("\n".join(rows))
    return p


def test_seed_loads_supported_vendors_and_keeps_crawl_state_on_reseed(conn, tmp_path):
    p = seed_csv(tmp_path)
    assert boards.seed(conn, p) == 5
    boards.record(conn, "greenhouse", "co0", ok=True, jobs=3)
    boards.seed(conn, p)
    assert conn.execute("select last_jobs from boards where slug='co0'").fetchone()["last_jobs"] == 3


def test_next_batch_prefers_never_checked_then_oldest_and_rests_failing_boards(conn, tmp_path):
    boards.seed(conn, seed_csv(tmp_path))
    boards.record(conn, "greenhouse", "co0", ok=True, jobs=0)
    for _ in range(3):
        boards.record(conn, "greenhouse", "co1", ok=False, jobs=0)
    now = conn.execute("select now() as t").fetchone()["t"]
    slugs = [b["slug"] for b in boards.next_batch(conn, 10, checked_before=now)]
    assert "co1" not in slugs and slugs[-1] == "co0" and len(slugs) == 4


def fake_fetch_factory(jobs_by_slug, failing=()):
    seen = []

    def fetch(board):
        seen.append(board["slug"])
        if board["slug"] in failing:
            return BoardResult(board["vendor"], board["slug"], False)
        jobs = jobs_by_slug.get(board["slug"], [])
        return BoardResult(board["vendor"], board["slug"], True, jobs, {j["url"] for j in jobs})

    fetch.seen = seen
    return fetch


def test_crawl_saves_jobs_records_boards_and_logs_the_run(conn, tmp_path):
    boards.seed(conn, seed_csv(tmp_path, 3))
    job = make_job(url="https://x.example/1", slug="co0")
    totals = run_crawl(conn, budget_seconds=1000, fetch=fake_fetch_factory({"co0": [job]}))
    assert totals["boards"] == 3 and totals["jobs_new"] == 1 and totals["failed"] == 0
    assert conn.execute("select count(*) as n from jobs").fetchone()["n"] == 1
    assert conn.execute("select count(*) as n from boards where last_checked is not null").fetchone()["n"] == 3
    run = conn.execute("select * from crawl_runs").fetchone()
    assert run["finished_at"] is not None and json.loads(json.dumps(run["stats"]))["jobs_new"] == 1


def test_pinned_boards_are_crawled_first_and_every_run(conn, tmp_path):
    boards.seed(conn, seed_csv(tmp_path, 3))
    boards.pin(conn, "lever", "stripe")
    fetch = fake_fetch_factory({})
    run_crawl(conn, budget_seconds=1000, fetch=fetch)
    assert fetch.seen[0] == "stripe"
    fetch2 = fake_fetch_factory({})
    run_crawl(conn, budget_seconds=1000, fetch=fetch2)
    assert fetch2.seen[0] == "stripe" and fetch2.seen.count("stripe") == 1


def test_a_failed_fetch_does_not_close_the_boards_jobs(conn, tmp_path):
    boards.seed(conn, seed_csv(tmp_path, 1))
    job = make_job(url="https://x.example/1", slug="co0")
    run_crawl(conn, budget_seconds=1000, fetch=fake_fetch_factory({"co0": [job]}))
    conn.execute("update boards set last_checked = null")
    run_crawl(conn, budget_seconds=1000, fetch=fake_fetch_factory({}, failing={"co0"}))
    assert conn.execute("select status from jobs").fetchone()["status"] == "active"
    assert conn.execute("select fails from boards where slug='co0'").fetchone()["fails"] == 1


def test_a_board_that_drops_a_job_closes_it(conn, tmp_path):
    boards.seed(conn, seed_csv(tmp_path, 1))
    job = make_job(url="https://x.example/1", slug="co0")
    run_crawl(conn, budget_seconds=1000, fetch=fake_fetch_factory({"co0": [job]}))
    conn.execute("update boards set last_checked = null")
    totals = run_crawl(conn, budget_seconds=1000, fetch=fake_fetch_factory({}))
    assert totals["closed"] == 1
    assert conn.execute("select status from jobs where url_hash = %s", (url_hash(job["url"]),)).fetchone()["status"] == "closed"


def test_the_budget_stops_the_crawl_and_the_next_run_resumes(conn, tmp_path):
    boards.seed(conn, seed_csv(tmp_path, 5))
    ticks = iter(range(0, 10_000, 40))  # each clock() call advances 40s
    fetch = fake_fetch_factory({})
    first = run_crawl(conn, budget_seconds=100, chunk_size=2, fetch=fetch, clock=lambda: next(ticks))
    assert first["stopped_early"] is True and first["boards"] < 5
    second = run_crawl(conn, budget_seconds=1000, fetch=fake_fetch_factory({}))
    assert first["boards"] + second["boards"] >= 5
    assert conn.execute("select count(*) as n from boards where last_checked is null").fetchone()["n"] == 0


def test_a_run_fetches_each_board_at_most_once_even_with_a_large_budget(conn, tmp_path):
    boards.seed(conn, seed_csv(tmp_path, 7))
    fetch = fake_fetch_factory({})
    run_crawl(conn, budget_seconds=100_000, fetch=fetch)
    assert sorted(fetch.seen) == sorted(set(fetch.seen)) and len(fetch.seen) == 7
