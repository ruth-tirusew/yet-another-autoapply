"""Voyage AI embeddings for jobs and the CV, stored in pgvector."""

from __future__ import annotations

import re
import time
from typing import Callable

import psycopg
import requests

from jobcrawl.catalog import MIN_DESCRIPTION_CHARS, embed_text
from jobcrawl.config import embed_dim, voyage_api_key, voyage_model
from jobcrawl.db import vec

VOYAGE_URL = "https://api.voyageai.com/v1/embeddings"
BATCH = 64
CV_CHUNK_CHARS = 700
CV_MAX_CHUNKS = 16

Embedder = Callable[[list[str], str], list[list[float]]]


class EmbeddingError(RuntimeError):
    pass


def embed_texts(texts: list[str], input_type: str = "document", *, post=requests.post, sleep=time.sleep) -> list[list[float]]:
    """Embed ``texts`` with Voyage. ``input_type`` is "document" for jobs and "query" for the CV."""
    vectors: list[list[float]] = []
    for i in range(0, len(texts), BATCH):
        vectors.extend(_embed_batch(texts[i : i + BATCH], input_type, post, sleep))
    return vectors


def _embed_batch(batch: list[str], input_type: str, post, sleep) -> list[list[float]]:
    body = {
        "input": batch,
        "model": voyage_model(),
        "input_type": input_type,
        "output_dimension": embed_dim(),
        "truncation": True,
    }
    headers = {"Authorization": f"Bearer {voyage_api_key()}"}
    for attempt in range(4):
        response = post(VOYAGE_URL, json=body, headers=headers, timeout=60)
        if response.status_code == 200:
            data = sorted(response.json()["data"], key=lambda d: d["index"])
            vectors = [d["embedding"] for d in data]
            if len(vectors) != len(batch) or any(len(v) != embed_dim() for v in vectors):
                raise EmbeddingError(f"Voyage returned unexpected vector shapes (expected {embed_dim()} dims)")
            return vectors
        if response.status_code in (429, 500, 502, 503, 504) and attempt < 3:
            sleep(2 * 2**attempt)
            continue
        raise EmbeddingError(f"Voyage {response.status_code}: {response.text[:200]}")
    raise EmbeddingError("Voyage kept failing")  # pragma: no cover


def embed_pending(
    conn: psycopg.Connection,
    embedder: Embedder = embed_texts,
    *,
    limit: int = 2000,
    clock: Callable[[], float] = time.monotonic,
    deadline: float | None = None,
) -> dict:
    """Embed eligible, active jobs that have none yet, newest first."""
    done = 0
    error = None
    while done < limit and (deadline is None or clock() < deadline):
        rows = conn.execute(
            """select id, title, company, location, tags, description from jobs
               where status = 'active' and eligible and embedding is null and length(description) >= %s
               order by posted_at desc nulls last, id
               limit %s""",
            (MIN_DESCRIPTION_CHARS, BATCH),
        ).fetchall()
        if not rows:
            break
        try:
            vectors = embedder([embed_text(r) for r in rows], "document")
        except EmbeddingError as e:
            error = str(e)
            break
        with conn.transaction():
            with conn.cursor() as cur:
                cur.executemany(
                    "update jobs set embedding = %s::vector, embedded_at = now() where id = %s",
                    [(vec(v), r["id"]) for v, r in zip(vectors, rows)],
                )
        done += len(rows)
    return {"embedded": done, "error": error}


def chunk_cv(text: str, max_chars: int = CV_CHUNK_CHARS, max_chunks: int = CV_MAX_CHUNKS) -> list[str]:
    """Split a CV into passages of about ``max_chars``, so each can match a different job."""
    lines = [line.strip() for line in re.split(r"\n+", text or "") if line.strip()]
    chunks: list[str] = []
    current = ""
    for line in lines:
        if current and len(current) + len(line) + 1 > max_chars:
            chunks.append(current)
            current = ""
        current = f"{current} {line}".strip()
    if current:
        chunks.append(current)
    return chunks[:max_chunks]


def save_profile(conn: psycopg.Connection, cv_text: str, country: str, embedder: Embedder = embed_texts) -> dict:
    chunks = chunk_cv(cv_text)
    if not chunks:
        raise ValueError("cv_text is empty")
    vectors = embedder(chunks, "query")
    with conn.transaction():
        conn.execute(
            """insert into profile (id, country, cv_text, updated_at) values (1, %s, %s, now())
               on conflict (id) do update set country = excluded.country, cv_text = excluded.cv_text, updated_at = now()""",
            (country, cv_text),
        )
        conn.execute("delete from profile_chunks")
        with conn.cursor() as cur:
            cur.executemany(
                "insert into profile_chunks (label, text, embedding) values (%s, %s, %s::vector)",
                [(f"chunk {i + 1}", chunk, vec(v)) for i, (chunk, v) in enumerate(zip(chunks, vectors))],
            )
    return {"chunks": len(chunks), "country": country}
