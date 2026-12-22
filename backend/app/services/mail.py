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
import smtplib
import ssl
import string
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import OutboxEmail, OutboxEmailStatus, utcnow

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
        return "console (worker log)"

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
    describe = getattr(sender, "describe", None)
    return describe() if callable(describe) else type(sender).__name__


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
    subject = " ".join(_template(settings, f"{kind}.subject.txt").substitute(context).split())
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
    expires_at: datetime | None = None,
) -> OutboxEmail:
    """Add the email to the caller's transaction; the worker sends it after the commit."""
    rendered = render(settings, kind, {"recipient": recipient, **values})
    row = OutboxEmail(
        kind=kind,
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


def _give_up(session: Session, email_id: int, reason: str, now: datetime) -> None:
    """Keep the row for the operator, without the bodies and their live link."""
    session.execute(
        update(OutboxEmail)
        .where(OutboxEmail.id == email_id)
        .values(
            status=OutboxEmailStatus.failed,
            body_text=None,
            body_html=None,
            last_error=reason[:2000],
            updated_at=now,
        )
    )
    session.commit()


def _is_permanent(exc: Exception) -> bool:
    """The server refused the recipient for good: retrying cannot help."""
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return all(code >= 500 for code, _ in exc.recipients.values())
    return False


def claim_email(session: Session, email_id: int, now: datetime) -> bool:
    """Take a pending email for this worker. Two workers that both listed it: one wins."""
    claimed = session.execute(
        update(OutboxEmail)
        .where(OutboxEmail.id == email_id, OutboxEmail.status == OutboxEmailStatus.pending)
        .values(status=OutboxEmailStatus.sending, attempts=OutboxEmail.attempts + 1, updated_at=now)
    ).rowcount
    session.commit()
    return claimed == 1


def deliver_pending_emails(
    session: Session,
    sender: EmailSender,
    settings: Settings,
    *,
    limit: int = 20,
    now: datetime | None = None,
) -> int:
    """Send the due emails, oldest first. Returns how many were delivered."""
    now = now or utcnow()
    session.execute(
        update(OutboxEmail)
        .where(
            OutboxEmail.status == OutboxEmailStatus.sending,
            OutboxEmail.updated_at < now - SENDING_TIMEOUT,
        )
        .values(status=OutboxEmailStatus.pending, updated_at=now)
    )
    session.commit()
    due = session.scalars(
        select(OutboxEmail.id)
        .where(OutboxEmail.status == OutboxEmailStatus.pending, OutboxEmail.next_attempt_at <= now)
        .order_by(OutboxEmail.next_attempt_at, OutboxEmail.id)
        .limit(limit)
    ).all()
    session.commit()

    delivered = 0
    for email_id in due:
        if not claim_email(session, email_id, now):
            continue
        row = session.get(OutboxEmail, email_id, populate_existing=True)
        session.commit()  # never hold a database transaction open while the mail server answers
        if row is None:
            continue
        if row.expires_at is not None and row.expires_at <= now:
            _give_up(session, email_id, "its link expired before it could be delivered", now)
            logger.warning("email %s (%s) expired before delivery", email_id, row.kind)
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
            reason = f"{type(exc).__name__}: {exc}"
            if _is_permanent(exc) or row.attempts >= settings.email_max_attempts:
                _give_up(session, email_id, reason, now)
                logger.error(
                    "email %s (%s) given up after %s attempt(s): %s",
                    email_id, row.kind, row.attempts, reason,
                )
            else:
                session.execute(
                    update(OutboxEmail)
                    .where(OutboxEmail.id == email_id)
                    .values(
                        status=OutboxEmailStatus.pending,
                        next_attempt_at=now + _backoff(row.attempts),
                        last_error=reason[:2000],
                        updated_at=now,
                    )
                )
                session.commit()
                logger.warning(
                    "email %s (%s) attempt %s failed, will retry: %s",
                    email_id, row.kind, row.attempts, reason,
                )
            continue
        session.execute(delete(OutboxEmail).where(OutboxEmail.id == email_id))
        session.commit()
        delivered += 1
        logger.info("email %s (%s) delivered", email_id, row.kind)
    return delivered


def outbox_summary(session: Session) -> dict[str, int]:
    """Queued, in-flight and given-up counts, for the operator command."""
    counts = dict(
        session.execute(
            select(OutboxEmail.status, func.count()).group_by(OutboxEmail.status)
        ).all()
    )
    return {status.value: counts.get(status, 0) for status in OutboxEmailStatus}
