"""Authentication, invitations and user administration (Sprint 3)."""

from __future__ import annotations

import logging
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Request, Response, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from .. import db as db_module
from ..access import DATASET_ADMIN_ASSIGNABLE_ROLES
from ..config import Settings
from ..db import bounded_lock_wait, is_lock_timeout, reserve_sqlite_writer
from ..deps import (
    MEDIA_COOKIE,
    Principal,
    bearer_token,
    ensure_session_not_inactive,
    get_db,
    require_authenticated,
    require_roles,
)
from ..errors import ApiError
from ..models import Invitation, PasswordResetToken, User, UserRole, UserSession, utcnow
from ..schemas import (
    BootstrapRequest,
    InvitationAccept,
    InvitationCreate,
    InvitationCreated,
    LoginRequest,
    LoginResponse,
    PasswordResetConfirm,
    PasswordResetLinkCreate,
    PasswordResetLinkOut,
    PasswordResetRequest,
    UserOut,
    UserUpdate,
)
from ..security import (
    DUMMY_PASSWORD_HASH,
    hash_password,
    hash_token,
    new_session_token,
    verify_password,
)
from ..services.mail import (
    InvalidRecipient,
    app_link,
    discard_link_emails,
    queue_email,
    recipient_address,
)

public_router = APIRouter(prefix="/auth", tags=["auth"])

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])


def _is_email(email: str) -> bool:
    r"""Same acceptance as the former ^[^@\s]+@[^@\s]+\.[^@\s]+$, in linear time.

    Review feedback (Emma): the regex replacement changed acceptance for
    legacy addresses (a@b..c etc.), risking login lockout; this string-based
    check keeps the old rules exactly and cannot backtrack.
    """
    local, at, domain = email.partition("@")
    return (
        bool(at and local)
        and "@" not in domain
        and not any(c.isspace() for c in email)
        and "." in domain[1:-1]
    )


def normalise_email(value: str, *, for_delivery: bool = False) -> str:
    email = value.strip().lower()
    if len(email) > 320 or not _is_email(email):
        raise ApiError(422, "INVALID_EMAIL", "a valid email address is required")
    if for_delivery:
        try:
            recipient_address(email)
        except InvalidRecipient as exc:
            raise ApiError(422, "INVALID_EMAIL", str(exc)) from None
    return email


def _enforce_password_policy(password: str, settings: Settings) -> None:
    """Single password policy shared by bootstrap, invitations and resets."""
    if len(password) < settings.password_min_length:
        raise ApiError(
            422,
            "PASSWORD_TOO_SHORT",
            f"password must be at least {settings.password_min_length} characters",
        )
    if len(password) > 200:
        raise ApiError(422, "PASSWORD_TOO_LONG", "password must be at most 200 characters")


def create_user(
    session: Session,
    settings: Settings,
    *,
    email: str,
    full_name: str,
    password: str,
    role: UserRole,
) -> User:
    """Validate and add a new user (not committed); shared by HTTP bootstrap and the CLI."""
    email = normalise_email(email)
    _enforce_password_policy(password, settings)
    if session.scalar(select(User).where(User.email == email)) is not None:
        raise ApiError(409, "EMAIL_ALREADY_EXISTS", "an account with this email already exists")
    user = User(
        email=email,
        full_name=full_name.strip(),
        password_hash=hash_password(password),
        role=role,
    )
    session.add(user)
    session.flush()
    return user


def _lock_account(session: Session, user_id: int) -> User | None:
    """Read current account state after waiting for any concurrent account change."""
    reserve_sqlite_writer(session)
    return session.get(User, user_id, populate_existing=True, with_for_update=True)


def _invalid_credentials() -> ApiError:
    """The one sign-in failure for unknown emails, wrong passwords and locked accounts."""
    return ApiError(
        401,
        "INVALID_CREDENTIALS",
        "invalid email or password, or sign-in is blocked for a while after too many failed attempts",
    )


