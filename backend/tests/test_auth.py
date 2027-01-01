"""Session authentication, invitations and role enforcement (Sprint 3)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from app import db
from app.api import auth
from app.models import Invitation, User, UserSession
from app.security import hash_password
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from tests.conftest import (
    accept_invitation,
    auth_header,
    bootstrap_admin,
    create_dataset,
    invite_user,
    login_user,
)


def test_bootstrap_login_me_logout(auth_client) -> None:
    session = bootstrap_admin(auth_client)
    token = session["access_token"]
    assert session["token_type"] == "bearer"
    assert session["user"]["role"] == "administrator"

    me = auth_client.get("/api/v1/auth/me", headers=auth_header(token))
    assert me.status_code == 200
    assert me.json()["email"] == "admin@example.com"

    logout = auth_client.post("/api/v1/auth/logout", headers=auth_header(token))
    assert logout.status_code == 204
    assert auth_client.get("/api/v1/auth/me", headers=auth_header(token)).status_code == 401


def test_bootstrap_requires_secret_and_runs_once(auth_client) -> None:
    payload = {
        "email": "other@example.com",
        "full_name": "Other Admin",
        "password": "another-password",
    }
    wrong = auth_client.post(
        "/api/v1/auth/bootstrap",
        json=payload,
        headers={"X-Bootstrap-Token": "wrong"},
    )
    assert wrong.status_code == 403
    assert wrong.json()["code"] == "INVALID_BOOTSTRAP_TOKEN"

    bootstrap_admin(auth_client)
    again = auth_client.post(
        "/api/v1/auth/bootstrap",
        json=payload,
        headers={"X-Bootstrap-Token": "test-bootstrap-token"},
    )
    assert again.status_code == 409
    assert again.json()["code"] == "ALREADY_BOOTSTRAPPED"


def test_unauthenticated_requests_are_rejected(auth_client) -> None:
    response = auth_client.get("/api/v1/datasets")
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHENTICATED"


def test_invitation_flow_and_annotator_scope(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    invitation = invite_user(auth_client, admin["access_token"], "annotator@example.com")
    assert invitation["role"] == "annotator"
    assert invitation["token"]

    annotator = accept_invitation(auth_client, invitation["token"], "Ana Annotator")
    assert annotator["user"]["role"] == "annotator"

    # Annotators cannot create datasets...
    forbidden = auth_client.post(
        "/api/v1/datasets",
        json={"name": "Nope"},
        headers=auth_header(annotator["access_token"]),
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["code"] == "FORBIDDEN"

    # ...but see the datasets they are assigned to.
    dataset = create_dataset(auth_client, admin["access_token"], "Interviews")
    members = auth_client.get(
        f"/api/v1/datasets/{dataset['id']}/members",
        headers=auth_header(admin["access_token"]),
    )
    assert members.status_code == 200
    assert members.json() == []

    added = auth_client.post(
        f"/api/v1/datasets/{dataset['id']}/members",
        json={"email": "annotator@example.com"},
        headers=auth_header(admin["access_token"]),
    )
    assert added.status_code == 201, added.text
    assert added.json()["user_id"] == annotator["user"]["id"]

    listing = auth_client.get(
        "/api/v1/datasets", headers=auth_header(annotator["access_token"])
    )
    assert [item["id"] for item in listing.json()] == [dataset["id"]]


def test_dataset_admin_scope_and_privilege_escalation(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    invitation = invite_user(
        auth_client, admin["access_token"], "dadmin@example.com", role="dataset_admin"
    )
    dataset_admin = accept_invitation(auth_client, invitation["token"], "Dana Dataset")
    assert dataset_admin["user"]["role"] == "dataset_admin"

    dataset = create_dataset(auth_client, dataset_admin["access_token"], "Own dataset")

    # A Dataset Administrator may invite annotators...
    annotator_invite = invite_user(
        auth_client, dataset_admin["access_token"], "worker@example.com"
    )
    # ...but not another administrator.
    escalation = auth_client.post(
        "/api/v1/auth/invitations",
        json={"email": "boss@example.com", "role": "administrator"},
        headers=auth_header(dataset_admin["access_token"]),
    )
    assert escalation.status_code == 403

    # ...nor add an administrator to their dataset.
    second_admin_invite = invite_user(
        auth_client, admin["access_token"], "admin2@example.com", role="administrator"
    )
    second_admin = accept_invitation(auth_client, second_admin_invite["token"], "Second Admin")
    escalation2 = auth_client.post(
        f"/api/v1/datasets/{dataset['id']}/members",
        json={"user_id": second_admin["user"]["id"]},
        headers=auth_header(dataset_admin["access_token"]),
    )
    assert escalation2.status_code == 403

    annotator = accept_invitation(auth_client, annotator_invite["token"], "Worker")
    added = auth_client.post(
        f"/api/v1/datasets/{dataset['id']}/members",
        json={"user_id": annotator["user"]["id"]},
        headers=auth_header(dataset_admin["access_token"]),
    )
    assert added.status_code == 201

    other = create_dataset(auth_client, admin["access_token"], "Other dataset")
    assert (
        auth_client.get(
            f"/api/v1/datasets/{other['id']}",
            headers=auth_header(annotator["access_token"]),
        ).status_code
        == 404
    )
    listing = auth_client.get(
        "/api/v1/datasets", headers=auth_header(annotator["access_token"])
    )
    assert [item["id"] for item in listing.json()] == [dataset["id"]]


def test_dataset_admin_invites_and_adds_a_peer_dataset_admin(auth_client) -> None:
    """USR-4 / CE-2: a Dataset Administrator sets up a dataset with another Dataset
    Administrator, without waiting for the global Administrator."""
    admin = bootstrap_admin(auth_client)
    owner_invite = invite_user(
        auth_client, admin["access_token"], "owner@example.com", role="dataset_admin"
    )
    owner = accept_invitation(auth_client, owner_invite["token"], "Olga Owner")
    dataset = create_dataset(auth_client, owner["access_token"], "Shared dataset")

    peer_invite = invite_user(
        auth_client, owner["access_token"], "peer@example.com", role="dataset_admin"
    )
    assert peer_invite["role"] == "dataset_admin"
    peer = accept_invitation(auth_client, peer_invite["token"], "Pia Peer")
    assert peer["user"]["role"] == "dataset_admin"

    url = f"/api/v1/datasets/{dataset['id']}/members"
    added = auth_client.post(
        url, json={"email": "peer@example.com"}, headers=auth_header(owner["access_token"])
    )
    assert added.status_code == 201
    assert added.json()["role"] == "dataset_admin"
    assert (
        auth_client.get(
            f"/api/v1/datasets/{dataset['id']}", headers=auth_header(peer["access_token"])
        ).status_code
        == 200
    )

    # Neither may remove the other: access is by membership alone, so a peer must
    # not be able to lock the dataset's creator out. An Administrator can.
    for caller, target in ((owner, peer), (peer, owner)):
        refused = auth_client.delete(
            f"{url}/{target['user']['id']}", headers=auth_header(caller["access_token"])
        )
        assert refused.status_code == 403
        assert refused.json()["code"] == "FORBIDDEN"
    assert (
        auth_client.delete(
            f"{url}/{peer['user']['id']}", headers=auth_header(admin["access_token"])
        ).status_code
        == 204
    )


def test_lockout_after_failed_logins(auth_client) -> None:
    bootstrap_admin(auth_client)
    for _ in range(3):
        failed = auth_client.post(
            "/api/v1/auth/login",
            json={"email": "admin@example.com", "password": "wrong-password"},
        )
        assert failed.status_code == 401

    locked = auth_client.post(
        "/api/v1/auth/login",
        json={"email": "admin@example.com", "password": "admin-password"},
    )
    assert locked.status_code == 401
    assert locked.json()["code"] == "INVALID_CREDENTIALS"


def _sign_in(client, email: str, password: str) -> tuple[int, dict]:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    return response.status_code, response.json()


def test_lockout_does_not_reveal_whether_the_email_exists(auth_client, monkeypatch) -> None:
    """NFR-14 / AT-09: the same answer, after the same password check, for every failure."""
    from app.api import auth as auth_api

    bootstrap_admin(auth_client)
    checked: list[str] = []
    real_verify = auth_api.verify_password

    def counting_verify(password: str, password_hash: str) -> bool:
        checked.append(password_hash)
        return real_verify(password, password_hash)

    monkeypatch.setattr(auth_api, "verify_password", counting_verify)

    def checked_sign_in(email: str, password: str) -> tuple[int, dict]:
        before = len(checked)
        response = _sign_in(auth_client, email, password)
        assert len(checked) == before + 1
        return response

    expected = checked_sign_in("nobody@example.com", "wrong-password")
    status, body = expected
    assert (status, body["code"]) == (401, "INVALID_CREDENTIALS")
    for _ in range(6):  # Includes failures before, at and after the threshold.
        assert checked_sign_in("admin@example.com", "wrong-password") == expected
        assert checked_sign_in("nobody@example.com", "wrong-password") == expected
    assert checked_sign_in("admin@example.com", "admin-password") == expected
    assert checked_sign_in("nobody@example.com", "admin-password") == expected


def test_attempts_during_the_block_do_not_extend_it(auth_client) -> None:
    from datetime import timedelta

    from app import db
    from app.models import User, utcnow
    from sqlalchemy import select

    bootstrap_admin(auth_client)
    for _ in range(3):
        _sign_in(auth_client, "admin@example.com", "wrong-password")
    with db.SessionLocal() as session:
        locked_until = session.scalar(select(User.locked_until).where(User.email == "admin@example.com"))
    assert locked_until is not None
    for _ in range(4):
        assert _sign_in(auth_client, "admin@example.com", "wrong-password")[0] == 401
    with db.SessionLocal() as session:
        user = session.scalar(select(User).where(User.email == "admin@example.com"))
        assert (user.locked_until, user.failed_login_count) == (locked_until, 0)
        # Once the block is over, the right password works again.
        user.locked_until = utcnow() - timedelta(seconds=1)
        session.commit()
    assert _sign_in(auth_client, "admin@example.com", "admin-password")[0] == 200


def test_invalid_and_duplicate_invitations(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    invitation = invite_user(auth_client, admin["access_token"], "dup@example.com")
    accept_invitation(auth_client, invitation["token"], "Dup User")

    duplicate = auth_client.post(
        "/api/v1/auth/invitations",
        json={"email": "dup@example.com", "role": "annotator"},
        headers=auth_header(admin["access_token"]),
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "EMAIL_ALREADY_EXISTS"

    reused = auth_client.post(
        "/api/v1/auth/accept-invitation",
        json={
            "token": invitation["token"],
            "full_name": "Dup Again",
            "password": "password-123",
        },
    )
    assert reused.status_code == 400
    assert reused.json()["code"] == "INVITATION_ALREADY_USED"

    invalid = auth_client.post(
        "/api/v1/auth/accept-invitation",
        json={"token": "x" * 40, "full_name": "Nobody", "password": "password-123"},
    )
    assert invalid.status_code == 400
    assert invalid.json()["code"] == "INVITATION_INVALID"


@pytest.mark.parametrize(
    ("same_invitation", "conflict"),
    [(True, (400, "INVITATION_ALREADY_USED")), (False, (409, "EMAIL_ALREADY_EXISTS"))],
)
def test_concurrent_acceptance_creates_one_account(
    auth_client, monkeypatch, same_invitation, conflict
) -> None:
    """Issue #142: the losing request gets a client error, not a 500."""
    admin = bootstrap_admin(auth_client)["access_token"]
    first = invite_user(auth_client, admin, "race@example.com")["token"]
    second = first if same_invitation else invite_user(auth_client, admin, "race@example.com")["token"]
    # Hashing runs after the account check and before the insert: hold both requests there.
    both_checked = Barrier(2, timeout=10)

    def hash_together(password: str) -> str:
        both_checked.wait()
        return hash_password(password)

    monkeypatch.setattr("app.api.auth.hash_password", hash_together)

    def accept(token: str):
        return auth_client.post(
            "/api/v1/auth/accept-invitation",
            json={"token": token, "full_name": "Race User", "password": "password-123"},
        )

    with ThreadPoolExecutor(2) as pool:
        won, lost = sorted(pool.map(accept, (first, second)), key=lambda r: r.status_code)
    assert won.status_code == 201, won.text
    assert (lost.status_code, lost.json()["code"]) == conflict
    with db.SessionLocal() as session:
        user_id = session.scalars(select(User.id).where(User.email == "race@example.com")).one()
        assert user_id == won.json()["user"]["id"]
        sessions = select(UserSession).where(UserSession.user_id == user_id)
        assert len(session.scalars(sessions).all()) == 1
        accepted = session.scalars(
            select(Invitation.accepted_at).where(Invitation.email == "race@example.com")
        ).all()
        assert sum(at is not None for at in accepted) == 1


