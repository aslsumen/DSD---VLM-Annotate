"""Test doubles for email delivery: a real SMTP server on localhost, and a recording sender."""

from __future__ import annotations

import base64
import socketserver
import threading
from dataclasses import dataclass, field
from email import message_from_bytes, policy
from email.message import EmailMessage


@dataclass
class Received:
    sender: str
    recipients: list[str]
    message: EmailMessage
    login: tuple[str, str] | None


@dataclass
class SmtpState:
    messages: list[Received] = field(default_factory=list)
    #: Recipients answered with ``550`` at ``RCPT TO``.
    refuse: set[str] = field(default_factory=set)
    credentials: tuple[str, str] | None = None
    quit_reply: str | None = "221 bye"


class _Handler(socketserver.StreamRequestHandler):
    """Just enough RFC 5321 for smtplib: EHLO, AUTH PLAIN, MAIL, RCPT, DATA, RSET, QUIT."""

    def reply(self, line: str) -> None:
        self.wfile.write(line.encode() + b"\r\n")

    def handle(self) -> None:
        state: SmtpState = self.server.state  # type: ignore[attr-defined]
        sender, recipients, login = "", [], None
        self.reply("220 stub ESMTP")
        while line := self.rfile.readline():
            command = line.decode().rstrip("\r\n")
            verb = command.split(" ", 1)[0].upper()
            if verb in {"EHLO", "HELO"}:
                self.reply("250-stub")
                self.reply("250 AUTH PLAIN")
            elif verb == "AUTH":
                _, user, password = base64.b64decode(command.split()[2]).split(b"\0")
                login = (user.decode(), password.decode())
                ok = state.credentials is None or login == state.credentials
                self.reply("235 accepted" if ok else "535 rejected")
            elif verb == "MAIL":
                sender = command.split(":", 1)[1].strip().strip("<>").split(">")[0]
                self.reply("250 ok")
            elif verb == "RCPT":
                address = command.split(":", 1)[1].strip().strip("<>")
                if address in state.refuse:
                    self.reply("550 no such user")
                else:
                    recipients.append(address)
                    self.reply("250 ok")
            elif verb == "DATA":
                self.reply("354 go ahead")
                data = b""
                while (chunk := self.rfile.readline()) != b".\r\n":
                    data += chunk[1:] if chunk.startswith(b"..") else chunk
                parsed = message_from_bytes(data, policy=policy.default)
                state.messages.append(Received(sender, recipients, parsed, login))  # type: ignore[arg-type]
                sender, recipients = "", []
                self.reply("250 queued")
            elif verb == "RSET":
                sender, recipients = "", []
                self.reply("250 ok")
            elif verb == "QUIT":
                if state.quit_reply is not None:
                    self.reply(state.quit_reply)
                return
            else:
                self.reply("502 not implemented")


class SmtpStub:
    """A threaded SMTP server on 127.0.0.1 and a free port, for one test."""

    def __init__(self) -> None:
        self.state = SmtpState()
        self._server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Handler)
        self._server.daemon_threads = True
        self._server.state = self.state  # type: ignore[attr-defined]
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> SmtpStub:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()

    @property
    def messages(self) -> list[Received]:
        return self.state.messages


class RecordingSender:
    """A custom ``VLM_EMAIL_BACKEND`` (``tests.mail_helpers:RecordingSender``)."""

    sent: list[EmailMessage] = []  # noqa: RUF012 - shared on purpose: the app builds its own instance

    def __init__(self, settings: object) -> None:
        self.settings = settings

    def send(self, message: EmailMessage) -> None:
        RecordingSender.sent.append(message)
