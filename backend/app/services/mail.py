"""Email delivery through the deployment's own mail server.

The app never runs a mail server. It renders a message from a template, queues
it in ``email_outbox`` in the same transaction as the token it announces, and the
worker hands it to whatever ``VLM_EMAIL_BACKEND`` names:

* ``smtp``: any SMTP relay (Microsoft 365, Google Workspace, Postfix, Amazon SES,
  SendGrid...), configured with ``VLM_SMTP_*``;
* ``console``: the worker log, for local development;
* ``package.module:ClassName``: a class built with the :class:`Settings`, whose
  ``send(message)`` delivers an :class:`email.message.EmailMessage`.

Requests never wait for the mail server. A failed attempt is retried with
backoff; a delivered row is deleted, and a row given up loses its bodies,
because they hold a live link.
"""

from __future__ import annotations

import html
import importlib
import logging
import re
import smtplib
import socket
import ssl
import string
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

from sqlalchemy import case, delete, func, select, true, update
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Invitation, OutboxEmail, OutboxEmailStatus, PasswordResetToken, User, utcnow

logger = logging.getLogger(__name__)

BUILTIN_TEMPLATES = Path(__file__).resolve().parents[1] / "mail_templates"

#: Variables each template may use, with sample values to validate templates at startup.
#: ``app_name``, ``public_url`` and ``recipient`` are available to every kind.
TEMPLATE_VARIABLES: dict[str, dict[str, str]] = {
    "invitation": {
        "link": "https://annotate.example.com/#/invite/sample",
        "role": "an Annotator",
        "inviter": "Ada Lovelace",
        "expires": "24 Dec 2026, 14:30 UTC",
    },
    "password_reset": {
        "link": "https://annotate.example.com/#/reset-password/sample",
        "lifetime": "30 minutes",
    },
    "test": {},
}

#: A claimed row whose worker died mid-send goes back to the queue after this.
SENDING_TIMEOUT = timedelta(minutes=10)
#: A due email still waiting after this suggests the worker is stopped or stuck.
DELIVERY_LATE_AFTER = timedelta(minutes=5)
BACKOFF_FIRST = timedelta(seconds=30)
BACKOFF_MAX = timedelta(hours=1)


class EmailSender(Protocol):
    """What a custom ``VLM_EMAIL_BACKEND`` class provides. Raise to report a failure."""

    def send(self, message: EmailMessage) -> None: ...


class SmtpSender:
    """Deliver through an SMTP relay, verifying its certificate for STARTTLS and SSL."""

    def __init__(self, settings: Settings) -> None:
        self.host = settings.smtp_host or ""
        self.port = settings.resolved_smtp_port
        self.security = settings.smtp_security
        self.username = settings.smtp_username
        self.password = settings.smtp_password.get_secret_value() if settings.smtp_password else ""
        self.timeout = settings.smtp_timeout_seconds

    def describe(self) -> str:
        return f"smtp {self.host}:{self.port} ({self.security})"

    def send(self, message: EmailMessage) -> None:
        context = ssl.create_default_context()
        if self.security == "ssl":
            client: smtplib.SMTP = smtplib.SMTP_SSL(
                self.host, self.port, timeout=self.timeout, context=context
            )
        else:
            client = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
        with client:
            client.ehlo()
            if self.security == "starttls":
                client.starttls(context=context)
                client.ehlo()
            if self.username:
                client.login(self.username, self.password)
            client.send_message(message)


class ConsoleSender:
    """Write the email to the log instead of sending it. Local development only."""

    def describe(self) -> str:
        return "console (local log)"

    def send(self, message: EmailMessage) -> None:
        body = message.get_body(preferencelist=("plain",))
        logger.warning(
            "DEV email, not sent (VLM_EMAIL_BACKEND=console)\nTo: %s\nSubject: %s\n\n%s",
            message["To"],
            message["Subject"],
            body.get_content() if body is not None else "",
        )


