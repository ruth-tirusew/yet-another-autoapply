"""Settings, read from the environment at call time so tests and deploys can override them."""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent

_WORLDWIDE_MARKERS = ["worldwide", "anywhere", "global", "international"]
_RESTRICTED_MARKERS = [
    "us only", "uk only", "eu only", "canada only", "usa only",
    "must be located in", "must reside in",
]


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def env_int(name: str, default: int) -> int:
    try:
        return int(env(name) or default)
    except ValueError:
        return default


def env_bool(name: str, default: bool = False) -> bool:
    raw = env(name).lower()
    return default if not raw else raw in ("1", "true", "yes", "on")


def database_url() -> str:
    url = env("DATABASE_URL") or env("POSTGRES_URL")
    if not url:
        raise RuntimeError("Set DATABASE_URL (a Postgres connection string with the pgvector extension available).")
    return url


def voyage_api_key() -> str:
    key = env("VOYAGE_API_KEY")
    if not key:
        raise RuntimeError("Set VOYAGE_API_KEY to embed jobs and your CV.")
    return key


def voyage_model() -> str:
    return env("VOYAGE_MODEL", "voyage-3.5-lite")


def embed_dim() -> int:
    """Vector size. The ``jobs.embedding`` column is created with this, so changing it means re-embedding."""
    return env_int("EMBED_DIM", 1024)


def candidate_country() -> str:
    """Default candidate country (ISO alpha-2) used to judge location eligibility."""
    return env("CANDIDATE_COUNTRY", "ET").upper()


def max_posting_age_days() -> int:
    return env_int("MAX_POSTING_AGE_DAYS", 30)


def stale_days() -> int:
    return env_int("STALE_DAYS", 30)


def crawl_budget_seconds() -> int:
    """Wall-clock budget for one crawl+embed invocation; keep it under the function's maxDuration."""
    return env_int("CRAWL_BUDGET_SECONDS", 240)


@lru_cache(maxsize=1)
def _keywords() -> dict:
    raw = env("KEYWORDS_JSON")
    if raw:
        return json.loads(raw)
    return json.loads((PACKAGE_DIR / "keywords.json").read_text())


def get_config() -> dict:
    """The slice of the main app's config that the location and keyword code reads."""
    return {
        "keywords": _keywords(),
        "filters": {
            "worldwide_markers": _WORLDWIDE_MARKERS,
            "restricted_markers": _RESTRICTED_MARKERS,
            # Keep every relevant posting and decide eligibility per candidate afterwards.
            "require_worldwide": env_bool("REQUIRE_WORLDWIDE", False),
        },
    }


# --- email digest -----------------------------------------------------------------------------


def smtp_host() -> str:
    return env("SMTP_HOST")


def smtp_port() -> int:
    return env_int("SMTP_PORT", 587)


def smtp_user() -> str:
    return env("SMTP_USER")


def smtp_password() -> str:
    return os.environ.get("SMTP_PASSWORD", "")


def smtp_security() -> str:
    """"ssl" (implicit TLS, the usual choice on port 465), "starttls" (port 587), or "none" (local testing only)."""
    explicit = env("SMTP_SECURITY").lower()
    if explicit in ("ssl", "starttls", "none"):
        return explicit
    return "ssl" if smtp_port() == 465 else "starttls"


def mail_from() -> str:
    return env("MAIL_FROM") or smtp_user()


def mail_to() -> list[str]:
    return [a.strip() for a in (env("MAIL_TO") or smtp_user()).split(",") if a.strip()]


def digest_max_jobs() -> int:
    return env_int("DIGEST_MAX_JOBS", 15)


def digest_min_similarity() -> float:
    try:
        return float(env("DIGEST_MIN_SIMILARITY") or 0.0)
    except ValueError:
        return 0.0


def app_url() -> str:
    return env("APP_URL").rstrip("/")
