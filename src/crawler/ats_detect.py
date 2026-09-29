"""Detect ATS platform from job URL."""

from __future__ import annotations

import re

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("greenhouse", re.compile(r"greenhouse\.io|boards\.greenhouse|grnh\.se|gh_jid=", re.I)),
    ("lever", re.compile(r"jobs\.lever\.co|lever\.co", re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com|ashbyhq\.com", re.I)),
    ("workable", re.compile(r"apply\.workable\.com|workable\.com", re.I)),
    ("smartrecruiters", re.compile(r"jobs\.smartrecruiters\.com|smartrecruiters\.com", re.I)),
    ("remotive", re.compile(r"remotive\.com", re.I)),
    ("remoteok", re.compile(r"remoteok\.com", re.I)),
]


# Hosts that serve a company's own job pages. Unlike re-listing boards
# (Arbeitnow, RemoteOK, Remotive, ...), a posting date these pages publish is
# the company's own. Kept apart from _PATTERNS, which drives ats_type (and
# with it the auto-apply allowlist).
_COMPANY_JOB_SITE = re.compile(
    r"greenhouse\.io|grnh\.se|lever\.co|ashbyhq\.com|workable\.com|smartrecruiters\.com"
    r"|myworkdayjobs\.com|icims\.com|bamboohr\.com|paylocity\.com|jobvite\.com"
    r"|recruitee\.com|teamtailor\.com|personio\.(?:de|com)|breezy\.hr|rippling\.com",
    re.I,
)


# Board slug in a job URL, for the ATSes whose public board API a native
# adapter can crawl by that slug.
_BOARD_SLUG: list[tuple[str, re.Pattern[str]]] = [
    ("greenhouse", re.compile(r"(?:job-)?boards\.greenhouse\.io/(?!embed/)([^/?#]+)/jobs/", re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([^/?#]+)", re.I)),
    ("lever", re.compile(r"jobs\.lever\.co/([^/?#]+)", re.I)),
]


def board_slug(url: str) -> tuple[str, str] | None:
    """``(ats_type, slug)`` of the company board a job URL belongs to."""
    for ats, pattern in _BOARD_SLUG:
        m = pattern.search(url or "")
        if m:
            return ats, m.group(1).lower()
    return None


def is_company_job_site(url: str) -> bool:
    return bool(url and _COMPANY_JOB_SITE.search(url))


def detect_ats_type(url: str) -> str:
    if not url:
        return ""
    for name, pattern in _PATTERNS:
        if pattern.search(url):
            return name
    return ""
