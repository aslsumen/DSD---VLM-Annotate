"""Access-control and adapter-availability tests."""

from __future__ import annotations

from app.main import create_app
from fastapi.testclient import TestClient
from tests.conftest import create_action, create_project, upload_video


def test_bearer_token_is_enforced_when_configured(settings, probe, extractor) -> None:
    secured = settings.model_copy(update={"api_token": "s3cret"})
    application = create_app(secured, probe=probe, extractor=extractor)
    with TestClient(application) as client:
        assert client.get("/api/v1/health").status_code == 200
        unauthenticated = client.get("/api/v1/projects")
        assert unauthenticated.status_code == 401
        assert unauthenticated.json()["code"] == "UNAUTHENTICATED"

        wrong = client.get("/api/v1/projects", headers={"Authorization": "Bearer nope"})
        assert wrong.status_code == 401

        allowed = client.get("/api/v1/projects", headers={"Authorization": "Bearer s3cret"})
        assert allowed.status_code == 200


def test_non_ascii_bearer_token_is_rejected_not_a_crash(settings, probe, extractor) -> None:
    """A hand-typed token with accents must be a 401, never a 500.

    ``secrets.compare_digest()`` raises ``TypeError`` when given ``str``
    operands with non-ASCII characters, so the guard used to blow up before it
    could answer.  The header is sent as raw bytes to model what a browser or
    curl would put on the wire.
    """
    secured = settings.model_copy(update={"api_token": "s3cret"})
    application = create_app(secured, probe=probe, extractor=extractor)
    with TestClient(application) as client:
        response = client.get(
            "/api/v1/projects",
            headers={"Authorization": b"Bearer caf\xc3\xa9"},
        )
        assert response.status_code == 401
        assert response.json()["code"] == "UNAUTHENTICATED"


def test_unknown_adapter_is_rejected(client) -> None:
    _, action, video = _ready(client)
    response = client.post(
        f"/api/v1/videos/{video['id']}/jobs",
        json={"action_id": action["id"], "adapter": "does-not-exist"},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "UNKNOWN_ADAPTER"


def test_removed_qwen_stub_is_not_selectable(client) -> None:
    _, action, video = _ready(client)
    response = client.post(
        f"/api/v1/videos/{video['id']}/jobs",
        json={"action_id": action["id"], "adapter": "qwen2.5-vl"},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "UNKNOWN_ADAPTER"
    assert "qwen2.5-vl" not in response.json()["details"]["available"]


def test_adapters_endpoint_does_not_offer_removed_stub(client) -> None:
    names = [item["name"] for item in client.get("/api/v1/adapters").json()["adapters"]]
    assert names == ["mock", "gemini", "videojev"]


def test_job_requires_probed_video(client, probe) -> None:
    project = create_project(client)
    action = create_action(client, project["id"])
    from app.services.media import MediaError

    probe.fail_with = MediaError("MEDIA_PROBE_FAILED", "no probe")
    response = client.post(
        f"/api/v1/projects/{project['id']}/videos",
        files={"file": ("x.mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 8, "video/mp4")},
    )
    assert response.status_code == 422
    # No video exists, so a job cannot reference one either.
    assert (
        client.post("/api/v1/videos/999/jobs", json={"action_id": action["id"]}).status_code == 404
    )


def _ready(client):
    project = create_project(client)
    action = create_action(client, project["id"])
    video = upload_video(client, project["id"])
    return project, action, video
