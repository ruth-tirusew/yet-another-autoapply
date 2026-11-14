"""Server-sent event streams that replace client-side status polling."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from starlette.responses import Response

CHECK_INTERVAL = 1.0
# Idle proxies (nginx defaults to 60s) close a stream that sends nothing.
KEEPALIVE_INTERVAL = 15.0


def _event(name: str, data: str) -> str:
    lines = "\n".join(f"data: {line}" for line in data.splitlines() or [""])
    return f"event: {name}\n{lines}\n\n"


def _payload(response: Response) -> str:
    """Turn a partial-endpoint response into the HTML htmx should swap in."""
    redirect = response.headers.get("HX-Redirect")
    if redirect:
        return f"<script>window.location.assign({json.dumps(redirect)})</script>"
    if response.headers.get("HX-Refresh"):
        return "<script>window.location.reload()</script>"
    return bytes(response.body).decode()


def status_stream(
    request: Request,
    is_running: Callable[[], bool],
    render_state: Callable[[], Response],
) -> StreamingResponse:
    """Stream status partials: emit when the rendered state changes, finish on a terminal one.

    The swapped-in partial carries its own ``sse-connect`` while running, so
    the first render is only a baseline (re-emitting it would loop); a state
    that is already finished is sent immediately so a missed completion is not lost.

    ``is_running`` is checked *after* rendering. The partials consume a
    finished job's one-shot result as they render, so a job that finishes
    mid-tick must still send that render rather than treat it as a baseline.
    If it finishes right after a render that showed it running, that stale
    partial reconnects and the new stream sends the final state.
    """

    async def gen():
        last: str | None = None
        last_sent = time.monotonic()
        while True:
            if await request.is_disconnected():
                return
            body = _payload(await run_in_threadpool(render_state))
            running = await run_in_threadpool(is_running)
            if not running:
                yield _event("update", body)
                return
            if last is not None and body != last:
                yield _event("update", body)
                last_sent = time.monotonic()
            elif time.monotonic() - last_sent >= KEEPALIVE_INTERVAL:
                yield ": keep-alive\n\n"
                last_sent = time.monotonic()
            last = body
            await asyncio.sleep(CHECK_INTERVAL)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
