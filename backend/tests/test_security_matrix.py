"""Full-route role, public-surface and fail-closed defaults matrix.

Complements the focused suite in test_dataset_authz.py: every caller class is
checked against public metadata, admin, dataset, shared-resource, export and
legacy project routes under ``VLM_AUTH_REQUIRED=true``.
"""

from __future__ import annotations

from app.main import create_app
from fastapi.testclient import TestClient
from tests.conftest import auth_header, bootstrap_admin, make_video_bytes
from tests.test_dataset_authz import (
    _cast,
    _create_dataset,
    _insert_candidates,
    _launch_search,
    _upload_dataset_video,
)


def _world(auth_client):
    admin = bootstrap_admin(auth_client)
    dataset = _create_dataset(auth_client, admin["access_token"])
    video = _upload_dataset_video(auth_client, dataset["id"], admin["access_token"])
    search = _launch_search(auth_client, dataset["id"], admin["access_token"])
    people = _cast(auth_client, admin, dataset["id"])
    job_id = search["videos"][0]["job_id"]
    candidate_id = _insert_candidates(job_id, video["id"], search["id"], count=1)[0]
    return admin, dataset, video, search, people, job_id, candidate_id


def _h(people: dict, key: str) -> dict[str, str]:
    return auth_header(people[key]["token"])


