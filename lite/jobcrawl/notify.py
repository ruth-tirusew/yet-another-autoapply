"""Email a digest of matches you have not been told about yet."""

from __future__ import annotations

import html
import smtplib
import ssl
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Callable

import psycopg

from jobcrawl import config
from jobcrawl.rank import rank_jobs

Sender = Callable[[str, str, str], None]


def smtp_configured() -> bool:
    return bool(config.smtp_host() and config.mail_to() and config.mail_from())


def send_email(subject: str, text: str, html_body: str) -> None:
    """Send one multipart message through the configured SMTP server."""
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = config.mail_from()
    msg["To"] = ", ".join(config.mail_to())
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid()
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")

    host, port, security = config.smtp_host(), config.smtp_port(), config.smtp_security()
    context = ssl.create_default_context()
    if security == "ssl":
        server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=30, context=context)
    else:
        server = smtplib.SMTP(host, port, timeout=30)
    with server:
        if security == "starttls":
            server.starttls(context=context)
        if config.smtp_user():
            server.login(config.smtp_user(), config.smtp_password())
        server.send_message(msg)


def _posted(job: dict) -> str:
    value = job.get("posted_at") or job.get("first_seen")
    return value.strftime("%Y-%m-%d") if hasattr(value, "strftime") else str(value or "")[:10]


def _link(url: str) -> str | None:
    return url if url.startswith(("http://", "https://")) else None


def subject_for(count: int, today: datetime | None = None) -> str:
    day = (today or datetime.now(timezone.utc)).strftime("%d %b")
    return f"{count} new job{'s' if count != 1 else ''} you can apply to ({day})"


def render(jobs: list[dict]) -> tuple[str, str]:
    """Plain-text and HTML bodies for a digest."""
    site = config.app_url()
    lines = [f"{len(jobs)} new job{'s' if len(jobs) != 1 else ''} matched your CV and are open to you.", ""]
    items = []
    for i, job in enumerate(jobs, 1):
        meta = f"Match score {float(job['similarity']):.2f} · posted {_posted(job)}"
        lines += [f"{i}. {job['title']} — {job['company']} ({job['location']})", f"   {meta}", f"   {job['url']}", ""]
        link = _link(job["url"])
        title = html.escape(job["title"])
        heading = f'<a href="{html.escape(link, quote=True)}">{title}</a>' if link else title
        items.append(
            f'<li style="margin:0 0 14px"><strong>{heading}</strong><br>'
            f'{html.escape(job["company"])} · {html.escape(job["location"])}<br>'
            f'<span style="color:#666">{html.escape(meta)}</span></li>'
        )
    if site:
        lines.append(f"All matches: {site}")
    footer = f'<p><a href="{html.escape(site, quote=True)}">See all matches</a></p>' if site else ""
    body = (
        '<div style="font-family:system-ui,sans-serif;max-width:40rem">'
        f"<p>{len(jobs)} new job{'s' if len(jobs) != 1 else ''} matched your CV and are open to you.</p>"
        f'<ol style="padding-left:1.2rem">{"".join(items)}</ol>{footer}</div>'
    )
    return "\n".join(lines).rstrip() + "\n", body


def send_digest(conn: psycopg.Connection, *, dry_run: bool = False, sender: Sender = send_email) -> dict:
    """Email the best matches not yet mentioned; they are remembered only after the send succeeds.

    Returns a summary rather than raising for the expected "nothing to do" cases,
    so a scheduled crawl does not fail because there was no news.
    """
    if not dry_run and not smtp_configured():
        return {"sent": 0, "skipped": "SMTP not configured (set SMTP_HOST, MAIL_TO and MAIL_FROM or SMTP_USER)"}
    if not conn.execute("select 1 from profile_chunks limit 1").fetchone():
        return {"sent": 0, "skipped": "no CV uploaded yet"}

    jobs = rank_jobs(
        conn,
        limit=config.digest_max_jobs(),
        min_similarity=config.digest_min_similarity(),
        only_new=True,
    )
    if not jobs:
        return {"sent": 0, "skipped": "no new matches"}

    text, html_body = render(jobs)
    subject = subject_for(len(jobs))
    if dry_run:
        return {"sent": 0, "dry_run": True, "subject": subject, "count": len(jobs), "text": text}

    sender(subject, text, html_body)
    with conn.transaction():
        with conn.cursor() as cur:
            cur.executemany(
                "insert into job_notifications (key, job_id) values (%s, %s) on conflict (key) do nothing",
                [(j["notify_key"], j["id"]) for j in jobs],
            )
    return {"sent": len(jobs), "subject": subject}
