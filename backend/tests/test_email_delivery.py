"""Email delivery: settings, templates, queue, SMTP, worker lane, API and operator commands."""

from __future__ import annotations

import logging
import re
import smtplib
from datetime import timedelta

import pytest
from app import db
from app.api import auth as auth_api
from app.config import Settings
from app.main import create_app
from app.models import Base, OutboxEmail, OutboxEmailStatus, User, utcnow
from app.services import mail
from app.services.mail import SmtpSender, deliver_pending_emails, queue_email
from app.worker import MailWorker
from pydantic import ValidationError
from sqlalchemy import func, select
from tests.conftest import (
    accept_invitation,
    auth_header,
    bootstrap_admin,
    invite_user,
    login_user,
)
from tests.mail_helpers import RecordingSender, SmtpStub

LINK = re.compile(r"https://annotate\.example\.com/#/(invite|reset-password)/(\S+)")


def _mail_settings(base: Settings, **overrides) -> Settings:
    values = {
        "auth_required": True,
        "bootstrap_token": "test-bootstrap-token",
        "database_url": base.database_url,
        "data_dir": base.data_dir,
        "email_backend": "smtp",
        "public_url": "https://annotate.example.com/",
        "mail_from": "VLM Annotate <noreply@example.com>",
        "smtp_host": "127.0.0.1",
        "smtp_security": "none",
        **overrides,
    }
    return Settings(**values)


@pytest.fixture()
def smtp():
    with SmtpStub() as stub:
        yield stub


@pytest.fixture()
def mail_settings(settings: Settings, smtp: SmtpStub) -> Settings:
    return _mail_settings(settings, smtp_port=smtp.port)


@pytest.fixture()
def mail_client(mail_settings: Settings, probe, extractor):
    from fastapi.testclient import TestClient

    Base.metadata.drop_all(bind=db.engine)
    Base.metadata.create_all(bind=db.engine)
    application = create_app(mail_settings, probe=probe, extractor=extractor)
    with TestClient(application) as client:
        yield client
    Base.metadata.drop_all(bind=db.engine)


def _deliver(settings: Settings, **kwargs) -> int:
    with db.SessionLocal() as session:
        return deliver_pending_emails(session, SmtpSender(settings), settings, **kwargs)


def _outbox() -> list[OutboxEmail]:
    with db.SessionLocal() as session:
        return list(session.scalars(select(OutboxEmail).order_by(OutboxEmail.id)))


def _link(message) -> tuple[str, str]:
    match = LINK.search(message.get_body(preferencelist=("plain",)).get_content())
    assert match, "no app link in the email"
    return match[1], match[2]


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #


def test_email_is_disabled_by_default() -> None:
    settings = Settings()
    assert settings.email_backend == "disabled"
    assert settings.email_enabled is False
    assert mail.get_sender(settings) is None


def test_incomplete_email_settings_refuse_to_start(settings: Settings) -> None:
    with pytest.raises(ValidationError) as missing:
        Settings(email_backend="smtp")
    message = str(missing.value)
    for name in ("VLM_PUBLIC_URL", "VLM_MAIL_FROM", "VLM_SMTP_HOST"):
        assert name in message
    with pytest.raises(ValidationError, match="VLM_SMTP_PASSWORD"):
        _mail_settings(settings, smtp_username="relay-user")
    with pytest.raises(ValidationError, match="http"):
        _mail_settings(settings, public_url="annotate.example.com")
    with pytest.raises(ValidationError, match="fragment"):
        _mail_settings(settings, public_url="https://annotate.example.com/#/x")
    with pytest.raises(ValidationError, match=r"package\.module:ClassName"):
        _mail_settings(settings, email_backend="sendgrid")
    with pytest.raises(ValidationError, match="VLM_MAIL_FROM"):
        _mail_settings(settings, mail_from="not an address")


