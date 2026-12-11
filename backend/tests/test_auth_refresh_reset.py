"""Refresh-token rotation and password reset flows."""

from __future__ import annotations

import logging

from tests.conftest import auth_header, bootstrap_admin, login_user

from app.models import PasswordResetToken

from app.models import PasswordResetToken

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


def test_reset_token_not_logged_without_explicit_opt_in(auth_client, caplog, monkeypatch) -> None:
    """Without the explicit dev flag, no environment value logs reset tokens."""
    bootstrap_admin(auth_client)
    monkeypatch.setattr(auth_client.app.state.settings, "auth_dev_log_reset_tokens", False)
    monkeypatch.setattr(auth_client.app.state.settings, "environment", "staging")
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        response = _request_reset(auth_client)
    assert response.status_code == 202
    assert not any("reset token" in r.getMessage() for r in caplog.records)


def test_auth_dev_log_reset_tokens_defaults_off() -> None:
    """The opt-in flag is off in the default configuration."""
    from app.config import Settings

    assert Settings().auth_dev_log_reset_tokens is False



def test_reset_rejects_weak_password_and_token_stays_usable(auth_client, caplog, monkeypatch) -> None:
    """A password violating the deployment policy is refused before the token
    is burned, so the same link still works for a compliant retry."""
    monkeypatch.setattr(auth_client.app.state.settings, "password_min_length", 12)
    bootstrap_admin(auth_client)
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        response = _request_reset(auth_client)
    assert response.status_code == 202
    token = _extract_reset_token(caplog)

    weak = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": "short-pw9"},
    )
    assert weak.status_code == 422
    assert "PASSWORD_TOO_SHORT" in str(weak.json())

    retry = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": "long-enough-password"},
    )
    assert retry.status_code == 200
    session = login_user(auth_client, ADMIN_EMAIL, "long-enough-password")
    assert session["access_token"]


def test_successful_reset_burns_all_open_tokens(auth_client, caplog) -> None:
    """With two outstanding reset links, confirming with one invalidates the
    other — a recovery after compromise must kill every issued link."""
    bootstrap_admin(auth_client)
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        _request_reset(auth_client)
    first = _extract_reset_token(caplog)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        _request_reset(auth_client)
    second = _extract_reset_token(caplog)
    assert first != second

    ok = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": first, "new_password": "new-password-1"},
    )
    assert ok.status_code == 200

    replay = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": second, "new_password": "new-password-2"},
    )
    assert replay.status_code == 400


def _force_session_expiry(token: str, *, hours_ago: float) -> None:
    """Rewind a session's expiry directly in the DB (endpoint-level time travel)."""
    from datetime import timedelta

    from app.db import SessionLocal
    from app.models import UserSession, utcnow
    from app.security import hash_token
    from sqlalchemy import update

    with SessionLocal() as db:
        db.execute(
            update(UserSession)
            .where(UserSession.token_hash == hash_token(token))
            .values(expires_at=utcnow() - timedelta(hours=hours_ago))
        )
        db.commit()


