"""A last gate before a role is queued: is the posting open to this candidate?

Regexes over location strings and descriptions kept missing new phrasings
("hired within the United States", "approved to hire in ...", "authorized to
work for any employer in the U.S."), and each miss queued a role the candidate
could not take. A model reads those sentences reliably, so it checks the few
roles that would otherwise be queued. One call per would-be candidate.
"""

from __future__ import annotations

import logging
from typing import Literal

from pydantic import BaseModel

from src.ats import JobMatchResult, parse_match_details
from src.config import get_config
from src.crawler.location import country_name, says_worldwide
from src.db import get_jobs_by_status, log_application_event, update_job
from src.llm import chat_json, render_template
from src.profile import load_resume
from src.crawler.filters import candidate_country_code
from src.tenant import resolve_user_id

logger = logging.getLogger(__name__)

MAX_POSTING_CHARS = 7000
DEFAULT_NUM_PREDICT = 1500


UNCONFIRMED_WARNING = "Location unconfirmed: the posting does not say it is open outside its hiring countries."
UNVERIFIED_WARNING = "Location eligibility was not verified (the check failed)."
GATE_WARNING_PREFIXES = ("Location unconfirmed", "Location eligibility was not verified")


class EligibilityVerdict(BaseModel):
    eligible: Literal["yes", "no", "unclear"] = "unclear"
    evidence: str = ""


def verify_eligibility(job: dict, country_code: str, *, model: str | None = None) -> EligibilityVerdict:
    """Ask the model; anything it cannot decide (or malformed output) is "unclear"."""
    cfg = get_config()
    country = country_name(country_code) or "an unspecified country"
    text = (job.get("description_full") or job.get("description_short") or "")[:MAX_POSTING_CHARS]
    prompt = render_template(
        "eligibility_check.jinja",
        country=country,
        job_title=job.get("title", "") or "",
        job_company=job.get("company", "") or "",
        job_location=job.get("location", "") or "not stated",
        job_text=text,
    )
    data = chat_json(
        prompt,
        system=render_template("eligibility_check_system.jinja"),
        model=model or cfg["quality_model"],
        schema=EligibilityVerdict,
        temperature=0.0,
        num_predict=int(cfg.get("matching", {}).get("eligibility_num_predict", DEFAULT_NUM_PREDICT)),
    )
    answer = str(data.get("eligible", "unclear")).strip().lower()
    return EligibilityVerdict(eligible=answer if answer in ("yes", "no", "unclear") else "unclear", evidence=str(data.get("evidence", ""))[:240])


def gate_queue_candidate(job: dict, country_code: str, result: JobMatchResult) -> tuple[bool, str, JobMatchResult]:
    """``(blocked, reason, result)``: block on a clear "no"; otherwise note what is unconfirmed."""
    country = country_name(country_code) or country_code
    # Idempotent: drop what an earlier run of this gate added before deciding again.
    result = result.model_copy(update={"warnings": [w for w in result.warnings if not w.startswith(GATE_WARNING_PREFIXES)]})
    if says_worldwide(job.get("location", "")):
        return False, "", result  # the listing itself says it is open worldwide: no model call needed
    try:
        verdict = verify_eligibility(job, country_code)
    except Exception as e:  # never decide a role's fate on a failed check
        logger.warning("[eligibility] job %s: check failed (%s)", job.get("id"), e)
        return False, "", result.model_copy(update={"warnings": [*result.warnings, UNVERIFIED_WARNING]})
    if verdict.eligible == "no":
        return True, f"Not open to a candidate in {country}: {verdict.evidence}".strip(": "), result
    if verdict.eligible == "unclear":
        return False, "", result.model_copy(update={"warnings": [*result.warnings, UNCONFIRMED_WARNING]})
    return False, "", result


def verify_queued_jobs(user_id: int | None = None) -> list[dict]:
    """Run the gate over jobs already queued; blocked ones are skipped, unclear ones flagged."""
    uid = resolve_user_id(user_id)
    country_code = candidate_country_code(load_resume(uid))
    changed: list[dict] = []
    for job in get_jobs_by_status("queued", limit=500, user_id=uid):
        result = parse_match_details(job)
        if result is None:
            continue
        blocked, reason, updated = gate_queue_candidate(job, country_code, result)
        if blocked:
            update_job(job["id"], user_id=uid, status="skipped", classified_by="eligibility_model", match_summary=f"SKIP — {reason}"[:500])
            log_application_event(job["id"], "status_change", {"from": "queued", "to": "skipped", "reason": reason[:300]}, user_id=uid)
            changed.append({"id": job["id"], "title": job.get("title", ""), "outcome": "skipped", "note": reason})
        elif updated.warnings != result.warnings:
            update_job(job["id"], user_id=uid, match_details=updated.model_dump_json())
            changed.append({"id": job["id"], "title": job.get("title", ""), "outcome": "flagged", "note": updated.warnings[-1]})
        else:
            changed.append({"id": job["id"], "title": job.get("title", ""), "outcome": "confirmed open", "note": ""})
    return changed
