"""Administrator-generated single-use password reset links (invitation-link pattern)."""

from __future__ import annotations

from datetime import timedelta

from app import db
from app.models import PasswordResetToken, utcnow
from sqlalchemy import select
from tests.conftest import (
    accept_invitation,
    auth_header,
    bootstrap_admin,
    invite_user,
    login_user,
)


def _annotator(client):
    admin = bootstrap_admin(client)
    invitation = invite_user(client, admin["access_token"], "ana@example.com", "annotator")
    ana = accept_invitation(client, invitation["token"], "Ana Annotator", "old-password-1")
    return admin, ana


def _link(client, admin_token: str, user_id: int):
    return client.post(
        "/api/v1/auth/password-reset/links",
        json={"user_id": user_id},
        headers=auth_header(admin_token),
    )


def test_admin_link_is_hashed_single_use_and_revokes_existing_sessions(auth_client) -> None:
    admin, ana = _annotator(auth_client)
    token = ana["access_token"]
    assert auth_client.get("/api/v1/auth/me", headers=auth_header(token)).status_code == 200

    first = _link(auth_client, admin["access_token"], ana["user"]["id"])
    assert first.status_code == 201, first.text
    first_link = first.json()
    assert first_link["email"] == "ana@example.com"
    assert first_link["user_id"] == ana["user"]["id"]
    assert len(first_link["token"]) >= 32
    with db.SessionLocal() as session:
        stored = session.scalar(
            select(PasswordResetToken).where(PasswordResetToken.id == first_link["id"])
        )
        assert stored is not None
        assert stored.token_hash != first_link["token"]
        assert len(stored.token_hash) == 64

    # Generating a new link burns the first open link for that account.
    second = _link(auth_client, admin["access_token"], ana["user"]["id"])
    assert second.status_code == 201
    second_link = second.json()
    burned = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": first_link["token"], "new_password": "new-password-2"},
    )
    assert burned.status_code == 400
    assert burned.json()["code"] == "INVALID_RESET_TOKEN"

    # The shared >= 8-character policy runs before the token is consumed.
    short = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": second_link["token"], "new_password": "short7!"},
    )
    assert short.status_code == 422
    assert short.json()["code"] == "PASSWORD_TOO_SHORT"

    changed = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": second_link["token"], "new_password": "new-password-2"},
    )
    assert changed.status_code == 200, changed.text

    # Every existing session (including media cookies' tokens) is now invalid.
    old_session = auth_client.get("/api/v1/auth/me", headers=auth_header(token))
    assert old_session.status_code == 401
    assert old_session.json()["code"] == "INVALID_SESSION"
    old_login = auth_client.post(
        "/api/v1/auth/login",
        json={"email": "ana@example.com", "password": "old-password-1"},
    )
    assert old_login.status_code == 401
    assert login_user(auth_client, "ana@example.com", "new-password-2")["user"]["email"] == "ana@example.com"

    replay = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": second_link["token"], "new_password": "another-password-3"},
    )
    assert replay.status_code == 400
    assert replay.json()["code"] == "INVALID_RESET_TOKEN"


def test_reset_link_by_email_and_expiry(auth_client) -> None:
    admin, _ana = _annotator(auth_client)
    by_email = auth_client.post(
        "/api/v1/auth/password-reset/links",
        json={"email": "ANA@example.com"},
        headers=auth_header(admin["access_token"]),
    )
    assert by_email.status_code == 201, by_email.text
    link = by_email.json()
    with db.SessionLocal() as session:
        record = session.scalar(
            select(PasswordResetToken).where(PasswordResetToken.id == link["id"])
        )
        assert record is not None
        record.expires_at = utcnow() - timedelta(seconds=1)
        session.commit()
    expired = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": link["token"], "new_password": "new-password-2"},
    )
    assert expired.status_code == 400
    assert expired.json()["code"] == "INVALID_RESET_TOKEN"


def test_reset_links_are_administrator_only_and_validate_target(auth_client) -> None:
    admin, ana = _annotator(auth_client)
    not_needed = auth_client.post(
        "/api/v1/auth/password-reset/links",
        json={"user_id": ana["user"]["id"]},
        headers=auth_header(ana["access_token"]),
    )
    assert not_needed.status_code == 403
    anonymous = auth_client.post(
        "/api/v1/auth/password-reset/links", json={"user_id": ana["user"]["id"]}
    )
    assert anonymous.status_code == 401
    missing = _link(auth_client, admin["access_token"], 99999)
    assert missing.status_code == 404
    both = auth_client.post(
        "/api/v1/auth/password-reset/links",
        json={"user_id": ana["user"]["id"], "email": "ana@example.com"},
        headers=auth_header(admin["access_token"]),
    )
    assert both.status_code == 422
    neither = auth_client.post(
        "/api/v1/auth/password-reset/links",
        json={},
        headers=auth_header(admin["access_token"]),
    )
    assert neither.status_code == 422
    # The path-form endpoint follows the same administrator-only contract.
    via_path = auth_client.post(
        f"/api/v1/auth/users/{ana['user']['id']}/password-reset-link",
        headers=auth_header(admin["access_token"]),
    )
    assert via_path.status_code == 201
    assert auth_client.post(
        f"/api/v1/auth/users/{ana['user']['id']}/password-reset-link",
        headers=auth_header(ana["access_token"]),
    ).status_code == 403