def test_invitation_used_before_account_check(auth_client, monkeypatch) -> None:
    admin = bootstrap_admin(auth_client)["access_token"]
    token = invite_user(auth_client, admin, "early@example.com")["token"]
    enforce = auth._enforce_password_policy

    def accept_before_check(password, settings):
        enforce(password, settings)
        # A second request commits after the invitation read but before the user lookup.
        monkeypatch.setattr(auth, "_enforce_password_policy", enforce)
        accept_invitation(auth_client, token)

    monkeypatch.setattr(auth, "_enforce_password_policy", accept_before_check)
    response = auth_client.post(
        "/api/v1/auth/accept-invitation",
        json={"token": token, "full_name": "Late User", "password": "password-123"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVITATION_ALREADY_USED"


def test_concurrent_acceptance_preserves_unrelated_integrity_error(auth_client, monkeypatch) -> None:
    admin = bootstrap_admin(auth_client)["access_token"]
    token = invite_user(auth_client, admin, "broken-race@example.com")["token"]

    def accept_then_fail_hash(password: str) -> None:
        # The account now exists, but this insert fails on password_hash being NULL.
        monkeypatch.setattr(auth, "hash_password", hash_password)
        accept_invitation(auth_client, token)
        return None

    monkeypatch.setattr(auth, "hash_password", accept_then_fail_hash)
    with pytest.raises(IntegrityError, match="password_hash"):
        accept_invitation(auth_client, token)


def test_acceptance_does_not_hide_other_database_errors(auth_client, monkeypatch) -> None:
    admin = bootstrap_admin(auth_client)["access_token"]
    token = invite_user(auth_client, admin, "broken@example.com")["token"]
    with monkeypatch.context() as patch:
        patch.setattr("app.api.auth.hash_password", lambda password: None)  # NOT NULL column
        with pytest.raises(IntegrityError):
            accept_invitation(auth_client, token)
    # Nothing was kept, so the invitation still works.
    assert accept_invitation(auth_client, token)["user"]["email"] == "broken@example.com"


def test_login_rejects_unknown_email(auth_client) -> None:
    bootstrap_admin(auth_client)
    response = login_user(auth_client, "admin@example.com", "admin-password")
    assert response["user"]["email"] == "admin@example.com"

    unknown = auth_client.post(
        "/api/v1/auth/login",
        json={"email": "ghost@example.com", "password": "whatever-password"},
    )
    assert unknown.status_code == 401
    assert unknown.json()["code"] == "INVALID_CREDENTIALS"


def test_bootstrap_rejects_non_ascii_token_without_crashing(auth_client) -> None:
    """compare_digest() raises TypeError on non-ASCII str: answer 403, not 500.

    The header is sent as raw bytes, which is how a mistyped non-ASCII secret
    reaches the server over the wire.
    """
    response = auth_client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "someone@example.com",
            "full_name": "Someone",
            "password": "someone-password",
        },
        headers={"X-Bootstrap-Token": b"caf\xc3\xa9"},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "INVALID_BOOTSTRAP_TOKEN"


def test_email_validation_matches_legacy_acceptance() -> None:
    from app.api.auth import _is_email

    valid = ["a@b.co", "a@b..c", "a@.b.c", "a@b.c.", "user+tag@sub.dom.io", "a-b@x.yz"]
    invalid = ["", "a@b", "a b@c.d", "@b.c", "a@", "a@@b.c", "a@ b.c", "a@.b", "a@b."]
    for address in valid:
        assert _is_email(address), address
    for address in invalid:
        assert not _is_email(address), address


def test_email_validation_stays_linear_on_adversarial_input() -> None:
    import time

    from app.api.auth import _is_email

    candidate = "a@" + "a" * 10_000  # the shape that made the old regex quadratic
    start = time.perf_counter()
    assert not _is_email(candidate)
    assert time.perf_counter() - start < 0.1


def test_login_accepts_existing_account_with_legacy_email(auth_client) -> None:
    bootstrap_admin(auth_client, email="legacy@b..c", password="legacy-password")
    session = login_user(auth_client, "legacy@b..c", "legacy-password")
    assert session["access_token"]


def test_invitation_accepts_legacy_email_shape(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    invitation = invite_user(auth_client, admin["access_token"], "invitee@d..e")
    invited = accept_invitation(auth_client, invitation["token"], "Ina Invitee")
    assert invited["user"]["email"] == "invitee@d..e"


def test_failed_sign_ins_only_add_up_within_the_window(auth_client, monkeypatch) -> None:
    """NFR-14: 3 failures (test settings) within 15 minutes lock; failures spread wider do not."""
    from datetime import timedelta

    from app import db
    from app.api import auth as auth_api
    from app.models import User, utcnow
    from sqlalchemy import select

    bootstrap_admin(auth_client)
    start = utcnow()
    clock = {"now": start}
    monkeypatch.setattr(auth_api, "utcnow", lambda: clock["now"])

    def wrong() -> int:
        return _sign_in(auth_client, "admin@example.com", "wrong-password")[0]

    def right() -> int:
        return _sign_in(auth_client, "admin@example.com", "admin-password")[0]

    assert wrong() == wrong() == 401  # two failures at the same instant
    clock["now"] = start + timedelta(minutes=15)  # both failures expire exactly here
    assert wrong() == 401
    clock["now"] += timedelta(minutes=14, seconds=59)
    assert wrong() == 401  # 4 failures in 30 minutes, but only 2 in this window
    with db.SessionLocal() as session:
        user = session.scalar(select(User).where(User.email == "admin@example.com"))
        assert (user.failed_login_count, user.first_failed_login_at) == (2, start + timedelta(minutes=15))
        assert user.locked_until is None
    assert right() == 200
    with db.SessionLocal() as session:
        user = session.scalar(select(User).where(User.email == "admin@example.com"))
        assert (user.failed_login_count, user.first_failed_login_at) == (0, None)
        assert user.additional_failed_login_times is None

    # 3 failures inside one window lock the account for auth_lockout_minutes (5 in the test settings).
    locked_at = clock["now"]
    for _ in range(3):
        clock["now"] += timedelta(minutes=7)
        assert wrong() == 401
    assert right() == 401
    with db.SessionLocal() as session:
        user = session.scalar(select(User).where(User.email == "admin@example.com"))
        assert user.locked_until == locked_at + timedelta(minutes=21 + 5)
        assert (user.failed_login_count, user.first_failed_login_at) == (0, None)
        assert user.additional_failed_login_times is None
    clock["now"] = locked_at + timedelta(minutes=26)
    assert right() == 200


def test_sliding_window_keeps_recent_failures_when_the_oldest_expires(auth_client, auth_settings, monkeypatch) -> None:
    from datetime import timedelta

    from app import db
    from app.api import auth as auth_api
    from app.models import User, utcnow

    admin = bootstrap_admin(auth_client)
    monkeypatch.setattr(auth_settings, "auth_max_failed_logins", 5)
    monkeypatch.setattr(auth_settings, "auth_failed_login_window_minutes", 15)
    monkeypatch.setattr(auth_settings, "auth_lockout_minutes", 15)
    start = utcnow()
    now = start
    monkeypatch.setattr(auth_api, "utcnow", lambda: now)

    def attempt(minute: int, password: str = "wrong-password") -> int:
        nonlocal now
        now = start + timedelta(minutes=minute)
        return _sign_in(auth_client, "admin@example.com", password)[0]

    for minute in (0, 12, 13, 14, 15):
        assert attempt(minute) == 401
    with db.SessionLocal() as session:
        user = session.get(User, admin["user"]["id"])
        assert user.locked_until is None
        assert user.failed_login_count == 4
        assert user.first_failed_login_at == start + timedelta(minutes=12)

    assert attempt(16) == 401  # Five failures in (1, 16], spanning two fixed windows.
    assert attempt(30, "admin-password") == 401
    assert attempt(31, "admin-password") == 200


def test_lockout_starts_after_waiting_for_the_account_lock(auth_client, auth_settings, monkeypatch) -> None:
    from datetime import timedelta

    from app import db
    from app.api import auth as auth_api
    from app.models import User, utcnow

    admin = bootstrap_admin(auth_client)
    monkeypatch.setattr(auth_settings, "auth_max_failed_logins", 1)
    now = utcnow()
    monkeypatch.setattr(auth_api, "utcnow", lambda: now)
    lock_account = auth_api._lock_account

    def delayed_lock(session, user_id):
        nonlocal now
        user = lock_account(session, user_id)
        now += timedelta(seconds=10)
        return user

    monkeypatch.setattr(auth_api, "_lock_account", delayed_lock)
    assert _sign_in(auth_client, "admin@example.com", "wrong-password")[0] == 401
    with db.SessionLocal() as session:
        user = session.get(User, admin["user"]["id"])
        assert user.locked_until == now + timedelta(minutes=auth_settings.auth_lockout_minutes)


@pytest.mark.parametrize("field", ["auth_max_failed_logins", "auth_failed_login_window_minutes", "auth_lockout_minutes"])
@pytest.mark.parametrize("value", [0, -1])
def test_lockout_settings_must_be_positive(settings, field, value) -> None:
    from app.config import Settings
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match=field):
        Settings(database_url=settings.database_url, **{field: value})
