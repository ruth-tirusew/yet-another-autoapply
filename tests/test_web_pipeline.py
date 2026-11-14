"""HTTP-level tests for src/web/routes/pipeline.py."""

from __future__ import annotations

from unittest import mock

from src.web.services.pipeline_runner import start_run
from src.web.services.ui_helpers import pipeline_health
from tests.web_helpers import auth_client  # noqa: F401


def test_pipeline_page_renders_on_empty_db(auth_client):
    resp = auth_client.get("/pipeline")
    assert resp.status_code == 200


def test_pipeline_status_partial_renders(auth_client):
    resp = auth_client.get("/partials/pipeline-status")
    assert resp.status_code == 200


def test_pipeline_run_returns_409_when_already_busy(auth_client):
    with mock.patch(
        "src.web.routes.pipeline.start_run", side_effect=RuntimeError("pipeline already running")
    ):
        resp = auth_client.post("/pipeline/run", data={"stages": "crawl"})
    assert resp.status_code == 409
    assert "already running" in resp.text


def test_pipeline_run_starts_with_requested_stages(auth_client):
    with mock.patch("src.web.routes.pipeline.start_run") as mocked_start:
        resp = auth_client.post("/pipeline/run", data={"stages": "crawl,match"})
    assert resp.status_code == 200
    args, kwargs = mocked_start.call_args
    assert args[0] == ["crawl", "match"]
    assert kwargs["user_id"] == 1


def test_pipeline_status_stream_sends_terminal_state_and_closes(auth_client):
    resp = auth_client.get("/stream/pipeline-status")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert resp.text.startswith("event: update\ndata: ")
    assert 'id="pipeline-status"' in resp.text


def test_jobs_list_sort_params(auth_client):
    for qs in ("sort=title&dir=asc", "sort=first_seen&dir=desc", "sort=bogus; DROP TABLE x"):
        assert auth_client.get(f"/jobs?{qs}").status_code == 200


def test_jobs_list_min_score_with_bad_value(auth_client):
    assert auth_client.get("/jobs?sort=title&dir=asc&min_score=80").status_code == 200
    assert auth_client.get("/jobs?min_score=abc").status_code == 200


def test_health_reaches_100_when_every_stage_is_complete():
    readiness = {
        "status_counts": {"scored": 2, "queued": 1},
        "jobs_scored": 2,
        "jobs_queued": 1,
        "jobs_needing_enrich": 0,
    }
    assert pipeline_health(readiness)["percent"] == 100


def test_requested_stages_run_in_pipeline_order():
    with mock.patch("src.web.services.pipeline_runner.threading.Thread") as thread, mock.patch.dict(
        "src.web.services.pipeline_runner._runs", clear=False
    ):
        run = start_run(["match", "enrich", "sync", "crawl"], user_id=987654)
    assert run.stages_requested == ["crawl", "sync", "enrich", "match"]
    assert thread.call_args.kwargs["args"][0] == ["crawl", "sync", "enrich", "match"]


def test_score_batch_stream_renders_the_compact_box(auth_client):
    resp = auth_client.get("/stream/score-batch-status")
    assert resp.status_code == 200
    assert 'id="score-batch-status"' in resp.text
    assert 'id="pipeline-status"' not in resp.text


def test_score_batch_box_connects_to_its_own_stream():
    from pathlib import Path

    template = Path("src/web/templates/partials/score_batch_status.html").read_text()
    assert "/stream/score-batch-status" in template
    assert "/stream/pipeline-status" not in template


def test_export_downloads_workbook_without_writing_to_disk(auth_client, tmp_path):
    import io

    from openpyxl import load_workbook

    with mock.patch("src.settings.DATA_DIR", tmp_path):
        resp = auth_client.get("/export/jobs.xlsx")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert resp.headers["content-disposition"] == 'attachment; filename="jobs_results.xlsx"'
    assert load_workbook(io.BytesIO(resp.content)).sheetnames == ["All Jobs", "Summary"]
    assert not list(tmp_path.rglob("*.xlsx"))


def test_export_is_not_a_pipeline_stage():
    from src.web.services.pipeline_runner import STAGES

    assert "export" not in STAGES