def test_email_settings_defaults(settings: Settings) -> None:
    smtp = _mail_settings(settings, smtp_security="starttls")
    assert smtp.public_url == "https://annotate.example.com"
    assert smtp.resolved_smtp_port == 587
    assert _mail_settings(settings, smtp_security="ssl").resolved_smtp_port == 465
    assert _mail_settings(settings, smtp_port=2525).resolved_smtp_port == 2525
    console = _mail_settings(settings, email_backend="Console", mail_from=None, smtp_host=None)
    assert console.email_backend == "console"
    assert "@" in (console.mail_from or "")


# --------------------------------------------------------------------------- #
# Invitations and password resets through the API
# --------------------------------------------------------------------------- #


def test_invitation_email_carries_a_working_single_use_link(mail_client, mail_settings, smtp) -> None:
    admin = bootstrap_admin(mail_client)
    created = invite_user(mail_client, admin["access_token"], "new.person@example.com")
    assert created["email_delivery"] == "queued"
    assert smtp.messages == []  # the request only queues; the worker sends

    assert _deliver(mail_settings) == 1
    assert _outbox() == []  # a delivered email leaves no copy of its link behind
    [received] = smtp.messages
    assert received.recipients == ["new.person@example.com"]
    message = received.message
    assert message["From"] == "VLM Annotate <noreply@example.com>"
    assert message["Subject"] == "You are invited to VLM Annotate"
    assert message["Auto-Submitted"] == "auto-generated"
    assert "an Annotator" in message.get_body(preferencelist=("plain",)).get_content()
    assert message.get_body(preferencelist=("html",)) is not None
    route, token = _link(message)
    assert (route, token) == ("invite", created["token"])
    accept_invitation(mail_client, token, password="invited-password")
    login_user(mail_client, "new.person@example.com", "invited-password")


def test_invitation_without_email_backend_queues_nothing(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    created = invite_user(auth_client, admin["access_token"], "manual@example.com")
    assert created["email_delivery"] == "not_configured"
    assert _outbox() == []


def test_failed_invitation_queues_no_email(mail_client) -> None:
    admin = bootstrap_admin(mail_client)
    response = mail_client.post(
        "/api/v1/auth/invitations",
        json={"email": "admin@example.com", "role": "annotator"},
        headers=auth_header(admin["access_token"]),
    )
    assert response.status_code == 409
    assert _outbox() == []


def test_reset_request_emails_active_accounts_only(mail_client, mail_settings, smtp) -> None:
    admin = bootstrap_admin(mail_client)
    invite = invite_user(mail_client, admin["access_token"], "former@example.com")
    former = accept_invitation(mail_client, invite["token"])
    assert _deliver(mail_settings) == 1
    smtp.messages.clear()
    deactivate = mail_client.patch(
        f"/api/v1/auth/users/{former['user']['id']}",
        json={"is_active": False},
        headers=auth_header(admin["access_token"]),
    )
    assert deactivate.status_code == 200

    answers = [
        mail_client.post("/api/v1/auth/password-reset/request", json={"email": email})
        for email in ("ADMIN@example.com ", "ghost@example.com", "former@example.com")
    ]
    assert [answer.status_code for answer in answers] == [202, 202, 202]
    assert answers[0].json() == answers[1].json() == answers[2].json()

    assert _deliver(mail_settings) == 1
    [received] = smtp.messages
    assert received.recipients == ["admin@example.com"]
    assert received.message["Subject"] == "Reset your VLM Annotate password"
    route, token = _link(received.message)
    assert route == "reset-password"
    confirm = mail_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": "a-new-password"},
    )
    assert confirm.status_code == 200
    login_user(mail_client, "admin@example.com", "a-new-password")


