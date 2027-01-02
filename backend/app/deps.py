"""Shared FastAPI dependencies and lookups."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings, get_settings
from .db import get_db
from .errors import ApiError
from .models import ProcessingJob, Project, User, UserRole, UserSession, Video, utcnow
from .security import hash_token
from .services.media import FFmpegClipExtractor, FFmpegMediaProbe
from .services.storage import LocalStorage

MEDIA_COOKIE = "vlm_media"


def settings_dep() -> Settings:
    return get_settings()


def storage_dep(request: Request) -> LocalStorage:
    return request.app.state.storage  # type: ignore[no-any-return]


def probe_dep(request: Request) -> FFmpegMediaProbe:
    return request.app.state.probe  # type: ignore[no-any-return]


def extractor_dep(request: Request) -> FFmpegClipExtractor:
    return request.app.state.extractor  # type: ignore[no-any-return]


def require_token(request: Request, settings: Settings = Depends(settings_dep)) -> None:
    """Bearer-token guard.  Disabled when VLM_API_TOKEN is unset (local dev)."""
    expected = settings.api_token
    if not expected:
        return
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    # Compare bytes: compare_digest() raises TypeError on non-ASCII str, which
    # would turn a mistyped token into a 500 instead of a 401.
    if (
        scheme.lower() != "bearer"
        or not token
        or not secrets.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))
    ):
        raise ApiError(
            401,
            "UNAUTHENTICATED",
            "a valid bearer token is required",
            {"hint": "send Authorization: Bearer <VLM_API_TOKEN>"},
        )


def get_project_or_404(session: Session, project_id: int) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise ApiError(404, "PROJECT_NOT_FOUND", f"project {project_id} does not exist")
    return project


@dataclass(frozen=True)
class Principal:
    """The caller identity for one request.

    ``user is None`` only in development when authentication is disabled: the
    caller is then treated as a synthetic administrator so the demo keeps
    working without accounts.
    """

    user: User | None
    role: UserRole
    is_authenticated: bool


def bearer_token(request: Request) -> str | None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return token


def inactivity_message(seconds: float) -> str:
    """Readable notice for the default 2-hour timeout and for test overrides."""
    if seconds > 0 and seconds >= 3600 and seconds % 3600 == 0:
        amount = f"{int(seconds // 3600)} hour{'s' if seconds != 3600 else ''}"
    elif seconds > 0 and seconds >= 60 and seconds % 60 == 0:
        amount = f"{int(seconds // 60)} minute{'s' if seconds != 60 else ''}"
    else:
        amount = f"{seconds:g} second{'s' if seconds != 1 else ''}"
    return f"You were signed out after {amount} of inactivity. Sign in again to continue."


def ensure_session_not_inactive(
    session: Session, record: UserSession, settings: Settings, *, now: datetime | None = None
) -> None:
    """Revoke a session idle past the configured sliding timeout and raise 401."""
    timeout = float(getattr(settings, "session_inactivity_timeout_seconds", 7200.0) or 0.0)
    if timeout <= 0:
        return
    current = now or utcnow()
    last_activity = record.last_activity_at or record.last_seen_at or record.created_at
    if (current - last_activity).total_seconds() > timeout:
        record.revoked_at = current
        session.commit()
        raise ApiError(
            401,
            "SESSION_INACTIVITY_EXPIRED",
            inactivity_message(timeout),
            {"inactivity_timeout_seconds": timeout},
        )


def principal_for_token(
    session: Session, token: str, settings: Settings | None = None, *, touch_activity: bool = True
) -> Principal:
    """Resolve a raw session token to its principal or raise ``401 INVALID_SESSION``.

    Shared by the Bearer header and the media cookie so both are validated
    identically: known hash, not revoked, not expired, user still active, and
    not idle beyond the sliding inactivity timeout.
    """
    record = session.scalar(select(UserSession).where(UserSession.token_hash == hash_token(token)))
    now = utcnow()
    if record is not None and record.revoked_at is None and record.expires_at > now:
        if settings is None:
            settings = get_settings()
        user = session.get(User, record.user_id)
        if user is not None and user.is_active:
            ensure_session_not_inactive(session, record, settings, now=now)
            timeout = float(
                getattr(settings, "session_inactivity_timeout_seconds", 7200.0) or 0.0
            )
            # Throttle writes so a busy request burst does not contend on SQLite;
            # short test timeouts scale the interval down so sliding still works.
            touch = min(60.0, max(0.05, timeout / 10.0)) if timeout > 0 else 60.0
            last_activity = record.last_activity_at or record.last_seen_at or record.created_at
            if touch_activity and (now - last_activity).total_seconds() >= touch:
                record.last_activity_at = now
                # Keep the legacy column monotonic for older diagnostic readers.
                if record.last_seen_at < now - timedelta(seconds=60):
                    record.last_seen_at = now
                session.commit()
            return Principal(user=user, role=user.role, is_authenticated=True)
    raise ApiError(
        401,
        "INVALID_SESSION",
        "the session token is invalid, revoked or expired",
        {"hint": "sign in again to obtain a new token"},
    )


def get_current_principal(
    request: Request,
    session: Session = Depends(get_db),
) -> Principal:
    settings: Settings = request.app.state.settings
    token = bearer_token(request)

    if token:
        # The optional static deployment token authenticates as the synthetic
        # administrator (there is no user row). It is intentionally not a
        # session: /auth/me and media-cookie minting still require real sign-in.
        if settings.api_token and secrets.compare_digest(
            token.encode("utf-8"), settings.api_token.encode("utf-8")
        ):
            return Principal(user=None, role=UserRole.administrator, is_authenticated=False)
        passive_check = False
        if request.method == "GET" and request.headers.get("X-Session-Check") == "passive":
            # Imported at request time because the auth router depends on this module.
            from .api.auth import me

            passive_check = request.scope.get("endpoint") is me
        return principal_for_token(session, token, settings, touch_activity=not passive_check)

    if settings.auth_required:
        raise ApiError(
            401,
            "UNAUTHENTICATED",
            "sign-in is required for this endpoint",
            {"hint": "POST /api/v1/auth/login and send Authorization: Bearer <token>"},
        )
    return Principal(user=None, role=UserRole.administrator, is_authenticated=False)


def require_roles(*allowed: UserRole):
    """Dependency factory: administrator always passes, others must be listed."""

    allowed_set = frozenset(allowed)

    def _dependency(principal: Principal = Depends(get_current_principal)) -> Principal:
        if principal.role == UserRole.administrator or principal.role in allowed_set:
            return principal
        raise ApiError(
            403,
            "FORBIDDEN",
            "your role is not allowed to perform this action",
            {"required_roles": sorted(role.value for role in allowed_set)},
        )

    return _dependency


def require_authenticated(
    principal: Principal = Depends(get_current_principal),
) -> Principal:
    if not principal.is_authenticated or principal.user is None:
        raise ApiError(401, "UNAUTHENTICATED", "sign-in is required for this endpoint")
    return principal


def get_video_or_404(session: Session, video_id: int) -> Video:
    video = session.get(Video, video_id)
    if video is None:
        raise ApiError(404, "VIDEO_NOT_FOUND", f"video {video_id} does not exist")
    return video


def get_job_or_404(session: Session, job_id: int) -> ProcessingJob:
    job = session.get(ProcessingJob, job_id)
    if job is None:
        raise ApiError(404, "JOB_NOT_FOUND", f"job {job_id} does not exist")
    return job


def get_optional_principal(
    request: Request,
    session: Session = Depends(get_db),
) -> Principal:
    """Like :func:`get_current_principal` but never answers ``401`` itself.

    The shared legacy routes (``/videos/{id}``, ``/jobs/*``, ``/candidates/*``)
    serve both project-owned rows, which were never authenticated, and
    dataset-owned rows, which must be.  Refusing anonymous callers here would
    break the project routes whenever ``VLM_AUTH_REQUIRED`` is on, so this
    variant returns an anonymous principal instead and lets the per-row guard
    decide: project rows stay open, dataset rows refuse it (``401`` for an
    anonymous caller, ``404`` for a signed-in stranger).

    A *presented* token is still validated — an invalid or expired one raises
    ``401`` rather than silently degrading to anonymous.
    """
    settings: Settings = request.app.state.settings
    token = bearer_token(request)

    if token:
        return get_current_principal(request, session)

    if settings.auth_required:
        return Principal(user=None, role=UserRole.annotator, is_authenticated=False)
    return Principal(user=None, role=UserRole.administrator, is_authenticated=False)


def get_media_principal(
    request: Request,
    session: Session = Depends(get_db),
) -> Principal:
    """:func:`get_optional_principal` that also accepts the ``vlm_media`` cookie.

    ``<video src>`` cannot send ``Authorization``, so ``POST /auth/media-session``
    stores the session token in an HttpOnly cookie.  Only the two media GET routes
    (``/videos/{id}/stream`` and ``/candidates/{id}/clip``) depend on this; every
    other route ignores the cookie, so it cannot be used to drive the API
    (CSRF-safe: no state-changing route reads it).  A Bearer header wins; a
    presented cookie is validated exactly like a Bearer token.
    """
    if bearer_token(request) is None:
        cookie = request.cookies.get(MEDIA_COOKIE)
        if cookie:
            return principal_for_token(session, cookie, request.app.state.settings)
    return get_optional_principal(request, session)


__all__ = [
    "MEDIA_COOKIE",
    "Principal",
    "bearer_token",
    "ensure_session_not_inactive",
    "extractor_dep",
    "get_current_principal",
    "get_db",
    "get_job_or_404",
    "get_media_principal",
    "get_optional_principal",
    "get_project_or_404",
    "get_video_or_404",
    "inactivity_message",
    "principal_for_token",
    "probe_dep",
    "require_authenticated",
    "require_roles",
    "require_token",
    "settings_dep",
    "storage_dep",
]