def get_sender(settings: Settings) -> EmailSender | None:
    """The configured sender, or ``None`` while email is disabled. Opens no connection."""
    if not settings.email_enabled:
        return None
    if settings.email_backend == "smtp":
        return SmtpSender(settings)
    if settings.email_backend == "console":
        return ConsoleSender()
    module_name, _, attribute = settings.email_backend.partition(":")
    try:
        factory = getattr(importlib.import_module(module_name), attribute)
    except (ImportError, AttributeError) as exc:
        raise ValueError(f"VLM_EMAIL_BACKEND={settings.email_backend} cannot be imported: {exc}") from exc
    sender = factory(settings)
    if not callable(getattr(sender, "send", None)):
        raise ValueError(f"VLM_EMAIL_BACKEND={settings.email_backend} has no send(message) method")
    return sender


def describe_sender(sender: EmailSender) -> str:
    # Custom senders may include credentials in a provider URL or description.
    if type(sender) in (SmtpSender, ConsoleSender):
        return sender.describe()
    return "custom sender"


# Never persist or display provider text. Exceptions may include a complete
# payload, an SMTP transcript or the provider's authenticated request URL.
_DELIVERY_ERRORS = {
    smtplib.SMTPRecipientsRefused: "SMTPRecipientsRefused: recipient refused",
    smtplib.SMTPAuthenticationError: "SMTPAuthenticationError: authentication failed",
    smtplib.SMTPSenderRefused: "SMTPSenderRefused: sender refused",
    smtplib.SMTPDataError: "SMTPDataError: message rejected",
    smtplib.SMTPConnectError: "SMTPConnectError: connection failed",
    smtplib.SMTPNotSupportedError: "SMTP feature unavailable",
    smtplib.SMTPServerDisconnected: "SMTP server disconnected",
    smtplib.SMTPException: "SMTP delivery failed",
    ssl.SSLCertVerificationError: "TLS certificate verification failed",
    ssl.SSLError: "TLS connection failed",
    socket.gaierror: "Mail server address lookup failed",
    TimeoutError: "Connection timed out",
    ConnectionRefusedError: "Mail server connection refused",
    OSError: "Mail transport unavailable",
}
_UNKNOWN_ERROR = "Email delivery failed"
_LINK_EXPIRED = "its link expired before delivery"
_LINK_INVALID = "its link is no longer valid"


def delivery_error(exc: Exception) -> str:
    """Keep only a known diagnostic and, where available, a numeric SMTP code."""
    description = next(
        (text for error, text in _DELIVERY_ERRORS.items() if isinstance(exc, error)),
        _UNKNOWN_ERROR,
    )
    code = None
    if isinstance(exc, smtplib.SMTPRecipientsRefused) and exc.recipients:
        code = next(iter(exc.recipients.values()))[0]
    elif isinstance(exc, smtplib.SMTPResponseException):
        code = exc.smtp_code
    if type(code) is int and 400 <= code <= 599:
        return f"{description} (SMTP {code})"
    return description


def _stored_error(value: str) -> str:
    """Also protect reads during an upgrade with older workers still writing."""
    if value in (_LINK_EXPIRED, _LINK_INVALID, "Cannot identify the original link"):
        return value
    text, separator, code = value.partition(" (SMTP ")
    if text in _DELIVERY_ERRORS.values() and (not separator or re.fullmatch(r"[45][0-9]{2}\)", code)):
        return value
    return _UNKNOWN_ERROR


# --------------------------------------------------------------------------- #
# Templates
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class RenderedEmail:
    subject: str
    text: str
    html: str


def _template(settings: Settings, name: str) -> string.Template:
    """The deployment's file of that name if it has one, else the built-in file."""
    for folder in (settings.email_template_dir, BUILTIN_TEMPLATES):
        if folder is not None and (folder / name).is_file():
            return string.Template((folder / name).read_text(encoding="utf-8"))
    raise FileNotFoundError(f"email template {name} does not exist")


def render(settings: Settings, kind: str, values: dict[str, str]) -> RenderedEmail:
    """Fill the three templates of ``kind``. HTML values are escaped; the subject is one line."""
    context = {"app_name": settings.app_name, "public_url": settings.public_url or "", **values}
    # Subjects survive failed deliveries and can appear in notifications.
    subject_template = _template(settings, f"{kind}.subject.txt")
    if "link" in subject_template.get_identifiers():
        raise ValueError(f"{kind}.subject.txt cannot contain $link")
    subject = " ".join(subject_template.substitute(context).split())
    text = _template(settings, f"{kind}.txt").substitute(context)
    escaped = {key: html.escape(value) for key, value in context.items()}
    body_html = _template(settings, f"{kind}.html").substitute(escaped)
    return RenderedEmail(subject=subject[:300], text=text, html=body_html)