# A sign-in waits this long for a concurrent change to the account or, on SQLite, for
# any other writer. The transactions it waits for normally last milliseconds.
SIGN_IN_LOCK_WAIT_SECONDS = 5.0


def _verify_for_sign_in(session: Session, email: str, password: str) -> tuple[User, bool]:
    """Check one password before locking and reload the account under the lock."""
    # PostgreSQL keeps SET LOCAL through commit. SQLite must restore the pooled
    # connection's timeout before commit, once we hold the database write lock.
    with bounded_lock_wait(session, SIGN_IN_LOCK_WAIT_SECONDS):
        user = session.scalar(select(User).where(User.email == email))
        checked_hash = user.password_hash if user is not None else DUMMY_PASSWORD_HASH
        valid = verify_password(password, checked_hash)
        if user is None:
            # Unknown emails must wait for SQLite's single writer too.
            reserve_sqlite_writer(session)
        else:
            user = _lock_account(session, user.id)

    if user is None or user.password_hash != checked_hash:
        session.rollback()
        raise _invalid_credentials()
    return user, valid


def _stored_failures(user: User) -> list[datetime]:
    """The readable failure times of the account, oldest first.

    A damaged entry is dropped and the others still count. The next change to the
    history rewrites the column, which repairs it.
    """
    first = user.first_failed_login_at
    stored = user.additional_failed_login_times
    failures = [first] if isinstance(first, datetime) else []
    entries = stored if isinstance(stored, list) else []
    damaged = (first is not None and not isinstance(first, datetime)) or (
        stored is not None and not isinstance(stored, list)
    )
    for value in entries:
        try:
            stamp = datetime.fromisoformat(value)
            # No offset means UTC, as in every other timestamp column.
            failures.append(stamp.replace(tzinfo=UTC) if stamp.tzinfo is None else stamp.astimezone(UTC))
        except (TypeError, ValueError, OverflowError):
            damaged = True
    if damaged:
        logger.warning("user %s: unreadable failed sign-in times ignored", user.id)
    return sorted(failures)


# An account stores at most this many times the threshold. Each backward clock step leaves
# fewer failures than the threshold in the future, so only repeated steps can fill it.
FAILURE_HISTORY_FACTOR = 10


def _count_failed_login(user: User, settings: Settings, now: datetime) -> None:
    """Count the failures in (now - window, now], including attempts at identical times.

    A failure dated after ``now`` means the clock moved back, or another server's clock is
    ahead. It does not count yet, but is kept: it counts once the clock reaches it. Any of
    them may complete a later window, so none is dropped: a full history locks the account.
    """
    cutoff = now - timedelta(minutes=settings.auth_failed_login_window_minutes)
    history = sorted([*(stamp for stamp in _stored_failures(user) if stamp > cutoff), now])
    recent = sum(stamp <= now for stamp in history)
    full = len(history) > FAILURE_HISTORY_FACTOR * settings.auth_max_failed_logins
    if recent >= settings.auth_max_failed_logins or full:
        if full:
            logger.warning("user %s: locked, too many failed sign-ins dated in the future", user.id)
        _clear_failed_logins(user)
        user.locked_until = now + timedelta(minutes=settings.auth_lockout_minutes)
        return

    user.locked_until = None
    user.failed_login_count = recent
    user.first_failed_login_at = history[0]
    user.additional_failed_login_times = [stamp.isoformat() for stamp in history[1:]] or None


def _clear_failed_logins(user: User) -> None:
    user.failed_login_count = 0
    user.first_failed_login_at = None
    user.additional_failed_login_times = None
    user.locked_until = None


def _issue_session(session: Session, user: User, hours: int) -> tuple[str, datetime]:
    token = new_session_token()
    expires_at = utcnow() + timedelta(hours=hours)
    now = utcnow()
    session.add(
        UserSession(
            token_hash=hash_token(token),
            user_id=user.id,
            expires_at=expires_at,
            last_seen_at=now,
            last_activity_at=now,
        )
    )
    session.commit()
    return token, expires_at