def test_reset_request_does_no_lookup_before_answering(mail_client, monkeypatch) -> None:
    """Known and unknown addresses take the same path: the lookup runs after the response."""
    bootstrap_admin(mail_client)
    scheduled: list[str] = []
    monkeypatch.setattr(auth_api, "_issue_requested_reset", lambda _s, email: scheduled.append(email))

    def no_database(*_args, **_kwargs):
        raise AssertionError("the reset request touched the database before answering")

    monkeypatch.setattr(db, "SessionLocal", no_database)
    for email in ("admin@example.com", "ghost@example.com"):
        response = mail_client.post("/api/v1/auth/password-reset/request", json={"email": email})
        assert response.status_code == 202
    assert scheduled == ["admin@example.com", "ghost@example.com"]


def test_reset_request_still_refused_without_any_delivery(auth_client, monkeypatch) -> None:
    monkeypatch.setattr(auth_client.app.state.settings, "auth_dev_log_reset_tokens", False)
    response = auth_client.post(
        "/api/v1/auth/password-reset/request", json={"email": "admin@example.com"}
    )
    assert response.status_code == 501
    assert response.json()["code"] == "EMAIL_DELIVERY_UNAVAILABLE"


def test_health_reports_email_delivery(mail_client, client) -> None:
    assert mail_client.get("/api/v1/health").json()["email_delivery"] is True
    assert client.get("/api/v1/health").json()["email_delivery"] is False


# --------------------------------------------------------------------------- #
# Delivery: retries, expiry, concurrency
# --------------------------------------------------------------------------- #


class _FailingSender:
    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls = 0

    def send(self, _message) -> None:
        self.calls += 1
        raise self.error


def _queue(settings: Settings, **kwargs) -> int:
    with db.SessionLocal() as session:
        row = queue_email(
            session,
            settings,
            kind="password_reset",
            recipient="person@example.com",
            values={"link": "https://annotate.example.com/#/reset-password/t", "lifetime": "30 minutes"},
            **kwargs,
        )
        session.commit()
        return row.id


def test_failures_back_off_then_give_up_without_the_link(app, mail_settings) -> None:
    settings = mail_settings.model_copy(update={"email_max_attempts": 3})
    email_id = _queue(settings)
    sender = _FailingSender(OSError("connection refused"))
    now = utcnow()
    with db.SessionLocal() as session:
        assert deliver_pending_emails(session, sender, settings, now=now) == 0
        row = session.get(OutboxEmail, email_id)
        assert (row.status, row.attempts) == (OutboxEmailStatus.pending, 1)
        assert row.next_attempt_at == now + timedelta(seconds=30)
        assert "connection refused" in row.last_error
        # Not due yet: nothing is attempted.
        deliver_pending_emails(session, sender, settings, now=now + timedelta(seconds=29))
        assert sender.calls == 1
        deliver_pending_emails(session, sender, settings, now=now + timedelta(seconds=30))
        row = session.get(OutboxEmail, email_id, populate_existing=True)
        assert row.next_attempt_at == now + timedelta(seconds=90)  # 30 s, then 60 s
        deliver_pending_emails(session, sender, settings, now=now + timedelta(hours=1))
        row = session.get(OutboxEmail, email_id, populate_existing=True)
    assert sender.calls == 3
    assert (row.status, row.attempts) == (OutboxEmailStatus.failed, 3)
    assert row.body_text is None and row.body_html is None
    assert row.subject and row.recipient  # kept for the operator


def test_refused_recipient_is_given_up_at_once(app, mail_settings, smtp) -> None:
    smtp.state.refuse.add("person@example.com")
    email_id = _queue(mail_settings)
    assert _deliver(mail_settings) == 0
    [row] = _outbox()
    assert (row.id, row.status, row.attempts) == (email_id, OutboxEmailStatus.failed, 1)
    assert "550" in row.last_error
    assert row.body_text is None


def test_expired_link_is_never_sent(app, mail_settings) -> None:
    _queue(mail_settings, expires_at=utcnow() - timedelta(seconds=1))
    sender = RecordingSender(mail_settings)
    RecordingSender.sent.clear()
    with db.SessionLocal() as session:
        assert deliver_pending_emails(session, sender, mail_settings) == 0
    assert RecordingSender.sent == []
    [row] = _outbox()
    assert row.status == OutboxEmailStatus.failed and row.body_text is None


