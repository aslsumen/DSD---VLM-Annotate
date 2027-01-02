"""Application configuration.

All values can be provided through environment variables prefixed with ``VLM_``
(for example ``VLM_DATABASE_URL``) or a local ``.env`` file.  Secrets are never
committed: see ``.env.example``.
"""

from __future__ import annotations

import ipaddress
import os
import re
import unicodedata
from email.utils import parseaddr
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from idna.core import valid_contextj
from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

REPO_ROOT = Path(__file__).resolve().parents[2]

_HOST_LABEL = re.compile(r"(?!-)[A-Za-z0-9_-]{1,63}(?<!-)")
_URL_PATH = re.compile(r"(?:[A-Za-z0-9\-._~!$&'()*+,;=:@/]|%[0-9A-Fa-f]{2})*")


def _valid_joiners(text: str) -> bool:
    """Whether each invisible joiner is where browsers allow it (RFC 5892, ContextJ rules)."""
    try:
        return all(
            valid_contextj(text, index)
            for index, char in enumerate(text)
            if char in "\u200c\u200d"
        )
    except ValueError:  # next to a character this Python does not know
        return False


def _valid_encoded_label(label: str) -> bool:
    """Whether a browser accepts this ``xn--`` label (UTS #46, without its bidi rule).

    The standard library only knows IDNA 2003, which refuses valid names such as
    ``xn--strae-oqa`` (straße).
    """
    try:
        encoded = label[4:].lower()
        text = encoded.encode("ascii").decode("punycode")
        canonical = text.encode("punycode").decode("ascii") == encoded
    except (UnicodeError, ValueError, OverflowError):
        return False
    if not canonical or text.isascii() or unicodedata.normalize("NFC", text) != text:
        return False
    if unicodedata.category(text[0]).startswith("M") or not _valid_joiners(text):
        return False
    return all(
        # ß, final sigma and the two joiners are kept as they are by browsers.
        char in "ß\u03c2\u200c\u200d"
        or (
            unicodedata.category(char)[0] not in "CZ"
            and unicodedata.normalize("NFKC", char.casefold()) == char
        )
        for char in text
    )


def _valid_smtp_host(host: str) -> bool:
    """Only bare hosts may appear in the worker log and the admin response."""
    # IPv6 scope IDs accept arbitrary text, including credentials.
    if "%" in host:
        return False
    if ":" in host or re.fullmatch(r"[0-9.]+", host):
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return False
        return True
    try:
        name = host.encode("idna").decode("ascii").removesuffix(".")
    except UnicodeError:
        return False
    return len(name) <= 253 and all(_HOST_LABEL.fullmatch(label) for label in name.split("."))


