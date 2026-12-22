"""Job-resume fit scoring."""

from __future__ import annotations

import contextvars
import json
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from src.ats import (
    CategoryScore,
    JobMatchResult,
    LegacyMatchResponse,
    is_non_engineering_title,
    should_queue,
)
from src.catalog_db import sync_target_company_watchlist
from src.config import get_config
from src.crawler.filters import candidate_country_code, is_job_eligible, parse_job_location
from src.crawler.location import candidate_matches_location
from src.enrich import is_stub_description
from src.db import (
    connect,
    get_job,
    get_jobs_by_status,
    get_profile,
    log_application_event,
    save_match_run,
    update_job,
)
from src.hiring_agent_bridge import format_evaluation_for_match, resume_to_text
from src.llm import chat_json, render_template
from src.llm.errors import LLMQuotaError
from src.llm.factory import get_pinned_model
from src.matching.eligibility_check import gate_queue_candidate
from src.matching.engine import MatchContext, grounded_match
from src.posting_age import reject_stale_postings
from src.profile import resolve_resume_variant_for_job
from src.rule_engine import UNCLASSIFIED_MARKER, score_job_rules
from src.tenant import resolve_user_id


# Re-export for callers that import from matcher
__all__ = ["CategoryScore", "JobMatchResult", "match_job", "match_all", "match_new_jobs", "count_matchable_new_jobs"]

_MATCH_RESUME_CHARS = 6000
_MATCH_GITHUB_CHARS = 2000
_MATCH_JOB_DESC_CHARS = 5000
# A posting shorter than this is a company blurb, not a job description: there
# is nothing to extract requirements from, and a model asked to anyway invents them.
MIN_DESCRIPTION_CHARS = 500


def eta_text(done: int, total: int, elapsed_seconds: float) -> str:
    """"3/25 done, ~N min left" from the batch's average pace so far."""
    if done <= 0 or total <= 0:
        return f"{done}/{total} done"
    remaining = max(total - done, 0)
    minutes = remaining * (elapsed_seconds / done) / 60
    return f"{done}/{total} done, ~{minutes:.0f} min left" if remaining else f"{done}/{total} done"


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 20].rstrip() + "\n… [truncated]"


def _record_match_failure(job_id: int, uid: int, error: str, cfg: dict[str, Any]) -> int:
    """Count a failed scoring attempt and retire the job once it keeps failing.

    Without this a job whose posting breaks extraction or JSON parsing stays
    ``new`` and is retried on every run forever, burning a model call each
    time.
    """
    job = get_job(job_id, user_id=uid) or {}
    attempts = int(job.get("match_attempts") or 0) + 1
    max_attempts = int((cfg.get("matching", {}) or {}).get("max_match_attempts", 3))
    fields: dict[str, Any] = {
        "match_attempts": attempts,
        "match_summary": f"MATCH ERROR ({attempts}/{max_attempts}) — {error}"[:500],
    }
    if attempts >= max_attempts:
        fields["status"] = "skipped"
        fields["classified_by"] = "match_error"
        fields["match_summary"] = f"SKIP — scoring failed {attempts} times: {error}"[:500]
    else:
        fields["status"] = "new"
    update_job(job_id, user_id=uid, **fields)
    log_application_event(
        job_id,
        "match_failed",
        {"attempts": attempts, "max_attempts": max_attempts, "error": error[:300]},
        user_id=uid,
    )
    return attempts


