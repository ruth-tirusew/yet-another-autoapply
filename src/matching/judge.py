"""Stage 2 — judge each requirement against the evidence retrieval surfaced.

One call per job covers every requirement, and the model is asked for a
verdict plus the chunk ids it relied on — not for a score. Citations are
validated against the chunks that were actually shown, so a "met" verdict
with no real evidence is downgraded rather than trusted.
"""

from __future__ import annotations

import logging
import re
from contextlib import ExitStack
from typing import Any, Sequence

from pydantic import BaseModel, Field, field_validator

from src.config_store import get_merged_config
from src.llm import chat_json, render_template
from src.llm.factory import pinned_model
from src.matching.citations import CvText
from src.matching.models import Evidence, Requirement, RequirementVerdict, ResumeChunk

logger = logging.getLogger(__name__)

PROMPT_VERSION = "judge-v1"
RETRIEVAL_ONLY_NOTE = "retrieval-only verdict (no model available)"
EVIDENCE_CHARS = 700


class _JudgedEvidence(BaseModel):
    chunk_id: str = ""
    quote: str = ""


class _Judgement(BaseModel):
    id: str = ""
    verdict: str = "missing"
    confidence: float = 0.0
    evidence: list[_JudgedEvidence] = Field(default_factory=list)
    note: str = ""

    @field_validator("evidence", mode="before")
    @classmethod
    def _coerce_evidence(cls, value: Any) -> Any:
        """Accept the shapes weaker models emit instead of ``{chunk_id, quote}``.

        A bare string is taken as a chunk id (the later citation check drops
        ids that were never shown); empty strings and nulls are discarded.
        One malformed entry must not fail the whole batch's judging.
        """
        if value is None or value == "":
            return []
        if isinstance(value, (str, dict)):
            value = [value]
        out: list[Any] = []
        for item in value:
            if isinstance(item, str):
                if item.strip():
                    out.append({"chunk_id": item.strip()})
            elif isinstance(item, dict):
                out.append(item)
        return out


class _JudgeResponse(BaseModel):
    verdicts: list[_Judgement] = Field(default_factory=list)


def _normalize_id(raw: str) -> str:
    """Strip stray punctuation models sometimes wrap ids in (e.g. ':r12').

    Requirement ids are always plain alphanumeric (``r1``, ``pc3``), so
    dropping every non-alphanumeric character is safe and makes the
    verdict-to-requirement join robust to model formatting quirks instead of
    silently failing an exact-string match.
    """
    return re.sub(r"[^a-zA-Z0-9]", "", raw or "")


def _clip(text: str, limit: int = EVIDENCE_CHARS) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def build_items(
    requirements: Sequence[Requirement],
    retrieved: dict[str, list[tuple[ResumeChunk, float]]],
) -> list[dict]:
    items: list[dict] = []
    for requirement in requirements:
        chunks = retrieved.get(requirement.id, [])
        items.append(
            {
                "id": requirement.id,
                "text": requirement.text,
                "kind": requirement.kind,
                "chunks": [
                    {"id": chunk.id, "ref": chunk.ref, "text": _clip(chunk.text)}
                    for chunk, _ in chunks
                ],
            }
        )
    return items


def lexical_verdicts(
    requirements: Sequence[Requirement],
    retrieved: dict[str, list[tuple[ResumeChunk, float]]],
    *,
    met_at: float = 0.70,
    partial_at: float = 0.50,
) -> list[RequirementVerdict]:
    """Model-free verdicts from retrieval scores alone.

    Used when no model is reachable so the pipeline degrades to a weaker but
    still grounded result instead of failing outright.

    ``met_at`` was tuned against hand-labelled jobs: at 0.55 the median
    requirement (similarity ~0.58) read as "met", which roughly doubled skill
    coverage (mean 34/40 against 16/40 by hand). At 0.70 the fallback's error
    falls to the LLM judge's (~7/40). ``partial_at`` is flat between 0.25 and 0.5
    on the labelled jobs; 0.5 is used because lower values hand half credit to
    unrelated jobs (an account-manager role scored 40/100). The cut-offs depend on the embedding model, so re-tune them if it changes.
    """
    out: list[RequirementVerdict] = []
    for requirement in requirements:
        scored = retrieved.get(requirement.id, [])
        top_score = scored[0][1] if scored else 0.0
        if top_score >= met_at:
            verdict = "met"
        elif top_score >= partial_at:
            verdict = "partial"
        else:
            verdict = "missing"
        evidence = (
            [Evidence(chunk_id=scored[0][0].id, ref=scored[0][0].ref, quote=_clip(scored[0][0].text, 160))]
            if scored and verdict != "missing"
            else []
        )
        out.append(
            RequirementVerdict(
                id=requirement.id,
                text=requirement.text,
                kind=requirement.kind,
                category=requirement.category,
                verdict=verdict,  # type: ignore[arg-type]
                confidence=round(min(1.0, top_score), 3),
                evidence=evidence,
                note=RETRIEVAL_ONLY_NOTE,
            )
        )
    return out


