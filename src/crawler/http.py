"""HTTP helpers for crawlers."""

from __future__ import annotations

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/html, */*",
    "Accept-Language": "en-US,en;q=0.9",
}


# Retry connection failures (DNS drops, resets) and transient 5xx/429 with backoff,
# so an unstable network does not silently turn boards into empty results.
_RETRY = Retry(
    total=4,
    connect=4,
    read=2,
    backoff_factor=1.5,
    status_forcelist=(429, 502, 503, 504),
    allowed_methods=("GET",),
    respect_retry_after_header=True,
)
_SESSION = requests.Session()
_SESSION.mount("https://", HTTPAdapter(max_retries=_RETRY, pool_maxsize=16))
_SESSION.mount("http://", HTTPAdapter(max_retries=_RETRY, pool_maxsize=16))


def get(url: str, **kwargs) -> requests.Response:
    kwargs.setdefault("timeout", 15)
    return _SESSION.get(url, headers=HEADERS, **kwargs)


# A company's own ATS API returns the whole posting; keep it, so matching does
# not have to scrape a JavaScript-rendered page (which yields nothing usable).
FULL_DESCRIPTION_CHARS = 8000


def clean(text: str, limit: int = 350) -> str:
    return BeautifulSoup(str(text), "lxml").get_text(separator=" ").strip()[:limit]