def match_job(
    job_id: int,
    user_id: int | None = None,
    *,
    context_cache: dict[str, MatchContext] | None = None,
    context_cache_lock: threading.Lock | None = None,
    batch_id: str | None = None,
) -> JobMatchResult | None:
    """Score one job.

    With ``batch_id`` the verdict is stored in ``match_runs`` under the pinned
    model and the job itself (status, score) is left untouched, so several
    models can score the same jobs side by side.

    ``context_cache`` lets a batch reuse the per-resume-variant match
    context (chunks, vectors, derived years/seniority) across jobs.
    ``context_cache_lock`` guards it when jobs are matched concurrently
    (e.g. from a thread pool) so two threads never build the same variant's
    context twice.
    """
    uid = resolve_user_id(user_id)
    job = get_job(job_id, user_id=uid)
    if not job:
        return None
    resume, resume_variant = resolve_resume_variant_for_job(job, uid)
    if not resume:
        raise RuntimeError("No profile loaded. Run: python cli.py upload-cv <pdf>")

    profile = get_profile(uid)
    job_title = job.get("title", "") or ""
    job_description = job.get("description_full") or job.get("description_short") or ""

    pin = get_pinned_model()
    if batch_id and not pin:
        raise RuntimeError("batch_id requires a pinned model (src.llm.factory.pinned_model)")

    def _record(**fields: Any) -> None:
        save_match_run(batch_id, job_id, pin[0], pin[1], user_id=uid, **fields)

    eligible, reason = is_job_eligible(job, resume)
    if not eligible and batch_id:
        _record(score=0, recommendation="skip", summary=f"SKIP — {reason}")
        return None
    if not eligible:
        update_job(
            job_id,
            user_id=uid,
            match_score=0,
            match_summary=f"SKIP — {reason}",
            match_details=json.dumps({"recommendation": "skip", "reason": reason}),
            status="skipped",
            classified_by="eligibility",
        )
        return None

    cc = candidate_country_code(resume)
    candidate_location = ""
    if resume.get("basics", {}).get("location"):
        loc = resume["basics"]["location"]
        candidate_location = ", ".join(
            p for p in [loc.get("city"), loc.get("region"), loc.get("countryCode")] if p
        )

    cfg = get_config()
    pipeline = cfg.get("pipeline", {})
    resume_limit = int(pipeline.get("match_resume_chars", _MATCH_RESUME_CHARS))
    github_limit = int(pipeline.get("match_github_chars", _MATCH_GITHUB_CHARS))
    desc_limit = int(pipeline.get("match_job_desc_chars", _MATCH_JOB_DESC_CHARS))

    threshold = cfg["match_threshold"]
    role_fit_min = int(pipeline.get("role_fit_min", 15))
    matching_cfg = cfg.get("matching", {})
    scoring_mode = matching_cfg.get("scoring_mode", "llm")
    rules_cfg = matching_cfg.get("rules", {})

    result: JobMatchResult | None = None

    if scoring_mode == "grounded":
        if context_cache is None:
            context = MatchContext.build(resume, user_id=uid, cfg=cfg)
        elif context_cache_lock is None:
            context = context_cache.get(resume_variant)
            if context is None:
                context = MatchContext.build(resume, user_id=uid, cfg=cfg)
                context_cache[resume_variant] = context
        else:
            with context_cache_lock:
                context = context_cache.get(resume_variant)
                if context is None:
                    context = MatchContext.build(resume, user_id=uid, cfg=cfg)
                    context_cache[resume_variant] = context
        result = grounded_match(job, resume, user_id=uid, cfg=cfg, context=context)

    if result is None and scoring_mode in ("rules", "hybrid"):
        rules_result = score_job_rules(
            resume, job, rules_cfg, threshold=threshold, role_fit_min=role_fit_min
        )
        if scoring_mode == "rules":
            result = rules_result
        else:
            hybrid_band = int(rules_cfg.get("hybrid_band", 10))
            unclassified = UNCLASSIFIED_MARKER in rules_result.role_fit.evidence
            near_threshold = abs(rules_result.overall_score - threshold) <= hybrid_band
            if not (unclassified or near_threshold):
                result = rules_result

    if result is None:
        resume_text, github_text = resume_to_text(
            resume, profile.get("github_json") if profile else None
        )
        profile_evaluation = format_evaluation_for_match(
            profile.get("evaluation_json") if profile else None,
            job_title=job_title,
            job_description=job_description,
            user_id=uid,
        )
        system = render_template("job_match_system.jinja")
        user = render_template(
            "job_match_criteria.jinja",
            resume_text=_clip(resume_text, resume_limit),
            github_text=_clip(github_text, github_limit),
            profile_evaluation=profile_evaluation,
            job_title=job_title,
            job_company=job.get("company", ""),
            job_location=job.get("location", ""),
            job_description=_clip(job_description, desc_limit),
            candidate_location=candidate_location,
            candidate_country=cc,
        )

        model = cfg["quality_model"]
        try:
            data = chat_json(
                user,
                system=system,
                model=model,
                schema=LegacyMatchResponse,
                temperature=0.0,
            )
            result = JobMatchResult(**LegacyMatchResponse(**data).model_dump(), engine="llm")
        except (ValueError, json.JSONDecodeError) as e:
            if batch_id:
                _record(error=str(e)[:500])
                return None
            _record_match_failure(job_id, uid, str(e), cfg)
            print(f"  [match] job {job_id}: {e}")
            return None

    parsed = parse_job_location(
        job.get("location", ""),
        job.get("description_full") or job.get("description_short") or "",
    )
    if parsed.allowed_country_codes:
        loc_ok, loc_reason = candidate_matches_location(parsed, cc)
        if not loc_ok:
            capped = min(result.overall_score, 30)
            result = result.model_copy(
                update={
                    "overall_score": capped,
                    "recommendation": "skip",
                    "gaps": result.gaps + [loc_reason],
                }
            )

    if is_non_engineering_title(job.get("title", "")):
        result = result.model_copy(
            update={
                "overall_score": min(result.overall_score, 30),
                "recommendation": "skip",
                "gaps": result.gaps + ["Non-engineering role"],
            }
        )

    maybe_boost = int(pipeline.get("maybe_score_boost", 10))
    queue_ok, queue_reason = should_queue(
        result,
        threshold,
        role_fit_min=role_fit_min,
        maybe_score_boost=maybe_boost,
    )

    # Last gate before queueing: location regexes keep missing new phrasings of
    # "US only", so the few roles that would be queued are read by the model.
    gate_blocked = False
    if queue_ok and not batch_id and matching_cfg.get("verify_eligibility", True):
        gate_blocked, gate_reason, result = gate_queue_candidate(job, cc, result)
        if gate_blocked:
            queue_ok, queue_reason = False, gate_reason

    summary = (
        f"{result.recommendation.upper()} ({result.overall_score}/100). "
        + "; ".join(result.strengths[:3])
    )
    if not queue_ok:
        summary += f" — not queued: {queue_reason}"
    status = "queued" if queue_ok else ("skipped" if gate_blocked else "scored")

    if batch_id:
        _record(
            score=result.overall_score,
            recommendation=result.recommendation,
            queued=queue_ok,
            summary=summary,
            details=result.model_dump(),
        )
        return result

    update_job(
        job_id,
        user_id=uid,
        match_score=result.overall_score,
        match_summary=summary,
        match_details=json.dumps(result.model_dump()),
        status=status,
        classified_by="eligibility_model" if gate_blocked else result.engine,
    )
    log_application_event(
        job_id,
        "matched",
        {
            "score": result.overall_score,
            "recommendation": result.recommendation,
            "queued": queue_ok,
            "reason": queue_reason if not queue_ok else "",
        },
        user_id=uid,
    )
    return result