def _login_response(user: User, token: str, expires_at: datetime) -> LoginResponse:
    return LoginResponse(
        access_token=token,
        expires_at=expires_at,
        user=UserOut.model_validate(user),
    )


@public_router.post("/bootstrap", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def bootstrap_admin(
    payload: BootstrapRequest,
    request: Request,
    x_bootstrap_token: str | None = Header(default=None, alias="X-Bootstrap-Token"),
    session: Session = Depends(get_db),
) -> User:
    """Create the first administrator once, guarded by VLM_BOOTSTRAP_TOKEN.

    Disabled unless the environment sets a bootstrap secret.  Refuses as soon as
    any user exists, so it cannot be used to add a second backdoor account.
    """
    settings = request.app.state.settings
    if not settings.bootstrap_token:
        raise ApiError(
            403,
            "BOOTSTRAP_DISABLED",
            "bootstrap is disabled; set VLM_BOOTSTRAP_TOKEN to enable it",
        )
    # See deps.require_token: bytes, because compare_digest() raises TypeError
    # on non-ASCII str and the route would answer 500 instead of 403.
    if not x_bootstrap_token or not secrets.compare_digest(
        x_bootstrap_token.encode("utf-8"), settings.bootstrap_token.encode("utf-8")
    ):
        raise ApiError(403, "INVALID_BOOTSTRAP_TOKEN", "the bootstrap token is not valid")
    if session.scalar(select(func.count()).select_from(User)) > 0:
        raise ApiError(409, "ALREADY_BOOTSTRAPPED", "an administrator already exists")

    user = create_user(
        session,
        settings,
        email=payload.email,
        full_name=payload.full_name,
        password=payload.password,
        role=UserRole.administrator,
    )
    session.commit()
    session.refresh(user)
    return user


@public_router.post("/login", response_model=LoginResponse)
def login(
    payload: LoginRequest,
    request: Request,
    session: Session = Depends(get_db),
) -> LoginResponse:
    settings = request.app.state.settings
    email = normalise_email(payload.email)
    try:
        user, valid = _verify_for_sign_in(session, email, payload.password)
        # Password verification and waiting for the account lock can cross a boundary.
        now = utcnow()
        if user.locked_until is not None and user.locked_until > now:
            # Attempts during the block are not counted, so it cannot be extended.
            raise _invalid_credentials()
        if not valid:
            _count_failed_login(user, settings, now)
            session.commit()
            raise _invalid_credentials()

        if not user.is_active:
            raise ApiError(403, "ACCOUNT_DISABLED", "this account is disabled")

        _clear_failed_logins(user)
        token, expires_at = _issue_session(session, user, settings.auth_session_hours)
    except DBAPIError as exc:
        session.rollback()
        if not is_lock_timeout(exc):
            raise
        logger.warning("sign-in rolled back: no database lock within %ss", SIGN_IN_LOCK_WAIT_SECONDS)
        if session.get_bind().dialect.name == "sqlite":
            raise ApiError(
                503, "SIGN_IN_BUSY", "sign-in is temporarily unavailable; try again in a moment"
            ) from exc
        # A PostgreSQL lock may affect only an existing account or session.
        raise _invalid_credentials() from exc

    # SessionLocal keeps the locked account snapshot after commit. A fresh query
    # here could fail after the session has already been created.
    return _login_response(user, token, expires_at)


REFRESH_GRACE_PERIOD = timedelta(hours=24)


@public_router.post("/refresh", response_model=LoginResponse)
def refresh_session(
    request: Request,
    session: Session = Depends(get_db),
) -> LoginResponse:
    """Rotate a session: revoke the presented token, issue a fresh one.

    Works while the session is valid and for a short grace period after
    expiry. The presented token stops working immediately (rotation); beyond
    the grace period, a fresh sign-in is required.
    """
    token = bearer_token(request)
    if not token:
        raise ApiError(401, "UNAUTHENTICATED", "sign-in is required for this endpoint")

    record = session.scalar(
        select(UserSession).where(UserSession.token_hash == hash_token(token))
    )
    now = utcnow()
    if record is None or record.revoked_at is not None:
        raise ApiError(401, "INVALID_SESSION", "the session token is invalid or revoked")
    if record.expires_at <= now - REFRESH_GRACE_PERIOD:
        raise ApiError(
            401,
            "SESSION_EXPIRED",
            "the session expired too long ago; sign in again",
        )
    settings = request.app.state.settings
    ensure_session_not_inactive(session, record, settings, now=now)

    user = _lock_account(session, record.user_id)
    if user is None or not user.is_active:
        raise ApiError(401, "INVALID_SESSION", "the session token is invalid or revoked")

    # Atomic claim: exactly one concurrent refresh can win this UPDATE.
    # The losing request sees rowcount 0 and is rejected; check-then-set
    # would leave a race where a stolen token could be redeemed twice.
    claimed = session.execute(
        update(UserSession)
        .where(UserSession.token_hash == record.token_hash)
        .where(UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    ).rowcount
    if claimed != 1:
        session.rollback()
        raise ApiError(401, "INVALID_SESSION", "the session token is invalid or revoked")
    new_token, expires_at = _issue_session(session, user, settings.auth_session_hours)
    session.refresh(user)
    return _login_response(user, new_token, expires_at)


def _is_user_email_conflict(exc: IntegrityError) -> bool:
    error = exc.orig
    if isinstance(error, sqlite3.IntegrityError):
        # SQLite reports the columns, not the name of the unique constraint.
        return (
            getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_CONSTRAINT_UNIQUE
            and str(error) == "UNIQUE constraint failed: users.email"
        )
    # PostgreSQL (psycopg 3 or psycopg2).
    state = getattr(error, "sqlstate", None) or getattr(error, "pgcode", None)
    diagnostics = getattr(error, "diag", None)
    return state == "23505" and getattr(diagnostics, "constraint_name", None) == "uq_user_email"


def _invitation_conflict(session: Session, invitation: Invitation) -> ApiError:
    # The winning transaction may have consumed this token or another for the same email.
    session.refresh(invitation, ["accepted_at"])
    if invitation.accepted_at is not None:
        return ApiError(400, "INVITATION_ALREADY_USED", "this invitation was already used")
    return ApiError(409, "EMAIL_ALREADY_EXISTS", "an account with this email already exists")


@public_router.post(
    "/accept-invitation", response_model=LoginResponse, status_code=status.HTTP_201_CREATED
)
def accept_invitation(
    payload: InvitationAccept,
    request: Request,
    session: Session = Depends(get_db),
) -> LoginResponse:
    settings = request.app.state.settings
    invitation = session.scalar(
        select(Invitation).where(Invitation.token_hash == hash_token(payload.token))
    )
    now = utcnow()
    if invitation is None:
        raise ApiError(400, "INVITATION_INVALID", "the invitation token is not valid")
    if invitation.accepted_at is not None:
        raise ApiError(400, "INVITATION_ALREADY_USED", "this invitation was already used")
    if invitation.expires_at <= now:
        raise ApiError(400, "INVITATION_EXPIRED", "this invitation has expired")

    _enforce_password_policy(payload.password, settings)
    existing = session.scalar(select(User.id).where(User.email == invitation.email))
    if existing is not None:
        raise _invitation_conflict(session, invitation)

    user = User(
        email=invitation.email,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        role=invitation.role,
    )
    session.add(user)
    try:
        session.flush()
    except IntegrityError as exc:
        # Another request may have created the account since the check above.
        session.rollback()
        if not _is_user_email_conflict(exc):
            raise
        raise _invitation_conflict(session, invitation) from exc
    invitation.accepted_at = now
    # Creating the account also makes any other invites to this address unusable.
    discard_link_emails(session, "invitation", invitation.email)
    token, expires_at = _issue_session(session, user, settings.auth_session_hours)
    session.refresh(user)
    return _login_response(user, token, expires_at)


@router.get("/me", response_model=UserOut)
def me(principal: Principal = Depends(require_authenticated)) -> User:
    assert principal.user is not None
    return principal.user


# The cookie only ever authenticates the two media GET routes (see
# deps.get_media_principal); Path keeps it off non-API requests.
_MEDIA_COOKIE_PATH = "/api/v1"


@router.post("/media-session", status_code=status.HTTP_204_NO_CONTENT)
def media_session(
    request: Request,
    principal: Principal = Depends(require_authenticated),
    session: Session = Depends(get_db),
) -> Response:
    """Mint the media-only cookie so ``<video src>`` can stream with Range requests.

    The cookie carries the caller's own session token, so it dies with that
    session (logout, revocation, expiry) and needs no extra table.  Idempotent.
    """
    token = bearer_token(request)
    record = session.scalar(
        select(UserSession).where(UserSession.token_hash == hash_token(token or ""))
    )
    assert record is not None  # require_authenticated validated this very token
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.set_cookie(
        MEDIA_COOKIE,
        token or "",
        max_age=max(0, int((record.expires_at - utcnow()).total_seconds())),
        path=_MEDIA_COOKIE_PATH,
        httponly=True,
        samesite="strict",
        # An HTTP LAN demo cannot set Secure (browsers would drop the cookie).
        secure=request.url.scheme == "https",
    )
    return response


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    principal: Principal = Depends(require_authenticated),
    session: Session = Depends(get_db),
) -> Response:
    token = bearer_token(request)
    if token:
        record = session.scalar(
            select(UserSession).where(UserSession.token_hash == hash_token(token))
        )
        if (
            record is not None
            and principal.user is not None
            and record.user_id == principal.user.id
        ):
            record.revoked_at = utcnow()
            session.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(MEDIA_COOKIE, path=_MEDIA_COOKIE_PATH)
    return response


_ROLE_WITH_ARTICLE = {
    UserRole.administrator: "an Administrator",
    UserRole.dataset_admin: "a Dataset Administrator",
    UserRole.annotator: "an Annotator",
}


@router.post(
    "/invitations", response_model=InvitationCreated, status_code=status.HTTP_201_CREATED
)
def create_invitation(
    payload: InvitationCreate,
    request: Request,
    principal: Principal = Depends(
        require_roles(UserRole.administrator, UserRole.dataset_admin)
    ),
    session: Session = Depends(get_db),
) -> InvitationCreated:
    """Dataset Administrators may invite Annotators and Dataset Administrators (USR-4,
    CE-2); only Administrators may invite another Administrator."""
    settings = request.app.state.settings
    if (
        principal.role == UserRole.dataset_admin
        and payload.role not in DATASET_ADMIN_ASSIGNABLE_ROLES
    ):
        raise ApiError(
            403,
            "FORBIDDEN",
            "dataset administrators cannot invite administrators",
        )
    email = normalise_email(payload.email, for_delivery=settings.email_enabled)
    if session.scalar(select(User).where(User.email == email)) is not None:
        raise ApiError(409, "EMAIL_ALREADY_EXISTS", "an account with this email already exists")

    token = new_session_token()
    invitation = Invitation(
        email=email,
        role=payload.role,
        token_hash=hash_token(token),
        created_by_id=principal.user.id if principal.user is not None else None,
        expires_at=utcnow() + timedelta(hours=settings.auth_invitation_hours),
    )
    session.add(invitation)
    if settings.email_enabled:
        # Queued in the invitation's transaction: no committed invitation without its email.
        inviter = principal.user.full_name if principal.user is not None else ""
        queue_email(
            session,
            settings,
            kind="invitation",
            token_hash=invitation.token_hash,
            recipient=email,
            values={
                "link": app_link(settings, "invite", token),
                "role": _ROLE_WITH_ARTICLE[payload.role],
                "inviter": inviter.strip() or "An administrator",
            },
            expires_at=invitation.expires_at,
        )
    session.commit()
    session.refresh(invitation)
    return InvitationCreated(
        id=invitation.id,
        email=invitation.email,
        role=invitation.role,
        expires_at=invitation.expires_at,
        token=token,
        email_delivery="queued" if settings.email_enabled else "not_configured",
    )


@router.get("/users", response_model=list[UserOut])
def list_users(
    principal: Principal = Depends(
        require_roles(UserRole.administrator, UserRole.dataset_admin)
    ),
    session: Session = Depends(get_db),
) -> list[User]:
    """Administrators see every account. Dataset Administrators see the accounts of
    their level and below (Dataset Administrators and Annotators), read-only: only
    Administrators change or deactivate accounts. Annotators are refused (403)."""
    stmt = select(User).order_by(User.id)
    if principal.role == UserRole.dataset_admin:
        stmt = stmt.where(User.role.in_((UserRole.dataset_admin, UserRole.annotator)))
    return list(session.scalars(stmt))


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: int,
    payload: UserUpdate,
    principal: Principal = Depends(require_roles(UserRole.administrator)),
    session: Session = Depends(get_db),
) -> User:
    """Change an account's global role or deactivate/reactivate it (USR-7, Administrators only).

    The role is read from the user row on every request, so a change applies to
    the person's next request. Deactivation revokes every open session and reset
    link at once; ``login`` then answers ``403 ACCOUNT_DISABLED``. Dataset
    memberships and review decisions are kept, so a reactivated account finds its
    datasets again.
    """
    # All account changes lock active administrators in the same order before
    # counting them. SQLite serializes writers instead of taking row locks.
    reserve_sqlite_writer(session)
    active_admins = set(session.scalars(
        select(User.id)
        .where(User.role == UserRole.administrator, User.is_active.is_(True))
        .order_by(User.id)
        .with_for_update()
    ))
    if principal.user is not None and principal.user.id not in active_admins:
        raise ApiError(403, "FORBIDDEN", "only active administrators can manage accounts")
    user = _lock_account(session, user_id)
    if user is None:
        raise ApiError(404, "USER_NOT_FOUND", "the user does not exist")
    if principal.user is not None and principal.user.id == user.id:
        # An administrator who demotes or deactivates themselves could leave nobody
        # able to manage accounts; another administrator has to do it.
        raise ApiError(
            409, "CANNOT_CHANGE_OWN_ACCOUNT", "you cannot change your own role or deactivate yourself"
        )

    role = payload.role if payload.role is not None else user.role
    is_active = payload.is_active if payload.is_active is not None else user.is_active
    if (
        user.role == UserRole.administrator
        and user.is_active
        and (role != UserRole.administrator or not is_active)
        and not active_admins.difference({user.id})
    ):
        raise ApiError(
            409, "LAST_ADMINISTRATOR", "at least one active administrator must remain"
        )

    now = utcnow()
    if user.is_active and not is_active:
        session.execute(
            update(UserSession)
            .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        _revoke_reset_links(session, user, now)
    if not user.is_active and is_active:
        # A fresh start: earlier failed attempts do not lock the reactivated account.
        _clear_failed_logins(user)
    user.role = role
    user.is_active = is_active
    session.commit()
    session.refresh(user)
    logger.info(
        "user %s updated by %s: role=%s active=%s",
        user.id,
        principal.user.id if principal.user is not None else "api-token",
        user.role.value,
        user.is_active,
    )
    return user


PASSWORD_RESET_TOKEN_LIFETIME = timedelta(minutes=30)
PASSWORD_RESET_RESPONSE = {"detail": "if this email is registered, a password reset link has been created"}


def _revoke_reset_links(session: Session, user: User, now: datetime) -> None:
    session.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.user_id == user.id, PasswordResetToken.used_at.is_(None))
        .values(used_at=now)
    )
    discard_link_emails(session, "password_reset", user.email)


