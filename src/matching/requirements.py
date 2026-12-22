"""Stage 1 — extract structured requirements from a posting, once per posting.

The extraction is cached on the shared ``catalog_jobs`` row and keyed by a
hash of the text it was derived from, so a posting whose description is later
enriched is re-extracted automatically while every user who already has that
job in their queue reuses the same requirement objects.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Sequence

from pydantic import BaseModel, Field

from src.catalog_db import update_catalog_job
from src.config_store import get_merged_config
from src.db import connect
from src.llm import chat_json, render_template
from src.llm.errors import LLMQuotaError
from src.matching.chunking import heuristic_requirements, requirement_section
from src.matching.models import Requirement, RequirementSet
from src.matching.scoring import extract_required_years

logger = logging.getLogger(__name__)

PROMPT_VERSION = "req-v2"
MAX_REQUIREMENTS = 18

# Output budget for one extraction call: ~18 short requirements fit in well under
# this, so a small model that starts looping is cut off in ~2 minutes, not 7.
EXTRACT_NUM_PREDICT = 1200  # default; hosted reasoning models need more (matching.extract_num_predict)
EXTRACT_CHARS = 6000

_SENIORITY_WORDS = (
    "intern", "junior", "mid", "senior", "staff", "principal",
    "lead", "manager", "director", "vp",
)


class _ExtractedRequirement(BaseModel):
    text: str = ""
    kind: str = "must"
    category: str = "skill"
    terms: list[str] = Field(default_factory=list)


class _ExtractionResponse(BaseModel):
    seniority: str = ""
    years_required: int | None = None
    requirements: list[_ExtractedRequirement] = Field(default_factory=list)


class _ExtractionSchema(_ExtractionResponse):
    """What the model is *constrained* to emit; parsing still uses the lenient class above.

    With every field optional, ``{}`` is a valid answer and a small model
    emits it for some postings, which was read as "no requirements" and the
    job never got evaluated. Requiring the list closes that exit.
    """

    requirements: list[_ExtractedRequirement] = Field(min_length=1)


def source_text(job: dict[str, Any]) -> str:
    """The posting text requirements are derived from: title + requirements section."""
    description = job.get("description_full") or job.get("description_short") or ""
    section = requirement_section(description)
    return f"{job.get('title') or ''}\n\n{section}".strip()


def source_hash(job: dict[str, Any]) -> str:
    return hashlib.sha256(source_text(job).encode("utf-8")).hexdigest()[:32]


# Personality and attitude statements ("positive attitude", "team player",
# "passionate about ...") cannot be checked against a CV. Kept as requirements
# they use up the 18 slots and are scored "missing" or "partial" on no evidence,
# which can sink a role the candidate fits ("sense of humor" cost one its place
# in the queue).
_SOFT_REQUIREMENT_RE = re.compile(
    r"\b(?:positive|good|great|can-do|growth|learning)\s+(?:attitude|mindset)\b"
    r"|sense of humou?r"
    r"|\bteam[- ]player\b"
    r"|\bself[- ](?:starter|motivated|driven|directed)\b"
    r"|\bhighly\s+motivated\b"
    r"|\bpassion(?:ate)?\b"
    r"|\bcurio(?:us|sity)\b"
    r"|\b(?:fast|quick)\s+learner\b"
    r"|\b(?:willing|eager)\s+to\s+learn\b"
    r"|\bdetail[- ]oriented\b"
    r"|\bwork ethic\b"
    r"|\bempath(?:y|etic)\b"
    r"|\b(?:strong|excellent|good|great)\s+(?:written\s+and\s+verbal\s+|verbal\s+and\s+written\s+|interpersonal\s+|written\s+|verbal\s+|oral\s+)?communicat(?:ion|or)"
    r"|\binterpersonal\s+skills\b"
    r"|\bproactive\b|\bpragmatic\b"
    r"|\bcreativ(?:e|ity)\b"
    r"|\bresilien(?:t|ce)\b"
    r"|\bthrive\b|\benthusias(?:m|tic)\b"
    r"|\bimpact[- ]driven\b"
    r"|\b(?:take|taking|show|sense of)\s+ownership\b",
    re.IGNORECASE,
)
# A longer statement is a real requirement that happens to use one of these words.
_MAX_SOFT_REQUIREMENT_CHARS = 200


def is_soft_requirement(text: str, terms: Sequence[str] = (), category: str = "skill") -> bool:
    """True for a short attitude or personality statement with nothing concrete in it.

    Anything naming a technology (``terms``), describing what the role does
    (``responsibility``) or asking for a degree is kept, so "data-driven
    decisions with SQL" or "collaborate with the Kafka team" are not touched.
    """
    if terms or category in ("responsibility", "education"):
        return False
    if len(text) > _MAX_SOFT_REQUIREMENT_CHARS:
        return False
    return bool(_SOFT_REQUIREMENT_RE.search(text))


def without_soft(req_set: RequirementSet) -> RequirementSet:
    """``req_set`` minus its soft requirements, renumbered r1..rN (for sets cached before this rule)."""
    kept = [r for r in req_set.requirements if not is_soft_requirement(r.text, r.terms, r.category)]
    if len(kept) == len(req_set.requirements):
        return req_set
    renumbered = [r.model_copy(update={"id": f"r{i}"}) for i, r in enumerate(kept, start=1)]
    return req_set.model_copy(update={"requirements": renumbered})


def _normalize(items: list[_ExtractedRequirement]) -> list[Requirement]:
    out: list[Requirement] = []
    seen: set[str] = set()
    for item in items:
        text = (item.text or "").strip()
        if not text:
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        kind = "nice" if str(item.kind).strip().lower().startswith("nice") else "must"
        category = str(item.category or "skill").strip().lower()
        if category not in ("skill", "experience", "responsibility", "education", "other"):
            category = "other"
        terms = [str(t).strip().lower() for t in item.terms if str(t).strip()]
        if is_soft_requirement(text, terms, category):
            continue
        out.append(
            Requirement(
                id=f"r{len(out) + 1}",
                text=text,
                kind=kind,
                category=category,  # type: ignore[arg-type]
                terms=terms,
            )
        )
        if len(out) >= MAX_REQUIREMENTS:
            break
    return out


def _seniority_from_title(title: str) -> str:
    lowered = (title or "").lower()
    for word in _SENIORITY_WORDS:
        if word in lowered:
            return word
    return ""


def heuristic_extract(job: dict[str, Any]) -> RequirementSet:
    """LLM-free extraction: bullet lines from the requirements section."""
    description = job.get("description_full") or job.get("description_short") or ""
    pairs = heuristic_requirements(description, limit=MAX_REQUIREMENTS)
    requirements = _normalize(
        [_ExtractedRequirement(text=text, kind=kind, category="other") for text, kind in pairs]
    )
    return RequirementSet(
        requirements=requirements,
        years_required=extract_required_years(requirement_section(description)),
        seniority=_seniority_from_title(job.get("title", "")),
        source_hash=source_hash(job),
        model="",
        engine="heuristic",
        extracted_at=datetime.now(timezone.utc).isoformat(),
    )


def llm_extract(job: dict[str, Any], *, model: str | None = None) -> RequirementSet:
    """Extract requirements with the tenant's configured model."""
    cfg = get_merged_config()
    model = model or cfg["quality_model"]
    text = source_text(job)[:EXTRACT_CHARS]
    prompt = render_template(
        "requirements_extract.jinja",
        job_title=job.get("title", "") or "",
        job_company=job.get("company", "") or "",
        job_text=text,
        max_requirements=MAX_REQUIREMENTS,
    )
    data = chat_json(
        prompt,
        system=render_template("requirements_system.jinja"),
        model=model,
        schema=_ExtractionSchema,
        temperature=0.0,
        num_predict=int(cfg.get("matching", {}).get("extract_num_predict", EXTRACT_NUM_PREDICT)),
    )
    parsed = _ExtractionResponse(**data)
    seniority = (parsed.seniority or "").strip().lower()
    if seniority not in _SENIORITY_WORDS:
        seniority = _seniority_from_title(job.get("title", ""))
    return RequirementSet(
        requirements=_normalize(parsed.requirements),
        years_required=parsed.years_required,
        seniority=seniority,
        source_hash=source_hash(job),
        model=model,
        engine="llm",
        extracted_at=datetime.now(timezone.utc).isoformat(),
    )


