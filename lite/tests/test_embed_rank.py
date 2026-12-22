import pytest

from conftest import fake_embed, make_job
from jobcrawl import embed
from jobcrawl.catalog import upsert_job
from jobcrawl.embed import EmbeddingError, chunk_cv, embed_pending, embed_texts, save_profile
from jobcrawl.rank import rank_jobs

CV = "Backend engineer building python payment services with postgres.\nReconciliation tooling for lending and payments."


class FakeResponse:
    def __init__(self, status, payload=None, text=""):
        self.status_code, self._payload, self.text = status, payload, text

    def json(self):
        return self._payload


def voyage_ok(batch, dim=64):
    return FakeResponse(200, {"data": [{"index": i, "embedding": [0.1] * dim} for i in reversed(range(len(batch)))]})


def test_voyage_request_shape_and_ordering(monkeypatch):
    monkeypatch.setenv("VOYAGE_API_KEY", "k")
    seen = {}

    def post(url, json, headers, timeout):
        seen.update(url=url, body=json, auth=headers["Authorization"])
        return voyage_ok(json["input"])

    out = embed_texts(["a", "b"], "query", post=post)
    assert len(out) == 2 and seen["auth"] == "Bearer k"
    assert seen["body"]["input_type"] == "query" and seen["body"]["output_dimension"] == 64
    assert seen["url"] == "https://api.voyageai.com/v1/embeddings"


def test_voyage_batches_large_inputs(monkeypatch):
    monkeypatch.setenv("VOYAGE_API_KEY", "k")
    calls = []

    def post(url, json, headers, timeout):
        calls.append(len(json["input"]))
        return voyage_ok(json["input"])

    embed_texts([str(i) for i in range(150)], post=post)
    assert calls == [64, 64, 22]


def test_voyage_retries_rate_limits_then_succeeds(monkeypatch):
    monkeypatch.setenv("VOYAGE_API_KEY", "k")
    responses = [FakeResponse(429, text="slow down"), FakeResponse(503), None]
    naps = []

    def post(url, json, headers, timeout):
        r = responses.pop(0)
        return r or voyage_ok(json["input"])

    assert len(embed_texts(["a"], post=post, sleep=naps.append)) == 1
    assert naps == [2, 4]


def test_voyage_error_and_bad_shapes_raise(monkeypatch):
    monkeypatch.setenv("VOYAGE_API_KEY", "k")
    with pytest.raises(EmbeddingError, match="401"):
        embed_texts(["a"], post=lambda *a, **k: FakeResponse(401, text="bad key"))
    with pytest.raises(EmbeddingError, match="shapes"):
        embed_texts(["a"], post=lambda url, json, headers, timeout: voyage_ok(json["input"], dim=8))


def test_missing_api_key_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="VOYAGE_API_KEY"):
        embed_texts(["a"], post=lambda *a, **k: None)


def test_chunk_cv_merges_short_lines_and_caps_the_count():
    assert chunk_cv("one\ntwo\nthree") == ["one two three"]
    long = "\n".join(["x" * 300] * 40)
    assert len(chunk_cv(long)) == embed.CV_MAX_CHUNKS
    assert chunk_cv("") == []


def test_embed_pending_only_embeds_eligible_active_jobs_with_descriptions(conn):
    upsert_job(conn, make_job("Good", url="https://x.example/good"))
    upsert_job(conn, make_job("Short", url="https://x.example/short", description="too short"))
    upsert_job(conn, make_job("Itar", url="https://x.example/itar", description="You must be a U.S. Person. " * 10))
    assert embed_pending(conn, fake_embed)["embedded"] == 1
    assert embed_pending(conn, fake_embed)["embedded"] == 0  # nothing left


def test_embed_pending_stops_cleanly_on_an_embedding_error(conn):
    upsert_job(conn, make_job("Good", url="https://x.example/good"))

    def boom(texts, input_type):
        raise EmbeddingError("rate limited")

    result = embed_pending(conn, boom)
    assert result == {"embedded": 0, "error": "rate limited"}


def seed_ranking(conn):
    jobs = [
        make_job("Python Backend Engineer", "Payco", url="https://x.example/1",
                 description="Build python payment services with postgres. Lending and reconciliation tooling. " * 4),
        make_job("Marketing Software Engineer", "Brandly", url="https://x.example/2",
                 description="Campaign dashboards, brand design and social media analytics. " * 6),
        make_job("Backend Engineer Payments", "Moneyly", url="https://x.example/3",
                 description="Payments backend in python with postgres and reconciliation. " * 5),
    ]
    for j in jobs:
        upsert_job(conn, {**j, "date_posted": "2099-01-01T00:00:00+00:00"})
    embed_pending(conn, fake_embed)
    save_profile(conn, CV, "ET", fake_embed)


def test_ranking_puts_the_relevant_jobs_first(conn):
    seed_ranking(conn)
    titles = [r["title"] for r in rank_jobs(conn, max_age_days=36500)]
    assert titles[-1] == "Marketing Software Engineer"
    assert set(titles[:2]) == {"Python Backend Engineer", "Backend Engineer Payments"}


def test_ranking_respects_min_similarity_age_status_and_eligibility(conn):
    seed_ranking(conn)
    everything = rank_jobs(conn, max_age_days=36500)
    assert len(everything) == 3
    midpoint = (float(everything[0]["similarity"]) + float(everything[1]["similarity"])) / 2
    assert len(rank_jobs(conn, min_similarity=midpoint, max_age_days=36500)) == 1
    conn.execute("update jobs set posted_at = now() - interval '90 days'")
    assert rank_jobs(conn, max_age_days=30) == []
    conn.execute("update jobs set posted_at = now(), status = 'closed'")
    assert rank_jobs(conn, max_age_days=30) == []
    conn.execute("update jobs set status = 'active', eligible = false")
    assert rank_jobs(conn, max_age_days=30) == []


def test_the_same_job_from_two_sources_is_listed_once(conn):
    seed_ranking(conn)
    dup = make_job("Python Backend Engineer", "Payco", url="https://other.example/dup",
                   description="Build python payment services with postgres. Lending and reconciliation tooling. " * 4)
    upsert_job(conn, {**dup, "date_posted": "2099-01-01T00:00:00+00:00"})
    embed_pending(conn, fake_embed)
    titles = [r["title"] for r in rank_jobs(conn, max_age_days=36500)]
    assert titles.count("Python Backend Engineer") == 1


def test_save_profile_replaces_the_previous_cv(conn):
    save_profile(conn, CV, "ET", fake_embed)
    first = conn.execute("select count(*) as n from profile_chunks").fetchone()["n"]
    save_profile(conn, "Only one short line.", "US", fake_embed)
    assert conn.execute("select count(*) as n from profile_chunks").fetchone()["n"] == 1 <= first
    assert conn.execute("select country from profile").fetchone()["country"] == "US"
    with pytest.raises(ValueError):
        save_profile(conn, "  \n ", "ET", fake_embed)