JUDGE_BATCH_SIZE = 6

# One batch of JUDGE_BATCH_SIZE verdicts with short quotes fits well inside this.
JUDGE_NUM_PREDICT = 1800  # default; hosted reasoning models need more (matching.judge_num_predict)


def judge_requirements(
    requirements: Sequence[Requirement],
    retrieved: dict[str, list[tuple[ResumeChunk, float]]],
    *,
    candidate_summary: str = "",
    model: str | None = None,
    cv_text: CvText | None = None,
) -> list[RequirementVerdict]:
    """Ask the model for one verdict per requirement, then validate the citations.

    Requirements are judged in small batches rather than one call for the
    whole posting. A single call covering everything (up to
    :data:`~src.matching.requirements.MAX_REQUIREMENTS`, 18) is fine for a
    strong hosted model, but a small local model routinely drops most of a
    long list — returning verdicts for only the last few ids and defaulting
    the rest to "missing" with no judgement at all. Batching keeps each call
    within what a small model can actually attend to, at the cost of more
    calls per job.
    """
    if not requirements:
        return []

    cfg = get_merged_config()
    model = model or cfg["quality_model"]
    matching = cfg.get("matching", {})
    judge_provider = str(matching.get("judge_provider") or "").strip()
    judge_model = str(matching.get("judge_model") or "").strip()
    out: list[RequirementVerdict] = []
    with ExitStack() as stack:
        # A dedicated judge (e.g. a hosted model) overrides the matcher model
        # for this step only; extraction and the rest keep the local model.
        if judge_provider and judge_model:
            stack.enter_context(pinned_model(judge_provider, judge_model))
        for start in range(0, len(requirements), JUDGE_BATCH_SIZE):
            batch = list(requirements[start : start + JUDGE_BATCH_SIZE])
            out.extend(
                _judge_batch(
                    batch, retrieved, candidate_summary=candidate_summary, model=model, cv_text=cv_text
                )
            )
    return out


def _judge_batch(
    requirements: Sequence[Requirement],
    retrieved: dict[str, list[tuple[ResumeChunk, float]]],
    *,
    candidate_summary: str,
    model: str,
    cv_text: CvText | None = None,
) -> list[RequirementVerdict]:
    items = build_items(requirements, retrieved)
    prompt = render_template(
        "requirement_judge.jinja",
        items=items,
        candidate_summary=_clip(candidate_summary, 600),
    )
    data = chat_json(
        prompt,
        system=render_template("requirement_judge_system.jinja"),
        model=model,
        schema=_JudgeResponse,
        temperature=0.0,
        num_predict=int(get_merged_config().get("matching", {}).get("judge_num_predict", JUDGE_NUM_PREDICT)),
    )
    parsed = _JudgeResponse(**data)
    by_id = {_normalize_id(j.id): j for j in parsed.verdicts if _normalize_id(j.id)}

    out: list[RequirementVerdict] = []
    for requirement in requirements:
        shown = {chunk.id: chunk for chunk, _ in retrieved.get(requirement.id, [])}
        judgement = by_id.get(_normalize_id(requirement.id))
        if judgement is None:
            out.append(
                RequirementVerdict(
                    id=requirement.id,
                    text=requirement.text,
                    kind=requirement.kind,
                    category=requirement.category,
                    verdict="missing",
                    note="no verdict returned for this requirement",
                )
            )
            continue

        verdict = str(judgement.verdict or "missing").strip().lower()
        if verdict not in ("met", "partial", "missing"):
            verdict = "missing"

        evidence = [
            Evidence(
                chunk_id=cited.chunk_id,
                ref=shown[cited.chunk_id].ref,
                quote=_clip(cited.quote or shown[cited.chunk_id].text, 200),
            )
            for cited in judgement.evidence
            if cited.chunk_id in shown
        ]
        note = judgement.note or ""
        dropped = 0
        if cv_text is not None and cv_text.available:
            # The chunk id being one we showed does not make its text true:
            # keep only evidence that traces back to the real CV.
            verified = [ev for ev in evidence if cv_text.supports(ev.quote)]
            dropped, evidence = len(evidence) - len(verified), verified
        if dropped and not evidence and verdict in ("met", "partial"):
            verdict = "partial" if verdict == "met" else "missing"
            note = (note + " (downgraded: cited text not found in your CV)").strip()
        if verdict == "met" and not evidence:
            # A "met" the model could not tie to any chunk it was shown is not
            # evidence — downgrade rather than trust it.
            verdict = "partial" if shown else "missing"
            note = (note + " (downgraded: no valid citation)").strip()

        out.append(
            RequirementVerdict(
                id=requirement.id,
                text=requirement.text,
                kind=requirement.kind,
                category=requirement.category,
                verdict=verdict,  # type: ignore[arg-type]
                confidence=round(max(0.0, min(1.0, float(judgement.confidence or 0.0))), 3),
                evidence=evidence,
                note=note[:240],
            )
        )
    return out