def _new_reset_token(
    session: Session, user: User, *, revoke_older: bool
) -> tuple[str, PasswordResetToken]:
    """Add a fresh single-use reset token, optionally invalidating the older open links.

    An Administrator's new link replaces the previous one. A self-service request
    keeps the earlier emails working until one is used: confirming any link burns
    them all.
    """
    now = utcnow()
    if revoke_older:
        _revoke_reset_links(session, user, now)
    token = secrets.token_urlsafe(32)
    record = PasswordResetToken(
        user_id=user.id,
        token_hash=hash_token(token),
        expires_at=now + PASSWORD_RESET_TOKEN_LIFETIME,
        created_at=now,
    )
    session.add(record)
    return token, record


def _mint_password_reset_link(
    session: Session, request: Request, user: User
) -> PasswordResetLinkOut:
    """Create a fresh single-use reset token and invalidate older open links."""
    user = _lock_account(session, user.id)
    if user is None:
        raise ApiError(404, "USER_NOT_FOUND", "the user does not exist")
    if not user.is_active:
        raise ApiError(409, "ACCOUNT_DISABLED", "this account is disabled")
    settings = request.app.state.settings
    token, record = _new_reset_token(session, user, revoke_older=True)
    session.commit()
    session.refresh(record)
    if settings.auth_dev_log_reset_tokens:
        # Explicit opt-in for throwaway local installs; never log a production link.
        logger.warning("DEV password reset token for %s: %s", user.email, token)
    return PasswordResetLinkOut(
        id=record.id,
        user_id=user.id,
        email=user.email,
        expires_at=record.expires_at,
        token=token,
    )


