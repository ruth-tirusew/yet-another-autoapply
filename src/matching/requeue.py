"""Re-apply the queueing rules to results that are already stored.

When a threshold changes (for example ``matching.must_coverage_min``) the jobs
scored under the old value would otherwise stay skipped until they are scored
again, which costs model calls. The recommendation is a pure function of the
stored verdicts, so it can be recomputed for free.
"""

from __future__ import annotations

import re
from typing import Any

from src.ats import is_non_engineering_title, parse_match_details, should_queue
from src.config import get_config
from src.crawler.filters import candidate_country_code
from src.crawler.location import candidate_matches_location, parse_job_location
from src.db import get_jobs_by_status, log_application_event, update_job
from src.matching.scoring import derive_recommendation
from src.profile import load_resume
from src.tenant import resolve_user_id

# The reasons derive_recommendation appends to warnings when it decides "skip".
_SKIP_REASON_RE = re.compile(r"^(?:Role fit \d+/\d+ below minimum|Only \d+% of required items covered|Score \d+ )")


def requeue_scored_jobs(user_id: int | None = None, *, dry_run: bool = False) -> list[dict[str, Any]]:
    """Queue ``scored`` jobs that the current rules would now queue; returns what changed."""
    uid = resolve_user_id(user_id)
    cfg = get_config()
    pipeline = cfg.get("pipeline", {})
    matching = cfg.get("matching", {})
    threshold = int(cfg.get("match_threshold", 70))
    role_fit_min = int(pipeline.get("role_fit_min", 15))
    maybe_boost = int(pipeline.get("maybe_score_boost", 10))
    must_coverage_min = float(matching.get("must_coverage_min", 0.5))
    country = candidate_country_code(load_resume(uid))

    changed: list[dict[str, Any]] = []
    for job in get_jobs_by_status("scored", limit=5000, user_id=uid):
        result = parse_match_details(job)
        if result is None or result.engine != "grounded" or not result.requirements:
            continue
        description = job.get("description_full") or job.get("description_short") or ""
        eligible, _ = candidate_matches_location(parse_job_location(job.get("location", ""), description), country)
        if not eligible or is_non_engineering_title(job.get("title", "")):
            continue

        recommendation, _reason = derive_recommendation(
            overall=result.overall_score,
            verdicts=result.requirements,
            role_fit=result.role_fit,
            threshold=threshold,
            role_fit_min=role_fit_min,
            must_coverage_min=must_coverage_min,
        )
        updated = result.model_copy(
            update={
                "recommendation": recommendation,
                "warnings": [w for w in result.warnings if not _SKIP_REASON_RE.match(w)],
            }
        )
        queue_ok, _ = should_queue(updated, threshold, role_fit_min=role_fit_min, maybe_score_boost=maybe_boost)
        if not queue_ok:
            continue

        changed.append({"id": job["id"], "title": job.get("title", ""), "score": updated.overall_score, "was": result.recommendation})
        if dry_run:
            continue
        summary = f"{updated.recommendation.upper()} ({updated.overall_score}/100). " + "; ".join(updated.strengths[:3])
        update_job(job["id"], user_id=uid, status="queued", match_summary=summary, match_details=updated.model_dump_json())
        log_application_event(
            job["id"],
            "status_change",
            {"from": "scored", "to": "queued", "reason": f"re-applied queue rules (must_coverage_min={must_coverage_min})"},
            user_id=uid,
        )
    return changed
