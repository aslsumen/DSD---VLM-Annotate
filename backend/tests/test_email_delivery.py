"""Email delivery: settings, templates, queue, SMTP, worker lane, API and operator commands."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import signal
import smtplib
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import CancelledError, Future
from contextlib import closing
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.util import CommandError
from app import db
from app.api import auth as auth_api
from app.config import Settings
from app.main import create_app
from app.models import (
    Base,
    Invitation,
    OutboxEmail,
    OutboxEmailStatus,
    PasswordResetToken,
    User,
    utcnow,
)
from app.security import hash_token
from app.services import mail
from app.services.mail import SmtpSender, deliver_pending_emails, queue_email
from app.worker import MailWorker
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from tests.conftest import (
    accept_invitation,
    auth_header,
    bootstrap_admin,
    invite_user,
    login_user,
)
from tests.mail_helpers import RecordingSender, SmtpStub

UNKNOWN = "delivery outcome unknown, not sent again to avoid a duplicate"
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


@pytest.mark.parametrize(("values", "missing"), [
    ({"smtp_host": "  \t "}, "VLM_SMTP_HOST"),
    ({"smtp_username": "relay-user", "smtp_password": ""}, "VLM_SMTP_PASSWORD"),
    ({"smtp_username": "  ", "smtp_password": "secret"}, "VLM_SMTP_USERNAME"),
    ({"smtp_username": "", "smtp_password": "secret"}, "VLM_SMTP_USERNAME"),
])
def test_incomplete_smtp_settings_are_rejected(settings, values, missing):
    with pytest.raises(ValidationError, match=missing):
        _mail_settings(settings, **values)


def test_smtp_trims_only_the_host_and_allows_relays_without_login(settings):
    config = _mail_settings(
        settings, smtp_host="  relay.example.org ", smtp_username="user", smtp_password=" secret "
    )
    sender = SmtpSender(config)
    assert sender.host == "relay.example.org"
    assert sender.password == " secret "
    assert not SmtpSender(_mail_settings(settings, smtp_username="", smtp_password="")).username


@pytest.mark.parametrize("host", [
    "smtp://user:private-host-value@relay.example.org:587",
    "user:private-host-value@relay.example.org",
    "user@relay.example.org", "relay.example.org:587", "relay.example.org/path",
    "relay.example.org?password=private-host-value", "relay.example.org#private-host-value",
    "relay.example.org\nprivate-host-value", "relay..example.org", "relay host",
    "fe80::1%user:private-host-value@relay.example.org",
])
def test_invalid_smtp_host_rejected_without_echoing_credentials(settings, host):
    with pytest.raises(ValidationError, match="VLM_SMTP_HOST") as error:
        _mail_settings(settings, smtp_host=host)
    output = "".join(traceback.format_exception(error.value))
    assert host not in output
    assert "private-host-value" not in output


@pytest.mark.parametrize("host", [
    "localhost", "mail-relay.example.org.", "bücher.example", "127.0.0.1", "::1", "2001:db8::1",
])
def test_smtp_accepts_bare_hosts(settings, host):
    assert _mail_settings(settings, smtp_host=host).smtp_host == host


def test_invalid_settings_do_not_print_credentials(settings, monkeypatch) -> None:
    monkeypatch.setenv("VLM_SMTP_PASSWORD", "private-smtp-value")
    invalid_url = "https://login:private-url-value@example.test"
    with pytest.raises(ValidationError, match="VLM_SMTP_HOST") as missing:
        _mail_settings(settings, smtp_host=None)
    with pytest.raises(ValidationError, match="VLM_PUBLIC_URL") as invalid:
        _mail_settings(settings, public_url=invalid_url)
    for failure in (missing, invalid):
        # A startup traceback includes the formatted validation error.
        output = "".join(traceback.format_exception(failure.value))
        assert "private-smtp-value" not in output
        assert "private-url-value" not in output
        assert "input_value" not in output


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
    created = invite_user(mail_client, admin["access_token"], "new.person+tag@example.com")
    assert created["email_delivery"] == "queued"
    assert smtp.messages == []  # the request only queues; the worker sends

    assert _deliver(mail_settings) == 1
    assert _outbox() == []  # a delivered email leaves no copy of its link behind
    [received] = smtp.messages
    assert received.recipients == ["new.person+tag@example.com"]
    message = received.message
    assert message["From"] == "VLM Annotate <noreply@example.com>"
    assert message["Subject"] == "You are invited to VLM Annotate"
    assert message["Auto-Submitted"] == "auto-generated"
    assert "an Annotator" in message.get_body(preferencelist=("plain",)).get_content()
    assert message.get_body(preferencelist=("html",)) is not None
    route, token = _link(message)
    assert (route, token) == ("invite", created["token"])
    accept_invitation(mail_client, token, password="invited-password")
    login_user(mail_client, "new.person+tag@example.com", "invited-password")


@pytest.mark.parametrize("recipient", [
    "alice,bob@example.org", "alice@example.org,bob", "alice@example.org(comment)",
    "=?utf-8?q?alice=2Cbob?=@example.org",
    "alice<other@example.org>", "group:alice@example.org;", "a@b..c",
    "alice\r\nBcc:other@example.org", "a" * 65 + "@example.org",
])
def test_mail_accepts_only_one_bare_recipient(settings, recipient):
    config = _mail_settings(settings, email_backend="console")
    with db.SessionLocal() as session, pytest.raises(mail.InvalidRecipient):
        queue_email(
            session, config, kind="test", recipient=recipient, values={}, token_hash="unused"
        )
    with pytest.raises(mail.InvalidRecipient):
        mail.send_test_email(config, recipient)


def test_invalid_delivery_address_keeps_legacy_login_but_cannot_receive_links(mail_client, smtp):
    address = "alice,bob@example.org"
    headers = auth_header(bootstrap_admin(mail_client, email=address)["access_token"])
    for route, payload in (
        ("auth/invitations", {"email": "alice,other@example.org", "role": "annotator"}),
        ("admin/email/test", {"to": address}),
        ("auth/password-reset/request", {"email": address}),
        ("auth/password-reset/request", {"email": "alice,unknown@example.org"}),
    ):
        result = mail_client.post(f"/api/v1/{route}", json=payload, headers=headers)
        assert result.status_code == 422
        assert result.json()["code"] == "INVALID_EMAIL"
    with db.SessionLocal() as session:
        assert session.scalar(select(Invitation)) is None
        assert session.scalar(select(PasswordResetToken)) is None
    assert _outbox() == []
    assert smtp.messages == []


def test_preexisting_ambiguous_recipient_is_scrubbed_without_sending(app, mail_settings, smtp):
    email_id = _queue(mail_settings)
    with db.SessionLocal() as session:
        row = session.get(OutboxEmail, email_id)
        user = session.scalar(select(User).where(User.email == row.recipient))
        user.email = row.recipient = "alice,bob@example.org"
        session.commit()
    assert _deliver(mail_settings) == 0
    assert smtp.messages == []
    [row] = _outbox()
    assert row.status == OutboxEmailStatus.failed
    assert row.last_error == "Invalid email recipient"
    assert row.body_text is row.body_html is row.token_hash is None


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
    assert _outbox() == []  # The fallback link was used before delivery.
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


def test_delayed_reset_shows_the_original_expiry_in_both_bodies(mail_client, mail_settings, smtp):
    bootstrap_admin(mail_client)
    response = mail_client.post(
        "/api/v1/auth/password-reset/request", json={"email": "admin@example.com"}
    )
    assert response.status_code == 202
    with db.SessionLocal() as session:
        expires = session.scalar(select(PasswordResetToken.expires_at))
    assert _deliver(mail_settings, now=expires - timedelta(minutes=5)) == 1
    [received] = smtp.messages
    for part in ("plain", "html"):
        content = received.message.get_body((part,)).get_content()
        assert mail.format_utc(expires) in content
        assert "expires in 30 minutes" not in content


def test_database_errors_hide_bound_email_bodies(app):
    with db.SessionLocal() as session:
        # An absent subject violates the NOT NULL constraint.
        session.add(OutboxEmail(
            kind="password_reset", recipient="person@example.com",
            body_text="private-reset-link", body_html="<p>private-reset-link</p>",
        ))
        with pytest.raises(IntegrityError) as failure:
            session.flush()
    assert "private-reset-link" not in str(failure.value)


def test_reset_queue_failures_do_not_log_the_message(mail_client, monkeypatch, caplog):
    bootstrap_admin(mail_client)

    def fail_queue(*args, **kwargs):
        raise RuntimeError(f"private body {kwargs['values']['link']}")

    monkeypatch.setattr(auth_api, "queue_email", fail_queue)
    response = mail_client.post(
        "/api/v1/auth/password-reset/request", json={"email": "admin@example.com"}
    )
    assert response.status_code == 202
    assert "could not be processed (RuntimeError)" in caplog.text
    assert "private body" not in caplog.text
    assert "/#/reset-password/" not in caplog.text
    with db.SessionLocal() as session:
        assert session.scalar(select(PasswordResetToken.id)) is None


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


def _queue(settings: Settings, *, expires_at: datetime | None = None) -> int:
    with db.SessionLocal() as session:
        user = session.scalar(select(User).where(User.email == "person@example.com"))
        if user is None:
            user = User(email="person@example.com", full_name="Person", password_hash="unused")
            session.add(user)
            session.flush()
        token = secrets.token_urlsafe(32)
        record = PasswordResetToken(
            user_id=user.id,
            token_hash=hash_token(token),
            expires_at=expires_at or utcnow() + timedelta(days=1),
        )
        session.add(record)
        row = queue_email(
            session,
            settings,
            token_hash=record.token_hash,
            kind="password_reset",
            recipient="person@example.com",
            values={"link": f"https://annotate.example.com/#/reset-password/{token}", "lifetime": "30 minutes"},
            expires_at=record.expires_at,
        )
        session.commit()
        return row.id


def test_failures_back_off_then_give_up_without_the_link(app, mail_settings) -> None:
    settings = mail_settings.model_copy(update={"email_max_attempts": 3})
    email_id = _queue(settings)
    sender = _FailingSender(ConnectionRefusedError("relay unavailable"))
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


@pytest.mark.parametrize("quit_reply", ["421 closing private-server-text", None])
def test_quit_error_after_acceptance_does_not_retry(app, mail_settings, smtp, caplog, quit_reply):
    smtp.state.quit_reply = quit_reply
    _queue(mail_settings)
    assert _deliver(mail_settings) == 1
    assert _outbox() == []
    assert _deliver(mail_settings, now=utcnow() + timedelta(minutes=1)) == 0
    assert len(smtp.messages) == 1
    assert "SMTP" in caplog.text
    assert "private-server-text" not in caplog.text


@pytest.mark.parametrize("quit_reply", ["221 bye", "421 closing"])
def test_refused_recipient_is_given_up_at_once(app, mail_settings, smtp, quit_reply) -> None:
    smtp.state.quit_reply = quit_reply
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
        assert mail.claim_email(first, email_id, now, max_attempts=mail_settings.email_max_attempts) == 1
        assert mail.claim_email(second, email_id, now, max_attempts=mail_settings.email_max_attempts) is None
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
    # Compare whole lines, not a URL substring (CodeQL py/incomplete-url-substring-sanitization).
    lines = received.message.get_body(("plain",)).get_content().splitlines()
    assert "Links in them will start with https://annotate.example.com." in lines
    for part in ("plain", "html"):
        body = received.message.get_body((part,)).get_content()
        assert "bypasses the email queue" in body
        assert "require a running worker" in body

    calls: list[str] = []

    class FakeSmtp:
        def __init__(self, host, port, timeout, **kwargs) -> None:
            calls.append(f"connect {host}:{port} context={'context' in kwargs}")

        def quit(self):
            calls.append("quit")
            return 221, b"bye"

        def ehlo(self) -> None:
            calls.append("ehlo")

        def starttls(self, context) -> None:
            calls.append(f"starttls verify={context.verify_mode.name}")

        def login(self, user, password) -> None:
            calls.append(f"login {user}")

        def send_message(self, message, *, to_addrs) -> None:
            assert to_addrs == ["ops@example.com"]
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
        assert mail.send_test_email(console, "dev@example.com") == "console (local log)"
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


def test_async_sender_is_rejected_at_api_and_worker_startup(settings, monkeypatch):
    async def send(self, message):
        raise AssertionError("an incompatible sender must never run")

    monkeypatch.setattr(RecordingSender, "send", send)
    config = _mail_settings(settings, email_backend="tests.mail_helpers:RecordingSender")
    with pytest.raises(ValueError, match="synchronous send"):
        create_app(config)
    with pytest.raises(ValueError, match="synchronous send"):
        MailWorker(config)


@pytest.mark.parametrize("wrapped", ["coroutine", "awaitable"])
def test_deferred_send_is_not_acknowledged(mail_client, mail_settings, monkeypatch, wrapped):
    import inspect

    class Deferred:
        def __await__(self):
            yield

    async def deferred():
        raise AssertionError("send must be synchronous")

    results = []

    def send(self, message):
        result = deferred() if wrapped == "coroutine" else Deferred()
        results.append(result)
        return result

    monkeypatch.setattr(RecordingSender, "send", send)
    config = _mail_settings(mail_settings, email_backend="tests.mail_helpers:RecordingSender")
    monkeypatch.setattr(mail_client.app.state, "settings", config)
    headers = _admin_headers(mail_client)
    response = mail_client.post(
        "/api/v1/admin/email/test", headers=headers, json={"to": "ops@example.com"}
    )
    assert response.status_code == 502
    assert "must send synchronously" in response.json()["message"]

    email_id = _queue(config)
    assert MailWorker(config).run_once() == 0
    [row] = _outbox()
    assert (row.id, row.status, row.attempts) == (email_id, OutboxEmailStatus.pending, 1)
    assert row.body_text and row.token_hash
    assert row.last_error == response.json()["message"]
    assert len(results) == 2
    if wrapped == "coroutine":
        assert all(inspect.getcoroutinestate(result) == inspect.CORO_CLOSED for result in results)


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
        deliver_pending_emails(session, _FailingSender(TimeoutError("no response")), mail_settings)
    assert cli.main(["email-status"]) == 0
    out = capsys.readouterr().out
    assert "pending: 1, sending: 0, failed: 0" in out
    assert "password_reset, 1 attempt(s): Connection timed out" in out
    with db.SessionLocal() as session:
        assert session.scalar(select(func.count()).select_from(OutboxEmail)) == 1


@pytest.mark.parametrize("outcome", ["sent", "retry", "refused"])
def test_late_worker_settles_an_attempt_given_up_by_a_peer(app, settings, outcome):
    config = _mail_settings(settings)
    email_id = _queue(config)
    start = utcnow()
    recovered_at = start + mail.SENDING_TIMEOUT + timedelta(seconds=1)
    RecordingSender.sent.clear()

    class DelayedSender:
        def send(self, message):
            with db.SessionLocal() as peer:
                # The reservation lapsed, but the transport had started: never sent again.
                assert deliver_pending_emails(peer, RecordingSender(config), config, now=recovered_at) == 0
                assert mail.claim_email(peer, email_id, recovered_at, max_attempts=24) is None
            if outcome == "retry":
                raise OSError("timeout")
            if outcome == "refused":
                raise smtplib.SMTPRecipientsRefused({message["To"]: (550, b"refused")})

    with db.SessionLocal() as session:
        delivered = deliver_pending_emails(session, DelayedSender(), config, now=start)
    assert RecordingSender.sent == []
    if outcome == "sent":
        assert delivered == 1 and _outbox() == []
        return
    [row] = _outbox()
    assert delivered == 0 and (row.status, row.attempts) == (OutboxEmailStatus.failed, 1)
    assert row.body_text is row.body_html is row.token_hash is None
    assert row.last_error == mail._stored_error(row.last_error) == UNKNOWN


def test_slow_failure_starts_backoff_at_failure_and_blocks_a_stale_claim(app, settings, monkeypatch):
    config = _mail_settings(settings)
    email_id = _queue(config)
    start = utcnow()
    failed = start + timedelta(seconds=45)
    monkeypatch.setattr(mail, "utcnow", lambda: start)

    class SlowFailure:
        def send(self, message):
            monkeypatch.setattr(mail, "utcnow", lambda: failed)
            raise OSError("relay busy")

    with db.SessionLocal() as session:
        deliver_pending_emails(session, SlowFailure(), config)
    retry_at = failed + mail.BACKOFF_FIRST
    assert _outbox()[0].next_attempt_at == retry_at
    with db.SessionLocal() as peer:
        assert mail.claim_email(peer, email_id, failed, max_attempts=config.email_max_attempts) is None
        assert mail.claim_email(peer, email_id, retry_at, max_attempts=config.email_max_attempts) == 2


def test_expiry_and_claim_time_are_checked_for_each_email(app, settings, monkeypatch):
    config = _mail_settings(settings)
    _queue(config)
    _queue(config, expires_at=utcnow() + timedelta(seconds=3))
    _queue(config)
    start = utcnow()
    later = start + timedelta(seconds=6)
    monkeypatch.setattr(mail, "utcnow", lambda: start)
    claimed_at = []

    class SlowSender:
        def send(self, message):
            claimed_at.extend(r.updated_at for r in _outbox() if r.status == OutboxEmailStatus.sending)
            monkeypatch.setattr(mail, "utcnow", lambda: later)

    with db.SessionLocal() as session:
        assert deliver_pending_emails(session, SlowSender(), config) == 2
    assert claimed_at == [start, later]
    [expired] = _outbox()
    assert expired.status == OutboxEmailStatus.failed and "expired" in expired.last_error


@pytest.mark.parametrize("action", ["admin", "confirm", "deactivate"])
def test_revoking_links_cancels_waiting_reset_emails(mail_client, mail_settings, smtp, action):
    admin = bootstrap_admin(mail_client)
    headers = auth_header(admin["access_token"])
    email = "reset@example.com"
    invite = invite_user(mail_client, admin["access_token"], email)
    user = accept_invitation(mail_client, invite["token"])["user"]
    assert _outbox() == []
    for _ in range(2):
        response = mail_client.post("/api/v1/auth/password-reset/request", json={"email": email})
        assert response.status_code == 202
    first, second = _outbox()
    assert first.token_hash != second.token_hash
    if action == "admin":
        response = mail_client.post(
            "/api/v1/auth/password-reset/links", json={"email": email}, headers=headers
        )
        assert response.status_code == 201
    elif action == "confirm":
        token = LINK.search(first.body_text)[2]
        response = mail_client.post(
            "/api/v1/auth/password-reset/confirm",
            json={"token": token, "new_password": "a-new-password"},
        )
        assert response.status_code == 200
    else:
        response = mail_client.patch(
            f"/api/v1/auth/users/{user['id']}", json={"is_active": False}, headers=headers
        )
        assert response.status_code == 200
    assert _outbox() == []
    assert _deliver(mail_settings) == 0 and not smtp.messages


def test_worker_rechecks_the_specific_token_before_delivery(app, settings):
    config = _mail_settings(settings)
    _queue(config)
    _queue(config)
    first, second = _outbox()
    with db.SessionLocal() as session:
        record = session.scalar(select(PasswordResetToken).where(
            PasswordResetToken.token_hash == first.token_hash
        ))
        record.used_at = utcnow()  # old API left an obsolete email behind
        session.commit()
    RecordingSender.sent.clear()
    assert MailWorker(config, RecordingSender(config)).run_once() == 1
    [message] = RecordingSender.sent
    assert hash_token(_link(message)[1]) == second.token_hash
    [obsolete] = _outbox()
    assert obsolete.status == OutboxEmailStatus.failed
    assert obsolete.body_text is obsolete.body_html is obsolete.token_hash is None


def test_drain_continues_after_an_entire_expired_batch(app, settings, monkeypatch):
    from app import worker

    config = _mail_settings(settings)
    for _ in range(20):
        _queue(config, expires_at=utcnow() - timedelta(seconds=1))
    _queue(config)
    sender = _FailingSender(OSError("busy"))
    monkeypatch.setattr(worker, "get_settings", lambda: config)
    monkeypatch.setattr(worker, "get_sender", lambda _: sender)
    assert worker.main(["--drain"]) == 0
    assert sender.calls == 1  # attempted the 21st email once and respected its backoff
    assert _outbox()[-1].status == OutboxEmailStatus.pending


@pytest.mark.parametrize("kind", ["invitation", "password_reset"])
@pytest.mark.parametrize("extension", ["txt", "html"])
def test_each_account_email_body_requires_a_link(settings, tmp_path, kind, extension):
    name = f"{kind}.{extension}"
    (tmp_path / name).write_text("Open $public_url or $$link", encoding="utf-8")
    config = _mail_settings(settings, email_template_dir=tmp_path)
    with pytest.raises(ValueError, match=rf"{kind}\.{extension} must contain \$link"):
        mail.check_email_settings(config)


def test_custom_reset_body_can_use_lifetime_and_expiry(app, settings, tmp_path):
    (tmp_path / "password_reset.txt").write_text(
        "Valid for $lifetime from request, until $expires. Open ${link}", encoding="utf-8"
    )
    config = _mail_settings(settings, email_template_dir=tmp_path)
    mail.check_email_settings(config)
    expires = utcnow() + timedelta(minutes=30)
    _queue(config, expires_at=expires)
    [row] = _outbox()
    assert row.body_text.startswith(f"Valid for 30 minutes from request, until {mail.format_utc(expires)}.")
    assert LINK.search(row.body_text)


@pytest.mark.parametrize("kind", ["invitation", "password_reset"])
def test_templates_cannot_put_links_in_subjects(settings, tmp_path, kind):
    (tmp_path / f"{kind}.subject.txt").write_text("Open ${link}", encoding="utf-8")
    config = _mail_settings(settings, email_template_dir=tmp_path)
    with pytest.raises(ValueError, match=r"subject.*link"):
        mail.check_email_settings(config)


@pytest.mark.parametrize("invalid", [
    {"smtp_port": 0}, {"smtp_port": 65536}, {"smtp_timeout_seconds": 0},
    {"smtp_timeout_seconds": float("inf")}, {"email_max_attempts": 0}, {"email_max_attempts": 25},
])
def test_invalid_delivery_limits_are_rejected(settings, invalid):
    with pytest.raises(ValidationError):
        _mail_settings(settings, **invalid)


@pytest.fixture()
def migration_db(tmp_path, settings, monkeypatch):
    config = Config(output_buffer=StringIO())
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    database = tmp_path / "outbox.sqlite"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{database}")
    return config, database


@pytest.mark.parametrize("offline", [False, True])
def test_upgrade_never_requeues_legacy_sends(migration_db, offline):
    config, database = migration_db
    command.upgrade(config, "e92bc34a1f08")
    with closing(sqlite3.connect(database)) as conn:
        conn.executemany(
            "INSERT INTO email_outbox (kind,recipient,subject,body_text,body_html,token_hash,status,"
            "attempts,next_attempt_at,created_at,updated_at) VALUES "
            "('invitation','person@example.org','Hi','link','html','hash',?,1,"
            "CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)",
            [("sending",), ("pending",)],
        )
        conn.commit()
        if offline:
            command.upgrade(config, "e92bc34a1f08:head", sql=True)
            conn.executescript(config.output_buffer.getvalue())
        else:
            command.upgrade(config, "head")
        assert conn.execute(
            "SELECT status, body_text, body_html, token_hash, last_error FROM email_outbox ORDER BY id"
        ).fetchall() == [
            ("failed", None, None, None, UNKNOWN),
            ("pending", "link", "html", "hash", None),
        ]


def test_email_migration_sql_round_trip(migration_db):
    config, database = migration_db
    command.upgrade(config, "b7f3e1a9c5d2")
    with closing(sqlite3.connect(database)) as conn:
        command.upgrade(config, "b7f3e1a9c5d2:head", sql=True)
        conn.executescript(config.output_buffer.getvalue())
        assert "transport_started_at" in {r[1] for r in conn.execute("PRAGMA table_info(email_outbox)")}
        config.output_buffer = StringIO()
        command.downgrade(config, "head:b7f3e1a9c5d2", sql=True)
        conn.executescript(config.output_buffer.getvalue())
        assert not conn.execute("PRAGMA table_info(email_outbox)").fetchall()
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == ("b7f3e1a9c5d2",)
    with pytest.raises(CommandError, match="without --sql"):
        command.upgrade(config, "c6e2a8f4b1d3:head", sql=True)


def test_upgrade_recovers_identifiable_links_and_scrubs_old_subjects(migration_db):
    config, database = migration_db
    command.upgrade(config, "c6e2a8f4b1d3")
    token = secrets.token_urlsafe(32)
    link = f"https://example.org/#/invite/{token}"
    with closing(sqlite3.connect(database)) as conn:
        conn.executemany(
            "INSERT INTO email_outbox (kind,recipient,subject,body_text,status,attempts,"
            "next_attempt_at,created_at,updated_at) VALUES "
            "('invitation','person@example.org',?,?,?,0,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)",
            [(link, link, "pending"), ("No link", "Unusable", "sending"), (link, None, "failed")],
        )
        conn.execute("UPDATE email_outbox SET last_error = ?", ("bad response " + link,))
        conn.commit()
        command.upgrade(config, "head")
        assert conn.execute("SELECT last_error FROM email_outbox ORDER BY id").fetchall() == [
            ("Email delivery failed",), ("Cannot identify the original link",), ("Email delivery failed",)
        ]
        kept, skipped, failed = conn.execute(
            "SELECT status, token_hash, subject, body_text FROM email_outbox ORDER BY id"
        )
        assert kept == ("pending", hash_token(token), "Account notification", link)
        assert skipped == ("failed", None, "No link", None)
        assert failed == ("failed", None, "Account notification", None)
        command.downgrade(config, "c6e2a8f4b1d3")
        assert "token_hash" not in {row[1] for row in conn.execute("PRAGMA table_info(email_outbox)")}


# --------------------------------------------------------------------------- #
# Administrator Email page: /admin/email
# --------------------------------------------------------------------------- #


@pytest.fixture()
def relay_client(settings: Settings, smtp: SmtpStub, probe, extractor):
    """An email-enabled app whose SMTP relay requires a login."""
    from fastapi.testclient import TestClient

    smtp.state.credentials = ("relay-user", "relay-secret-value")
    relay = _mail_settings(
        settings, smtp_port=smtp.port, smtp_username="relay-user", smtp_password="relay-secret-value"
    )
    Base.metadata.drop_all(bind=db.engine)
    Base.metadata.create_all(bind=db.engine)
    with TestClient(create_app(relay, probe=probe, extractor=extractor)) as client:
        yield client
    Base.metadata.drop_all(bind=db.engine)


def _admin_headers(client) -> dict[str, str]:
    return auth_header(bootstrap_admin(client)["access_token"])


def test_email_page_shows_the_settings_but_never_the_password(relay_client, smtp) -> None:
    response = relay_client.get("/api/v1/admin/email", headers=_admin_headers(relay_client))
    assert response.status_code == 200, response.text
    assert "relay-secret-value" not in response.text
    body = response.json()
    assert body["enabled"] is True
    assert body["backend"] == "smtp"
    assert body["custom_backend"] is None
    assert body["smtp"] == {
        "host": "127.0.0.1",
        "port": smtp.port,
        "security": "none",
        "username": "relay-user",
        "timeout_seconds": 15.0,
    }
    assert body["mail_from"] == "VLM Annotate <noreply@example.com>"
    assert body["public_url"] == "https://annotate.example.com"
    assert body["max_attempts"] == 6
    assert body["templates_overridden"] is False
    assert body["queue"] == {"pending": 0, "sending": 0, "failed": 0}
    assert (body["oldest_due_at"], body["delivery_late"], body["issues"]) == (None, False, [])


def test_email_page_when_email_is_disabled(auth_client, monkeypatch) -> None:
    monkeypatch.setattr(auth_client.app.state.settings, "public_url", "https://login:secret@example.test")
    headers = _admin_headers(auth_client)
    body = auth_client.get("/api/v1/admin/email", headers=headers).json()
    assert (body["enabled"], body["backend"], body["smtp"], body["mail_from"]) == (False, "disabled", None, None)
    assert body["public_url"] is None
    refused = auth_client.post(
        "/api/v1/admin/email/test", json={"to": "ops@example.com"}, headers=headers
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "EMAIL_DISABLED"


def test_email_page_lists_failures_without_links_and_clears_given_up_ones(mail_client, mail_settings) -> None:
    headers = _admin_headers(mail_client)
    settings = mail_settings.model_copy(update={"email_max_attempts": 1})
    given_up = _queue(settings)
    with db.SessionLocal() as session:
        # Its single attempt fails, so it is given up at once.
        deliver_pending_emails(session, _FailingSender(ConnectionRefusedError("relay unavailable")), settings)
    retrying = _queue(mail_settings)
    with db.SessionLocal() as session:
        token_hint = session.get(OutboxEmail, retrying).body_text.rsplit("/", 1)[1][:20]
        deliver_pending_emails(session, _FailingSender(TimeoutError("no response")), mail_settings)

    response = mail_client.get("/api/v1/admin/email", headers=headers)
    assert token_hint not in response.text and "reset-password/" not in response.text
    body = response.json()
    assert body["queue"] == {"pending": 1, "sending": 0, "failed": 1}
    issues = {issue["id"]: issue for issue in body["issues"]}
    assert issues[given_up]["status"] == "failed"
    assert issues[given_up]["next_attempt_at"] is None
    assert "connection refused" in issues[given_up]["last_error"]
    assert issues[retrying]["status"] == "pending"
    assert issues[retrying]["next_attempt_at"] is not None
    assert "timed out" in issues[retrying]["last_error"]
    assert issues[retrying]["recipient"] == "person@example.com"
    assert issues[retrying]["kind"] == "password_reset"

    cleared = mail_client.delete("/api/v1/admin/email/failed", headers=headers)
    assert cleared.json() == {"removed": 1}
    assert [row.id for row in _outbox()] == [retrying]  # a waiting retry is kept


def test_email_page_warns_when_due_emails_wait_too_long(app, mail_settings) -> None:
    email_id = _queue(mail_settings)
    now = utcnow()
    with db.SessionLocal() as session:
        fresh = mail.email_service_status(session, mail_settings, now=now)
        assert fresh["delivery_late"] is False and fresh["oldest_due_at"] is not None
        later = now + mail.DELIVERY_LATE_AFTER + timedelta(seconds=1)
        assert mail.email_service_status(session, mail_settings, now=later)["delivery_late"] is True
        # A retry scheduled in the future is not late, only waiting.
        session.get(OutboxEmail, email_id).next_attempt_at = later + timedelta(minutes=1)
        session.commit()
        waiting = mail.email_service_status(session, mail_settings, now=later)
    assert (waiting["oldest_due_at"], waiting["delivery_late"]) == (None, False)


def test_email_page_sends_a_test_email_and_reports_the_server_answer(relay_client, smtp) -> None:
    headers = _admin_headers(relay_client)
    sent = relay_client.post("/api/v1/admin/email/test", json={"to": " Ops@Example.com "}, headers=headers)
    assert sent.status_code == 200, sent.text
    assert sent.json() == {"to": "ops@example.com", "sender": f"smtp 127.0.0.1:{smtp.port} (none)"}
    [received] = smtp.messages
    assert received.recipients == ["ops@example.com"]
    assert received.message["Subject"] == "VLM Annotate test email"
    assert _outbox() == []  # sent at once, never queued

    smtp.state.refuse.add("nobody@example.com")
    refused = relay_client.post("/api/v1/admin/email/test", json={"to": "nobody@example.com"}, headers=headers)
    assert refused.status_code == 502
    assert refused.json()["code"] == "EMAIL_TEST_FAILED"
    assert "SMTPRecipientsRefused" in refused.json()["message"]
    assert "relay-secret-value" not in refused.text

    smtp.state.credentials = ("relay-user", "another-password")
    denied = relay_client.post("/api/v1/admin/email/test", json={"to": "ops@example.com"}, headers=headers)
    assert denied.status_code == 502
    assert "SMTPAuthenticationError" in denied.json()["message"]
    assert "relay-secret-value" not in denied.text

    invalid = relay_client.post("/api/v1/admin/email/test", json={"to": "not-an-address"}, headers=headers)
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "INVALID_EMAIL"


def test_email_page_is_for_administrators_only(mail_client) -> None:
    from app.rate_limit import LIMITED_PATHS

    admin = bootstrap_admin(mail_client)
    people = {}
    for role in ("dataset_admin", "annotator"):
        address = f"{role.replace('_', '.')}@example.com"
        created = invite_user(mail_client, admin["access_token"], address, role=role)
        accept_invitation(mail_client, created["token"], password="invited-password")
        people[role] = auth_header(login_user(mail_client, address, "invited-password")["access_token"])
    calls = [
        ("get", "/api/v1/admin/email", None),
        ("post", "/api/v1/admin/email/test", {"to": "ops@example.com"}),
        ("delete", "/api/v1/admin/email/failed", None),
    ]
    for method, path, body in calls:
        kwargs = {"json": body} if body else {}
        assert getattr(mail_client, method)(path, **kwargs).status_code == 401
        for headers in people.values():
            assert getattr(mail_client, method)(path, headers=headers, **kwargs).status_code == 403
    # A test email reaches an outside server: it is rate-limited like sign-in.
    assert "/api/v1/admin/email/test" in LIMITED_PATHS


@pytest.mark.parametrize("max_attempts", [1, 3])
def test_transport_errors_never_expose_payload_or_secrets(
    mail_client, mail_settings, monkeypatch, caplog, capsys, max_attempts
):
    from app import cli

    headers = _admin_headers(mail_client)
    config = mail_settings.model_copy(update={"email_max_attempts": max_attempts})
    _queue(config)
    secret = "PRIVATE-RELAY-CREDENTIAL"

    class VerboseSender:
        def send(self, message):
            raise RuntimeError(secret + message.get_body(("plain",)).get_content())

    monkeypatch.setattr(mail, "get_sender", lambda _: VerboseSender())
    monkeypatch.setattr(cli, "get_settings", lambda: config)
    with db.SessionLocal() as session:
        assert deliver_pending_emails(session, VerboseSender(), config) == 0
    [row] = _outbox()
    assert row.last_error == "Email delivery failed"
    if max_attempts == 1:
        assert row.body_text is row.body_html is None
    status = mail_client.get("/api/v1/admin/email", headers=headers)
    assert status.json()["issues"][0]["last_error"] == row.last_error
    response = mail_client.post(
        "/api/v1/admin/email/test", headers=headers, json={"to": "ops@example.com"}
    )
    assert response.status_code == 502 and response.json()["message"] == row.last_error
    assert cli.main(["email-status"]) == 0
    assert cli.main(["send-test-email", "--to", "ops@example.com"]) == 1
    output = capsys.readouterr()
    for channel in (status.text, response.text, caplog.text, output.out, output.err):
        assert secret not in channel and "/reset-password/" not in channel


def test_smtp_diagnostics_keep_only_the_code_and_safe_description():
    error = smtplib.SMTPAuthenticationError(535, b"secret https://example.com/#/invite/token")
    assert mail.delivery_error(error) == "SMTPAuthenticationError: authentication failed (SMTP 535)"
    refused = smtplib.SMTPRecipientsRefused({"user@example.com": (550, b"private response")})
    assert mail.delivery_error(refused) == "SMTPRecipientsRefused: recipient refused (SMTP 550)"


def test_legacy_errors_are_filtered_on_read(mail_client, mail_settings, capsys):
    from app import cli

    headers = _admin_headers(mail_client)
    email_id = _queue(mail_settings)
    with db.SessionLocal() as session:
        row = session.get(OutboxEmail, email_id)
        row.last_error = "Connection timed out (SMTP 550) https://example.com/#/invite/secret"
        session.commit()
    status = mail_client.get("/api/v1/admin/email", headers=headers)
    assert status.json()["issues"][0]["last_error"] == "Email delivery failed"
    assert cli.main(["email-status"]) == 0
    assert "secret" not in capsys.readouterr().out


def test_queue_read_stays_coherent_when_a_peer_delivers(app, settings):
    from sqlalchemy import delete, event

    config = _mail_settings(settings)
    email_id = _queue(config)
    with db.SessionLocal() as session:
        session.get(OutboxEmail, email_id).last_error = "Connection timed out"
        session.commit()
        reads = []

        def deliver_after_select(conn, cursor, statement, params, context, many):
            if "email_outbox" in statement and statement.lstrip().upper().startswith("SELECT"):
                reads.append(statement)
                if len(reads) == 1:
                    with db.SessionLocal() as peer:
                        peer.execute(delete(OutboxEmail).where(OutboxEmail.id == email_id))
                        peer.commit()

        connection = session.connection()
        event.listen(connection, "after_cursor_execute", deliver_after_select)
        try:
            snapshot = mail.email_service_status(session, config)
        finally:
            event.remove(connection, "after_cursor_execute", deliver_after_select)
        assert len(reads) == 1 and "body_text" not in reads[0] and "body_html" not in reads[0]
        assert snapshot["queue"]["pending"] == len(snapshot["issues"]) == 1
        assert snapshot["oldest_due_at"] is not None
        after = mail.email_service_status(session, config)
        assert after["queue"]["pending"] == 0 and not after["issues"]
        assert after["oldest_due_at"] is None


def test_queue_counts_include_messages_outside_the_issue_limit(app, settings):
    config = _mail_settings(settings)
    ids = [_queue(config) for _ in range(3)]
    with db.SessionLocal() as session:
        for email_id in ids[:2]:
            session.get(OutboxEmail, email_id).last_error = "Connection timed out"
        session.commit()
        status = mail.email_service_status(session, config, issues=1)
    assert status["queue"]["pending"] == 3
    assert [issue["id"] for issue in status["issues"]] == [ids[1]]


def test_stale_sending_warns_without_recovering_the_reservation(app, settings):
    config = _mail_settings(settings)
    email_id = _queue(config)
    now = utcnow()
    with db.SessionLocal() as session:
        assert mail.claim_email(session, email_id, now, max_attempts=config.email_max_attempts) == 1
        deadline = now + mail.SENDING_TIMEOUT
        live = mail.email_service_status(session, config, now=deadline)
        assert live["stuck_since"] is None and not live["delivery_late"]
        stale = mail.email_service_status(session, config, now=deadline + timedelta(seconds=1))
        assert stale["stuck_since"] == now and stale["delivery_late"]
        assert stale["oldest_due_at"] is None and stale["queue"]["sending"] == 1
        assert session.get(OutboxEmail, email_id).status == OutboxEmailStatus.sending


# --------------------------------------------------------------------------- #
# Review of #139: attempt ceiling (E1), public URL (E2), live reservations (E3)
# --------------------------------------------------------------------------- #


def _reserve(email_id: int, now) -> None:
    """Claim an email the way a worker does, then leave it as a crashed worker would."""
    with db.SessionLocal() as session:
        assert mail.claim_email(session, email_id, now, max_attempts=24) is not None


def test_interrupted_last_attempt_is_given_up_not_sent_again(app, settings):
    config = _mail_settings(settings, email_max_attempts=1)
    email_id = _queue(config)
    start = utcnow()
    _reserve(email_id, start)
    RecordingSender.sent.clear()
    recovered_at = start + mail.SENDING_TIMEOUT + timedelta(seconds=1)
    with db.SessionLocal() as session:
        assert deliver_pending_emails(session, RecordingSender(config), config, now=recovered_at) == 0
        assert mail.claim_email(session, email_id, recovered_at, max_attempts=1) is None
    assert RecordingSender.sent == []
    [row] = _outbox()
    assert (row.status, row.attempts) == (OutboxEmailStatus.failed, 1)
    assert row.body_text is row.body_html is row.token_hash is None
    assert row.last_error == "delivery was interrupted on its last attempt"


def test_interrupted_attempt_with_attempts_left_is_retried(app, settings):
    config = _mail_settings(settings, email_max_attempts=2)
    email_id = _queue(config)
    start = utcnow()
    _reserve(email_id, start)
    RecordingSender.sent.clear()
    recovered_at = start + mail.SENDING_TIMEOUT + timedelta(seconds=1)
    with db.SessionLocal() as session:
        assert deliver_pending_emails(session, RecordingSender(config), config, now=recovered_at) == 1
    assert len(RecordingSender.sent) == 1 and _outbox() == []


def test_no_email_is_claimed_past_the_attempt_ceiling(app, settings):
    # The ceiling was lowered while emails were waiting for their next attempt.
    config = _mail_settings(settings, email_max_attempts=2)
    email_id = _queue(config)
    with db.SessionLocal() as session:
        row = session.get(OutboxEmail, email_id)
        row.attempts, row.last_error = 2, "Connection timed out"
        session.commit()
        assert mail.claim_email(session, email_id, utcnow(), max_attempts=2) is None
    RecordingSender.sent.clear()
    with db.SessionLocal() as session:
        assert deliver_pending_emails(session, RecordingSender(config), config) == 0
        assert not mail.has_due_email(session)
    assert RecordingSender.sent == []
    [row] = _outbox()
    assert (row.status, row.attempts, row.last_error) == (OutboxEmailStatus.failed, 2, "Connection timed out")
    assert row.body_text is row.body_html is row.token_hash is None


def test_slow_send_keeps_its_reservation_from_a_second_worker(app, settings, monkeypatch):
    import threading
    import time

    config = _mail_settings(settings)
    email_id = _queue(config)
    start = utcnow()
    clock = {"now": start}
    monkeypatch.setattr(mail, "utcnow", lambda: clock["now"])
    monkeypatch.setattr(mail, "RESERVATION_RENEWAL", timedelta(milliseconds=10))
    sending, release = threading.Event(), threading.Event()
    sends: list[str] = []
    delivered: list[int] = []

    class SlowSender:
        def send(self, message) -> None:
            sends.append(message["To"])
            sending.set()
            assert release.wait(10), "the test never released the first send"

    def first_worker() -> None:
        with db.SessionLocal() as session:
            delivered.append(deliver_pending_emails(session, SlowSender(), config))

    worker = threading.Thread(target=first_worker)
    worker.start()
    try:
        assert sending.wait(10)
        # The transport outlives the reservation timeout; the first worker is still alive.
        late = start + mail.SENDING_TIMEOUT + timedelta(seconds=1)
        clock["now"] = late
        deadline = time.monotonic() + 10
        while _outbox()[0].updated_at != late:
            assert time.monotonic() < deadline, "the first worker never renewed its reservation"
            time.sleep(0.01)
        RecordingSender.sent.clear()
        with db.SessionLocal() as peer:
            assert deliver_pending_emails(peer, RecordingSender(config), config) == 0
        assert RecordingSender.sent == []
        [row] = _outbox()
        assert (row.id, row.status, row.attempts) == (email_id, OutboxEmailStatus.sending, 1)
    finally:
        release.set()
        worker.join(10)
    assert delivered == [1] and sends == ["person@example.com"] and _outbox() == []


def test_reservation_renewal_stops_when_lost_or_hung(app, settings):
    config = _mail_settings(settings)
    email_id = _queue(config)
    start = utcnow()
    clock = {"now": start}
    with db.SessionLocal() as session:
        attempt = mail.claim_email(session, email_id, start, max_attempts=config.email_max_attempts)
        reservation = mail._Reservation(session, email_id, attempt, lambda: clock["now"])
        clock["now"] = start + timedelta(minutes=5)
        assert reservation.renew()
        assert session.get(OutboxEmail, email_id, populate_existing=True).updated_at == clock["now"]
        # A send that runs past the limit is presumed hung: the reservation is left to lapse.
        clock["now"] = start + mail.SENDING_MAX_DURATION
        assert not reservation.renew()
        assert session.get(OutboxEmail, email_id, populate_existing=True).updated_at == start + timedelta(minutes=5)
        # Another worker took over: this one never touches its successor's attempt.
        taken_over = mail._Reservation(session, email_id, attempt + 1, lambda: start)
        assert not taken_over.renew()


@pytest.mark.parametrize("address", [
    "https://example.test:bad",
    "http://example.test:70000",
    "https://bad host",
    "https://my\nsite.example",
    "https://example.test/\tpath",
    "https://example.test\r",
    "https://example.test/\x00",
    "https://service.0xff",
    "https://service.0X1A",
    "https://service.0x",
    "https://example.test:0",
    "https://example.test:",
    "https://user:secret@example.test",
    "https://999.1.1.1",
    "https://-bad.example.test",
    "https://bad..example.test",
    "https://[2001:db8::1",
    "https://[not-ipv6]",
    "https://[fe80::1%25en0]",
    "https://example.test/my tool",
    "https://xn--a.example/vlm",
    "https://xn--.example",
    "https://xn--abc-.example",
    # A joiner between two Latin letters, encoded or not.
    "https://xn--ab-m1t.example/vlm",
    "https://a\u200db.example/vlm",
    "https://xn--ab-j1t.example",
    "https://a\u200cb.example",
    "ftp://example.test",
])
def test_malformed_public_urls_stop_the_app_at_startup(settings, address):
    with pytest.raises(ValidationError, match="VLM_PUBLIC_URL"):
        _mail_settings(settings, public_url=address)


@pytest.mark.parametrize(("address", "stored"), [
    ("https://annotate.example.com/", "https://annotate.example.com"),
    ("http://127.0.0.1:8000", "http://127.0.0.1:8000"),
    ("https://[2001:db8::1]:8443/vlm/", "https://[2001:db8::1]:8443/vlm"),
    ("https://[::1]", "https://[::1]"),
    ("https://tools.example.com/annotation/vlm", "https://tools.example.com/annotation/vlm"),
    ("http://localhost:5173", "http://localhost:5173"),
    ("https://bücher.example", "https://bücher.example"),
    ("https://xn--bcher-kva.example", "https://xn--bcher-kva.example"),
    ("https://xn--strae-oqa.example", "https://xn--strae-oqa.example"),
    ("https://XN--BCHER-KVA.example", "https://XN--BCHER-KVA.example"),
    # Joiners that Persian and Sinhala spelling requires.
    ("https://xn--mgba3gch31f060k.example", "https://xn--mgba3gch31f060k.example"),
    ("https://\u0646\u0627\u0645\u0647\u200c\u0627\u06cc.example", "https://\u0646\u0627\u0645\u0647\u200c\u0627\u06cc.example"),
    ("https://xn--10cl1a0b660p.example", "https://xn--10cl1a0b660p.example"),
])
def test_valid_public_urls_keep_ipv6_and_path_prefixes(settings, address, stored):
    assert _mail_settings(settings, public_url=address).public_url == stored


# --------------------------------------------------------------------------- #
# Second review of #139: transport start (E3), deferred senders (E5), migrations (E7)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("cause", ["cutoff", "renewal_failure"])
def test_a_live_transport_is_never_duplicated_after_its_reservation_lapses(
    app, settings, monkeypatch, cause
):
    config = _mail_settings(settings)
    _queue(config)
    start = utcnow()
    clock = {"now": start}
    monkeypatch.setattr(mail, "utcnow", lambda: clock["now"])
    monkeypatch.setattr(mail, "RESERVATION_RENEWAL", timedelta(milliseconds=5))
    sending, release, renewals = threading.Event(), threading.Event(), threading.Semaphore(0)
    renew = mail._Reservation.renew

    def observed_renew(self):
        try:
            if cause == "renewal_failure":
                raise OSError("database unreachable")
            return renew(self)
        finally:
            renewals.release()

    monkeypatch.setattr(mail._Reservation, "renew", observed_renew)
    sends, delivered = [], []

    class SlowSender:
        def send(self, message):
            sends.append(message["To"])
            sending.set()
            assert release.wait(10)

    def first_worker():
        with db.SessionLocal() as session:
            delivered.append(deliver_pending_emails(session, SlowSender(), config))

    worker = threading.Thread(target=first_worker)
    worker.start()
    RecordingSender.sent.clear()
    try:
        assert sending.wait(10)
        # Walk through the whole cutoff and recovery interval with a polling peer.
        for minutes in (11, 59, 60, 61, 71, 82, 180):
            clock["now"] = start + timedelta(minutes=minutes)
            if cause == "renewal_failure":
                assert renewals.acquire(timeout=10)
            with db.SessionLocal() as peer:
                assert deliver_pending_emails(peer, RecordingSender(config), config) == 0
        [row] = _outbox()
        assert (row.status, row.last_error) == (OutboxEmailStatus.failed, UNKNOWN)
    finally:
        release.set()
        worker.join(10)
    # The slow send succeeded after all: the row is settled, not left as a failure.
    assert RecordingSender.sent == [] and len(sends) == 1
    assert delivered == [1] and _outbox() == []


@pytest.mark.parametrize("meanwhile", ["delivered", "requeued", "revoked", "used", "expired"])
def test_a_worker_paused_before_transport_rechecks_ownership_and_link(
    app, settings, monkeypatch, meanwhile
):
    config = _mail_settings(settings)
    email_id = _queue(config)
    start = utcnow()
    clock = {"now": start}
    monkeypatch.setattr(mail, "utcnow", lambda: clock["now"])
    build = mail.build_message
    paused, peer_sent = [], []

    class Peer:
        def send(self, message):
            peer_sent.append(message["To"])
            if meanwhile == "requeued":
                raise OSError("busy")

    def pause(*args, **kwargs):
        message = build(*args, **kwargs)
        if paused:
            return message
        paused.append(True)
        with db.SessionLocal() as peer:
            if meanwhile in {"delivered", "requeued"}:
                clock["now"] = start + mail.SENDING_TIMEOUT + timedelta(seconds=1)
                deliver_pending_emails(peer, Peer(), config)
            elif meanwhile == "revoked":
                mail.discard_link_emails(peer, "password_reset", "person@example.com")
            elif meanwhile == "used":
                peer.scalar(select(PasswordResetToken)).used_at = start
            else:
                clock["now"] = start + timedelta(days=2)
            peer.commit()
        return message

    monkeypatch.setattr(mail, "build_message", pause)
    RecordingSender.sent.clear()
    with db.SessionLocal() as session:
        assert deliver_pending_emails(session, RecordingSender(config), config) == 0
    assert paused and RecordingSender.sent == []
    assert len(peer_sent) == (meanwhile in {"delivered", "requeued"})
    rows = [(row.id, row.status, row.attempts) for row in _outbox()]
    assert rows == {
        "delivered": [],
        "requeued": [(email_id, OutboxEmailStatus.pending, 2)],
        "revoked": [],
        "used": [(email_id, OutboxEmailStatus.failed, 1)],
        "expired": [(email_id, OutboxEmailStatus.failed, 1)],
    }[meanwhile]


@pytest.mark.parametrize("expires", ["message", "token"])
def test_expiry_during_transport_lock_wait(app, settings, monkeypatch, expires):
    from sqlalchemy import event

    config = _mail_settings(settings)
    deadline = utcnow() + timedelta(minutes=5)
    later = deadline + timedelta(minutes=5)
    email_id = _queue(config, expires_at=deadline if expires == "token" else later)
    with db.SessionLocal() as session:
        # Exercise the outbox deadline and the token deadline independently.
        session.get(OutboxEmail, email_id).expires_at = deadline if expires == "message" else later
        session.commit()
    now = utcnow()
    monkeypatch.setattr(mail, "utcnow", lambda: now)

    def advance_clock(_conn, _cursor, _sql, _params, context, _many):
        # Simulate the wait for the final UPDATE without a wall-clock sleep.
        nonlocal now
        if context.isupdate and context.compiled_parameters[0].get("transport_started_at"):
            now = deadline

    sender = _FailingSender(AssertionError("expired link reached the sender"))
    event.listen(db.engine, "after_cursor_execute", advance_clock)
    try:
        with db.SessionLocal() as session:
            assert deliver_pending_emails(session, sender, config) == 0
    finally:
        event.remove(db.engine, "after_cursor_execute", advance_clock)
    assert sender.calls == 0
    [row] = _outbox()
    assert row.status == OutboxEmailStatus.failed and row.updated_at == deadline
    assert row.body_text is row.body_html is row.token_hash is None


def test_nothing_is_sent_when_the_last_check_cannot_be_recorded(app, settings, monkeypatch):
    config = _mail_settings(settings)
    _queue(config)

    def unavailable(*_args):
        raise OSError("database unreachable")

    RecordingSender.sent.clear()
    with monkeypatch.context() as patch, db.SessionLocal() as session:
        patch.setattr(mail, "_link_valid", unavailable)
        assert deliver_pending_emails(session, RecordingSender(config), config) == 0
    [row] = _outbox()
    assert RecordingSender.sent == []
    assert row.status == OutboxEmailStatus.pending and row.transport_started_at is None and row.body_text
    with db.SessionLocal() as session:
        assert deliver_pending_emails(session, RecordingSender(config), config, now=row.next_attempt_at) == 1


def test_a_hung_transport_is_given_up_and_frees_the_mail_lane(app, settings, monkeypatch):
    config = _mail_settings(settings)
    _queue(config)
    _queue(config)
    monkeypatch.setattr(mail, "SENDING_MAX_DURATION", timedelta(milliseconds=200))
    release, calls = threading.Event(), []

    class HungOnce:
        def send(self, message):
            calls.append(message["To"])
            if len(calls) == 1:
                release.wait(10)

    try:
        with db.SessionLocal() as session:
            assert deliver_pending_emails(session, HungOnce(), config) == 1
            later = utcnow() + timedelta(hours=3)
            assert deliver_pending_emails(session, HungOnce(), config, now=later) == 0
    finally:
        release.set()
    [row] = _outbox()
    assert len(calls) == 2
    assert (row.status, row.last_error, row.body_text) == (OutboxEmailStatus.failed, UNKNOWN, None)


_PAUSED_WORKER = """
import sys
from app import db
from app.config import Settings
from app.services import mail

