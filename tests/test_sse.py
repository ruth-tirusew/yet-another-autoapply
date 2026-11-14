"""Tests for src/web/services/sse.py (status streams)."""

from __future__ import annotations

import asyncio
from unittest import mock

from starlette.responses import Response

from src.web.services import sse


class _Request:
    async def is_disconnected(self) -> bool:
        return False


def _collect(stream) -> list[str]:
    async def run() -> list[str]:
        return [chunk async for chunk in stream.body_iterator]

    return asyncio.run(run())


def _ok(body: str) -> Response:
    return Response(body)


def test_result_consumed_on_the_finishing_tick_is_still_sent():
    # The job is running when the tick starts, finishes while the partial
    # renders (which consumes its one-shot result), and is done afterwards.
    state = {"running": True, "result": "final result"}

    def render() -> Response:
        state["running"] = False
        # One-shot, like consume_generate_result: a second render finds nothing.
        return _ok(state.pop("result", "nothing left"))

    stream = sse.status_stream(_Request(), is_running=lambda: state["running"], render_state=render)
    assert _collect(stream) == ["event: update\ndata: final result\n\n"]


def test_unchanged_running_state_is_not_resent():
    running = iter([True, True, False])
    bodies = iter(["a", "a", "done"])
    stream = sse.status_stream(
        _Request(), is_running=lambda: next(running), render_state=lambda: _ok(next(bodies))
    )
    with mock.patch.object(sse, "CHECK_INTERVAL", 0):
        assert _collect(stream) == ["event: update\ndata: done\n\n"]


def test_idle_stream_sends_keepalive_comment():
    running = iter([True, True, False])
    stream = sse.status_stream(_Request(), is_running=lambda: next(running), render_state=lambda: _ok("same"))
    with mock.patch.object(sse, "CHECK_INTERVAL", 0), mock.patch.object(sse, "KEEPALIVE_INTERVAL", 0):
        chunks = _collect(stream)
    assert ": keep-alive\n\n" in chunks
    assert chunks[-1] == "event: update\ndata: same\n\n"
