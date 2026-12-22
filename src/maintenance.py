"""Database upkeep: backups, backup rotation, and archiving finished jobs.

Archiving never touches ``catalog_jobs`` rows: they stay as tombstones so a
re-crawl still recognises a posting it has already seen. What moves out is the
per-user history of jobs that are over (rejected, skipped, stale) and whose
posting is no longer listed. Vectors of old non-active postings are dropped
outright; the embed stage rebuilds them if a posting is ever relisted.
"""

from __future__ import annotations

import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src import settings
from src.db import ARCHIVED_JOB_STATUSES, connect

BACKUP_PREFIX = "jobs.db.bak-"
DEFAULT_KEEP_BACKUPS = 3
DEFAULT_ARCHIVE_AFTER_DAYS = 60


def archive_dir() -> Path:
    return settings.DB_PATH.parent / "archive"


def backup_db(label: str = "manual") -> Path:
    """Consistent copy of the live DB (SQLite backup API, safe while in use)."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = settings.DB_PATH.with_name(f"{BACKUP_PREFIX}{stamp}-{label}")
    source = sqlite3.connect(settings.DB_PATH)
    target = sqlite3.connect(dest)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    return dest


def list_backups() -> list[Path]:
    """Backups next to the DB, newest first."""
    found = settings.DB_PATH.parent.glob(f"{BACKUP_PREFIX}*")
    return sorted((p for p in found if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)


def prune_backups(
    keep: int = DEFAULT_KEEP_BACKUPS, *, delete: bool = False, dry_run: bool = False
) -> list[Path]:
    """Keep the newest ``keep`` backups; archive (or ``delete``) the rest."""
    surplus = list_backups()[max(keep, 0):]
    if dry_run:
        return surplus
    target = archive_dir() / "backups"
    for path in surplus:
        if delete:
            path.unlink()
        else:
            target.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(target / path.name))
    return surplus


def _candidates(conn: Any, cutoff: str) -> dict[str, list[int]]:
    marks = ",".join("?" * len(ARCHIVED_JOB_STATUSES))
    user_job_ids = [
        r["id"]
        for r in conn.execute(
            f"""SELECT uj.id FROM user_jobs uj JOIN catalog_jobs cj ON cj.id = uj.catalog_job_id
                WHERE uj.status IN ({marks}) AND cj.status != 'active' AND cj.last_seen < ?""",
            (*ARCHIVED_JOB_STATUSES, cutoff),
        )
    ]
    catalog_ids = [
        r["id"]
        for r in conn.execute(
            "SELECT id FROM catalog_jobs WHERE status != 'active' AND last_seen < ?", (cutoff,)
        )
    ]
    return {"user_jobs": user_job_ids, "catalog": catalog_ids}


def _in(ids: list[int]) -> str:
    return ",".join("?" * len(ids))


# Requirement vectors are owned by "<catalog id>:<req>" or "pf:<catalog id>:<chunk>".
_VECTOR_CATALOG_ID = """
    CASE WHEN owner_id LIKE 'pf:%'
         THEN substr(owner_id, 4, instr(substr(owner_id, 4), ':') - 1)
         ELSE substr(owner_id, 1, instr(owner_id, ':') - 1) END
"""


def _stage_catalog_ids(conn: Any, catalog_ids: list[int]) -> None:
    """Temp table of ids, because a long OR/IN chain overflows SQLite's expression depth."""
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS _archive_catalog_ids (id TEXT PRIMARY KEY)")
    conn.execute("DELETE FROM _archive_catalog_ids")
    conn.executemany(
        "INSERT OR IGNORE INTO _archive_catalog_ids (id) VALUES (?)", [(str(c),) for c in catalog_ids]
    )


_VECTOR_WHERE = (
    f"owner_kind = 'requirement' AND ({_VECTOR_CATALOG_ID}) IN (SELECT id FROM _archive_catalog_ids)"
)


def archive_finished_jobs(
    older_than_days: int = DEFAULT_ARCHIVE_AFTER_DAYS, *, apply: bool = False
) -> dict[str, int]:
    """Count (and with ``apply``, move) finished jobs; see the module docstring."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=older_than_days)).isoformat()
    with connect() as conn:
        found = _candidates(conn, cutoff)
        uj_ids, catalog_ids = found["user_jobs"], found["catalog"]
        stats = {
            "user_jobs": len(uj_ids),
            "events": 0,
            "match_runs": 0,
            "applications": 0,
            "vectors": 0,
        }
        if uj_ids:
            marks = _in(uj_ids)
            stats["events"] = conn.execute(
                f"SELECT COUNT(*) FROM application_events WHERE job_id IN ({marks})", uj_ids
            ).fetchone()[0]
            stats["match_runs"] = conn.execute(
                f"SELECT COUNT(*) FROM match_runs WHERE job_id IN ({marks})", uj_ids
            ).fetchone()[0]
            stats["applications"] = conn.execute(
                f"SELECT COUNT(*) FROM applications WHERE job_id IN ({marks})", uj_ids
            ).fetchone()[0]
        if catalog_ids:
            _stage_catalog_ids(conn, catalog_ids)
            stats["vectors"] = conn.execute(
                f"SELECT COUNT(*) FROM vector_store WHERE {_VECTOR_WHERE}"
            ).fetchone()[0]
        if not apply or not (uj_ids or catalog_ids):
            return stats

        archive_dir().mkdir(parents=True, exist_ok=True)
        conn.execute("ATTACH DATABASE ? AS arch", (str(archive_dir() / "jobs-archive.db"),))
        moves = [
            ("user_jobs", f"id IN ({_in(uj_ids)})", uj_ids),
            ("application_events", f"job_id IN ({_in(uj_ids)})", uj_ids),
            ("match_runs", f"job_id IN ({_in(uj_ids)})", uj_ids),
            ("applications", f"job_id IN ({_in(uj_ids)})", uj_ids),
        ]
        if uj_ids:
            # Context for the archived history; the live row stays as a tombstone.
            conn.execute("CREATE TABLE IF NOT EXISTS arch.catalog_jobs AS SELECT * FROM main.catalog_jobs WHERE 0")
            conn.execute(
                f"""INSERT INTO arch.catalog_jobs SELECT * FROM main.catalog_jobs
                    WHERE id IN (SELECT catalog_job_id FROM main.user_jobs WHERE id IN ({_in(uj_ids)}))
                    AND id NOT IN (SELECT id FROM arch.catalog_jobs)""",
                uj_ids,
            )
            for table, where, params in moves:
                conn.execute(f"CREATE TABLE IF NOT EXISTS arch.{table} AS SELECT * FROM main.{table} WHERE 0")
                conn.execute(f"INSERT INTO arch.{table} SELECT * FROM main.{table} WHERE {where}", params)
                conn.execute(f"DELETE FROM main.{table} WHERE {where}", params)
        if catalog_ids:
            conn.execute(f"DELETE FROM vector_store WHERE {_VECTOR_WHERE}")
        conn.commit()
        conn.execute("DETACH DATABASE arch")

    vacuum = sqlite3.connect(settings.DB_PATH, isolation_level=None)
    try:
        vacuum.execute("VACUUM")
    finally:
        vacuum.close()
    return stats
