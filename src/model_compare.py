"""Score the same jobs with each pinned model, keeping every verdict in ``match_runs``."""

from __future__ import annotations

import contextvars
import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any

from src.config import get_config
from src.db import (
    compared_job_ids,
    get_job,
    get_match_runs_for_model,
    log_application_event,
    save_pipeline_run,
    update_job,
)
from src.llm.catalog import COMPARE_MODELS
from src.llm.factory import pinned_model
from src.matcher import match_job, select_matchable_jobs
from src.matching.engine import MatchContext
from src.tenant import resolve_user_id


def new_batch_id() -> str:
    return datetime.utcnow().strftime("cmp-%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]


def run_model_comparison(
    models: list[tuple[str, str]] | None = None,
    limit: int | None = None,
    user_id: int | None = None,
    *,
    include_compared: bool = False,
) -> dict[str, Any]:
    """Run one match pass per ``(provider, model)`` over an identical job set.

    Jobs that earlier batches already scored are skipped unless
    ``include_compared`` is set, so each batch covers fresh jobs.
    """
    models = models or COMPARE_MODELS
    cfg = get_config()
    uid = resolve_user_id(user_id)
    limit = limit if limit is not None else int(cfg.get("pipeline", {}).get("match_limit", 100))
    workers = max(1, int(cfg.get("pipeline", {}).get("match_workers", 4)))

    done = set() if include_compared else compared_job_ids(uid)
    candidates, _ = select_matchable_jobs(limit=limit + len(done), user_id=uid)
    jobs = [j for j in candidates if j["id"] not in done][:limit]
    batch_id = new_batch_id()
    print(f"\n── Model comparison {batch_id}: {len(jobs)} jobs × {len(models)} models ──")

    summary: dict[str, Any] = {"batch_id": batch_id, "jobs": len(jobs), "models": {}}
    for provider, model in models:
        label = f"{provider}/{model}"
        started = datetime.utcnow().isoformat()
        errors: list[str] = []
        context_cache: dict[str, MatchContext] = {}
        context_lock = threading.Lock()

        def _one(index: int, job: dict[str, Any]) -> None:
            print(f"  [{label}] {index}/{len(jobs)} job {job['id']}: {(job.get('title') or '')[:50]}")
            try:
                with pinned_model(provider, model):
                    match_job(
                        job["id"],
                        user_id=uid,
                        context_cache=context_cache,
                        context_cache_lock=context_lock,
                        batch_id=batch_id,
                    )
            except Exception as e:
                errors.append(f"job {job['id']}: {e}")
                print(f"  [{label}] job {job['id']}: {e}")

        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [
                executor.submit(contextvars.copy_context().run, _one, i, job)
                for i, job in enumerate(jobs, start=1)
            ]
            for future in as_completed(futures):
                future.result()

        summary["models"][label] = {"errors": len(errors)}
        save_pipeline_run(
            f"{batch_id}:{provider}:{model}",
            ["match"],
            {"batch_id": batch_id, "model": label, "jobs": len(jobs), "errors": len(errors)},
            errors,
            errors[0] if errors else None,
            started,
            datetime.utcnow().isoformat(),
            user_id=uid,
        )
    return summary



def promote_model_verdicts(provider: str, model: str, user_id: int | None = None) -> list[int]:
    """Apply one model's queue-worthy verdicts to jobs still ``new``; returns promoted job ids."""
    uid = resolve_user_id(user_id)
    promoted: list[int] = []
    for run in get_match_runs_for_model(provider, model, queued_only=True, user_id=uid):
        job = get_job(run["job_id"], user_id=uid)
        if not job or job.get("status") != "new" or run["job_id"] in promoted:
            continue
        details = json.loads(run["details_json"] or "{}")
        update_job(
            run["job_id"],
            user_id=uid,
            match_score=run["score"],
            match_summary=run["summary"],
            match_details=run["details_json"],
            status="queued",
            classified_by=details.get("engine", "llm"),
        )
        log_application_event(
            run["job_id"],
            "matched",
            {"score": run["score"], "recommendation": run["recommendation"], "queued": True,
             "promoted_from": f"{provider}/{model}", "batch_id": run["batch_id"]},
            user_id=uid,
        )
        promoted.append(run["job_id"])
    return promoted