def check_email_settings(settings: Settings) -> None:
    """Fail at startup, not at the first invitation, on a broken template or sender."""
    if not settings.email_enabled:
        return
    get_sender(settings)
    for kind, values in TEMPLATE_VARIABLES.items():
        try:
            render(settings, kind, {"recipient": "person@example.com", **values})
        except (KeyError, ValueError) as exc:
            raise ValueError(
                f"email template {kind} uses an unknown or malformed variable: {exc}. "
                f"Available: app_name, public_url, recipient, {', '.join(values) or '(none)'}"
            ) from exc


def app_link(settings: Settings, route: str, token: str) -> str:
    """A link into the web app, e.g. ``https://host/#/invite/<token>``."""
    return f"{settings.public_url}/#/{route}/{quote(token, safe='')}"


def format_utc(moment: datetime) -> str:
    return f"{moment.day} {moment:%b %Y, %H:%M} UTC"


# --------------------------------------------------------------------------- #
# Queue and delivery
# --------------------------------------------------------------------------- #


def queue_email(
    session: Session,
    settings: Settings,
    *,
    kind: str,
    recipient: str,
    values: dict[str, str],
    token_hash: str,
    expires_at: datetime | None = None,
) -> OutboxEmail:
    """Add the email to the caller's transaction; the worker sends it after the commit."""
    rendered = render(settings, kind, {"recipient": recipient, **values})
    row = OutboxEmail(
        kind=kind,
        token_hash=token_hash,
        recipient=recipient,
        subject=rendered.subject,
        body_text=rendered.text,
        body_html=rendered.html,
        status=OutboxEmailStatus.pending,
        attempts=0,
        next_attempt_at=utcnow(),
        expires_at=expires_at,
    )
    session.add(row)
    return row


def build_message(
    settings: Settings, *, recipient: str, subject: str, text: str, body_html: str | None
) -> EmailMessage:
    message = EmailMessage()
    message["From"] = settings.mail_from or ""
    message["To"] = recipient
    message["Subject"] = subject
    message["Date"] = formatdate(usegmt=True)
    domain = parseaddr(settings.mail_from or "")[1].rpartition("@")[2]
    message["Message-ID"] = make_msgid(domain=domain or None)
    # Asks mail servers not to answer with out-of-office replies (RFC 3834).
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(text)
    if body_html:
        message.add_alternative(body_html, subtype="html")
    return message


def send_test_email(settings: Settings, recipient: str) -> str:
    """Send one email right away, bypassing the queue. Returns the sender's description."""
    sender = get_sender(settings)
    if sender is None:
        raise ValueError("email is disabled: set VLM_EMAIL_BACKEND (see INSTALLATION_MANUAL)")
    rendered = render(settings, "test", {"recipient": recipient})
    sender.send(
        build_message(
            settings,
            recipient=recipient,
            subject=rendered.subject,
            text=rendered.text,
            body_html=rendered.html,
        )
    )
    return describe_sender(sender)


def _backoff(attempts: int) -> timedelta:
    return min(BACKOFF_FIRST * 2 ** max(attempts - 1, 0), BACKOFF_MAX)


def discard_link_emails(session: Session, kind: str, recipient: str) -> None:
    """Cancel outstanding messages in the same transaction that burns the links."""
    session.execute(
        delete(OutboxEmail).where(
            OutboxEmail.kind == kind,
            OutboxEmail.recipient == recipient,
            OutboxEmail.status.in_([OutboxEmailStatus.pending, OutboxEmailStatus.sending]),
        )
    )


def _link_valid(session: Session, row: OutboxEmail, now: datetime) -> bool:
    if row.kind == "invitation":
        query = select(Invitation.id).where(
            Invitation.token_hash == row.token_hash,
            Invitation.email == row.recipient,
            Invitation.accepted_at.is_(None),
            Invitation.expires_at > now,
            ~select(User.id).where(User.email == row.recipient).exists(),
        )
    elif row.kind == "password_reset":
        query = select(PasswordResetToken.id).join(User).where(
            PasswordResetToken.token_hash == row.token_hash,
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.expires_at > now,
            User.email == row.recipient,
            User.is_active.is_(True),
        )
    else:
        return True
    return session.scalar(query) is not None


