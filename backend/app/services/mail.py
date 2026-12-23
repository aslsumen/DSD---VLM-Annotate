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
because they hold a live link. A reservation abandoned before the transport
started is retried, never past ``VLM_EMAIL_MAX_ATTEMPTS``. One abandoned after it
started is given up instead: the mail server may already have the message.
"""

from __future__ import annotations

import asyncio
import html
import importlib
import inspect
import logging
import re
import smtplib
import socket
import ssl
import string
import threading
from collections.abc import Callable
from concurrent.futures import CancelledError, Future
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.headerregistry import Address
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
        "expires": "24 Dec 2026, 14:30 UTC",
        "lifetime": "30 minutes",
    },
    "test": {},
}

#: A claimed row not renewed for this long is abandoned: requeued if its transport
#: never started, given up otherwise.
SENDING_TIMEOUT = timedelta(minutes=10)
#: A worker renews its reservation this often while the transport runs, so a slow
#: send is never taken over by another worker.
RESERVATION_RENEWAL = timedelta(minutes=1)
#: A send still running after this is presumed hung: the worker gives the email up
#: and moves on to the next one.
SENDING_MAX_DURATION = timedelta(hours=1)
#: A due email still waiting after this suggests the worker is stopped or stuck.
DELIVERY_LATE_AFTER = timedelta(minutes=5)
BACKOFF_FIRST = timedelta(seconds=30)
BACKOFF_MAX = timedelta(hours=1)


class EmailSender(Protocol):
    """Send synchronously and raise on failure. Returning acknowledges delivery."""

    def send(self, message: EmailMessage) -> None: ...


class InvalidRecipient(ValueError):
    """The account identifier cannot be used as a single delivery address."""


_LOCAL_ATOM = re.compile(r"[\w!#$%&'*+/=?^`{|}~-]+")
_DOMAIN_LABEL = re.compile(r"[^\W_](?:[^\W_]|-){0,62}(?<!-)")


def recipient_address(value: str) -> Address:
    """Accept one bare mailbox, never display names, comments or address lists.

    Login also accepts legacy identifiers. Do not let an email header parser
    reinterpret those identifiers as different or additional recipients.
    """
    local, _, domain = value.partition("@")
    if (
        len(value.encode("utf-8")) > 254
        or len(local.encode("utf-8")) > 64
        or "=?" in local  # A header reader may decode an encoded word into an address list.
        or not all(_LOCAL_ATOM.fullmatch(atom) for atom in local.split("."))
        or "." not in domain
        or not all(_DOMAIN_LABEL.fullmatch(label) for label in domain.split("."))
    ):
        raise InvalidRecipient("a single email address is required")
    return Address(username=local, domain=domain)


class _AsyncSenderError(ValueError):
    """A custom backend deferred work that the synchronous mail worker cannot run."""


class _OutcomeUnknownError(Exception):
    """The message may still be delivered, so sending it again could duplicate it."""


def _require_sync_result(result: object) -> None:
    # A completed wrapper may itself have returned deferred work.
    seen: set[Future | asyncio.Future] = set()
    while isinstance(result, Future) or asyncio.isfuture(result):
        if result in seen:
            raise _AsyncSenderError("VLM_EMAIL_BACKEND returned a cyclic Future")
        seen.add(result)
        if not result.done():
            # Already scheduled: it may have sent the message, and even a successful
            # cancel() proves nothing (asyncio.run_coroutine_threadsafe). An asyncio
            # Future must not be cancelled from this thread at all.
            if isinstance(result, Future):
                result.cancel()
            raise _OutcomeUnknownError("VLM_EMAIL_BACKEND returned while still sending")
        result = result.result()  # propagate any failure before acknowledging delivery

    if inspect.iscoroutine(result) or inspect.isgenerator(result):
        result.close()
    elif not (inspect.isawaitable(result) or inspect.isasyncgen(result)):
        return
    raise _AsyncSenderError("VLM_EMAIL_BACKEND must complete its work synchronously")


def _send(sender: EmailSender, message: EmailMessage) -> None:
    """Use the same acknowledgement rule for immediate tests and queued deliveries.

    A cancelled transport may have sent the message already. ``asyncio.CancelledError``
    is not an ``Exception``: left as it is, it would end the mail lane.
    """
    try:
        _require_sync_result(sender.send(message))
    except (asyncio.CancelledError, CancelledError) as exc:
        raise _OutcomeUnknownError("the transport was cancelled") from exc
    except SystemExit as exc:
        # One email must not stop the worker, nor a test email the API.
        raise _OutcomeUnknownError("the transport tried to exit the process") from exc


_TRANSPORT_THREAD = "email-transport"


def _send_within_limit(sender: EmailSender, message: EmailMessage) -> None:
    """Send on a separate thread, so a hung transport cannot hold the mail lane forever.

    Python cannot kill that thread. It may still deliver after the limit, which is why
    the email is then given up and never sent again.

    Signals reach the main thread, never this one, so whatever ends the transport
    concerns this email only and is reported as an ``Exception``.
    """
    outcome: list[BaseException | None] = []

    def run() -> None:
        try:
            _send(sender, message)
        except BaseException as exc:  # re-raised on the worker's thread
            outcome.append(exc)
        else:
            outcome.append(None)

    transport = threading.Thread(target=run, name=_TRANSPORT_THREAD, daemon=True)
    transport.start()
    transport.join(SENDING_MAX_DURATION.total_seconds())
    if not outcome:
        logger.error(
            "email transport still running after %s: abandoned. %s transport thread(s) of this "
            "worker never returned. Set a network timeout in the sender and restart the worker.",
            SENDING_MAX_DURATION,
            sum(thread.name == _TRANSPORT_THREAD for thread in threading.enumerate()),
        )
        raise _OutcomeUnknownError(f"still sending after {SENDING_MAX_DURATION}")
    error = outcome[0]
    if error is None:
        return
    if not isinstance(error, Exception):
        raise _OutcomeUnknownError("the transport was interrupted") from error
    raise error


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
        try:
            client.ehlo()
            if self.security == "starttls":
                client.starttls(context=context)
                client.ehlo()
            if self.username:
                client.login(self.username, self.password)
            # Keep the SMTP envelope independent of header address-list parsing.
            (recipient,) = message["To"].addresses
            client.send_message(message, to_addrs=[recipient.addr_spec])
        finally:
            # QUIT cannot undo acceptance of DATA or change a prior refusal.
            # The SMTP context manager would raise on a non-221 reply here.
            try:
                code, _ = client.quit()
                if code != 221:
                    logger.warning("SMTP relay returned an unexpected response to QUIT")
            except OSError:
                with suppress(OSError):
                    client.close()
                logger.warning("Could not close the SMTP session cleanly")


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
    _require_sync_result(sender)
    send = getattr(sender, "send", None)
    if not callable(send):
        raise ValueError(f"VLM_EMAIL_BACKEND={settings.email_backend} has no send(message) method")
    if any(
        inspect.iscoroutinefunction(fn)
        or inspect.isasyncgenfunction(fn)
        or inspect.isgeneratorfunction(fn)
        for fn in (send, send.__call__)
    ):
        raise _AsyncSenderError("VLM_EMAIL_BACKEND requires a synchronous send(message) method")
    return sender


def describe_sender(sender: EmailSender) -> str:
    # Custom senders may include credentials in a provider URL or description.
    if type(sender) in (SmtpSender, ConsoleSender):
        return sender.describe()
    return "custom sender"


_OUTCOME_UNKNOWN = "delivery outcome unknown, not sent again to avoid a duplicate"
# Never persist or display provider text. Exceptions may include a complete
# payload, an SMTP transcript or the provider's authenticated request URL.
_DELIVERY_ERRORS = {
    InvalidRecipient: "Invalid email recipient",
    _AsyncSenderError: "Custom email backend must send synchronously",
    _OutcomeUnknownError: _OUTCOME_UNKNOWN,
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
_INTERRUPTED = "delivery was interrupted on its last attempt"
_NO_ATTEMPTS_LEFT = "no delivery attempts left"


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
    if value in (
        _LINK_EXPIRED,
        _LINK_INVALID,
        _INTERRUPTED,
        _NO_ATTEMPTS_LEFT,
        "Cannot identify the original link",
    ):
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

    def body(extension: str, variables: dict[str, str]) -> str:
        name = f"{kind}.{extension}"
        template = _template(settings, name)
        content = template.substitute(variables)
        if kind in {"invitation", "password_reset"} and "link" not in template.get_identifiers():
            raise ValueError(f"{name} must contain $link")
        return content

    text = body("txt", context)
    escaped = {key: html.escape(value) for key, value in context.items()}
    body_html = body("html", escaped)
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
                f"invalid email template for {kind}: {exc}. "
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
    recipient_address(recipient)
    context = {"recipient": recipient, **values}
    if expires_at is not None:
        context["expires"] = format_utc(expires_at)
    rendered = render(settings, kind, context)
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
    message["To"] = recipient_address(recipient)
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
    message = build_message(
        settings,
        recipient=recipient,
        subject=rendered.subject,
        text=rendered.text,
        body_html=rendered.html,
    )
    _send(sender, message)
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
    """Retrying cannot help (recipient refused for good) or could send a duplicate."""
    if isinstance(exc, (_OutcomeUnknownError, InvalidRecipient)):
        return True
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return all(code >= 500 for code, _ in exc.recipients.values())
    return False


def _due(now: datetime):
    return (OutboxEmail.status == OutboxEmailStatus.pending, OutboxEmail.next_attempt_at <= now)


def claim_email(session: Session, email_id: int, now: datetime, *, max_attempts: int) -> int | None:
    """Return the attempt number reserved by this worker, or None if not due or out of attempts."""
    attempt = session.scalar(
        update(OutboxEmail)
        .where(OutboxEmail.id == email_id, *_due(now), OutboxEmail.attempts < max_attempts)
        .values(
            status=OutboxEmailStatus.sending,
            attempts=OutboxEmail.attempts + 1,
            transport_started_at=None,
            updated_at=now,
        )
        .returning(OutboxEmail.attempts)
    )
    session.commit()
    return attempt


def _begin_transport(
    session: Session, row: OutboxEmail, attempt: int, clock: Callable[[], datetime]
) -> bool:
    """Last gate before the sender runs; True only if this worker may send the email.

    One transaction checks that the reservation is still ours and the link still
    works, and records that the transport starts. From then on no other worker sends
    this email, whatever happens to this one.
    """
    email_id, kind = row.id, row.kind
    try:
        # The UPDATE comes first: its row lock (SQLite: the write lock) makes a
        # concurrent recovery or link revocation wait, or makes this one see it.
        requested_at = clock()
        started = session.execute(
            update(OutboxEmail)
            .where(*_owned(email_id, attempt), OutboxEmail.transport_started_at.is_(None))
            .values(transport_started_at=requested_at, updated_at=requested_at)
        ).rowcount
        if not started:
            session.commit()
            logger.warning("email %s (%s) not sent: its reservation was lost", email_id, kind)
            return False
        # The UPDATE may have waited for a writer past the link's deadline.
        now = clock()
        expired = row.expires_at is not None and row.expires_at <= now
        if expired or not _link_valid(session, row, now):
            reason = _LINK_EXPIRED if expired else _LINK_INVALID
            _give_up(session, email_id, attempt, reason, now)
            logger.warning("email %s (%s) skipped: %s", email_id, kind, reason)
            return False
        session.commit()  # never hold a transaction open while the mail server answers
        return True
    except Exception:
        session.rollback()
        raise


def recover_reservations(session: Session, settings: Settings, now: datetime) -> None:
    """Requeue abandoned reservations, and give up the emails that must not be sent again.

    Once the transport has started, the mail server may have the message, or a live
    worker cut off from the database may still be sending it: the email is given up.
    An abandoned reservation counts as an attempt. A queued email over the ceiling (the
    setting was lowered) is closed too, so no row can be claimed past
    ``VLM_EMAIL_MAX_ATTEMPTS``.
    """
    stale = (
        OutboxEmail.status == OutboxEmailStatus.sending,
        OutboxEmail.updated_at < now - SENDING_TIMEOUT,
    )
    exhausted = OutboxEmail.attempts >= settings.email_max_attempts
    closed = {
        "status": OutboxEmailStatus.failed,
        "body_text": None,
        "body_html": None,
        "token_hash": None,
        "updated_at": now,
    }
    unknown = session.execute(
        update(OutboxEmail)
        .where(*stale, OutboxEmail.transport_started_at.is_not(None))
        .values(**closed, last_error=_OUTCOME_UNKNOWN)
    ).rowcount
    stale = (*stale, OutboxEmail.transport_started_at.is_(None))
    interrupted = session.execute(
        update(OutboxEmail).where(*stale, exhausted).values(**closed, last_error=_INTERRUPTED)
    ).rowcount
    session.execute(
        update(OutboxEmail).where(*stale).values(status=OutboxEmailStatus.pending, updated_at=now)
    )
    over_limit = session.execute(
        update(OutboxEmail)
        .where(OutboxEmail.status == OutboxEmailStatus.pending, exhausted)
        .values(**closed, last_error=func.coalesce(OutboxEmail.last_error, _NO_ATTEMPTS_LEFT))
    ).rowcount
    session.commit()
    if unknown:
        logger.error("%s email(s) given up: %s", unknown, _OUTCOME_UNKNOWN)
    if interrupted or over_limit:
        logger.error(
            "%s email(s) given up with no attempts left (%s interrupted on their last attempt)",
            interrupted + over_limit, interrupted,
        )


class _Reservation:
    """Keep a claimed email reserved while its sender runs, however long the transport takes.

    A background thread moves ``updated_at`` forward with its own session, so a peer
    does not close a slow send as abandoned. Renewal is not what prevents duplicates:
    if it fails, ``transport_started_at`` still keeps every peer from sending the email.
    """

    def __init__(self, session: Session, email_id: int, attempt: int, clock) -> None:
        self._bind = session.get_bind()
        self._email_id = email_id
        self._attempt = attempt
        self._clock = clock
        self._claimed_at = clock()
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name=f"email-{email_id}-reservation", daemon=True
        )

    def __enter__(self) -> _Reservation:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join()

    def renew(self) -> bool:
        """Extend the reservation; False once it is lost or the send is presumed hung."""
        now = self._clock()
        if now - self._claimed_at >= SENDING_MAX_DURATION:
            logger.error(
                "email %s still sending after %s: its reservation is released",
                self._email_id, SENDING_MAX_DURATION,
            )
            return False
        with Session(self._bind) as session:
            renewed = session.execute(
                update(OutboxEmail)
                .where(*_owned(self._email_id, self._attempt))
                .values(updated_at=now)
            ).rowcount
            session.commit()
        if not renewed:
            logger.warning("email %s: reservation lost while sending", self._email_id)
        return renewed == 1

    def _run(self) -> None:
        while not self._stop.wait(RESERVATION_RENEWAL.total_seconds()):
            try:
                if not self.renew():
                    return
            except Exception:
                # A busy database must not end the send; the next beat tries again.
                logger.exception("email %s: could not renew its reservation", self._email_id)


def has_due_email(session: Session) -> bool:
    return session.scalar(select(OutboxEmail.id).where(*_due(utcnow())).limit(1)) is not None


def deliver_pending_emails(
    session: Session,
    sender: EmailSender,
    settings: Settings,
    *,
    limit: int = 20,
    now: datetime | None = None,
    stop: threading.Event | None = None,
) -> int:
    """Send due emails oldest first. An explicit now freezes the clock for tests.

    Once ``stop`` is set, the email being sent is finished and no other is claimed.
    """
    def clock() -> datetime:
        return now if now is not None else utcnow()

    start = clock()
    recover_reservations(session, settings, start)
    due = session.scalars(
        select(OutboxEmail.id)
        .where(*_due(start))
        .order_by(OutboxEmail.next_attempt_at, OutboxEmail.id)
        .limit(limit)
    ).all()
    session.commit()

    delivered = 0
    for email_id in due:
        if stop is not None and stop.is_set():
            break
        attempt = claim_email(session, email_id, clock(), max_attempts=settings.email_max_attempts)
        if attempt is None:
            continue
        row = session.scalar(
            select(OutboxEmail).where(*_owned(email_id, attempt))
            .execution_options(populate_existing=True)
        )
        if row is None:
            session.commit()
            continue
        kind = row.kind
        session.commit()
        try:
            message = build_message(
                settings,
                recipient=row.recipient,
                subject=row.subject,
                text=row.body_text or "",
                body_html=row.body_html,
            )
            with _Reservation(session, email_id, attempt, clock):
                if not _begin_transport(session, row, attempt, clock):
                    continue
                _send_within_limit(sender, message)
        except Exception as exc:
            failed_at = clock()
            reason = delivery_error(exc)
            if _is_permanent(exc) or attempt >= settings.email_max_attempts:
                if _give_up(session, email_id, attempt, reason, failed_at):
                    logger.error(
                        "email %s (%s) given up after %s attempt(s): %s",
                        email_id, kind, attempt, reason,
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
                        email_id, kind, attempt, reason,
                    )
            continue
        # A peer may have given this attempt up as unknown meanwhile: now it is known.
        removed = session.execute(
            delete(OutboxEmail).where(
                OutboxEmail.id == email_id,
                OutboxEmail.attempts == attempt,
                OutboxEmail.transport_started_at.is_not(None),
                OutboxEmail.status.in_([OutboxEmailStatus.sending, OutboxEmailStatus.failed]),
            )
        ).rowcount
        session.commit()
        if removed:
            delivered += 1
            logger.info("email %s (%s) delivered", email_id, kind)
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
        # Disabled configurations skip URL validation and may contain userinfo.
        "public_url": settings.public_url if settings.email_enabled else None,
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