def normalise_public_url(value: str) -> str:
    """Check that ``VLM_PUBLIC_URL`` makes links a browser can open; drop a trailing slash.

    Accepts a DNS name (internationalised names included), an IPv4 address or a
    bracketed IPv6 address, an optional port 1-65535 and an optional path prefix
    such as ``/vlm``. Refuses a query, a fragment, credentials, spaces and any
    host or port a browser would reject.
    """
    def invalid(reason: str) -> ValueError:
        # A misconfigured URL can itself contain credentials.
        return ValueError(f"VLM_PUBLIC_URL is not a valid address: {reason}")

    # urlsplit silently discards tabs and line breaks. Never put them into a message.
    if re.search(r"[\x00-\x1f\x7f-\x9f]", value):
        raise invalid("control characters are not allowed")
    text = value.strip()
    try:
        parts = urlsplit(text)
    except ValueError:
        raise invalid("malformed URL or bracketed host") from None
    if parts.scheme not in {"http", "https"} or not parts.netloc or "?" in text or "#" in text:
        raise ValueError(
            "VLM_PUBLIC_URL must be an http(s) address without ?query or #fragment, "
            "e.g. https://annotate.example.com"
        )
    netloc = parts.netloc
    if "@" in netloc:
        raise invalid("it must not contain a user name or password")
    if netloc.startswith("["):
        host, bracket, port = netloc[1:].partition("]")
        if not bracket:
            raise invalid("an IPv6 address is written in brackets, e.g. https://[2001:db8::1]")
        if "%" in host:
            raise invalid("browsers do not open IPv6 addresses with a zone ID")
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            raise invalid("invalid IPv6 address") from None
    else:
        host, colon, port = netloc.partition(":")
        port = colon + port
        try:
            name = host.encode("idna").decode("ascii")
        except UnicodeError:
            raise invalid("invalid host name") from None
        name = name.removesuffix(".")
        labels = name.split(".")
        if not name or len(name) > 253 or not all(_HOST_LABEL.fullmatch(label) for label in labels):
            raise invalid("invalid host name")
        # The conversion above drops the joiners of a name that is not encoded yet.
        if not _valid_joiners(host) or not all(
            _valid_encoded_label(x) for x in labels if x.lower().startswith("xn--")
        ):
            raise invalid("invalid internationalised host name")
        if labels[-1].isdigit() or re.fullmatch(r"0[xX][0-9a-fA-F]*", labels[-1]):
            # Browsers interpret numeric endings, including hex, as IPv4.
            # Only allow unambiguous dotted decimal addresses.
            try:
                ipaddress.IPv4Address(name)
            except ValueError:
                raise invalid("invalid IPv4 address") from None
    if port and not (re.fullmatch(r":[0-9]{1,5}", port) and 1 <= int(port[1:]) <= 65535):
        raise invalid("the port must be a number from 1 to 65535")
    if not _URL_PATH.fullmatch(parts.path):
        raise invalid("the path may only contain URL characters, with spaces written %20")
    return text.rstrip("/")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="VLM_",
        env_file=(str(REPO_ROOT / ".env"), ".env"),
        env_file_encoding="utf-8",
        hide_input_in_errors=True,
        extra="ignore",
    )

    app_name: str = "VLM Annotate"
    environment: str = "development"
    # Explicit opt-in: log password reset tokens to the server log.
    # Local development only; never enable on a real deployment.
    auth_dev_log_reset_tokens: bool = False
    api_version: str = "v1"

    # --- persistence -------------------------------------------------
    # VLM_DATA_DIR is the one knob: unless VLM_DATABASE_URL is given, the SQLite DB lives
    # in it.  Relative paths resolve against the repository root, never the cwd.
    database_url: str = ""
    data_dir: Path = REPO_ROOT / "data"
    # Alembic is the schema authority. Only isolated tests/smoke harnesses opt
    # in explicitly to Base.metadata.create_all; a normal server never creates
    # tables implicitly on an empty/partially migrated database.
    auto_create_schema: bool = False

    # --- access control ----------------------------------------------
    # When set, every /api/v1 route except /health requires
    # `Authorization: Bearer <token>`.  Empty means "development, open".
    api_token: str | None = None
    # Fail closed by default: a server starts with session enforcement ON unless
    # an operator explicitly opts into development open mode
    # (VLM_AUTH_REQUIRED=false or the launchers' -OpenLocal / --open-local flag).
    auth_required: bool = True
    # Interactive API docs are disabled on a fail-closed server unless explicitly
    # exposed with VLM_EXPOSE_API_DOCS=true. They remain on in open local mode.
    expose_api_docs: bool = False
    # Lightweight in-process sliding-window limiter for credential and paid
    # provider routes (login, reset request/confirm, prompt refinement).
    rate_limit_enabled: bool = True
    rate_limit_window_seconds: float = 60.0
    rate_limit_max_requests: int = 10
    # One-time bootstrap secret for the first administrator (POST /auth/bootstrap).
    bootstrap_token: str | None = None
    auth_session_hours: int = 12
    # Sliding inactivity timeout (seconds).  Every authenticated request is
    # activity; a session idle longer than this answers 401 with
    # SESSION_INACTIVITY_EXPIRED and is revoked.  0 disables the check.
    session_inactivity_timeout_seconds: float = 7200.0
    auth_invitation_hours: int = 48
    # The maxima bound the failure history stored per account and keep date arithmetic valid.
    auth_max_failed_logins: int = Field(default=5, ge=1, le=100)
    # Each failed sign-in looks back this many minutes (NFR-14).
    auth_failed_login_window_minutes: int = Field(default=15, ge=1, le=7 * 24 * 60)
    auth_lockout_minutes: int = Field(default=15, ge=1, le=7 * 24 * 60)
    password_min_length: int = 8
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:4173",
        ]
    )

    # --- email delivery (invitations, password resets) -----------------
    # The deployment brings its own mail server; the app only connects to it.
    #   disabled  no email (default): links are shown once and shared by hand
    #   smtp      send through VLM_SMTP_* (Microsoft 365, Gmail, Postfix, SES...)
    #   console   write each email to the worker log (local development only)
    #   pkg.module:ClassName  a custom sender class, built with the Settings
    email_backend: str = "disabled"
    # Public address of the web app, used to build the links in emails. Never
    # derived from a request Host header, which a client controls.
    public_url: str | None = None
    # RFC 5322 sender, e.g. "VLM Annotate <noreply@example.com>".
    mail_from: str | None = None
    smtp_host: str | None = None
    # Defaults to 587 (starttls), 465 (ssl) or 25 (none).
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_timeout_seconds: float = Field(default=15.0, gt=0, allow_inf_nan=False)
    # Folder whose files replace the built-in templates of the same name.
    email_template_dir: Path | None = None
    # Delivery attempts before a queued email is given up (backoff 30 s .. 1 h).
    email_max_attempts: int = Field(default=6, ge=1, le=24)

    # --- upload limits ------------------------------------------------
    max_upload_bytes: int = 2 * 1024**3  # 2 GiB
    max_export_bytes: int = 8 * 1024**3  # 8 GiB
    min_video_duration_seconds: float = 1.0
    max_video_duration_seconds: float = 4 * 3600.0
    allowed_video_extensions: list[str] = Field(
        default_factory=lambda: [".mp4", ".mov", ".m4v", ".webm", ".mkv"]
    )
    allowed_video_content_types: list[str] = Field(
        default_factory=lambda: [
            "video/mp4",
            "video/quicktime",
            "video/x-m4v",
            "video/webm",
            "video/x-matroska",
            "video/matroska",
            "application/octet-stream",
        ]
    )

    # --- candidate proposal ------------------------------------------
    candidate_min_duration_seconds: float = 1.5
    candidate_max_duration_seconds: float = 40.0
    max_candidates_per_job: int = 12
    clip_padding_seconds: float = 1.0
    clip_max_duration_seconds: float = 90.0
    vlm_adapter: str = "mock"
    mock_seed_salt: str = "vlm-annotate-mock-v1"
    # YAML settings file for the VideoJev engine (video_grounding); None = engine defaults.
    videojev_config: str | None = None

    # --- prompt refinement (Gemini API) -------------------------------
    # GEMINI_API_KEY is the customer-facing name; VLM_GEMINI_API_KEY also works
    # for deployments that keep every setting behind the VLM_ prefix.
    gemini_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("GEMINI_API_KEY", "VLM_GEMINI_API_KEY"),
    )
    # Selected by the 2026-12-18 live audit (eval_results/gemini_model_audit.json):
    # 3.5-flash-lite won detection quality while staying reliable; 3.1-flash-lite is
    # the audited fallback. Override with VLM_GEMINI_MODEL after rerunning the audit.
    gemini_model: str = "gemini-3.5-flash-lite"
    # Comma-separated fallback models used only when the primary is temporarily
    # unavailable (high demand / quota / 404).  The default action must not fail
    # just because Google's newest lite model is having a demand spike.
    gemini_fallback_models: str = "gemini-3.1-flash-lite"
    gemini_refine_timeout_seconds: float = 120.0
    # Frame-sampling strategy for the Gemini grounding adapter (free-tier friendly).
    gemini_timeout_seconds: float = 120.0
    gemini_frame_fps: float = 1.0
    gemini_max_frame_side: int = 512
    gemini_frames_per_request: int = 600
    gemini_max_frames: int = 3600
    gemini_max_request_bytes: int = 12 * 1024 * 1024

    # --- worker -------------------------------------------------------
    worker_poll_interval_seconds: float = 1.0
    worker_max_attempts: int = 3
    worker_retry_backoff_seconds: float = 5.0
    # A running job is touched every beat and counts as stale after 3 missed beats.  This only
    # changes how fast a crashed job is retried, never results.
    worker_heartbeat_seconds: float = 30.0
    ffmpeg_binary: str | None = None

    # --- storage cleanup ----------------------------------------------
    # An unreferenced file younger than this is assumed to belong to a writer
    # that is still running (a clip extraction, a fresh engine dir) and is left
    # alone.  Five minutes is far longer than any clip extraction and far
    # shorter than a human would notice a leak.
    storage_gc_grace_seconds: float = 300.0
    storage_gc_batch_size: int = 200

    @field_validator("data_dir", mode="before")
    @classmethod
    def _expand_data_dir(cls, value: str | Path) -> Path:
        return Path(value).expanduser()

    @model_validator(mode="after")
    def _resolve_paths(self) -> Settings:
        if not self.data_dir.is_absolute():
            self.data_dir = REPO_ROOT / self.data_dir
        if not self.database_url:
            self.database_url = f"sqlite:///{(self.data_dir / 'vlm_annotate.db').as_posix()}"
            return self
        url = make_url(self.database_url)
        if url.get_backend_name() == "sqlite" and url.database and url.database != ":memory:":
            path = Path(url.database).expanduser()
            if not path.is_absolute():
                path = REPO_ROOT / path
            if path.as_posix() != url.database:
                # SQLAlchemy renders a Windows drive colon as %3A, which SQLite
                # cannot open.  Keep the documented ``sqlite:///C:/...`` form.
                rendered = url.set(database=path.as_posix()).render_as_string(
                    hide_password=False
                )
                self.database_url = rendered.replace("%3A", ":")
        return self

    @model_validator(mode="after")
    def _check_email(self) -> Settings:
        """Refuse to start with a half-configured mail setup instead of failing per email."""
        self.email_backend = self.email_backend.strip()
        backend = self.email_backend.lower()
        if backend in {"", "disabled", "none", "off"}:
            self.email_backend = "disabled"
            return self
        if backend in {"smtp", "console"}:
            self.email_backend = backend
        elif ":" not in self.email_backend:
            raise ValueError(
                "VLM_EMAIL_BACKEND must be disabled, smtp, console or package.module:ClassName"
            )
        problems = []
        if not self.public_url:
            problems.append("VLM_PUBLIC_URL (the address people open, e.g. https://annotate.example.com)")
        else:
            self.public_url = normalise_public_url(self.public_url)
        if self.email_backend == "console":
            self.mail_from = self.mail_from or f"{self.app_name} <noreply@localhost>"
        if not self.mail_from or "@" not in parseaddr(self.mail_from)[1]:
            problems.append('VLM_MAIL_FROM (e.g. "VLM Annotate <noreply@example.com>")')
        if self.email_backend == "smtp":
            self.smtp_host = (self.smtp_host or "").strip()
            if not _valid_smtp_host(self.smtp_host):
                problems.append("VLM_SMTP_HOST (hostname or IP address only, without credentials or port)")
            has_password = self.smtp_password is not None and bool(self.smtp_password.get_secret_value())
            if self.smtp_username and not has_password:
                problems.append("VLM_SMTP_PASSWORD (VLM_SMTP_USERNAME is set)")
            if (self.smtp_username or has_password) and not (self.smtp_username or "").strip():
                problems.append("VLM_SMTP_USERNAME")
        if problems:
            raise ValueError(
                f"VLM_EMAIL_BACKEND={self.email_backend} also needs: " + "; ".join(problems)
            )
        if self.email_template_dir is not None:
            self.email_template_dir = Path(self.email_template_dir).expanduser()
            if not self.email_template_dir.is_absolute():
                self.email_template_dir = REPO_ROOT / self.email_template_dir
        return self

    @property
    def email_enabled(self) -> bool:
        return self.email_backend != "disabled"

    @property
    def resolved_smtp_port(self) -> int:
        if self.smtp_port:
            return self.smtp_port
        return {"starttls": 587, "ssl": 465, "none": 25}[self.smtp_security]

    @field_validator("allowed_video_extensions")
    @classmethod
    def _normalise_extensions(cls, value: list[str]) -> list[str]:
        return [ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in value]

    @property
    def storage_root(self) -> Path:
        return self.data_dir / "storage"

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.storage_root.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    # VLM_ENV_FILE replaces the default env files entirely, so a chosen file never
    # mixes with the repository .env.  A missing file is an error, not a silent default.
    env_file = os.environ.get("VLM_ENV_FILE")
    if env_file:
        path = Path(env_file).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f"VLM_ENV_FILE does not exist: {path}")
        settings = Settings(_env_file=path)
    else:
        settings = Settings()
    settings.ensure_directories()
    return settings


def reset_settings_cache() -> None:
    """Used by tests that override environment variables."""
    get_settings.cache_clear()