@router.post(
    "/password-reset/links",
    response_model=PasswordResetLinkOut,
    status_code=status.HTTP_201_CREATED,
)
def create_password_reset_link(
    payload: PasswordResetLinkCreate,
    request: Request,
    principal: Principal = Depends(require_roles(UserRole.administrator)),
    session: Session = Depends(get_db),
) -> PasswordResetLinkOut:
    """Administrator-generated single-use reset link (same delivery pattern as invitations)."""
    if payload.user_id is not None:
        user = session.get(User, payload.user_id)
    else:
        assert payload.email is not None
        email = normalise_email(payload.email)
        user = session.scalar(select(User).where(User.email == email))
    if user is None:
        raise ApiError(404, "USER_NOT_FOUND", "the user does not exist")
    return _mint_password_reset_link(session, request, user)


@router.post(
    "/users/{user_id}/password-reset-link",
    response_model=PasswordResetLinkOut,
    status_code=status.HTTP_201_CREATED,
)
def create_password_reset_link_for_user(
    user_id: int,
    request: Request,
    principal: Principal = Depends(require_roles(UserRole.administrator)),
    session: Session = Depends(get_db),
) -> PasswordResetLinkOut:
    """Convenience path form for the Users page (Administrators only)."""
    user = session.get(User, user_id)
    if user is None:
        raise ApiError(404, "USER_NOT_FOUND", "the user does not exist")
    return _mint_password_reset_link(session, request, user)