def load_cached(catalog_job_id: int, expected_hash: str) -> RequirementSet | None:
    """Return the cached requirement set when it was built from the current text."""
    with connect() as conn:
        row = conn.execute(
            "SELECT requirements_json, requirements_hash FROM catalog_jobs WHERE id = ?",
            (catalog_job_id,),
        ).fetchone()
    if not row or not row["requirements_json"]:
        return None
    if row["requirements_hash"] != expected_hash:
        return None  # description changed since extraction (e.g. enrichment filled it in)
    try:
        return RequirementSet(**json.loads(row["requirements_json"]))
    except (json.JSONDecodeError, TypeError, ValueError):
        return None


def save_cached(catalog_job_id: int, req_set: RequirementSet) -> None:
    update_catalog_job(
        catalog_job_id,
        requirements_json=req_set.model_dump_json(),
        requirements_hash=req_set.source_hash,
        requirements_model=req_set.model,
        requirements_at=req_set.extracted_at,
    )


def extract_requirements(
    job: dict[str, Any],
    *,
    force: bool = False,
    allow_llm: bool = True,
) -> RequirementSet:
    """Return the posting's requirements, extracting and caching them if needed.

    Heuristic results are deliberately not cached: they are a degraded
    fallback, and the next run with a reachable model should upgrade them.
    """
    expected = source_hash(job)
    catalog_job_id = job.get("catalog_job_id") or job.get("id")

    if not force and catalog_job_id:
        cached = load_cached(int(catalog_job_id), expected)
        if cached:
            cached = without_soft(cached)
            if cached.requirements:
                return cached

    if allow_llm:
        try:
            req_set = llm_extract(job)
            if req_set.requirements:
                if catalog_job_id:
                    save_cached(int(catalog_job_id), req_set)
                return req_set
            logger.info("[requirements] job %s: model returned no requirements", catalog_job_id)
        except LLMQuotaError:
            raise
        except Exception as e:
            logger.warning("[requirements] job %s: extraction failed (%s)", catalog_job_id, e)

    return heuristic_extract(job)