def test_security_matrix_all_roles(auth_client) -> None:
    _admin, dataset, video, search, people, job_id, candidate_id = _world(auth_client)
    dataset_id = dataset["id"]
    admin_h = _h(people, "admin")

    # --- Public health, metadata, docs and security headers -----------------
    health = auth_client.get("/api/v1/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["database"] == "sqlite"
    assert "sqlite:///" not in health.text and "C:" not in health.text and "/home/" not in health.text
    assert health.headers["x-content-type-options"] == "nosniff"
    assert health.headers["x-frame-options"] == "DENY"
    assert health.headers["referrer-policy"] == "no-referrer"
    login = auth_client.post(
        "/api/v1/auth/login", json={"email": "nobody@example.com", "password": "wrong-password"}
    )
    assert login.status_code == 401
    assert login.headers["x-content-type-options"] == "nosniff"
    assert login.headers["x-frame-options"] == "DENY"
    assert login.headers["referrer-policy"] == "no-referrer"

    for path in ("/api/v1/adapters", "/api/v1/system/media", "/api/v1/datasets"):
        assert auth_client.get(path).status_code == 401, path
    for path in ("/api/docs", "/api/redoc", "/api/openapi.json"):
        assert auth_client.get(path).status_code == 404, path
        assert auth_client.get(path, headers=admin_h).status_code == 404, path
    for path in ("/api/v1/adapters", "/api/v1/system/media"):
        allowed = auth_client.get(path, headers=admin_h)
        assert allowed.status_code == 200, (path, allowed.text)
        assert "C:" not in allowed.text and "AppData" not in allowed.text and "ffmpeg.exe" not in allowed.text
    media = auth_client.get("/api/v1/system/media", headers=admin_h).json()
    assert isinstance(media["available"], bool)
    assert isinstance(media["ffmpeg"], dict) and "version" in media["ffmpeg"]
    adapters = auth_client.get("/api/v1/adapters", headers=admin_h).json()
    assert {a["name"] for a in adapters["adapters"]} == {"mock", "gemini", "videojev"}
    assert isinstance(
        next(a for a in adapters["adapters"] if a["name"] == "videojev")["available"], bool
    )

    # --- Admin / account endpoints -----------------------------------------
    for who, headers, status in [
        ("anonymous", {}, 401),
        ("annotator", _h(people, "annotator"), 403),
        ("dataset_admin", _h(people, "dataset_admin"), 403),
        ("outsider", _h(people, "outsider"), 403),
        ("admin", admin_h, 200),
    ]:
        r = auth_client.get("/api/v1/admin/benchmarks", headers=headers)
        assert r.status_code == status, (who, r.status_code, r.text)

    # The account list: everyone for Administrators, their level and below for
    # Dataset Administrators (member or not), nothing for Annotators.
    for who, headers, status in [
        ("anonymous", {}, 401),
        ("annotator", _h(people, "annotator"), 403),
        ("dataset_admin", _h(people, "dataset_admin"), 200),
        ("outsider", _h(people, "outsider"), 200),
        ("admin", admin_h, 200),
    ]:
        r = auth_client.get("/api/v1/auth/users", headers=headers)
        assert r.status_code == status, (who, r.status_code, r.text)
        if status == 200:
            roles = {user["role"] for user in r.json()}
            expected = (
                {"administrator", "dataset_admin", "annotator"}
                if who == "admin"
                else {"dataset_admin", "annotator"}
            )
            assert roles == expected, (who, roles)

    invitation_calls = [
        ("anonymous", {}, 401),
        ("annotator", _h(people, "annotator"), 403),
        ("dataset_admin", _h(people, "dataset_admin"), 201),
        ("outsider", _h(people, "outsider"), 201),
        ("admin", admin_h, 201),
    ]
    for who, headers, status in invitation_calls:
        r = auth_client.post(
            "/api/v1/auth/invitations",
            json={"email": f"matrix-{who}@example.com", "role": "annotator"},
            headers=headers,
        )
        assert r.status_code == status, (who, r.status_code, r.text)

    # --- Datasets, membership and uploads ----------------------------------
    for who, headers, status in [
        ("anonymous", {}, 401),
        ("annotator", _h(people, "annotator"), 403),
        ("dataset_admin", _h(people, "dataset_admin"), 201),
        ("outsider", _h(people, "outsider"), 201),
        ("admin", admin_h, 201),
    ]:
        r = auth_client.post(
            "/api/v1/datasets",
            json={"name": f"Matrix {who}", "description": "matrix probe"},
            headers=headers,
        )
        assert r.status_code == status, (who, r.status_code, r.text)
    for who, headers, status in [
        ("anonymous", {}, 401),
        ("admin", admin_h, 200),
        ("dataset_admin", _h(people, "dataset_admin"), 200),
        ("annotator", _h(people, "annotator"), 200),
        ("outsider", _h(people, "outsider"), 404),
    ]:
        assert auth_client.get(f"/api/v1/datasets/{dataset_id}", headers=headers).status_code == status, who
        assert auth_client.get(f"/api/v1/datasets/{dataset_id}/videos", headers=headers).status_code == status, who
    for who, headers, status in [
        ("anonymous", {}, 401),
        ("admin", admin_h, 200),
        ("dataset_admin", _h(people, "dataset_admin"), 200),
        ("annotator", _h(people, "annotator"), 403),
        ("outsider", _h(people, "outsider"), 404),
    ]:
        r = auth_client.get(f"/api/v1/datasets/{dataset_id}/members", headers=headers)
        assert r.status_code == status, (who, r.status_code, r.text)
    for who, headers, status in [
        ("anonymous", {}, 401),
        ("annotator", _h(people, "annotator"), 403),
        ("outsider", _h(people, "outsider"), 404),
        ("dataset_admin", _h(people, "dataset_admin"), 201),
        ("admin", admin_h, 201),
    ]:
        r = auth_client.post(
            f"/api/v1/datasets/{dataset_id}/videos",
            files={"file": ("matrix.mp4", make_video_bytes(), "video/mp4")},
            headers=headers,
        )
        assert r.status_code == status, (who, r.status_code, r.text)
    for who, headers, status in [
        ("anonymous", {}, 401),
        ("annotator", _h(people, "annotator"), 403),
        ("outsider", _h(people, "outsider"), 404),
        ("dataset_admin", _h(people, "dataset_admin"), 202),
        ("admin", admin_h, 202),
    ]:
        r = auth_client.post(
            f"/api/v1/datasets/{dataset_id}/searches",
            json={"prompt": f"matrix search {who}"},
            headers=headers,
        )
        assert r.status_code == status, (who, r.status_code, r.text)
    export_id = None
    for who, headers, status in [
        ("anonymous", {}, 401),
        ("annotator", _h(people, "annotator"), 403),
        ("outsider", _h(people, "outsider"), 404),
        ("dataset_admin", _h(people, "dataset_admin"), 202),
        ("admin", admin_h, 202),
    ]:
        r = auth_client.post(
            f"/api/v1/datasets/{dataset_id}/exports",
            json={"format": "openlabel", "include_unreviewed": True},
            headers=headers,
        )
        assert r.status_code == status, (who, r.status_code, r.text)
        if who == "admin":
            export_id = r.json()["export"]["id"]
    assert export_id is not None

    # --- Shared dataset-owned rows ------------------------------------------
    for path in (
        f"/api/v1/videos/{video['id']}",
        f"/api/v1/videos/{video['id']}/stream",
        f"/api/v1/candidates/{candidate_id}",
        f"/api/v1/jobs/{job_id}",
        f"/api/v1/jobs/{job_id}/candidates",
        f"/api/v1/searches/{search['id']}",
        f"/api/v1/searches/{search['id']}/candidates",
        f"/api/v1/datasets/{dataset_id}/searches",
    ):
        for who, headers, status in [
            ("anonymous", {}, 401),
            ("annotator", _h(people, "annotator"), 200),
            ("dataset_admin", _h(people, "dataset_admin"), 200),
            ("outsider", _h(people, "outsider"), 404),
            ("admin", admin_h, 200),
        ]:
            r = auth_client.get(path, headers=headers)
            assert r.status_code == status, (path, who, r.status_code, r.text)
    for who, headers, status in [
        ("anonymous", {}, 401),
        ("outsider", _h(people, "outsider"), 404),
        ("annotator", _h(people, "annotator"), 200),
        ("dataset_admin", _h(people, "dataset_admin"), 200),
        ("admin", admin_h, 200),
    ]:
        r = auth_client.put(
            f"/api/v1/candidates/{candidate_id}/annotation",
            json={"verdict": "true_positive", "reviewer": who},
            headers=headers,
        )
        assert r.status_code == status, (who, r.status_code, r.text)

    # --- Exports (dataset-scoped, manager write role) -----------------------
    for who, headers, status in [
        ("anonymous", {}, 401),
        ("annotator", _h(people, "annotator"), 403),
        ("outsider", _h(people, "outsider"), 404),
        ("dataset_admin", _h(people, "dataset_admin"), 200),
        ("admin", admin_h, 200),
    ]:
        r = auth_client.get(f"/api/v1/exports/{export_id}", headers=headers)
        assert r.status_code == status, (who, r.status_code, r.text)
    for who, headers, status in [
        ("anonymous", {}, 401),
        ("annotator", _h(people, "annotator"), 403),
        ("outsider", _h(people, "outsider"), 404),
    ]:
        r = auth_client.get(f"/api/v1/exports/{export_id}/download", headers=headers)
        assert r.status_code == status, (who, r.status_code, r.text)

    # --- Legacy project surface: manager-only, never anonymous --------------
    for who, headers, status in [
        ("anonymous", {}, 401),
        ("annotator", _h(people, "annotator"), 403),
        ("dataset_admin", _h(people, "dataset_admin"), 200),
        ("outsider", _h(people, "outsider"), 200),
        ("admin", admin_h, 200),
    ]:
        r = auth_client.get("/api/v1/projects", headers=headers)
        assert r.status_code == status, (who, r.status_code, r.text)
    for who, headers, status in [
        ("anonymous", {}, 401),
        ("annotator", _h(people, "annotator"), 403),
        ("dataset_admin", _h(people, "dataset_admin"), 201),
        ("outsider", _h(people, "outsider"), 201),
        ("admin", admin_h, 201),
    ]:
        r = auth_client.post(
            "/api/v1/projects",
            json={"name": f"Legacy {who}", "description": "matrix probe"},
            headers=headers,
        )
        assert r.status_code == status, (who, r.status_code, r.text)

    # --- Cancel semantics on the dataset job --------------------------------
    for who, headers, status in [
        ("anonymous", {}, 401),
        ("annotator", _h(people, "annotator"), 403),
        ("outsider", _h(people, "outsider"), 404),
        ("dataset_admin", _h(people, "dataset_admin"), 200),
    ]:
        r = auth_client.post(f"/api/v1/jobs/{job_id}/cancel", headers=headers)
        assert r.status_code == status, (who, r.status_code, r.text)


def test_static_api_token_is_an_admin_but_not_a_session(settings, probe, extractor) -> None:
    custom = settings.model_copy(
        update={"api_token": "matrix-static-token", "rate_limit_enabled": False}
    )
    with TestClient(create_app(custom, probe=probe, extractor=extractor)) as client:
        headers = {"Authorization": "Bearer matrix-static-token"}
        assert client.get("/api/v1/projects").status_code == 401
        assert client.get("/api/v1/projects", headers=headers).status_code == 200
        assert client.post(
            "/api/v1/projects",
            json={"name": "Static token project", "description": "probe"},
            headers=headers,
        ).status_code == 201
        assert client.get("/api/v1/adapters", headers=headers).status_code == 200
        assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_api_docs_require_explicit_opt_in_when_auth_required(settings, probe, extractor) -> None:
    exposed = settings.model_copy(
        update={"auth_required": True, "expose_api_docs": True, "rate_limit_enabled": False}
    )
    with TestClient(create_app(exposed, probe=probe, extractor=extractor)) as client:
        assert client.get("/api/openapi.json").status_code == 200
        assert client.get("/api/docs").status_code == 200
        assert client.get("/api/redoc").status_code == 200