@public_router.post("/password-reset/request", status_code=status.HTTP_202_ACCEPTED)
def request_password_reset(
    payload: PasswordResetRequest, request: Request, background: BackgroundTasks
) -> dict:
    """Email a reset link to the account, if it exists and is active.

    The answer is the same for every well-formed address and is sent before any
    database work, so neither its content nor its timing reveals whether an
    account exists. Without an email backend there is no way to deliver the
    link: the request is refused and no token is minted. An Administrator then
    generates a link from Users -> Reset password and hands it over.
    """
    settings = request.app.state.settings
    if not (settings.email_enabled or settings.auth_dev_log_reset_tokens):
        raise ApiError(
            501,
            "EMAIL_DELIVERY_UNAVAILABLE",
            "automatic password-reset email is not configured; ask an Administrator "
            "to generate a single-use reset link from Users -> Reset password",
        )
    email = normalise_email(payload.email, for_delivery=settings.email_enabled)
    background.add_task(_issue_requested_reset, settings, email)
    return PASSWORD_RESET_RESPONSE


def _issue_requested_reset(settings: Settings, email: str) -> None:
    """Runs after the response: mint the token and queue its email in one commit."""
    try:
        with db_module.SessionLocal() as session:
            user = session.scalar(select(User).where(User.email == email))
            if user is not None:
                user = _lock_account(session, user.id)
            if user is None or not user.is_active:
                session.rollback()
                return
            token, record = _new_reset_token(session, user, revoke_older=False)
            if settings.email_enabled:
                queue_email(
                    session,
                    settings,
                    kind="password_reset",
                    token_hash=record.token_hash,
                    recipient=user.email,
                    values={
                        "link": app_link(settings, "reset-password", token),
                        "lifetime": f"{int(PASSWORD_RESET_TOKEN_LIFETIME.total_seconds() // 60)} minutes",
                    },
                    expires_at=record.expires_at,
                )
            session.commit()
            if settings.auth_dev_log_reset_tokens:
                # Local-dev delivery: the token goes to the server log. Off by
                # default; enable only on throwaway dev installs.
                logger.warning("DEV password reset token for %s: %s", user.email, token)
    except Exception as exc:
        # Database and template errors can contain the message body or its link.
        logger.error("a password reset request could not be processed (%s)", type(exc).__name__)