# A company that lists one role in every office or country posts it many
# times, and a target company is ranked first, so without a cap one employer
# can take every slot in a batch.
MAX_PER_COMPANY_PER_BATCH = 3


def skip_duplicate_postings(user_id: int | None = None) -> int:
    """Skip 'new' jobs that repeat another's company, title and location.

    One of each group is kept (the best vector score, then the oldest) and the
    rest are skipped with a pointer to it, so scoring is not spent several
    times on the same role. Returns how many were skipped.
    """
    uid = resolve_user_id(user_id)
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT uj.id, uj.vector_score, cj.company, cj.title, cj.location
            FROM user_jobs uj JOIN catalog_jobs cj ON cj.id = uj.catalog_job_id
            WHERE uj.user_id = ? AND uj.status = 'new'
            """,
            (uid,),
        ).fetchall()
    groups: dict[tuple[str, str, str], list] = {}
    for r in rows:
        key = tuple((r[f] or "").strip().lower() for f in ("company", "title", "location"))
        if all(key[:2]):
            groups.setdefault(key, []).append(r)
    skipped = 0
    for members in groups.values():
        if len(members) < 2:
            continue
        members.sort(key=lambda r: (-(r["vector_score"] if r["vector_score"] is not None else -1), r["id"]))
        keep = members[0]["id"]
        for r in members[1:]:
            update_job(
                r["id"],
                user_id=uid,
                status="skipped",
                classified_by="duplicate",
                match_summary=f"SKIP — duplicate of job {keep} (same company, title and location)",
            )
            skipped += 1
    return skipped


def select_matchable_jobs(
    limit: int, user_id: int | None = None
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Next ``limit`` new jobs worth an LLM call, plus counts of those passed over."""
    matching = get_config().get("matching", {})
    prefilter_on = matching.get("vector_prefilter_enabled", True)
    vector_llm_min = float(matching.get("vector_llm_min_score", 0.50))
    min_description_chars = int(matching.get("min_description_chars", MIN_DESCRIPTION_CHARS))
    # Stub-description jobs are dropped below but stay 'new', so they keep
    # heading the queue; fetch a wider window so they cannot use up every slot.
    jobs = get_jobs_by_status(
        "new",
        limit=limit * 10 + 100,
        user_id=user_id,
        vector_llm_min=vector_llm_min if prefilter_on else None,
        prefilter_enabled=prefilter_on,
        require_description=True,
    )
    skipped = {"skipped_no_desc": 0, "skipped_vector": 0}
    selected: list[dict[str, Any]] = []
    per_company: Counter[str] = Counter()
    for job in jobs:
        if len(selected) >= limit:
            break
        if prefilter_on:
            vs = job.get("vector_score")
            if vs is not None and vs < vector_llm_min:
                skipped["skipped_vector"] += 1
                continue
        desc = job.get("description_full") or job.get("description_short") or ""
        if is_stub_description(desc) or len(desc.strip()) < min_description_chars:
            skipped["skipped_no_desc"] += 1
            continue
        company = (job.get("company") or "").strip().lower()
        if company and per_company[company] >= MAX_PER_COMPANY_PER_BATCH:
            continue  # stays 'new'; a later batch reaches it
        per_company[company] += 1
        selected.append(job)
    return selected, skipped


