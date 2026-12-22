"""Ashby and Lever postings are read from the ATS JSON API, not the JS-rendered page."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from src import enrich

ASHBY_ID = "c1f9fb78-7ad2-450f-9da2-9e0c46fd07e6"
LEVER_ID = "0a1b2c3d-1111-2222-3333-444455556666"


def _resp(status: int, payload=None):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = payload
    return r


@pytest.fixture(autouse=True)
def _clear_ashby_cache():
    enrich._ASHBY_BOARDS.clear()
    yield
    enrich._ASHBY_BOARDS.clear()


def test_ashby_returns_the_postings_plain_text(monkeypatch):
    board = {"jobs": [{"id": ASHBY_ID, "location": "Cologne", "descriptionPlain": "Build things. " * 40}]}
    monkeypatch.setattr(enrich, "get", lambda *a, **k: _resp(200, board))
    text, closed = enrich._ashby_lookup(f"https://jobs.ashbyhq.com/acme/{ASHBY_ID}")
    assert not closed
    assert text.startswith("Location: Cologne")
    assert "Build things." in text


def test_ashby_posting_missing_from_a_readable_board_is_closed(monkeypatch):
    monkeypatch.setattr(enrich, "get", lambda *a, **k: _resp(200, {"jobs": []}))
    assert enrich._ashby_lookup(f"https://jobs.ashbyhq.com/acme/{ASHBY_ID}") == ("", True)


def test_ashby_unreadable_board_is_not_treated_as_closed(monkeypatch):
    monkeypatch.setattr(enrich, "get", lambda *a, **k: _resp(500))
    assert enrich._ashby_lookup(f"https://jobs.ashbyhq.com/acme/{ASHBY_ID}") == ("", False)


def test_ashby_board_is_fetched_once_per_company(monkeypatch):
    calls = []

    def fake_get(url, **kw):
        calls.append(url)
        return _resp(200, {"jobs": [{"id": ASHBY_ID, "descriptionPlain": "x" * 300}]})

    monkeypatch.setattr(enrich, "get", fake_get)
    for _ in range(3):
        enrich._ashby_lookup(f"https://jobs.ashbyhq.com/acme/{ASHBY_ID}")
    assert len(calls) == 1


def test_lever_joins_intro_and_lists(monkeypatch):
    data = {
        "descriptionPlain": "About the role. " * 10,
        "lists": [{"text": "Requirements", "content": "<li>Python</li><li>Go</li>"}],
        "additionalPlain": "We are an equal opportunity employer.",
    }
    monkeypatch.setattr(enrich, "get", lambda *a, **k: _resp(200, data))
    text, closed = enrich._lever_lookup(f"https://jobs.lever.co/acme/{LEVER_ID}")
    assert not closed
    assert "About the role." in text and "Requirements" in text and "Python" in text and "equal opportunity" in text


def test_lever_404_is_closed(monkeypatch):
    monkeypatch.setattr(enrich, "get", lambda *a, **k: _resp(404))
    assert enrich._lever_lookup(f"https://jobs.lever.co/acme/{LEVER_ID}") == ("", True)


def test_other_hosts_are_ignored():
    assert enrich._ashby_lookup("https://example.com/jobs/1") == ("", False)
    assert enrich._lever_lookup("https://example.com/jobs/1") == ("", False)
