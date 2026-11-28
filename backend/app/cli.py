"""Operator commands.

    python -m app.cli create-admin [--email E] [--name N] [--password-stdin]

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
from .models import UserRole
from .schemas import BootstrapRequest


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create-admin", help="create an administrator account")
    p.add_argument("--email")
    p.add_argument("--name")
    p.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    p.set_defaults(func=create_admin)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main())
