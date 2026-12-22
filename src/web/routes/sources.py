"""Job source management routes."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from src.source_discovery import fetch_awesome_list
from src.web.deps import render
from src.web.services.config_service import get_source_stats, get_sources_list, toggle_source

router = APIRouter()


@router.get("/sources")
def sources_page(request: Request):
    sources = get_sources_list()
    source_stats, target_jobs = get_source_stats(sources)
    return render(
        request,
        "sources.html",
        {
            "sources": sources,
            "source_stats": source_stats,
            "target_jobs": target_jobs,
            "discovered": fetch_awesome_list()[:50],
        },
    )


@router.post("/sources/toggle")
async def toggle_source_endpoint(request: Request):
    form = await request.form()
    source_id = str(form.get("source_id", ""))
    enabled = form.get("enabled") == "true"
    toggle_source(source_id, enabled)
    sources = get_sources_list()
    source = next((s for s in sources if s.get("id") == source_id), None)
    if not source:
        return HTMLResponse("Source not found", status_code=404)
    stats, _ = get_source_stats([source])
    return render(request, "partials/source_row.html", {"s": source, "stats": stats[source["id"]]})