@public_router.post("/password-reset/confirm")
def confirm_password_reset(payload: PasswordResetConfirm, request: Request, session: Session = Depends(get_db)) -> dict:
    """Redeem a reset token: set the new password, burn the token, revoke all sessions."""
    record = session.scalar(
        select(PasswordResetToken).where(PasswordResetToken.token_hash == hash_token(payload.token))
    )
    now = utcnow()
    if record is None or record.used_at is not None or record.expires_at <= now:
        raise ApiError(400, "INVALID_RESET_TOKEN", "the reset token is invalid, already used, or expired")
    settings = request.app.state.settings
    _enforce_password_policy(payload.new_password, settings)
    new_hash = hash_password(payload.new_password)
    # Include failures committed during hashing when clearing the sign-in history.
    user = _lock_account(session, record.user_id)
    now = utcnow()
    if user is None or not user.is_active or record.expires_at <= now:
        raise ApiError(400, "INVALID_RESET_TOKEN", "the reset token is invalid, already used, or expired")
    user.password_hash = new_hash
    _clear_failed_logins(user)
    # Two-step atomic claim. First claim the PRESENTED token itself:
    # exactly one concurrent confirm can win this row, so a token consumed
    # between our SELECT and this UPDATE makes the loser see rowcount 0.
    claimed = session.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.id == record.id)
        .where(PasswordResetToken.used_at.is_(None))
        .where(PasswordResetToken.expires_at > now)
        .values(used_at=now)
    ).rowcount
    if claimed != 1:
        session.rollback()
        raise ApiError(400, "INVALID_RESET_TOKEN", "the reset token is invalid, already used, or expired")
    # Then burn the account's other open links in the same transaction, so a
    # recovery after a compromise kills every outstanding reset URL.
    _revoke_reset_links(session, user, now)
    for user_session in session.scalars(
        select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
    ):
        user_session.revoked_at = now
    session.commit()
    return {"detail": "password updated; sign in with your new password"}
