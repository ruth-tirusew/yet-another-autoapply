"""Vercel entrypoint: one FastAPI app, with every path rewritten to it (see vercel.json)."""

from __future__ import annotations

import hmac
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request  # noqa: E402
from fastapi.responses import HTMLResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from jobcrawl import embed as embed_mod  # noqa: E402
from jobcrawl.catalog import recompute_eligibility, stats  # noqa: E402
from jobcrawl.config import candidate_country, crawl_budget_seconds, env  # noqa: E402
from jobcrawl.crawl import run_crawl  # noqa: E402
from jobcrawl.db import connect  # noqa: E402
from jobcrawl.notify import send_digest  # noqa: E402
from jobcrawl.rank import rank_jobs  # noqa: E402

app = FastAPI(title="Job crawler (lite)", docs_url=None, redoc_url=None)


def embedder():
    """The embedding function; tests replace this so they never call Voyage."""
    return embed_mod.embed_texts


def _authorized(header: str | None, *secrets: str) -> bool:
    presented = (header or "").removeprefix("Bearer ").strip()
    # An unset secret never matches, so a missing env var fails closed.
    return any(s and hmac.compare_digest(presented, s) for s in secrets)


def admin(authorization: str | None = Header(default=None)) -> None:
    if not _authorized(authorization, env("ADMIN_TOKEN")):
        raise HTTPException(status_code=401, detail="Missing or wrong bearer token")


def cron_or_admin(authorization: str | None = Header(default=None)) -> None:
    # Vercel Cron sends "Authorization: Bearer $CRON_SECRET".
    if not _authorized(authorization, env("CRON_SECRET"), env("ADMIN_TOKEN")):
        raise HTTPException(status_code=401, detail="Missing or wrong bearer token")


class ProfileIn(BaseModel):
    cv_text: str
    country: str = ""


def _crawl_then_embed() -> dict:
    """Crawl for most of the budget, then embed whatever new jobs have no vector yet."""
    budget = crawl_budget_seconds()
    started = time.monotonic()
    conn = connect()
    try:
        crawl = run_crawl(conn, budget_seconds=int(budget * 0.65))
        try:
            embedded = embed_mod.embed_pending(conn, embedder(), deadline=started + budget - 10)
        except RuntimeError as e:  # e.g. VOYAGE_API_KEY not set: the crawl still stands
            embedded = {"embedded": 0, "error": str(e)}
        try:
            digest = send_digest(conn)
        except Exception as e:  # a mail problem must not fail the crawl that already saved its work
            digest = {"sent": 0, "error": f"{type(e).__name__}: {e}"}
        return {"crawl": crawl, "embed": embedded, "digest": digest}
    finally:
        conn.close()


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/cron/crawl", dependencies=[Depends(cron_or_admin)])
def cron_crawl() -> dict:
    return _crawl_then_embed()


@app.post("/api/crawl", dependencies=[Depends(admin)])
def crawl_now() -> dict:
    return _crawl_then_embed()


@app.post("/api/embed", dependencies=[Depends(admin)])
def embed_now(limit: int = Query(500, ge=1, le=5000)) -> dict:
    conn = connect()
    try:
        return embed_mod.embed_pending(conn, embedder(), limit=limit)
    finally:
        conn.close()


@app.post("/api/digest", dependencies=[Depends(admin)])
def digest_now(dry_run: bool = False) -> dict:
    """Send the digest now, or with ``dry_run=true`` show what it would say without sending or remembering anything."""
    conn = connect()
    try:
        try:
            return send_digest(conn, dry_run=dry_run)
        except OSError as e:  # smtplib and ssl failures (refused, timeout, bad login, TLS) are OSErrors
            raise HTTPException(status_code=502, detail=f"Could not send email: {e}")
    finally:
        conn.close()


@app.put("/api/profile", dependencies=[Depends(admin)])
def put_profile(body: ProfileIn) -> dict:
    country = (body.country or candidate_country()).upper()
    conn = connect()
    try:
        try:
            saved = embed_mod.save_profile(conn, body.cv_text, country, embedder())
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        saved["eligibility"] = recompute_eligibility(conn, country)
        return saved
    finally:
        conn.close()


@app.get("/api/jobs", dependencies=[Depends(admin)])
def jobs(
    limit: int = Query(50, ge=1, le=200),
    min_similarity: float = Query(0.0, ge=0.0, le=1.0),
    max_age_days: int | None = Query(None, ge=1, le=365),
) -> dict:
    conn = connect()
    try:
        if not conn.execute("select 1 from profile_chunks limit 1").fetchone():
            raise HTTPException(status_code=409, detail="No CV yet: PUT /api/profile first")
        rows = rank_jobs(conn, limit=limit, min_similarity=min_similarity, max_age_days=max_age_days)
        for r in rows:
            r["similarity"] = float(r["similarity"])
        return {"count": len(rows), "jobs": rows}
    finally:
        conn.close()


@app.get("/api/stats", dependencies=[Depends(admin)])
def get_stats() -> dict:
    conn = connect()
    try:
        return stats(conn)
    finally:
        conn.close()


@app.get("/api/_debug/path")
def debug_path(request: Request) -> dict:
    """Temporary: show the path FastAPI received, to diagnose Vercel routing. Remove once routing works."""
    scope = request.scope
    return {
        "path": scope.get("path"),
        "raw_path": (scope.get("raw_path") or b"").decode(),
        "root_path": scope.get("root_path"),
        "query": scope.get("query_string", b"").decode(),
        "vercel_headers": {k: v for k, v in request.headers.items() if k.startswith(("x-vercel", "x-matched"))},
    }


_PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Matches</title>
<style>body{font:15px system-ui;max-width:60rem;margin:2rem auto;padding:0 1rem}td,th{padding:.4rem .6rem;text-align:left;
border-bottom:1px solid #8884}a{color:inherit}.s{font-variant-numeric:tabular-nums}</style>
<h1>Best matches</h1><p id=m>Loading…</p><table id=t hidden><thead><tr><th>Match<th>Role<th>Company<th>Location<th>Posted
</thead><tbody></tbody></table>
<script>
let k=localStorage.token||(localStorage.token=prompt("Admin token")||"");
fetch("/api/jobs?limit=100",{headers:{Authorization:"Bearer "+k}}).then(async r=>{
 if(r.status==401){localStorage.removeItem("token");return m.textContent="Wrong token — reload."}
 const d=await r.json(); if(!r.ok)return m.textContent=d.detail;
 m.textContent=d.count+" jobs"; t.hidden=false;
 t.tBodies[0].innerHTML=d.jobs.map(j=>`<tr><td class=s>${(j.similarity*100).toFixed(1)}
 <td><a href="${j.url}" target=_blank rel=noopener>${j.title.replace(/</g,"&lt;")}</a><td>${j.company.replace(/</g,"&lt;")}
 <td>${j.location.replace(/</g,"&lt;")}<td>${(j.posted_at||j.first_seen||"").slice(0,10)}`).join("")});
</script>"""


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return _PAGE
