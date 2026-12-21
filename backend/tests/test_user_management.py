"""Administrator role changes and account deactivation (USR-7)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from app.api import auth
from tests.conftest import (
    accept_invitation,
    auth_header,
    bootstrap_admin,
    create_dataset,
    invite_user,
)

PASSWORD = "invited-password"


def _invite(client, admin_token: str, email: str, role: str = "annotator") -> dict:
    invitation = invite_user(client, admin_token, email, role=role)
    return accept_invitation(client, invitation["token"], email.split("@")[0].title(), PASSWORD)


def _patch(client, token: str, user_id: int, **body):
    return client.patch(
        f"/api/v1/auth/users/{user_id}", json=body, headers=auth_header(token)
    )


def _login(client, email: str, password: str = PASSWORD):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def test_deactivated_account_cannot_sign_in_and_loses_its_sessions(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    ana = _invite(auth_client, admin["access_token"], "ana@example.com")
    ana_id = ana["user"]["id"]
    assert auth_client.get("/api/v1/auth/me", headers=auth_header(ana["access_token"])).status_code == 200

    response = _patch(auth_client, admin["access_token"], ana_id, is_active=False)
    assert response.status_code == 200
    assert response.json()["is_active"] is False

    # The open session is refused at once, and a new sign-in is refused too.
    stale = auth_client.get("/api/v1/auth/me", headers=auth_header(ana["access_token"]))
    assert stale.status_code == 401
    refused = _login(auth_client, "ana@example.com")
    assert refused.status_code == 403
    assert refused.json()["code"] == "ACCOUNT_DISABLED"
    # No reset link can bring the account back either.
    link = auth_client.post(
        f"/api/v1/auth/users/{ana_id}/password-reset-link",
        headers=auth_header(admin["access_token"]),
    )
    assert link.status_code == 409

    listed = auth_client.get("/api/v1/auth/users", headers=auth_header(admin["access_token"]))
    assert next(u for u in listed.json() if u["id"] == ana_id)["is_active"] is False


def test_deactivation_revokes_open_reset_links(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    ana = _invite(auth_client, admin["access_token"], "ana@example.com")
    link = auth_client.post(
        f"/api/v1/auth/users/{ana['user']['id']}/password-reset-link",
        headers=auth_header(admin["access_token"]),
    ).json()
    _patch(auth_client, admin["access_token"], ana["user"]["id"], is_active=False)
    _patch(auth_client, admin["access_token"], ana["user"]["id"], is_active=True)

    reset = auth_client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": link["token"], "new_password": "brand-new-password"},
    )
    assert reset.status_code == 400


def test_reactivated_account_signs_in_and_keeps_its_datasets(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    dataset = create_dataset(auth_client, admin["access_token"], "Kitchen")
    ana = _invite(auth_client, admin["access_token"], "ana@example.com")
    added = auth_client.post(
        f"/api/v1/datasets/{dataset['id']}/members",
        json={"user_id": ana["user"]["id"]},
        headers=auth_header(admin["access_token"]),
    )
    assert added.status_code == 201

    _patch(auth_client, admin["access_token"], ana["user"]["id"], is_active=False)
    response = _patch(auth_client, admin["access_token"], ana["user"]["id"], is_active=True)
    assert response.json()["is_active"] is True

    session = _login(auth_client, "ana@example.com")
    assert session.status_code == 200
    listing = auth_client.get(
        "/api/v1/datasets", headers=auth_header(session.json()["access_token"])
    )
    assert [item["id"] for item in listing.json()] == [dataset["id"]]


def test_role_change_applies_to_the_next_request(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    ana = _invite(auth_client, admin["access_token"], "ana@example.com")
    token = ana["access_token"]
    refused = auth_client.post(
        "/api/v1/datasets", json={"name": "Mine", "description": ""}, headers=auth_header(token)
    )
    assert refused.status_code == 403

    response = _patch(auth_client, admin["access_token"], ana["user"]["id"], role="dataset_admin")
    assert response.status_code == 200
    assert response.json()["role"] == "dataset_admin"
    assert auth_client.get("/api/v1/auth/me", headers=auth_header(token)).json()["role"] == "dataset_admin"
    created = auth_client.post(
        "/api/v1/datasets", json={"name": "Mine", "description": ""}, headers=auth_header(token)
    )
    assert created.status_code == 201

    # And back: the same session loses the manager rights.
    _patch(auth_client, admin["access_token"], ana["user"]["id"], role="annotator")
    again = auth_client.post(
        "/api/v1/datasets", json={"name": "Other", "description": ""}, headers=auth_header(token)
    )
    assert again.status_code == 403


def test_annotators_and_anonymous_callers_manage_no_account(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    ana = _invite(auth_client, admin["access_token"], "ana@example.com")
    alex = _invite(auth_client, admin["access_token"], "alex@example.com")
    for target in (ana, alex):
        response = _patch(auth_client, alex["access_token"], target["user"]["id"], is_active=False)
        assert response.status_code == 403
    anonymous = auth_client.patch(
        f"/api/v1/auth/users/{ana['user']['id']}", json={"is_active": False}
    )
    assert anonymous.status_code == 401
    assert _login(auth_client, "ana@example.com").status_code == 200


def test_administrator_cannot_change_their_own_account(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    for body in ({"is_active": False}, {"role": "annotator"}):
        response = _patch(auth_client, admin["access_token"], admin["user"]["id"], **body)
        assert response.status_code == 409
        assert response.json()["code"] == "CANNOT_CHANGE_OWN_ACCOUNT"
    me = auth_client.get("/api/v1/auth/me", headers=auth_header(admin["access_token"]))
    assert me.json()["role"] == "administrator"


def test_another_administrator_can_be_demoted_and_deactivated(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    second = _invite(auth_client, admin["access_token"], "second@example.com", "administrator")
    second_id = second["user"]["id"]
    assert _patch(auth_client, admin["access_token"], second_id, role="annotator").status_code == 200
    assert _patch(auth_client, admin["access_token"], second_id, role="administrator").status_code == 200
    assert _patch(auth_client, admin["access_token"], second_id, is_active=False).status_code == 200
    # Changing a deactivated account's role is allowed and keeps it deactivated.
    response = _patch(auth_client, admin["access_token"], second_id, role="dataset_admin")
    assert response.status_code == 200
    assert response.json() == {**response.json(), "role": "dataset_admin", "is_active": False}


def test_last_active_administrator_is_protected(auth_client) -> None:
    """With the static API token (no user), nobody may remove the last administrator."""
    admin = bootstrap_admin(auth_client)
    auth_client.app.state.settings.api_token = "static-token"
    try:
        for body in ({"is_active": False}, {"role": "dataset_admin"}):
            response = _patch(auth_client, "static-token", admin["user"]["id"], **body)
            assert response.status_code == 409, response.text
            assert response.json()["code"] == "LAST_ADMINISTRATOR"
    finally:
        auth_client.app.state.settings.api_token = None


def test_update_validates_its_input(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    ana = _invite(auth_client, admin["access_token"], "ana@example.com")
    url_id = ana["user"]["id"]
    for body in ({}, {"role": "viewer"}, {"is_active": False, "email": "x@example.com"}):
        response = auth_client.patch(
            f"/api/v1/auth/users/{url_id}", json=body, headers=auth_header(admin["access_token"])
        )
        assert response.status_code == 422, body
    missing = _patch(auth_client, admin["access_token"], 9999, is_active=False)
    assert missing.status_code == 404
    assert missing.json()["code"] == "USER_NOT_FOUND"


def test_concurrent_admin_changes_keep_one_active_administrator(auth_client, monkeypatch):
    first = bootstrap_admin(auth_client)
    second = _invite(auth_client, first["access_token"], "second@example.com", "administrator")
    monkeypatch.setattr(auth_client.app.state.settings, "api_token", "static-token")
    start = Barrier(2, timeout=10)

    def change(account, body):
        start.wait()
        return _patch(auth_client, "static-token", account["user"]["id"], **body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        demote = pool.submit(change, first, {"role": "annotator"})
        disable = pool.submit(change, second, {"is_active": False})
        responses = [demote.result(), disable.result()]
    assert sorted(response.status_code for response in responses) == [200, 409]
    refused = next(response for response in responses if response.status_code == 409)
    assert refused.json()["code"] == "LAST_ADMINISTRATOR"
    users = auth_client.get("/api/v1/auth/users", headers=auth_header("static-token")).json()
    assert sum(u["role"] == "administrator" and u["is_active"] for u in users) == 1


@pytest.mark.parametrize("operation", ["login", "reset"])
def test_account_state_rechecked_after_concurrent_deactivation(auth_client, monkeypatch, operation):
    admin = bootstrap_admin(auth_client)["access_token"]
    user = _invite(auth_client, admin, "staff@example.com")["user"]
    waiting, resume = Event(), Event()
    lock_account = auth._lock_account

    def pause_first_read(session, user_id):
        if user_id == user["id"] and not waiting.is_set():
            waiting.set()
            assert resume.wait(10)
        return lock_account(session, user_id)

    monkeypatch.setattr(auth, "_lock_account", pause_first_read)
    with ThreadPoolExecutor(max_workers=1) as pool:
        if operation == "login":
            pending = pool.submit(_login, auth_client, user["email"])
        else:
            pending = pool.submit(
                auth_client.post,
                "/api/v1/auth/password-reset/links",
                json={"user_id": user["id"]},
                headers=auth_header(admin),
            )
        try:
            assert waiting.wait(10)
            assert _patch(auth_client, admin, user["id"], is_active=False).status_code == 200
        finally:
            resume.set()
        result = pending.result()
    assert result.status_code == (403 if operation == "login" else 409)
    assert result.json()["code"] == "ACCOUNT_DISABLED"


def test_disabled_account_cannot_receive_new_memberships(auth_client):
    admin = bootstrap_admin(auth_client)["access_token"]
    user = _invite(auth_client, admin, "staff@example.com")["user"]
    dataset = create_dataset(auth_client, admin, "Kitchen")
    url = f"/api/v1/datasets/{dataset['id']}/members"
    assert _patch(auth_client, admin, user["id"], is_active=False).status_code == 200
    for target in ({"email": user["email"]}, {"user_id": user["id"]}):
        result = auth_client.post(url, json=target, headers=auth_header(admin))
        assert result.status_code == 409
        assert result.json()["code"] == "ACCOUNT_DISABLED"
    assert _patch(auth_client, admin, user["id"], is_active=True).status_code == 200
    added = auth_client.post(url, json={"email": user["email"]}, headers=auth_header(admin))
    assert added.status_code == 201


def test_user_list_is_scoped_by_role(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    token = admin["access_token"]
    dana = _invite(auth_client, token, "dana@example.com", "dataset_admin")
    _invite(auth_client, token, "dora@example.com", "dataset_admin")
    ana = _invite(auth_client, token, "ana@example.com")
    _invite(auth_client, token, "boss@example.com", "administrator")

    def emails(caller):
        response = auth_client.get("/api/v1/auth/users", headers=auth_header(caller["access_token"]))
        return response.status_code, sorted(u["email"] for u in response.json()) if response.status_code == 200 else None

    # Administrators see every account, themselves included.
    assert emails(admin) == (
        200,
        ["admin@example.com", "ana@example.com", "boss@example.com", "dana@example.com", "dora@example.com"],
    )
    # Dataset Administrators see their level and below, deactivated accounts included.
    assert _patch(auth_client, token, ana["user"]["id"], is_active=False).status_code == 200
    status, listed = emails(dana)
    assert status == 200
    assert listed == ["ana@example.com", "dana@example.com", "dora@example.com"]
    # Annotators see nothing.
    _patch(auth_client, token, ana["user"]["id"], is_active=True)
    ana_session = _login(auth_client, "ana@example.com").json()
    refused = auth_client.get("/api/v1/auth/users", headers=auth_header(ana_session["access_token"]))
    assert refused.status_code == 403

    # Seeing an account does not allow changing its role or resetting its password.
    assert _patch(auth_client, dana["access_token"], ana["user"]["id"], role="dataset_admin").status_code == 403
    link = auth_client.post(
        f"/api/v1/auth/users/{ana['user']['id']}/password-reset-link",
        headers=auth_header(dana["access_token"]),
    )
    assert link.status_code == 403


def test_dataset_admin_deactivates_and_reactivates_annotators_only(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    token = admin["access_token"]
    dana = _invite(auth_client, token, "dana@example.com", "dataset_admin")
    dora = _invite(auth_client, token, "dora@example.com", "dataset_admin")
    boss = _invite(auth_client, token, "boss@example.com", "administrator")
    ana = _invite(auth_client, token, "ana@example.com")
    ana_id = ana["user"]["id"]

    # An Annotator: deactivation ends their sessions and blocks sign-in; reactivation restores it.
    response = _patch(auth_client, dana["access_token"], ana_id, is_active=False)
    assert response.status_code == 200
    assert response.json()["is_active"] is False
    assert auth_client.get("/api/v1/auth/me", headers=auth_header(ana["access_token"])).status_code == 401
    assert _login(auth_client, "ana@example.com").json()["code"] == "ACCOUNT_DISABLED"
    assert _patch(auth_client, dana["access_token"], ana_id, is_active=True).status_code == 200
    assert _login(auth_client, "ana@example.com").status_code == 200

    # Never a role change, not even together with an allowed activation change.
    for body in ({"role": "dataset_admin"}, {"role": "annotator"}, {"role": "dataset_admin", "is_active": False}):
        refused = _patch(auth_client, dana["access_token"], ana_id, **body)
        assert refused.status_code == 403
        assert refused.json()["code"] == "FORBIDDEN"
    # Never another Dataset Administrator, an Administrator, or themselves.
    for target in (dora, boss, admin, dana):
        assert _patch(auth_client, dana["access_token"], target["user"]["id"], is_active=False).status_code == 403
    users = {u["email"]: u for u in auth_client.get("/api/v1/auth/users", headers=auth_header(token)).json()}
    assert all(u["is_active"] for u in users.values())
    assert users["ana@example.com"]["role"] == "annotator"
    assert _patch(auth_client, dana["access_token"], 9999, is_active=False).status_code == 404

    # The rule follows the target's current role and the caller's current role.
    assert _patch(auth_client, token, ana_id, role="dataset_admin").status_code == 200
    assert _patch(auth_client, dana["access_token"], ana_id, is_active=False).status_code == 403
    assert _patch(auth_client, token, ana_id, role="annotator").status_code == 200
    assert _patch(auth_client, token, dana["user"]["id"], role="annotator").status_code == 200
    assert _patch(auth_client, dana["access_token"], ana_id, is_active=False).status_code == 403
