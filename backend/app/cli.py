"""Operator commands.

    python -m app.cli create-admin [--email E] [--name N] [--password-stdin]
    python -m app.cli send-test-email --to person@example.com
    python -m app.cli email-status

Writes straight to the database configured by the environment (VLM_DATA_DIR /
VLM_DATABASE_URL / VLM_ENV_FILE), so no bootstrap token is needed.  Run the
migrations first (``scripts/vlm.sh admin`` does).
"""

from __future__ import annotations

import argparse
import getpass
import sys

from pydantic import ValidationError

from .api.auth import create_user
from .config import get_settings
from .db import session_scope
from .errors import ApiError
from .models import OutboxEmail, OutboxEmailStatus, UserRole
from .schemas import BootstrapRequest
from .services.mail import outbox_summary, send_test_email


def _password(args: argparse.Namespace) -> str:
    if args.password_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass("Password: ")
    if first != getpass.getpass("Password (again): "):
        raise SystemExit("error: passwords do not match")
    return first


def create_admin(args: argparse.Namespace) -> int:
    try:
        email = args.email or input("Email: ")
        name = args.name or input("Full name: ")
        payload = BootstrapRequest(email=email, full_name=name, password=_password(args))
        with session_scope() as session:
            user = create_user(
                session,
                get_settings(),
                email=payload.email,
                full_name=payload.full_name,
                password=payload.password,
                role=UserRole.administrator,
            )
            print(f"Created administrator {user.email}")
    except ApiError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 1
    except ValidationError as exc:
        print("error: " + "; ".join(e["msg"] for e in exc.errors()), file=sys.stderr)
        return 1
    except EOFError:
        print("error: missing input (use --email/--name/--password-stdin)", file=sys.stderr)
        return 1
    return 0


def test_email(args: argparse.Namespace) -> int:
    """Send one email now, through the configured backend, to check the mail settings."""
    try:
        settings = get_settings()
        route = send_test_email(settings, args.to.strip())
    except ValidationError as exc:
        print("error: " + "; ".join(e["msg"] for e in exc.errors()), file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"error: the test email was not sent: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"Sent a test email to {args.to.strip()} through {route}.")
    return 0


def email_status(_args: argparse.Namespace) -> int:
    """Print queue counts and the latest failures (never the bodies, which hold live links)."""
    from sqlalchemy import select

    with session_scope() as session:
        counts = outbox_summary(session)
        print(", ".join(f"{status}: {count}" for status, count in counts.items()))
        failures = session.execute(
            select(OutboxEmail.id, OutboxEmail.kind, OutboxEmail.attempts, OutboxEmail.last_error)
            .where(OutboxEmail.last_error.is_not(None))
            .order_by(OutboxEmail.updated_at.desc())
            .limit(10)
        ).all()
        for email_id, kind, attempts, error in failures:
            print(f"#{email_id} {kind}, {attempts} attempt(s): {error}")
        if counts[OutboxEmailStatus.failed.value]:
            print("Given-up emails keep no link: create a new invitation or reset link instead.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create-admin", help="create an administrator account")
    p.add_argument("--email")
    p.add_argument("--name")
    p.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    p.set_defaults(func=create_admin)
    p = sub.add_parser("send-test-email", help="send one email now to check the mail settings")
    p.add_argument("--to", required=True, help="address that should receive the test email")
    p.set_defaults(func=test_email)
    p = sub.add_parser("email-status", help="show queued, in-flight and given-up emails")
    p.set_defaults(func=email_status)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main())
