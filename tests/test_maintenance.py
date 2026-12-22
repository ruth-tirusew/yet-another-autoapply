"""Backups, backup rotation and archiving of finished jobs."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta, timezone

from src import maintenance, settings
from src.db import connect, upsert_job
from tests.web_helpers import auth_client  # noqa: F401


def _old(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def _seed(url: str, *, user_status: str, catalog_status: str, last_seen_days_ago: int) -> int:
    upsert_job({"url": url, "title": url}, user_id=1)
    with connect() as conn:
        cid = conn.execute("SELECT id FROM catalog_jobs WHERE url=?", (url,)).fetchone()["id"]
        conn.execute(
            "UPDATE catalog_jobs SET status=?, last_seen=? WHERE id=?",
            (catalog_status, _old(last_seen_days_ago), cid),
        )
        conn.execute("UPDATE user_jobs SET status=? WHERE catalog_job_id=?", (user_status, cid))
        ujid = conn.execute("SELECT id FROM user_jobs WHERE catalog_job_id=?", (cid,)).fetchone()["id"]
        conn.execute(
            "INSERT INTO application_events (job_id, event_type, created_at) VALUES (?, 'x', 'now')", (ujid,)
        )
        for owner in (f"{cid}:r1", f"pf:{cid}:pc0"):
            conn.execute(
                "INSERT INTO vector_store (owner_kind, owner_id, model, dim, text_hash, vec, created_at) "
                "VALUES ('requirement', ?, 'm', 1, 'h', x'00', 'now')",
                (owner,),
            )
    return cid


def _count(sql: str, *args) -> int:
    with connect() as conn:
        return conn.execute(sql, args).fetchone()[0]


def test_backup_is_a_readable_copy(auth_client):
    path = maintenance.backup_db("unit")
    assert path.name.startswith("jobs.db.bak-") and path.name.endswith("-unit")
    with sqlite3.connect(path) as copy:
        assert copy.execute("SELECT COUNT(*) FROM users").fetchone()[0] >= 1


def test_prune_keeps_newest_and_archives_the_rest(auth_client):
    paths = []
    for i in range(5):
        p = settings.DB_PATH.with_name(f"jobs.db.bak-2026010{i}-t")
        p.write_bytes(b"x")
        os.utime(p, (1_700_000_000 + i, 1_700_000_000 + i))
        paths.append(p)

    assert len(maintenance.prune_backups(keep=2, dry_run=True)) == 3
    assert all(p.exists() for p in paths)

    moved = maintenance.prune_backups(keep=2)
    assert {p.name for p in moved} == {paths[0].name, paths[1].name, paths[2].name}
    assert paths[4].exists() and paths[3].exists() and not paths[0].exists()
    assert (maintenance.archive_dir() / "backups" / paths[0].name).exists()


def test_archive_moves_only_old_finished_jobs_with_closed_postings(auth_client):
    done = _seed("https://x.test/done", user_status="rejected", catalog_status="expired", last_seen_days_ago=90)
    recent = _seed("https://x.test/recent", user_status="rejected", catalog_status="expired", last_seen_days_ago=5)
    live = _seed("https://x.test/live", user_status="rejected", catalog_status="active", last_seen_days_ago=90)
    acted = _seed("https://x.test/acted", user_status="applied", catalog_status="expired", last_seen_days_ago=90)

    dry = maintenance.archive_finished_jobs(30)
    assert dry["user_jobs"] == 1 and dry["events"] == 1 and dry["vectors"] == 4  # vectors: done + acted, both closed and old
    assert _count("SELECT COUNT(*) FROM user_jobs") == 4  # dry run changes nothing

    maintenance.archive_finished_jobs(30, apply=True)

    assert _count("SELECT COUNT(*) FROM user_jobs WHERE catalog_job_id=?", done) == 0
    for kept in (recent, live, acted):
        assert _count("SELECT COUNT(*) FROM user_jobs WHERE catalog_job_id=?", kept) == 1
    # catalog row stays as a tombstone so a re-crawl still recognises it
    assert _count("SELECT COUNT(*) FROM catalog_jobs WHERE id=?", done) == 1
    assert _count("SELECT COUNT(*) FROM vector_store WHERE owner_id IN (?, ?)", f"{done}:r1", f"pf:{done}:pc0") == 0
    # regenerable vectors of any old closed posting go, even if its job is kept (acted on)
    assert _count("SELECT COUNT(*) FROM vector_store WHERE owner_id LIKE ?", f"{acted}:%") == 0
    assert _count("SELECT COUNT(*) FROM vector_store WHERE owner_id LIKE ?", f"{recent}:%") == 1
    assert _count("SELECT COUNT(*) FROM vector_store WHERE owner_id LIKE ?", f"{live}:%") == 1

    with sqlite3.connect(maintenance.archive_dir() / "jobs-archive.db") as arch:
        assert arch.execute("SELECT COUNT(*) FROM user_jobs").fetchone()[0] == 1
        assert arch.execute("SELECT COUNT(*) FROM application_events").fetchone()[0] == 1
        assert arch.execute("SELECT COUNT(*) FROM catalog_jobs").fetchone()[0] == 1

    # idempotent: nothing left to move
    assert maintenance.archive_finished_jobs(30, apply=True)["user_jobs"] == 0
