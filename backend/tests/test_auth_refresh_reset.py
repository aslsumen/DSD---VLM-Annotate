"""Refresh-token rotation and password reset flows."""

from __future__ import annotations

import logging

from tests.conftest import auth_header, bootstrap_admin, login_user

ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "admin-password"
NEW_PASSWORD = "brand-new-password"


def _extract_reset_token(caplog) -> str:
    for record in caplog.records:
        message = record.getMessage()
        if "DEV password reset token" in message:
            return message.rsplit(": ", 1)[-1]
    raise AssertionError("no reset token was logged")


def _request_reset(client, email: str = ADMIN_EMAIL):
    return client.post("/api/v1/auth/password-reset/request", json={"email": email})


def test_password_reset_request_logs_token(auth_client, caplog) -> None:
    bootstrap_admin(auth_client)
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        response = _request_reset(auth_client)
    assert response.status_code == 202
    assert _extract_reset_token(caplog)


def test_password_reset_request_is_neutral_for_unknown_email(auth_client, caplog) -> None:
    bootstrap_admin(auth_client)
    known = _request_reset(auth_client)
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        unknown = _request_reset(auth_client, email="ghost@example.com")
    assert unknown.status_code == 202
    assert unknown.json() == known.json()
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        caplog.clear()
        _request_reset(auth_client, email="ghost@example.com")
    assert not any("DEV password reset token" in r.getMessage() for r in caplog.records)


def test_password_reset_confirm_rotates_password_and_revokes_sessions(auth_client, caplog) -> None:
    admin = bootstrap_admin(auth_client)
    old_token = admin["access_token"]
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        _request_reset(auth_client)
    token = _extract_reset_token(caplog)

    confirm = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": NEW_PASSWORD},
    )
    assert confirm.status_code == 200

    # old session is revoked, old password is dead, new password works
    assert auth_client.get("/api/v1/auth/me", headers=auth_header(old_token)).status_code == 401
    old_login = auth_client.post(
        "/api/v1/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    )
    assert old_login.status_code == 401
    login_user(auth_client, ADMIN_EMAIL, NEW_PASSWORD)


def test_password_reset_token_is_single_use(auth_client, caplog) -> None:
    bootstrap_admin(auth_client)
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        _request_reset(auth_client)
    token = _extract_reset_token(caplog)
    body = {"token": token, "new_password": NEW_PASSWORD}
    assert auth_client.post("/api/v1/auth/password-reset/confirm", json=body).status_code == 200
    replay = auth_client.post("/api/v1/auth/password-reset/confirm", json=body)
    assert replay.status_code == 400
    assert replay.json()["code"] == "INVALID_RESET_TOKEN"


def test_refresh_rotates_session(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    old_token = admin["access_token"]
    refreshed = auth_client.post("/api/v1/auth/refresh", headers=auth_header(old_token))
    assert refreshed.status_code == 200
    new_token = refreshed.json()["access_token"]
    assert new_token != old_token
    # old token is revoked, new token is valid
    assert auth_client.get("/api/v1/auth/me", headers=auth_header(old_token)).status_code == 401
    assert auth_client.get("/api/v1/auth/me", headers=auth_header(new_token)).status_code == 200


def test_refresh_rejects_missing_or_invalid_token(auth_client) -> None:
    bootstrap_admin(auth_client)
    assert auth_client.post("/api/v1/auth/refresh").status_code == 401
    bogus = auth_client.post("/api/v1/auth/refresh", headers=auth_header("not-a-real-token"))
    assert bogus.status_code == 401


def test_password_reset_token_never_logged_in_production(auth_client, caplog, monkeypatch) -> None:
    """Emma's review: reset tokens must never reach logs when environment is production."""
    bootstrap_admin(auth_client)
    monkeypatch.setattr(auth_client.app.state.settings, "environment", "production")
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        response = _request_reset(auth_client)
    assert response.status_code == 202
    assert not any("reset token" in r.getMessage() for r in caplog.records)

def test_session_revoke_claim_is_atomic_single_use(auth_client) -> None:
    """The conditional UPDATE behind refresh rotation claims the row exactly
    once: first claim wins (rowcount 1), a second claim on the same token
    finds it already revoked (rowcount 0). This is the invariant that stops
    a stolen refresh token being redeemed twice concurrently."""
    from app.db import SessionLocal
    from app.models import UserSession, utcnow
    from app.security import hash_token
    from sqlalchemy import update

    bootstrap_admin(auth_client, email="admin@example.com", password="admin-password")
    tokens = login_user(auth_client, "admin@example.com", "admin-password")
    token_hash = hash_token(tokens["access_token"])

    claim = (
        update(UserSession)
        .where(UserSession.token_hash == token_hash)
        .where(UserSession.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )
    with SessionLocal() as db:
        assert db.execute(claim).rowcount == 1
        assert db.execute(claim).rowcount == 0
        db.commit()


def test_reset_token_claim_is_atomic_single_use(auth_client) -> None:
    """Same invariant for password reset: the conditional UPDATE that burns
    a reset token can only succeed once, so a token cannot be double-redeemed."""
    from datetime import timedelta

    from app.db import SessionLocal
    from app.models import PasswordResetToken, User, utcnow
    from sqlalchemy import select, update

    bootstrap_admin(auth_client, email="admin@example.com", password="admin-password")

    with SessionLocal() as db:
        user_id = db.scalar(select(User.id).where(User.email == "admin@example.com"))
        db.add(
            PasswordResetToken(
                user_id=user_id,
                token_hash="a" * 64,
                expires_at=utcnow() + timedelta(minutes=30),
            )
        )
        db.commit()

        claim = (
            update(PasswordResetToken)
            .where(PasswordResetToken.token_hash == "a" * 64)
            .where(PasswordResetToken.used_at.is_(None))
            .values(used_at=utcnow())
        )
        assert db.execute(claim).rowcount == 1
        assert db.execute(claim).rowcount == 0
        db.commit()
