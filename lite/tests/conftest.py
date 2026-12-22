from __future__ import annotations

import hashlib
import math
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DATABASE_URL", "postgresql://postgres:test@127.0.0.1:54329/lite")
os.environ.setdefault("EMBED_DIM", "64")  # small vectors keep tests fast; the schema follows EMBED_DIM
os.environ.setdefault("CANDIDATE_COUNTRY", "ET")

from jobcrawl.config import embed_dim  # noqa: E402
from jobcrawl.db import connect, migrate  # noqa: E402


def fake_embed(texts: list[str], input_type: str = "document") -> list[list[float]]:
    """Bag-of-words vectors: texts that share words are close, without any network call."""
    dim = embed_dim()
    out = []
    for text in texts:
        v = [0.0] * dim
        for word in re.findall(r"[a-z]+", text.lower()):
            v[int(hashlib.md5(word.encode()).hexdigest(), 16) % dim] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        out.append([x / norm for x in v])
    return out


@pytest.fixture
def conn():
    try:
        c = connect()
    except Exception as e:  # no database reachable
        pytest.skip(f"test Postgres not reachable: {e}")
    c.execute("drop table if exists job_notifications, crawl_runs, profile_chunks, profile, jobs, boards cascade")
    migrate(c)
    yield c
    c.close()


def make_job(title="Backend Engineer", company="Acme", *, url=None, location="Worldwide",
             description=None, date_posted=None, slug="acme", **extra):
    return {
        "source": f"Greenhouse ({company})",
        "source_id": "1",
        "title": title,
        "company": company,
        "location": location,
        "url": url or f"https://boards.example.com/{company.lower()}/{title.lower().replace(' ', '-')}",
        "description": description if description is not None else
        f"{title} at {company}. " + "We build payment services in python with postgres and queues. " * 8,
        "date_posted": date_posted or "",
        "company_slug": slug,
        **extra,
    }