def test_email_abandoned_mid_send_is_sent_later(app, mail_settings, smtp) -> None:
    email_id = _queue(mail_settings)
    with db.SessionLocal() as session:
        row = session.get(OutboxEmail, email_id)
        row.status = OutboxEmailStatus.sending
        session.commit()
    assert _deliver(mail_settings) == 0  # a live worker may still be sending it
    later = utcnow() + mail.SENDING_TIMEOUT + timedelta(seconds=1)
    assert _deliver(mail_settings, now=later) == 1
    assert len(smtp.messages) == 1


def test_two_workers_never_send_the_same_email(app, mail_settings) -> None:
    _queue(mail_settings)
    sent: list[str] = []

    class Reentrant:
        def send(self, message) -> None:
            # A second worker polls while the first is still talking to the server.
            with db.SessionLocal() as other:
                deliver_pending_emails(other, RecordingSender(mail_settings), mail_settings)
            sent.append(message["To"])

    RecordingSender.sent.clear()
    with db.SessionLocal() as session:
        assert deliver_pending_emails(session, Reentrant(), mail_settings) == 1
    assert sent == ["person@example.com"]
    assert RecordingSender.sent == []


def test_an_email_listed_by_two_workers_is_claimed_once(app, mail_settings) -> None:
    email_id = _queue(mail_settings)
    now = utcnow()
    with db.SessionLocal() as first, db.SessionLocal() as second:
        assert mail.claim_email(first, email_id, now) is True
        assert mail.claim_email(second, email_id, now) is False
    [row] = _outbox()
    assert (row.status, row.attempts) == (OutboxEmailStatus.sending, 1)


def test_mail_lane_delivers_queued_emails(app, mail_settings, smtp) -> None:
    _queue(mail_settings)
    assert MailWorker(mail_settings).run_once() == 1
    assert len(smtp.messages) == 1
    assert MailWorker(Settings()).run_once() == 0  # disabled: the lane does nothing


# --------------------------------------------------------------------------- #
# Senders and templates
# --------------------------------------------------------------------------- #


def test_smtp_sender_authenticates_over_the_configured_security(settings, smtp, monkeypatch) -> None:
    smtp.state.credentials = ("relay-user", "relay-secret")
    relay = {"smtp_username": "relay-user", "smtp_password": "relay-secret"}
    plain = _mail_settings(settings, smtp_port=smtp.port, **relay)
    assert mail.send_test_email(plain, "ops@example.com").startswith("smtp 127.0.0.1:")
    [received] = smtp.messages
    assert received.login == ("relay-user", "relay-secret")
    assert received.message["Subject"] == "VLM Annotate test email"
    assert "https://annotate.example.com" in received.message.get_body(("plain",)).get_content()

    calls: list[str] = []

    class FakeSmtp:
        def __init__(self, host, port, timeout, **kwargs) -> None:
            calls.append(f"connect {host}:{port} context={'context' in kwargs}")

        def __enter__(self):
            return self

        def __exit__(self, *_exc) -> None:
            calls.append("quit")

        def ehlo(self) -> None:
            calls.append("ehlo")

        def starttls(self, context) -> None:
            calls.append(f"starttls verify={context.verify_mode.name}")

        def login(self, user, password) -> None:
            calls.append(f"login {user}")

        def send_message(self, message) -> None:
            calls.append(f"send {message['To']}")

    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSmtp)
    mail.send_test_email(_mail_settings(settings, smtp_security="starttls", **relay), "ops@example.com")
    assert calls == [
        "connect 127.0.0.1:587 context=False", "ehlo", "starttls verify=CERT_REQUIRED", "ehlo",
        "login relay-user", "send ops@example.com", "quit",
    ]
    calls.clear()
    mail.send_test_email(_mail_settings(settings, smtp_security="ssl", **relay), "ops@example.com")
    assert calls[0] == "connect 127.0.0.1:465 context=True"
    assert "starttls" not in " ".join(calls)