def match_all(
    limit: int | None = None,
    user_id: int | None = None,
    *,
    log_fn: Callable[[str], None] | None = None,
) -> dict[str, int]:
    cfg = get_config()
    if limit is None:
        limit = int(cfg.get("pipeline", {}).get("match_limit", 50))
    matching = cfg.get("matching", {})

    aged = reject_stale_postings(user_id=user_id)
    if aged["rejected"] and log_fn:
        log_fn(f"  Rejected {aged['rejected']} postings open longer than the age limit")

    dupes = skip_duplicate_postings(user_id)
    if dupes and log_fn:
        log_fn(f"  Skipped {dupes} duplicate postings")

    to_match, skipped = select_matchable_jobs(limit=limit, user_id=user_id)
    context_cache: dict[str, MatchContext] = {}
    context_cache_lock = threading.Lock()
    stats = {
        "processed": 0,
        "scored": 0,
        "queued": 0,
        "skipped_no_desc": 0,
        "skipped_vector": 0,
        "errors": 0,
        "quota_stopped": 0,
    }
    quota_hit = threading.Event()
    stats_lock = threading.Lock()
    stats.update(skipped)
    workers = max(1, int(cfg.get("pipeline", {}).get("match_workers", 4)))

    def _emit(msg: str) -> None:
        print(msg)
        if log_fn:
            log_fn(msg)

    batch_started = time.monotonic()

    def _match_one(index: int, job: dict[str, Any]) -> None:
        if quota_hit.is_set():
            return  # the provider is out of capacity; leave the rest untouched as 'new'
        title = (job.get("title") or "Untitled")[:50]
        _emit(f"  [match] {index}/{len(to_match)} job {job['id']}: {title}")
        job_started = time.monotonic()
        try:
            match_job(
                job["id"],
                user_id=user_id,
                context_cache=context_cache,
                context_cache_lock=context_cache_lock,
            )
            updated = get_job(job["id"], user_id=user_id)
            if not updated:
                return
            with stats_lock:
                stats["processed"] += 1
                if updated.get("status") == "queued":
                    stats["queued"] += 1
                elif updated.get("status") == "scored":
                    stats["scored"] += 1
                finished = stats["processed"] + stats["errors"]
            score = updated.get("match_score")
            _emit(
                f"  [match]   job {job['id']} → {updated.get('status')}"
                f"{f' ({score:.0f})' if score is not None else ''} in "
                f"{time.monotonic() - job_started:.0f}s; "
                f"{eta_text(finished, len(to_match), time.monotonic() - batch_started)}"
            )
        except LLMQuotaError as e:
            # Not this job's fault: do not count an attempt (three would retire
            # it), do not store a score, and stop spending calls this run.
            with stats_lock:
                stats["quota_stopped"] = 1
            quota_hit.set()
            _emit(f"  [match] job {job['id']}: provider quota reached ({e}); stopping, job left as 'new'")
        except Exception as e:
            with stats_lock:
                stats["errors"] += 1
            try:
                _record_match_failure(job["id"], resolve_user_id(user_id), str(e), cfg)
            except Exception:  # never let bookkeeping mask the original error
                pass
            _emit(f"  [match] job {job['id']}: {e}")

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [
            # Workers don't inherit the tenant ContextVar; without a copy the
            # config lookup falls back to platform settings (wrong model).
            executor.submit(contextvars.copy_context().run, _match_one, index, job)
            for index, job in enumerate(to_match, start=1)
        ]
        for future in as_completed(futures):
            future.result()  # surface any bug the try/except above didn't catch

    _emit(
        f"  Matched {stats['processed']} jobs "
        f"({stats['scored']} scored, {stats['queued']} queued)"
    )
    if stats["quota_stopped"]:
        _emit("  Stopped early: the model provider's rate or daily quota is used up. "
              "The remaining jobs stay 'new'; run again once it resets.")
    if stats["skipped_no_desc"]:
        _emit(f"  Skipped {stats['skipped_no_desc']} without descriptions")
    if stats["skipped_vector"]:
        _emit(f"  Skipped {stats['skipped_vector']} below vector threshold")

    if stats["processed"]:
        watchlist = sync_target_company_watchlist(
            resolve_user_id(user_id),
            threshold=int(cfg.get("match_threshold", 70)),
            auto_max=int(matching.get("auto_target_max", 50)),
            auto_prune_days=int(matching.get("auto_target_prune_days", 60)),
        )
        if watchlist["added"] or watchlist["pruned"]:
            _emit(
                f"  Target watchlist: +{watchlist['added']} auto-added, "
                f"-{watchlist['pruned']} auto-pruned"
            )

    return stats


