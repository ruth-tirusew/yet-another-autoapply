"""Title relevance: a posting must hit a primary keyword group and no exclude term."""

from __future__ import annotations

from jobcrawl.config import get_config

_DEFAULT_PRIMARY = ["stack", "roles"]


def _terms(values) -> list[str]:
    return [str(v).strip().lower() for v in values or [] if str(v).strip()]


def is_relevant(title: str, tags: str = "", description: str = "") -> bool:
    kw = get_config()["keywords"]
    text = f"{title} {tags} {description}".lower()
    if any(term in text for term in _terms(kw.get("exclude"))):
        return False
    include = kw.get("include") or {}
    primary = kw.get("primary_groups") or _DEFAULT_PRIMARY
    terms = [t for group in primary for t in _terms(include.get(group))]
    if not terms:
        return True  # nothing configured means nothing to filter on
    return any(term in text for term in terms)