def test_console_backend_writes_the_email_to_the_log(mail_settings, caplog) -> None:
    console = mail_settings.model_copy(update={"email_backend": "console"})
    with caplog.at_level(logging.WARNING, logger="app.services.mail"):
        assert mail.send_test_email(console, "dev@example.com") == "console (worker log)"
    assert "To: dev@example.com" in caplog.text
    assert "This is a test email from VLM Annotate." in caplog.text


def test_custom_backend_and_template_overrides(app, settings, tmp_path, probe, extractor) -> None:
    (tmp_path / "invitation.subject.txt").write_text("Bienvenue\nsur $app_name", encoding="utf-8")
    custom = _mail_settings(
        settings,
        email_backend="tests.mail_helpers:RecordingSender",
        smtp_host=None,
        email_template_dir=tmp_path,
    )
    application = create_app(custom, probe=probe, extractor=extractor)
    from fastapi.testclient import TestClient

    with TestClient(application) as client:
        admin = bootstrap_admin(client)
        with db.SessionLocal() as session:
            session.get(User, admin["user"]["id"]).full_name = "Ada <b>Lovelace</b>"
            session.commit()
        invite_user(client, admin["access_token"], "fr@example.com")

    RecordingSender.sent.clear()
    assert MailWorker(custom).run_once() == 1
    [message] = RecordingSender.sent
    assert message["Subject"] == "Bienvenue sur VLM Annotate"  # one header line
    assert "Ada <b>Lovelace</b> invited you" in message.get_body(("plain",)).get_content()
    assert "Ada &lt;b&gt;Lovelace&lt;/b&gt;" in message.get_body(("html",)).get_content()


def test_broken_template_or_backend_stops_the_app_at_startup(settings, tmp_path, probe, extractor) -> None:
    (tmp_path / "password_reset.txt").write_text("Open $reset_url", encoding="utf-8")
    broken = _mail_settings(settings, email_template_dir=tmp_path)
    with pytest.raises(ValueError, match=r"password_reset.*reset_url"):
        create_app(broken, probe=probe, extractor=extractor)
    missing = _mail_settings(settings, email_backend="tests.mail_helpers:NoSuchSender")
    with pytest.raises(ValueError, match="cannot be imported"):
        create_app(missing, probe=probe, extractor=extractor)


# --------------------------------------------------------------------------- #
# Operator commands
# --------------------------------------------------------------------------- #


def test_cli_send_test_email_and_status(app, mail_settings, smtp, monkeypatch, capsys) -> None:
    from app import cli

    monkeypatch.setattr(cli, "get_settings", lambda: mail_settings)
    assert cli.main(["send-test-email", "--to", "ops@example.com"]) == 0
    assert "Sent a test email to ops@example.com through smtp 127.0.0.1:" in capsys.readouterr().out
    assert len(smtp.messages) == 1

    smtp.state.refuse.add("nobody@example.com")
    assert cli.main(["send-test-email", "--to", "nobody@example.com"]) == 1
    assert "the test email was not sent" in capsys.readouterr().err

    monkeypatch.setattr(cli, "get_settings", Settings)
    assert cli.main(["send-test-email", "--to", "ops@example.com"]) == 1
    assert "email is disabled" in capsys.readouterr().err

    _queue(mail_settings)
    with db.SessionLocal() as session:
        deliver_pending_emails(session, _FailingSender(OSError("timed out")), mail_settings)
    assert cli.main(["email-status"]) == 0
    out = capsys.readouterr().out
    assert "pending: 1, sending: 0, failed: 0" in out
    assert "password_reset, 1 attempt(s): OSError: timed out" in out
    with db.SessionLocal() as session:
        assert session.scalar(select(func.count()).select_from(OutboxEmail)) == 1
