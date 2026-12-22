import pytest
from fastapi.testclient import TestClient

from conftest import fake_embed, make_job
from jobcrawl.catalog import upsert_job
from jobcrawl.embed import embed_pending

HEADERS = {"Authorization": "Bearer admin-secret"}


@pytest.fixture
def client(conn, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "admin-secret")
    monkeypatch.setenv("CRON_SECRET", "cron-secret")
    from api import index

    monkeypatch.setattr(index, "embedder", lambda: fake_embed)
    return TestClient(index.app)


def test_health_is_public_and_the_page_is_served(client):
    assert client.get("/api/health").json() == {"ok": True}
    assert "Best matches" in client.get("/").text


def test_everything_else_needs_a_token(client):
    for method, path in (("get", "/api/jobs"), ("get", "/api/stats"), ("post", "/api/crawl"), ("put", "/api/profile")):
        assert getattr(client, method)(path).status_code in (401, 422), path
    assert client.get("/api/jobs", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_unset_secrets_fail_closed(conn, monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("CRON_SECRET", raising=False)
    from api import index

    c = TestClient(index.app)
    assert c.get("/api/stats", headers={"Authorization": "Bearer "}).status_code == 401
    assert c.get("/api/cron/crawl", headers={"Authorization": "Bearer "}).status_code == 401


def test_cron_accepts_the_cron_secret_and_reports_crawl_and_embed(client, monkeypatch):
    from api import index

    monkeypatch.setattr(index, "run_crawl", lambda conn, budget_seconds: {"boards": 2, "jobs_new": 1})
    upsert_job(__import__("jobcrawl.db", fromlist=["connect"]).connect(), make_job())
    r = client.get("/api/cron/crawl", headers={"Authorization": "Bearer cron-secret"})
    assert r.status_code == 200
    assert r.json()["crawl"]["boards"] == 2 and r.json()["embed"]["embedded"] == 1


def test_a_missing_voyage_key_does_not_fail_the_crawl(client, monkeypatch):
    from api import index
    from jobcrawl import embed

    monkeypatch.setattr(index, "embedder", lambda: embed.embed_texts)
    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)
    monkeypatch.setattr(index, "run_crawl", lambda conn, budget_seconds: {"boards": 0})
    upsert_job(__import__("jobcrawl.db", fromlist=["connect"]).connect(), make_job())
    r = client.get("/api/cron/crawl", headers={"Authorization": "Bearer cron-secret"})
    assert r.status_code == 200 and "VOYAGE_API_KEY" in r.json()["embed"]["error"]


def test_profile_then_ranked_jobs_flow(client, conn):
    assert client.get("/api/jobs", headers=HEADERS).status_code == 409
    upsert_job(conn, {**make_job("Python Backend Engineer", url="https://x.example/1"), "date_posted": "2099-01-01T00:00:00+00:00"})
    upsert_job(conn, {**make_job("Marketing Software Engineer", url="https://x.example/2",
                                 description="Brand design and social media campaigns. " * 8), "date_posted": "2099-01-01T00:00:00+00:00"})
    embed_pending(conn, fake_embed)
    saved = client.put("/api/profile", headers=HEADERS,
                       json={"cv_text": "Python backend engineer building payment services with postgres.", "country": "et"})
    assert saved.status_code == 200 and saved.json()["country"] == "ET" and saved.json()["chunks"] == 1
    jobs = client.get("/api/jobs?max_age_days=365", headers=HEADERS)
    # the fixture jobs are dated in 2099 (future), so the age window keeps them
    assert jobs.status_code == 200 and jobs.json()["jobs"][0]["title"] == "Python Backend Engineer"
    assert isinstance(jobs.json()["jobs"][0]["similarity"], float)


def test_profile_change_re_judges_eligibility(client, conn):
    upsert_job(conn, make_job("Cleared Engineer", url="https://x.example/itar", description="You must be a U.S. Person. " * 10), country="ET")
    r = client.put("/api/profile", headers=HEADERS, json={"cv_text": "Engineer.", "country": "US"})
    assert r.json()["eligibility"]["changed"] == 1


def test_empty_cv_is_rejected(client):
    assert client.put("/api/profile", headers=HEADERS, json={"cv_text": " \n "}).status_code == 422


def test_stats_endpoint(client, conn):
    upsert_job(conn, make_job())
    s = client.get("/api/stats", headers=HEADERS).json()
    assert s["active"] == 1 and s["awaiting_embedding"] == 1


def test_the_cron_reports_a_digest_skip_when_smtp_is_not_configured(client, monkeypatch):
    from api import index

    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.setattr(index, "run_crawl", lambda conn, budget_seconds: {"boards": 0})
    r = client.get("/api/cron/crawl", headers={"Authorization": "Bearer cron-secret"})
    assert r.status_code == 200 and "SMTP not configured" in r.json()["digest"]["skipped"]


def test_a_mail_failure_does_not_fail_the_cron(client, monkeypatch):
    from api import index

    def boom(conn):
        raise ConnectionRefusedError("smtp down")

    monkeypatch.setattr(index, "run_crawl", lambda conn, budget_seconds: {"boards": 0})
    monkeypatch.setattr(index, "send_digest", boom)
    r = client.get("/api/cron/crawl", headers={"Authorization": "Bearer cron-secret"})
    assert r.status_code == 200 and "ConnectionRefusedError" in r.json()["digest"]["error"]


def test_digest_endpoint_needs_admin_and_supports_dry_run(client, conn):
    assert client.post("/api/digest").status_code == 401
    assert client.post("/api/digest", headers={"Authorization": "Bearer cron-secret"}).status_code == 401
    upsert_job(conn, {**make_job("Python Backend Engineer"), "date_posted": "2099-01-01T00:00:00+00:00"})
    embed_pending(conn, fake_embed)
    client.put("/api/profile", headers=HEADERS, json={"cv_text": "Python backend engineer.", "country": "ET"})
    r = client.post("/api/digest?dry_run=true", headers=HEADERS)
    assert r.status_code == 200 and r.json()["dry_run"] is True and r.json()["count"] == 1


def test_digest_endpoint_reports_smtp_failures_as_502(client, conn, monkeypatch):
    from api import index

    monkeypatch.setattr(index, "send_digest", lambda conn, dry_run=False: (_ for _ in ()).throw(ConnectionRefusedError("down")))
    r = client.post("/api/digest", headers=HEADERS)
    assert r.status_code == 502 and "Could not send email" in r.json()["detail"]