def test_refresh_within_grace_period_succeeds(auth_client) -> None:
    """Expired 1h ago, inside the 24h grace window: rotation still succeeds."""
    bootstrap_admin(auth_client, email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
    tokens = login_user(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    _force_session_expiry(tokens["access_token"], hours_ago=1)
    response = auth_client.post("/api/v1/auth/refresh", headers=auth_header(tokens["access_token"]))
    assert response.status_code == 200
    assert response.json()["access_token"] != tokens["access_token"]


def test_refresh_beyond_grace_period_rejected(auth_client) -> None:
    """Expired 25h ago, outside the grace window: a fresh sign-in is required."""
    bootstrap_admin(auth_client, email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
    tokens = login_user(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    _force_session_expiry(tokens["access_token"], hours_ago=25)
    response = auth_client.post("/api/v1/auth/refresh", headers=auth_header(tokens["access_token"]))
    assert response.status_code == 401
    assert "SESSION_EXPIRED" in str(response.json())


def test_refresh_replay_after_rotation_leaves_single_active_session(auth_client) -> None:
    """Losing the rotation race: a rotated-out token is rejected, and the
    database ends with exactly one active session for the user."""
    bootstrap_admin(auth_client, email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
    first = login_user(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    rotated = auth_client.post("/api/v1/auth/refresh", headers=auth_header(first["access_token"]))
    assert rotated.status_code == 200

    replay = auth_client.post("/api/v1/auth/refresh", headers=auth_header(first["access_token"]))
    assert replay.status_code == 401

    from app.db import SessionLocal
    from app.models import UserSession
    from app.security import hash_token
    from sqlalchemy import select

    with SessionLocal() as db:
        rows = db.scalars(select(UserSession)).all()
    by_hash = {row.token_hash: row for row in rows}
    assert by_hash[hash_token(first["access_token"])].revoked_at is not None
    assert by_hash[hash_token(rotated.json()["access_token"])].revoked_at is None


def test_refresh_rejected_for_deactivated_user(auth_client) -> None:
    """A deactivated account cannot refresh, even with an otherwise valid token."""
    from app.db import SessionLocal
    from app.models import User
    from sqlalchemy import update

    bootstrap_admin(auth_client, email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
    tokens = login_user(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    with SessionLocal() as db:
        db.execute(update(User).where(User.email == ADMIN_EMAIL).values(is_active=False))
        db.commit()

    response = auth_client.post("/api/v1/auth/refresh", headers=auth_header(tokens["access_token"]))
    assert response.status_code == 401


def test_reset_request_creates_no_token_for_deactivated_user(auth_client, caplog) -> None:
    """Deactivated account: the response stays neutral and no token is created."""
    from app.db import SessionLocal
    from app.models import PasswordResetToken, User
    from sqlalchemy import func, select, update

    bootstrap_admin(auth_client, email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
    with SessionLocal() as db:
        db.execute(update(User).where(User.email == ADMIN_EMAIL).values(is_active=False))
        db.commit()

    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        response = _request_reset(auth_client)
    assert response.status_code == 202
    assert not any("DEV password reset token" in r.getMessage() for r in caplog.records)

    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(PasswordResetToken)) == 0


def test_expired_reset_token_rejected(auth_client) -> None:
    """A reset token past its 30-minute lifetime is rejected; the old password still works."""
    from datetime import timedelta

    from app.db import SessionLocal
    from app.models import PasswordResetToken, User, utcnow
    from app.security import hash_token
    from sqlalchemy import select

    bootstrap_admin(auth_client, email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
    with SessionLocal() as db:
        user_id = db.scalar(select(User.id).where(User.email == ADMIN_EMAIL))
        db.add(
            PasswordResetToken(
                user_id=user_id,
                token_hash=hash_token("expired-reset-token"),
                expires_at=utcnow() - timedelta(minutes=1),
            )
        )
        db.commit()

    response = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": "expired-reset-token", "new_password": "whatever-123"},
    )
    assert response.status_code == 400
    assert login_user(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)["access_token"]

def test_reset_token_replay_after_use_rejected(auth_client, caplog) -> None:
    bootstrap_admin(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        _request_reset(auth_client, email=ADMIN_EMAIL)
    token = _extract_reset_token(caplog)
    first = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": "new-strong-password"},
    )
    assert first.status_code == 200
    replay = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": "another-strong-password"},
    )
    assert replay.status_code == 400


def _consume_after_select(monkeypatch, model, column):
    """Mark the row consumed right after the endpoint loads it, as a concurrent
    winner would. synchronize_session=False keeps the loaded object unchanged,
    so the pre-check passes and only the conditional UPDATE can catch it."""
    from sqlalchemy import func, update
    from sqlalchemy.orm import Session

    original = Session.scalar

    def scalar(self, statement, *args, **kwargs):
        result = original(self, statement, *args, **kwargs)
        if isinstance(result, model) and getattr(result, column) is None:
            self.execute(
                update(model).where(model.id == result.id).values({column: func.now()}),
                execution_options={"synchronize_session": False},
            )
            monkeypatch.setattr(Session, "scalar", original)
        return result

    monkeypatch.setattr(Session, "scalar", scalar)


def test_refresh_claim_loses_to_concurrent_consumer(auth_client, monkeypatch) -> None:
    from sqlalchemy import func, select

    from app.db import SessionLocal
    from app.models import UserSession

    bootstrap_admin(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    tokens = login_user(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    with SessionLocal() as db:
        before = db.scalar(select(func.count()).select_from(UserSession))
    _consume_after_select(monkeypatch, UserSession, "revoked_at")
    response = auth_client.post("/api/v1/auth/refresh", headers=auth_header(tokens["access_token"]))
    assert response.status_code == 401
    with SessionLocal() as db:
        after = db.scalar(select(func.count()).select_from(UserSession))
    assert after == before


def test_reset_claim_loses_to_concurrent_consumer(auth_client, caplog, monkeypatch) -> None:
    bootstrap_admin(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        _request_reset(auth_client, email=ADMIN_EMAIL)
    token = _extract_reset_token(caplog)
    _consume_after_select(monkeypatch, PasswordResetToken, "used_at")
    response = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": "brand-new-password"},
    )
    assert response.status_code == 400
    ok = auth_client.post("/api/v1/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert ok.status_code == 200


def test_reset_claim_race_with_second_open_link_rejected(auth_client, caplog, monkeypatch) -> None:
    """Emma's item-1 reproduction: two open links, presented token consumed
    between SELECT and UPDATE must NOT succeed via the sibling link."""
    bootstrap_admin(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        _request_reset(auth_client, email=ADMIN_EMAIL)
    first_token = _extract_reset_token(caplog)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        _request_reset(auth_client, email=ADMIN_EMAIL)
    second_token = _extract_reset_token(caplog)
    _consume_after_select(monkeypatch, PasswordResetToken, "used_at")
    response = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": first_token, "new_password": "brand-new-password"},
    )
    assert response.status_code == 400
    # The second link survives the failed confirm and still works.
    retry = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": second_token, "new_password": "brand-new-password"},
    )
    assert retry.status_code == 200


def _consume_after_select(monkeypatch, model, column):
    """Mark the row consumed right after the endpoint loads it, as a concurrent
    winner would. synchronize_session=False keeps the loaded object unchanged,
    so the pre-check passes and only the conditional UPDATE can catch it."""
    from sqlalchemy import func, update
    from sqlalchemy.orm import Session

    original = Session.scalar

    def scalar(self, statement, *args, **kwargs):
        result = original(self, statement, *args, **kwargs)
        if isinstance(result, model) and getattr(result, column) is None:
            self.execute(
                update(model).where(model.id == result.id).values({column: func.now()}),
                execution_options={"synchronize_session": False},
            )
            monkeypatch.setattr(Session, "scalar", original)
        return result

    monkeypatch.setattr(Session, "scalar", scalar)


def test_refresh_claim_loses_to_concurrent_consumer(auth_client, monkeypatch) -> None:
    from sqlalchemy import func, select

    from app.db import SessionLocal
    from app.models import UserSession

    bootstrap_admin(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    tokens = login_user(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    with SessionLocal() as db:
        before = db.scalar(select(func.count()).select_from(UserSession))
    _consume_after_select(monkeypatch, UserSession, "revoked_at")
    response = auth_client.post("/api/v1/auth/refresh", headers=auth_header(tokens["access_token"]))
    assert response.status_code == 401
    with SessionLocal() as db:
        after = db.scalar(select(func.count()).select_from(UserSession))
    assert after == before


def test_reset_claim_loses_to_concurrent_consumer(auth_client, caplog, monkeypatch) -> None:
    bootstrap_admin(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        _request_reset(auth_client, email=ADMIN_EMAIL)
    token = _extract_reset_token(caplog)
    _consume_after_select(monkeypatch, PasswordResetToken, "used_at")
    response = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": "brand-new-password"},
    )
    assert response.status_code == 400
    ok = auth_client.post("/api/v1/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert ok.status_code == 200


def test_reset_claim_race_with_second_open_link_rejected(auth_client, caplog, monkeypatch) -> None:
    """Emma's item-1 reproduction: two open links, presented token consumed
    between SELECT and UPDATE must NOT succeed via the sibling link."""
    bootstrap_admin(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        _request_reset(auth_client, email=ADMIN_EMAIL)
    first_token = _extract_reset_token(caplog)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        _request_reset(auth_client, email=ADMIN_EMAIL)
    second_token = _extract_reset_token(caplog)
    _consume_after_select(monkeypatch, PasswordResetToken, "used_at")
    response = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": first_token, "new_password": "brand-new-password"},
    )
    assert response.status_code == 400
    # The second link survives the failed confirm and still works.
    retry = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": second_token, "new_password": "brand-new-password"},
    )
    assert retry.status_code == 200


def _consume_after_select(monkeypatch, model, column):
    """Mark the row consumed right after the endpoint loads it, as a concurrent
    winner would. synchronize_session=False keeps the loaded object unchanged,
    so the pre-check passes and only the conditional UPDATE can catch it."""
    from sqlalchemy import func, update
    from sqlalchemy.orm import Session

    original = Session.scalar

    def scalar(self, statement, *args, **kwargs):
        result = original(self, statement, *args, **kwargs)
        if isinstance(result, model) and getattr(result, column) is None:
            self.execute(
                update(model).where(model.id == result.id).values({column: func.now()}),
                execution_options={"synchronize_session": False},
            )
            monkeypatch.setattr(Session, "scalar", original)
        return result

    monkeypatch.setattr(Session, "scalar", scalar)


def test_refresh_claim_loses_to_concurrent_consumer(auth_client, monkeypatch) -> None:
    from sqlalchemy import func, select

    from app.db import SessionLocal
    from app.models import UserSession

    bootstrap_admin(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    tokens = login_user(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    with SessionLocal() as db:
        before = db.scalar(select(func.count()).select_from(UserSession))
    _consume_after_select(monkeypatch, UserSession, "revoked_at")
    response = auth_client.post("/api/v1/auth/refresh", headers=auth_header(tokens["access_token"]))
    assert response.status_code == 401
    with SessionLocal() as db:
        after = db.scalar(select(func.count()).select_from(UserSession))
    assert after == before


def test_reset_claim_loses_to_concurrent_consumer(auth_client, caplog, monkeypatch) -> None:
    bootstrap_admin(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        _request_reset(auth_client, email=ADMIN_EMAIL)
    token = _extract_reset_token(caplog)
    _consume_after_select(monkeypatch, PasswordResetToken, "used_at")
    response = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": "brand-new-password"},
    )
    assert response.status_code == 400
    ok = auth_client.post("/api/v1/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert ok.status_code == 200


def test_reset_claim_race_with_second_open_link_rejected(auth_client, caplog, monkeypatch) -> None:
    """Emma's item-1 reproduction: two open links, presented token consumed
    between SELECT and UPDATE must NOT succeed via the sibling link."""
    bootstrap_admin(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        _request_reset(auth_client, email=ADMIN_EMAIL)
    first_token = _extract_reset_token(caplog)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="app.api.auth"):
        _request_reset(auth_client, email=ADMIN_EMAIL)
    second_token = _extract_reset_token(caplog)
    _consume_after_select(monkeypatch, PasswordResetToken, "used_at")
    response = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": first_token, "new_password": "brand-new-password"},
    )
    assert response.status_code == 400
    # The second link survives the failed confirm and still works.
    retry = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": second_token, "new_password": "brand-new-password"},
    )
    assert retry.status_code == 200