def _owned(email_id: int, attempt: int):
    # A worker returning from SMTP after recovery must not finish its successor's attempt.
    return (
        OutboxEmail.id == email_id,
        OutboxEmail.status == OutboxEmailStatus.sending,
        OutboxEmail.attempts == attempt,
    )


def _give_up(session: Session, email_id: int, attempt: int, reason: str, now: datetime) -> bool:
    changed = session.execute(
        update(OutboxEmail)
        .where(*_owned(email_id, attempt))
        .values(
            status=OutboxEmailStatus.failed,
            body_text=None,
            body_html=None,
            token_hash=None,
            last_error=reason,
            updated_at=now,
        )
    ).rowcount
    session.commit()
    return changed == 1


def _is_permanent(exc: Exception) -> bool:
    """The server refused the recipient for good: retrying cannot help."""
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return all(code >= 500 for code, _ in exc.recipients.values())
    return False


def _due(now: datetime):
    return (OutboxEmail.status == OutboxEmailStatus.pending, OutboxEmail.next_attempt_at <= now)


def claim_email(session: Session, email_id: int, now: datetime) -> int | None:
    """Return the attempt number reserved by this worker, or None if no longer due."""
    attempt = session.scalar(
        update(OutboxEmail)
        .where(OutboxEmail.id == email_id, *_due(now))
        .values(status=OutboxEmailStatus.sending, attempts=OutboxEmail.attempts + 1, updated_at=now)
        .returning(OutboxEmail.attempts)
    )
    session.commit()
    return attempt


def has_due_email(session: Session) -> bool:
    return session.scalar(select(OutboxEmail.id).where(*_due(utcnow())).limit(1)) is not None


def deliver_pending_emails(
    session: Session,
    sender: EmailSender,
    settings: Settings,
    *,
    limit: int = 20,
    now: datetime | None = None,
) -> int:
    """Send due emails oldest first. An explicit now freezes the clock for tests."""
    def clock() -> datetime:
        return now if now is not None else utcnow()

    start = clock()
    session.execute(
        update(OutboxEmail)
        .where(
            OutboxEmail.status == OutboxEmailStatus.sending,
            OutboxEmail.updated_at < start - SENDING_TIMEOUT,
        )
        .values(status=OutboxEmailStatus.pending, updated_at=start)
    )
    session.commit()
    due = session.scalars(
        select(OutboxEmail.id)
        .where(*_due(start))
        .order_by(OutboxEmail.next_attempt_at, OutboxEmail.id)
        .limit(limit)
    ).all()
    session.commit()

    delivered = 0
    for email_id in due:
        attempt = claim_email(session, email_id, clock())
        if attempt is None:
            continue
        row = session.scalar(
            select(OutboxEmail).where(*_owned(email_id, attempt))
            .execution_options(populate_existing=True)
        )
        if row is None:
            session.commit()
            continue
        valid = _link_valid(session, row, clock())
        session.commit()  # never hold a transaction open while the mail server answers
        checked = clock()
        expired = row.expires_at is not None and row.expires_at <= checked
        if expired or not valid:
            reason = _LINK_EXPIRED if expired else _LINK_INVALID
            if _give_up(session, email_id, attempt, reason, checked):
                logger.warning("email %s (%s) skipped: %s", email_id, row.kind, reason)
            continue
        try:
            sender.send(
                build_message(
                    settings,
                    recipient=row.recipient,
                    subject=row.subject,
                    text=row.body_text or "",
                    body_html=row.body_html,
                )
            )
        except Exception as exc:
            failed_at = clock()
            reason = delivery_error(exc)
            if _is_permanent(exc) or attempt >= settings.email_max_attempts:
                if _give_up(session, email_id, attempt, reason, failed_at):
                    logger.error(
                        "email %s (%s) given up after %s attempt(s): %s",
                        email_id, row.kind, attempt, reason,
                    )
            else:
                changed = session.execute(
                    update(OutboxEmail)
                    .where(*_owned(email_id, attempt))
                    .values(
                        status=OutboxEmailStatus.pending,
                        next_attempt_at=failed_at + _backoff(attempt),
                        last_error=reason,
                        updated_at=failed_at,
                    )
                ).rowcount
                session.commit()
                if changed:
                    logger.warning(
                        "email %s (%s) attempt %s failed, will retry: %s",
                        email_id, row.kind, attempt, reason,
                    )
            continue
        removed = session.execute(delete(OutboxEmail).where(*_owned(email_id, attempt))).rowcount
        session.commit()
        if removed:
            delivered += 1
            logger.info("email %s (%s) delivered", email_id, row.kind)
    return delivered


