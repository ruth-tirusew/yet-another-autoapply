import pytest

from conftest import fake_embed, make_job
from jobcrawl import notify
from jobcrawl.catalog import upsert_job
from jobcrawl.embed import embed_pending, save_profile
from jobcrawl.notify import render, send_digest, send_email, smtp_configured

CV = "Python backend engineer building payment services with postgres."


@pytest.fixture
def smtp_env(monkeypatch):
    for k, v in {"SMTP_HOST": "smtp.example.com", "SMTP_PORT": "587", "SMTP_USER": "me@example.com",
                 "SMTP_PASSWORD": "pw", "MAIL_TO": "me@example.com"}.items():
        monkeypatch.setenv(k, v)


def seed(conn, *titles):
    for i, title in enumerate(titles):
        upsert_job(conn, {**make_job(title, f"Co{i}", url=f"https://x.example/{i}"), "date_posted": "2099-01-01T00:00:00+00:00"})
    embed_pending(conn, fake_embed)
    save_profile(conn, CV, "ET", fake_embed)


class Outbox:
    def __init__(self):
        self.sent = []

    def __call__(self, subject, text, html):
        self.sent.append((subject, text, html))


def test_not_configured_is_a_skip_not_an_error(conn, monkeypatch):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    assert not smtp_configured()
    assert "SMTP not configured" in send_digest(conn)["skipped"]


def test_no_cv_means_nothing_to_send(conn, smtp_env):
    assert send_digest(conn, sender=Outbox())["skipped"] == "no CV uploaded yet"


def test_sends_new_matches_once_and_then_stays_quiet(conn, smtp_env):
    seed(conn, "Python Backend Engineer", "Backend Payments Engineer")
    outbox = Outbox()
    first = send_digest(conn, sender=outbox)
    assert first["sent"] == 2 and len(outbox.sent) == 1
    subject, text, html = outbox.sent[0]
    assert subject.startswith("2 new jobs you can apply to")
    assert "Python Backend Engineer — Co0" in text and "https://x.example/0" in text
    assert send_digest(conn, sender=outbox) == {"sent": 0, "skipped": "no new matches"}
    assert len(outbox.sent) == 1


def test_a_job_crawled_later_is_sent_in_the_next_digest_only(conn, smtp_env):
    seed(conn, "Python Backend Engineer")
    outbox = Outbox()
    send_digest(conn, sender=outbox)
    upsert_job(conn, {**make_job("Payments Backend Engineer", "Newco", url="https://x.example/new"),
                      "date_posted": "2099-01-02T00:00:00+00:00"})
    embed_pending(conn, fake_embed)
    result = send_digest(conn, sender=outbox)
    assert result["sent"] == 1 and "Payments Backend Engineer" in outbox.sent[1][1]
    assert "Python Backend Engineer" not in outbox.sent[1][1]


def test_a_failed_send_does_not_mark_jobs_as_sent(conn, smtp_env):
    seed(conn, "Python Backend Engineer")

    def boom(*args):
        raise ConnectionRefusedError("smtp down")

    with pytest.raises(ConnectionRefusedError):
        send_digest(conn, sender=boom)
    assert conn.execute("select count(*) as n from job_notifications").fetchone()["n"] == 0
    outbox = Outbox()
    assert send_digest(conn, sender=outbox)["sent"] == 1


def test_dry_run_previews_without_sending_or_remembering(conn, smtp_env):
    seed(conn, "Python Backend Engineer")
    outbox = Outbox()
    preview = send_digest(conn, dry_run=True, sender=outbox)
    assert preview["dry_run"] is True and preview["count"] == 1 and "Python Backend Engineer" in preview["text"]
    assert outbox.sent == [] and conn.execute("select count(*) as n from job_notifications").fetchone()["n"] == 0


def test_dry_run_works_without_smtp_settings(conn, monkeypatch):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    seed(conn, "Python Backend Engineer")
    assert send_digest(conn, dry_run=True)["count"] == 1


def test_digest_respects_min_similarity_and_max_jobs(conn, smtp_env, monkeypatch):
    seed(conn, "Python Backend Engineer", "Backend Payments Engineer", "Backend Python Engineer")
    monkeypatch.setenv("DIGEST_MAX_JOBS", "2")
    assert send_digest(conn, dry_run=True)["count"] == 2
    monkeypatch.setenv("DIGEST_MIN_SIMILARITY", "0.99")
    assert send_digest(conn, dry_run=True)["skipped"] == "no new matches"


def test_the_same_role_from_two_sources_is_emailed_once(conn, smtp_env):
    seed(conn, "Python Backend Engineer")
    upsert_job(conn, {**make_job("Python Backend Engineer", "Co0", url="https://other.example/dup"),
                      "date_posted": "2099-01-01T00:00:00+00:00"})
    embed_pending(conn, fake_embed)
    outbox = Outbox()
    assert send_digest(conn, sender=outbox)["sent"] == 1


def test_render_escapes_html_and_only_links_http_urls(monkeypatch):
    monkeypatch.setenv("APP_URL", "https://app.example/")
    job = {"title": "<script>alert(1)</script> Engineer", "company": "A&B", "location": "Remote",
           "url": "javascript:alert(1)", "similarity": 0.5, "posted_at": None, "first_seen": "2026-12-01"}
    text, html = render([job])
    assert "<script>" not in html and "&lt;script&gt;" in html and "A&amp;B" in html
    assert 'href="javascript:' not in html
    assert "https://app.example" in html and "All matches: https://app.example" in text


class FakeSMTP:
    instances = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.ssl = host, port, context is not None and type(self).__name__ == "FakeSMTPSSL"
        self.calls, self.message = [], None
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        self.calls.append("starttls")

    def login(self, user, password):
        self.calls.append(("login", user, password))

    def send_message(self, msg):
        self.calls.append("send")
        self.message = msg


class FakeSMTPSSL(FakeSMTP):
    pass


def test_send_email_uses_starttls_on_587_and_logs_in(monkeypatch, smtp_env):
    FakeSMTP.instances.clear()
    monkeypatch.setattr(notify.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(notify.smtplib, "SMTP_SSL", FakeSMTPSSL)
    send_email("Hello", "plain", "<p>html</p>")
    server = FakeSMTP.instances[0]
    assert type(server) is FakeSMTP and server.port == 587
    assert server.calls == ["starttls", ("login", "me@example.com", "pw"), "send"]
    assert server.message["To"] == "me@example.com" and server.message["Subject"] == "Hello"
    assert server.message.get_body(("plain",)).get_content().strip() == "plain"
    assert server.message.get_body(("html",)).get_content().strip() == "<p>html</p>"


def test_send_email_uses_implicit_tls_on_465(monkeypatch, smtp_env):
    FakeSMTP.instances.clear()
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.setattr(notify.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(notify.smtplib, "SMTP_SSL", FakeSMTPSSL)
    send_email("Hello", "plain", "<p>html</p>")
    server = FakeSMTP.instances[0]
    assert type(server) is FakeSMTPSSL and "starttls" not in server.calls


def test_security_none_skips_tls_and_no_user_skips_login(monkeypatch, smtp_env):
    FakeSMTP.instances.clear()
    monkeypatch.setenv("SMTP_SECURITY", "none")
    monkeypatch.delenv("SMTP_USER")
    monkeypatch.setenv("MAIL_FROM", "bot@example.com")
    monkeypatch.setattr(notify.smtplib, "SMTP", FakeSMTP)
    send_email("Hello", "plain", "<p>html</p>")
    assert FakeSMTP.instances[0].calls == ["send"]
    assert FakeSMTP.instances[0].message["From"] == "bot@example.com"
