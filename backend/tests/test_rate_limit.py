"""Sliding-window rate limiting on credential and paid-provider routes."""

from __future__ import annotations

import pytest
from app.main import create_app
from fastapi.testclient import TestClient

LIMITED_CASES = [
    ("/api/v1/auth/login", {"email": "nobody@example.com", "password": "wrong-password"}),
    ("/api/v1/auth/password-reset/request", {"email": "nobody@example.com"}),
    (
        "/api/v1/auth/password-reset/confirm",
        {"token": "x" * 24, "new_password": "long-enough-password"},
    ),
    ("/api/v1/prompts/refine", {"prompt": "a person waves at the camera"}),
]


def _client(settings, probe, extractor, **updates) -> TestClient:
    live = settings.model_copy(
        update={
            "auth_required": True,
            "auth_dev_log_reset_tokens": False,
            "rate_limit_enabled": True,
            "rate_limit_window_seconds": 60.0,
            "rate_limit_max_requests": 1,
            **updates,
        }
    )
    return TestClient(create_app(live, probe=probe, extractor=extractor))


@pytest.mark.parametrize(("path", "body"), LIMITED_CASES)
def test_limited_routes_return_429_with_retry_after(settings, probe, extractor, path, body) -> None:
    with _client(settings, probe, extractor) as client:
        first = client.post(path, json=body)
        # The first call reaches the handler (or its auth/validation guard) but is
        # never itself throttled. Its exact 4xx depends on the route's own rules.
        assert first.status_code != 429, first.text
        second = client.post(path, json=body)
        assert second.status_code == 429, second.text
        assert second.json()["code"] == "RATE_LIMITED"
        assert int(second.headers["Retry-After"]) >= 1
        assert second.json()["details"]["retry_after_seconds"] >= 1
        # Baseline security headers are also present on limiter responses.
        assert second.headers["x-content-type-options"] == "nosniff"
        assert second.headers["x-frame-options"] == "DENY"
        assert second.headers["referrer-policy"] == "no-referrer"


def test_limits_are_independent_per_route(settings, probe, extractor) -> None:
    with _client(settings, probe, extractor) as client:
        login = LIMITED_CASES[0]
        reset = LIMITED_CASES[1]
        assert client.post(login[0], json=login[1]).status_code != 429
        assert client.post(login[0], json=login[1]).status_code == 429
        # Exhausting login does not consume the reset-request budget.
        assert client.post(reset[0], json=reset[1]).status_code != 429


def test_limiter_can_be_disabled_for_automated_suites(settings, probe, extractor) -> None:
    with _client(
        settings, probe, extractor, rate_limit_enabled=False, rate_limit_max_requests=1
    ) as client:
        body = {"email": "nobody@example.com", "password": "wrong-password"}
        for _ in range(5):
            response = client.post("/api/v1/auth/login", json=body)
            assert response.status_code == 401
            assert response.json()["code"] == "INVALID_CREDENTIALS"