def count_matchable_new_jobs(user_id: int | None = None) -> int:
    from src.tenant import resolve_user_id

    cfg = get_config()
    matching = cfg.get("matching", {})
    prefilter_on = matching.get("vector_prefilter_enabled", True)
    vector_llm_min = float(matching.get("vector_llm_min_score", 0.50))
    uid = resolve_user_id(user_id)
    min_chars = int(matching.get("min_description_chars", MIN_DESCRIPTION_CHARS))
    extra = ""
    params: list[Any] = [uid, min_chars]
    if prefilter_on:
        extra = " AND (uj.vector_score IS NULL OR uj.vector_score >= ?)"
        params.append(vector_llm_min)
    with connect() as conn:
        row = conn.execute(
            f"""
            SELECT COUNT(*) FROM user_jobs uj
            JOIN catalog_jobs cj ON cj.id = uj.catalog_job_id
            WHERE uj.user_id = ? AND uj.status = 'new'
              AND LENGTH(TRIM(COALESCE(NULLIF(cj.description_full, ''), cj.description_short, ''))) >= ?
              AND (
                (cj.description_full IS NOT NULL AND cj.description_full != ''
                  AND cj.description_full NOT LIKE '{{"%')
                OR (cj.description_short IS NOT NULL AND cj.description_short != '')
              ){extra}
            """,
            params,
        ).fetchone()
    return int(row[0]) if row else 0


def match_new_jobs(
    limit: int | None = None,
    user_id: int | None = None,
    *,
    all_remaining: bool = False,
) -> dict[str, int]:
    """Score new jobs via LLM, moving them to scored or queued."""
    totals = {
        "processed": 0,
        "scored": 0,
        "queued": 0,
        "skipped_no_desc": 0,
        "skipped_vector": 0,
        "errors": 0,
        "batches": 0,
    }
    while True:
        batch = match_all(limit=limit, user_id=user_id)
        totals["batches"] += 1
        for key in ("processed", "scored", "queued", "skipped_no_desc", "skipped_vector", "errors"):
            totals[key] += batch.get(key, 0)
        if not all_remaining or batch.get("processed", 0) == 0:
            break
    return totals
