"""Postgres access. One short-lived connection per invocation suits serverless."""

from __future__ import annotations

from typing import Iterable

import psycopg
from psycopg.rows import dict_row

from jobcrawl.config import PACKAGE_DIR, database_url, embed_dim


def connect() -> psycopg.Connection:
    """Autocommit connection returning dict rows.

    Use ``with conn.transaction():`` around multi-statement writes. Point
    DATABASE_URL at a pooled endpoint (for example Neon's ``-pooler`` host)
    so concurrent invocations do not exhaust connections.
    """
    return psycopg.connect(database_url(), row_factory=dict_row, autocommit=True)


def vec(values: Iterable[float]) -> str:
    """A pgvector text literal; pass it with a ``%s::vector`` placeholder."""
    return "[" + ",".join(f"{v:.7g}" for v in values) + "]"


def migrate(conn: psycopg.Connection) -> None:
    sql = (PACKAGE_DIR / "schema.sql").read_text().replace("__DIM__", str(embed_dim()))
    conn.execute(sql)