build = mail.build_message

def pause(*args, **kwargs):
    message = build(*args, **kwargs)
    print("ready", flush=True)
    sys.stdin.readline()
    return message

class Sender:
    def send(self, message):
        print("sent", flush=True)

mail.build_message = pause
config = Settings(email_backend="console", public_url="https://annotate.example.com")
with db.SessionLocal() as session:
    print("done", mail.deliver_pending_emails(session, Sender(), config), flush=True)
"""


@pytest.mark.skipif(not hasattr(signal, "SIGSTOP"), reason="needs POSIX job control")
@pytest.mark.parametrize("meanwhile", ["recovered", "confirmed"])
def test_a_suspended_process_does_not_send_once_resumed(mail_client, mail_settings, meanwhile):
    email_id = _queue(mail_settings)
    token = _link_token(email_id)
    environment = {**os.environ, "VLM_DATABASE_URL": str(db.engine.url)}
    process = subprocess.Popen(
        [sys.executable, "-c", _PAUSED_WORKER],
        cwd=Path(__file__).resolve().parents[1],
        env=environment,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout.readline() == "ready\n"
        process.send_signal(signal.SIGSTOP)
        if meanwhile == "recovered":
            RecordingSender.sent.clear()
            later = utcnow() + mail.SENDING_TIMEOUT + timedelta(seconds=1)
            with db.SessionLocal() as session:
                sender = RecordingSender(mail_settings)
                assert deliver_pending_emails(session, sender, mail_settings, now=later) == 1
        else:
            response = mail_client.post(
                "/api/v1/auth/password-reset/confirm",
                json={"token": token, "new_password": "a-new-password"},
            )
            assert response.status_code == 200
        assert _outbox() == []
        process.send_signal(signal.SIGCONT)
        output, _ = process.communicate("\n", timeout=30)
    finally:
        process.kill()
        process.wait()
    assert output == "done 0\n"


def _link_token(email_id: int) -> str:
    with db.SessionLocal() as session:
        return LINK.search(session.get(OutboxEmail, email_id).body_text)[2]


def _generator_send(message):
    yield message


@pytest.mark.parametrize("form", ["function", "callable", "async_generator"])
def test_generator_senders_are_rejected_at_startup(settings, monkeypatch, form):
    class Callable:
        def __call__(self, message):
            yield message

    async def async_generator(self, message):
        yield message

    send = {
        "function": lambda: staticmethod(_generator_send),
        "callable": Callable,
        "async_generator": lambda: async_generator,
    }[form]()
    monkeypatch.setattr(RecordingSender, "send", send)
    config = _mail_settings(settings, email_backend="tests.mail_helpers:RecordingSender")
    with pytest.raises(ValueError, match="synchronous send"):
        create_app(config)
    with pytest.raises(ValueError, match="synchronous send"):
        MailWorker(config)


def _completed_future(result):
    future = Future()
    future.set_result(result)
    return future


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("form", ["generator", "coroutine"])
def test_deferred_results_keep_the_email_queued(app, settings, monkeypatch, form, wrapped):
    results = []

    async def deferred(message):
        return message

    def send(self, message):
        result = {"generator": _generator_send, "coroutine": deferred}[form](message)
        results.append(result)
        return _completed_future(result) if wrapped else result

    monkeypatch.setattr(RecordingSender, "send", send)
    config = _mail_settings(settings, email_backend="tests.mail_helpers:RecordingSender")
    _queue(config)
    assert MailWorker(config).run_once() == 0
    [row] = _outbox()
    assert row.status == OutboxEmailStatus.pending and row.body_text and row.token_hash
    assert row.last_error == "Custom email backend must send synchronously"
    [result] = results
    if form == "coroutine":
        assert result.cr_frame is None
    else:
        assert result.gi_frame is None


def test_cyclic_future_is_not_an_acknowledgement():
    future = Future()
    future.set_result(future)
    with pytest.raises(mail._AsyncSenderError):
        mail._require_sync_result(future)


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("state", ["unfinished", "running", "cancelled", "succeeded", "failed"])
@pytest.mark.parametrize("kind", ["thread", "asyncio"])
def test_a_future_counts_only_once_its_work_is_over(app, settings, kind, state, wrapped):
    loop = asyncio.new_event_loop()
    loop.close()  # nothing here needs it to run
    future = Future() if kind == "thread" else asyncio.Future(loop=loop)
    if state == "running" and kind == "thread":
        future.set_running_or_notify_cancel()
    elif state == "cancelled":
        future.cancel()
    elif state == "succeeded":
        future.set_result(None)
    elif state == "failed":
        future.set_exception(ConnectionRefusedError())

    class Sender:
        def send(self, _message):
            return _completed_future(future) if wrapped else future

    config = _mail_settings(settings)
    _queue(config)
    with db.SessionLocal() as session:
        delivered = deliver_pending_emails(session, Sender(), config)
    assert delivered == (state == "succeeded")
    # Scheduled work may have sent the email: a retry could send it twice.
    assert [(row.status, row.last_error) for row in _outbox()] == {
        "succeeded": [],
        "failed": [(OutboxEmailStatus.pending, "Mail server connection refused")],
    }.get(state, [(OutboxEmailStatus.failed, UNKNOWN)])


@pytest.mark.parametrize(("previous", "statement"), [
    ("b7f3e1a9c5d2", "CREATE TABLE email_outbox"),
    ("b7f3e1a9c5d2", "CREATE INDEX ix_email_outbox_due"),
    ("c6e2a8f4b1d3", "ALTER TABLE email_outbox ADD COLUMN token_hash"),
    ("c6e2a8f4b1d3", "UPDATE email_outbox SET token_hash"),
    ("e92bc34a1f08", "ALTER TABLE email_outbox ADD COLUMN transport_started_at"),
    ("e92bc34a1f08", "UPDATE email_outbox SET status"),
])
def test_interrupted_email_migrations_can_be_run_again(migration_db, previous, statement):
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    config, database = migration_db
    command.upgrade(config, previous)
    token = secrets.token_urlsafe(32)

    def state():
        with closing(sqlite3.connect(database)) as conn:
            return list(conn.iterdump())

    if previous != "b7f3e1a9c5d2":
        with closing(sqlite3.connect(database)) as conn:
            conn.execute(
                "INSERT INTO email_outbox (kind,recipient,subject,body_text,status,attempts,"
                "next_attempt_at,created_at,updated_at) VALUES ('invitation','p@example.org','Hi',?,"
                "'pending',0,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)",
                (f"https://example.org/#/invite/{token}",),
            )
            conn.commit()
    before = state()
    reached = []

    def interrupt(_conn, _cursor, sql, *_rest):
        if " ".join(sql.split()).startswith(statement):
            reached.append(sql)
            raise KeyboardInterrupt

    event.listen(Engine, "after_cursor_execute", interrupt)
    try:
        with pytest.raises(KeyboardInterrupt):
            command.upgrade(config, "head")
    finally:
        event.remove(Engine, "after_cursor_execute", interrupt)
    assert reached
    assert state() == before
    command.upgrade(config, "head")
    with closing(sqlite3.connect(database)) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(email_outbox)")}
        assert {"token_hash", "transport_started_at"} <= columns
        if previous == "c6e2a8f4b1d3":
            assert conn.execute("SELECT token_hash FROM email_outbox").fetchall() == [(hash_token(token),)]


# --------------------------------------------------------------------------- #
# Third review of #139: cancelled transports (E9), scheduled work (E5), hung
# transports and shutdown (E10)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("error", [
    asyncio.CancelledError("https://provider.example/?key=secret"),
    CancelledError(),
    SystemExit(3),
    KeyboardInterrupt(),
], ids=lambda error: f"{type(error).__module__}.{type(error).__name__}")
def test_a_cancelled_transport_never_ends_the_mail_lane(app, settings, caplog, error):
    config = _mail_settings(settings, worker_poll_interval_seconds=0.01)
    cancelled, _ = _queue(config), _queue(config)
    calls, stop = [], threading.Event()

    class Sender:
        def send(self, message):
            calls.append(message)
            if len(calls) == 1:
                raise error
            if len(calls) == 3:
                stop.set()

    lane = threading.Thread(target=MailWorker(config, Sender()).run_forever, args=(stop,))
    lane.start()
    try:
        _wait_until(lambda: len(_outbox()) == 1)
        assert lane.is_alive()
        _queue(config)  # queued after the cancellation: the same lane still sends it
        lane.join(10)
        assert not lane.is_alive()  # and a normal shutdown still ends it
    finally:
        stop.set()
        lane.join(10)
    [row] = _outbox()
    assert len(calls) == 3
    assert (row.id, row.status, row.last_error) == (cancelled, OutboxEmailStatus.failed, UNKNOWN)
    assert row.body_text is row.body_html is row.token_hash is None
    assert "secret" not in caplog.text


def _wait_until(condition) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


@pytest.mark.parametrize("error", [asyncio.CancelledError(), SystemExit(0)], ids=["cancelled", "exit"])
def test_a_cancelled_test_email_is_reported_not_raised(relay_client, monkeypatch, error):
    def send(_self, _message):
        raise error

    monkeypatch.setattr(SmtpSender, "send", send)
    response = relay_client.post(
        "/api/v1/admin/email/test", json={"to": "a@example.com"}, headers=_admin_headers(relay_client)
    )
    assert (response.status_code, response.json()["message"]) == (502, UNKNOWN)


def test_ctrl_c_still_interrupts_a_send_on_the_main_thread(settings):
    class Interrupted:
        def send(self, _message):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        mail._send(Interrupted(), None)


@pytest.mark.parametrize("form", ["task", "threadsafe", "threadsafe_cancelled"])
def test_scheduled_asyncio_work_is_never_sent_twice(app, settings, form):
    config = _mail_settings(settings)
    _queue(config)
    loop, effects = asyncio.new_event_loop(), []
    runner = threading.Thread(target=loop.run_forever)
    runner.start()

    async def deliver():
        effects.append("sent")
        if form == "threadsafe_cancelled":
            raise asyncio.CancelledError
        await asyncio.sleep(0.05)

    async def schedule():
        return asyncio.create_task(deliver())

    class Sender:
        def send(self, _message):
            if form == "task":
                return asyncio.run_coroutine_threadsafe(schedule(), loop).result(10)
            future = asyncio.run_coroutine_threadsafe(deliver(), loop)
            _wait_until(lambda: effects)
            return future.result(10) if form == "threadsafe_cancelled" else future

    async def settle():
        others = asyncio.all_tasks() - {asyncio.current_task()}
        await asyncio.gather(*others, return_exceptions=True)

    try:
        with db.SessionLocal() as session:
            assert deliver_pending_emails(session, Sender(), config) == 0
            later = utcnow() + timedelta(hours=3)
            assert deliver_pending_emails(session, Sender(), config, now=later) == 0
        asyncio.run_coroutine_threadsafe(settle(), loop).result(10)
    finally:
        loop.call_soon_threadsafe(loop.stop)
        runner.join(10)
        loop.close()
    assert effects == ["sent"]
    assert [(row.status, row.last_error) for row in _outbox()] == [(OutboxEmailStatus.failed, UNKNOWN)]


def test_abandoned_transports_are_counted_in_the_log(app, settings, monkeypatch, caplog):
    config = _mail_settings(settings)
    for _ in range(3):
        _queue(config)
    monkeypatch.setattr(mail, "SENDING_MAX_DURATION", timedelta(milliseconds=100))
    release, calls = threading.Event(), []

    class HungTwice:
        def send(self, _message):
            calls.append(threading.current_thread())
            if len(calls) <= 2:
                release.wait(10)

    try:
        with db.SessionLocal() as session:
            assert deliver_pending_emails(session, HungTwice(), config) == 1
    finally:
        release.set()
        for transport in calls:
            transport.join(10)
    counts = [int(n) for n in re.findall(r"(\d+) transport thread\(s\)", caplog.text)]
    assert counts == [1, 2]


def test_shutdown_finishes_the_current_email_and_starts_no_other(app, settings):
    config = _mail_settings(settings)
    first, *_ = [_queue(config) for _ in range(4)]
    stop, calls = threading.Event(), []

    class Sender:
        def send(self, message):
            calls.append(message)
            stop.set()

    MailWorker(config, Sender()).run_forever(stop)
    rows = _outbox()
    assert len(calls) == 1 and first not in [row.id for row in rows]
    # The others were not even claimed: the next worker sends them at once.
    assert [(row.status, row.attempts) for row in rows] == [(OutboxEmailStatus.pending, 0)] * 3
    assert MailWorker(config, RecordingSender(config)).run_once() == 3
