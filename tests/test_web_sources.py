"""HTTP-level tests for src/web/routes/sources.py (network calls mocked out)."""

from __future__ import annotations

from unittest import mock

from tests.web_helpers import auth_client  # noqa: F401


def test_sources_page_renders_without_hitting_the_network(auth_client):
    with mock.patch("src.web.routes.sources.fetch_awesome_list", return_value=[]) as mocked:
        resp = auth_client.get("/sources")
    assert resp.status_code == 200
    mocked.assert_called_once()


def test_toggle_unknown_source_returns_404(auth_client):
    with mock.patch("src.web.routes.sources.fetch_awesome_list", return_value=[]):
        resp = auth_client.post("/sources/toggle", data={"source_id": "does-not-exist", "enabled": "true"})
    assert resp.status_code == 404
    assert "Source not found" in resp.text


def test_toggle_known_source_returns_row_fragment(auth_client):
    from src.web.services.config_service import get_sources_list

    with mock.patch("src.web.routes.sources.fetch_awesome_list", return_value=[]):
        sources = get_sources_list()
        if not sources:
            return  # no built-in static sources configured in this environment
        source_id = sources[0]["id"]
        resp = auth_client.post("/sources/toggle", data={"source_id": source_id, "enabled": "true"})

    assert resp.status_code == 200
    assert "<tr" in resp.text


def _platform_source(source_id: str, **extra) -> dict:
    return {"id": source_id, "name": f"Name {source_id}", "adapter": "json_api", "enabled": True, **extra}


def test_page_lists_the_platform_sources_the_crawl_runs(auth_client):
    from src.config_store import PLATFORM_SOURCES_USER_ID, save_sources

    save_sources([_platform_source("only-on-platform")], PLATFORM_SOURCES_USER_ID)
    with mock.patch("src.web.routes.sources.fetch_awesome_list", return_value=[]):
        resp = auth_client.get("/sources")
    assert "only-on-platform" in resp.text


def test_toggle_changes_the_list_the_crawl_reads(auth_client):
    from src.config_store import PLATFORM_SOURCES_USER_ID, list_sources, save_sources

    save_sources([_platform_source("toggle-me")], PLATFORM_SOURCES_USER_ID)
    with mock.patch("src.web.routes.sources.fetch_awesome_list", return_value=[]):
        resp = auth_client.post("/sources/toggle", data={"source_id": "toggle-me", "enabled": "false"})
    assert resp.status_code == 200
    crawl_view = {s["id"]: s for s in list_sources(PLATFORM_SOURCES_USER_ID)}
    assert crawl_view["toggle-me"]["enabled"] is False


def test_rows_show_last_run_status_error_and_active_job_count(auth_client):
    from src.config_store import PLATFORM_SOURCES_USER_ID, save_sources
    from src.db import connect, upsert_job, upsert_source_registry

    source = _platform_source("shown", name="Shown Board")
    save_sources([source, _platform_source("broken", name="Broken Board")], PLATFORM_SOURCES_USER_ID)
    upsert_source_registry(source, status="ok", user_id=PLATFORM_SOURCES_USER_ID)
    upsert_source_registry(_platform_source("broken", name="Broken Board"), status="error",
                           error="HTTP 500 from upstream", user_id=PLATFORM_SOURCES_USER_ID)
    upsert_job({"url": "https://x.test/1", "title": "A", "source": "Shown Board"}, user_id=1)
    upsert_job({"url": "https://x.test/2", "title": "B", "source": "Shown Board"}, user_id=1)

    with mock.patch("src.web.routes.sources.fetch_awesome_list", return_value=[]):
        text = auth_client.get("/sources").text
    row = text[text.index("Shown Board"):]
    assert "never" not in row.split("</tr>")[0]
    assert ">ok<" in row.split("</tr>")[0]
    assert ">2</td>" in row.split("</tr>")[0]
    assert "HTTP 500 from upstream" in text