def outbox_snapshot(session: Session, *, issues: int, now: datetime) -> dict[str, Any]:
    """Read counts, delays and recent failures in a single database snapshot.

    The aggregate produces one row even for an empty queue. The outer join
    keeps it when there are no issues, without reading subjects or bodies.
    """
    email = OutboxEmail
    counts = select(
        *(
            func.count(case((email.status == status, 1))).label(status.value)
            for status in OutboxEmailStatus
        ),
        func.min(case((email.status == OutboxEmailStatus.pending, email.next_attempt_at))).label(
            "due"
        ),
        func.min(case((email.status == OutboxEmailStatus.sending, email.updated_at))).label(
            "sending_since"
        ),
    ).subquery()
    recent = (
        select(
            email.id,
            email.kind,
            email.recipient,
            email.status,
            email.attempts,
            email.last_error,
            email.updated_at,
            email.next_attempt_at,
        )
        .where(email.last_error.is_not(None))
        .order_by(email.updated_at.desc(), email.id.desc())
        .limit(issues)
        .subquery()
    )
    rows = session.execute(
        select(counts, recent)
        .select_from(counts.outerjoin(recent, true()))
        .order_by(recent.c.updated_at.desc(), recent.c.id.desc())
    ).all()
    summary = rows[0]
    due = summary.due if summary.due is not None and summary.due <= now else None
    stuck = summary.sending_since
    if stuck is not None and stuck >= now - SENDING_TIMEOUT:
        stuck = None
    return {
        "queue": {status.value: summary._mapping[status.value] for status in OutboxEmailStatus},
        "oldest_due_at": due,
        "stuck_since": stuck,
        "delivery_late": stuck is not None
        or (due is not None and due <= now - DELIVERY_LATE_AFTER),
        "issues": [
            {
                "id": row.id,
                "kind": row.kind,
                "recipient": row.recipient,
                "status": row.status,
                "attempts": row.attempts,
                "last_error": _stored_error(row.last_error),
                "updated_at": row.updated_at,
                "next_attempt_at": row.next_attempt_at
                if row.status == OutboxEmailStatus.pending
                else None,
            }
            for row in rows
            if row.id is not None
        ],
    }


def backend_kind(settings: Settings) -> str:
    """``disabled``, ``smtp``, ``console`` or ``custom`` (a ``package.module:Class``)."""
    if not settings.email_enabled:
        return "disabled"
    return settings.email_backend if settings.email_backend in ("smtp", "console") else "custom"


def email_service_status(
    session: Session, settings: Settings, *, issues: int = 20, now: datetime | None = None
) -> dict[str, Any]:
    """What the Administrator's Email page shows: settings without secrets, and the queue.

    Reads the settings only: no sender is built, so a custom class is never run here.
    """
    now = now or utcnow()
    kind = backend_kind(settings)
    return {
        "enabled": settings.email_enabled,
        "backend": kind,
        "custom_backend": settings.email_backend if kind == "custom" else None,
        "mail_from": settings.mail_from if settings.email_enabled else None,
        "public_url": settings.public_url,
        "smtp": {
            "host": settings.smtp_host or "",
            "port": settings.resolved_smtp_port,
            "security": settings.smtp_security,
            "username": settings.smtp_username or None,
            "timeout_seconds": settings.smtp_timeout_seconds,
        }
        if kind == "smtp"
        else None,
        "max_attempts": settings.email_max_attempts,
        "templates_overridden": settings.email_template_dir is not None,
        **outbox_snapshot(session, issues=issues, now=now),
    }


def clear_failed_emails(session: Session) -> int:
    """Delete the given-up emails. They hold no link, so nothing can be resent from them."""
    removed = session.execute(
        delete(OutboxEmail).where(OutboxEmail.status == OutboxEmailStatus.failed)
    ).rowcount
    session.commit()
    return removed or 0
