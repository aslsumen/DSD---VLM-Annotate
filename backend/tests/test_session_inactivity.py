"""Sliding 2-hour inert activity timeout for authenticated sessions."""

from __future__ import annotations

import time

from app.config import Settings
from tests.conftest import auth_header, bootstrap_admin


def test_default_inactivity_timeout_is_two_hours() -> None:
    assert Settings().session_inactivity_timeout_seconds == 7200.0


def test_idle_session_expires_with_dedicated_code_and_is_revoked(
    auth_client, auth_settings
) -> None:
    admin = bootstrap_admin(auth_client)
    headers = auth_header(admin["access_token"])
    auth_settings.session_inactivity_timeout_seconds = 0.6

    # Activity keeps sliding: a request at ~0.25 s restarts the 0.6 s window.
    time.sleep(0.25)
    assert auth_client.get("/api/v1/auth/me", headers=headers).status_code == 200
    time.sleep(0.25)
    assert auth_client.get("/api/v1/auth/me", headers=headers).status_code == 200

    # More than 0.6 s without a request now expires the session.
    time.sleep(0.85)
    expired = auth_client.get("/api/v1/auth/me", headers=headers)
    assert expired.status_code == 401, expired.text
    assert expired.json()["code"] == "SESSION_INACTIVITY_EXPIRED"
    assert "inactivity" in expired.json()["message"].lower()
    assert expired.json()["details"]["inactivity_timeout_seconds"] == 0.6
    assert "0.6 seconds" in expired.json()["message"]

    # The idle session is revoked, not merely refused for this one call.
    again = auth_client.get("/api/v1/auth/me", headers=headers)
    assert again.status_code == 401
    assert again.json()["code"] == "INVALID_SESSION"


def test_refresh_also_refuses_to_resurrect_an_idle_session(auth_client, auth_settings) -> None:
    admin = bootstrap_admin(auth_client)
    token = admin["access_token"]
    auth_settings.session_inactivity_timeout_seconds = 0.3
    time.sleep(0.55)

    refreshed = auth_client.post("/api/v1/auth/refresh", headers=auth_header(token))
    assert refreshed.status_code == 401, refreshed.text
    assert refreshed.json()["code"] == "SESSION_INACTIVITY_EXPIRED"
    assert auth_client.get("/api/v1/auth/me", headers=auth_header(token)).json()["code"] == "INVALID_SESSION"


def test_passive_session_checks_do_not_extend_inactivity(auth_client, auth_settings) -> None:
    admin = bootstrap_admin(auth_client)
    auth_settings.session_inactivity_timeout_seconds = 0.6
    headers = {**auth_header(admin["access_token"]), "X-Session-Check": "passive"}

    time.sleep(0.35)
    assert auth_client.get("/api/v1/auth/me", headers=headers).status_code == 200
    time.sleep(0.35)
    expired = auth_client.get("/api/v1/auth/me", headers=headers)
    assert expired.status_code == 401
    assert expired.json()["code"] == "SESSION_INACTIVITY_EXPIRED"
