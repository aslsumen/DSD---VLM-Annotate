"""Deleting a dataset with its videos, searches, decisions and exports."""

from __future__ import annotations

from app import db
from app.models import (
    Annotation,
    Candidate,
    DatasetExport,
    DatasetMembership,
    PendingDeletion,
    ProcessingJob,
    Search,
    SearchVideo,
    Video,
)
from sqlalchemy import func, select
from tests.conftest import (
    accept_invitation,
    auth_header,
    bootstrap_admin,
    create_dataset,
    invite_user,
    make_engine_dirs,
    make_video_bytes,
)


def _upload(client, dataset_id: int, name: str, headers: dict | None = None) -> dict:
    response = client.post(
        f"/api/v1/datasets/{dataset_id}/videos",
        files={"file": (name, make_video_bytes(), "video/mp4")},
        headers=headers or {},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _reviewed_dataset(client, worker, name: str) -> dict:
    """A dataset with two processed videos, one decision and a ready export."""
    dataset = client.post("/api/v1/datasets", json={"name": name, "description": ""}).json()
    videos = [_upload(client, dataset["id"], f"{name}-{i}.mp4") for i in range(2)]
    search = client.post(
        f"/api/v1/datasets/{dataset['id']}/searches", json={"prompt": "a person waves"}
    ).json()
    assert worker.run_once() is True
    assert worker.run_once() is True
    candidates = client.get(f"/api/v1/searches/{search['id']}/candidates").json()
    assert candidates
    decided = client.put(
        f"/api/v1/candidates/{candidates[0]['id']}/annotation", json={"verdict": "true_positive"}
    )
    assert decided.status_code == 200, decided.text
    export = client.post(f"/api/v1/datasets/{dataset['id']}/exports", json={})
    assert export.status_code == 202, export.text
    assert worker.run_once() is True
    return {"dataset": dataset, "videos": videos, "search": search, "export": export.json()["export"]}


def _count(model, *where) -> int:
    with db.SessionLocal() as session:
        return session.scalar(select(func.count()).select_from(model).where(*where)) or 0


def test_delete_removes_the_dataset_and_everything_derived_from_it(client, worker) -> None:
    doomed = _reviewed_dataset(client, worker, "Doomed")
    kept = _reviewed_dataset(client, worker, "Kept")
    dataset_id = doomed["dataset"]["id"]
    video_ids = [video["id"] for video in doomed["videos"]]
    storage = client.app.state.storage
    with db.SessionLocal() as session:
        video_keys = list(session.scalars(select(Video.storage_key).where(Video.id.in_(video_ids))))
        job_ids = list(session.scalars(select(ProcessingJob.id).where(ProcessingJob.video_id.in_(video_ids))))
        export_key = session.get(DatasetExport, doomed["export"]["id"]).storage_key
        candidate_ids = list(session.scalars(select(Candidate.id).where(Candidate.video_id.in_(video_ids))))
    make_engine_dirs(storage, job_ids, video_ids)
    assert all(storage.path_for(key).exists() for key in [*video_keys, export_key])
    assert _count(Annotation, Annotation.candidate_id.in_(candidate_ids)) == 1

    response = client.delete(f"/api/v1/datasets/{dataset_id}")
    assert response.status_code == 204, response.text

    assert client.get(f"/api/v1/datasets/{dataset_id}").status_code == 404
    assert client.get(f"/api/v1/searches/{doomed['search']['id']}").status_code == 404
    assert client.get(f"/api/v1/exports/{doomed['export']['id']}").status_code == 404
    assert _count(Video, Video.dataset_id == dataset_id) == 0
    assert _count(Search, Search.dataset_id == dataset_id) == 0
    assert _count(SearchVideo, SearchVideo.video_id.in_(video_ids)) == 0
    assert _count(Candidate, Candidate.video_id.in_(video_ids)) == 0
    assert _count(Annotation, Annotation.candidate_id.in_(candidate_ids)) == 0
    assert _count(DatasetExport, DatasetExport.dataset_id == dataset_id) == 0
    assert _count(ProcessingJob, ProcessingJob.id.in_(job_ids)) == 0
    assert _count(ProcessingJob, ProcessingJob.export_id == doomed["export"]["id"]) == 0
    assert _count(DatasetMembership, DatasetMembership.dataset_id == dataset_id) == 0
    for key in [*video_keys, export_key]:
        assert not storage.path_for(key).exists(), key
    for job_id in job_ids:
        assert not storage.path_for(f"engine/job-{job_id}").exists()
    for video_id in video_ids:
        assert not storage.path_for(f"engine/features/video-{video_id}").exists()
    assert _count(PendingDeletion) == 0

    # The other dataset is untouched.
    other = kept["dataset"]["id"]
    assert client.get(f"/api/v1/datasets/{other}").status_code == 200
    assert len(client.get(f"/api/v1/datasets/{other}/videos").json()) == 2
    assert client.get(f"/api/v1/searches/{kept['search']['id']}").json()["candidates_total"] > 0
    assert client.get(f"/api/v1/exports/{kept['export']['id']}/download").status_code == 200
    assert client.delete(f"/api/v1/datasets/{dataset_id}").status_code == 404


def test_delete_is_refused_while_a_search_runs_and_allowed_once_canceled(client) -> None:
    dataset = client.post("/api/v1/datasets", json={"name": "Busy", "description": ""}).json()
    _upload(client, dataset["id"], "busy.mp4")
    search = client.post(
        f"/api/v1/datasets/{dataset['id']}/searches", json={"prompt": "a person waves"}
    ).json()
    assert search["status"] == "queued"

    refused = client.delete(f"/api/v1/datasets/{dataset['id']}")
    assert refused.status_code == 409
    body = refused.json()
    assert body["code"] == "DATASET_BUSY"
    assert body["details"] == {"searches": 1, "jobs": 1, "exports": 0}
    assert client.get(f"/api/v1/searches/{search['id']}").status_code == 200
    assert _count(PendingDeletion) == 0

    canceled = client.post(f"/api/v1/datasets/{dataset['id']}/searches/{search['id']}/cancel")
    assert canceled.status_code == 200, canceled.text
    assert client.delete(f"/api/v1/datasets/{dataset['id']}").status_code == 204
    assert client.get(f"/api/v1/datasets/{dataset['id']}").status_code == 404


def test_delete_is_refused_while_an_export_is_queued(client, worker) -> None:
    dataset = client.post("/api/v1/datasets", json={"name": "Exporting", "description": ""}).json()
    _upload(client, dataset["id"], "export.mp4")
    client.post(f"/api/v1/datasets/{dataset['id']}/searches", json={"prompt": "a person waves"})
    assert worker.run_once() is True
    export = client.post(
        f"/api/v1/datasets/{dataset['id']}/exports", json={"include_unreviewed": True}
    )
    assert export.status_code == 202, export.text

    refused = client.delete(f"/api/v1/datasets/{dataset['id']}")
    assert refused.status_code == 409
    assert refused.json()["details"] == {"searches": 0, "jobs": 0, "exports": 1}
    assert client.get(f"/api/v1/datasets/{dataset['id']}").status_code == 200


def test_delete_an_empty_dataset(client) -> None:
    dataset = client.post("/api/v1/datasets", json={"name": "Empty", "description": ""}).json()
    assert client.delete(f"/api/v1/datasets/{dataset['id']}").status_code == 204
    assert client.get("/api/v1/datasets").json() == []


def test_delete_needs_a_manager_with_access(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    admin_token = admin["access_token"]
    dataset = create_dataset(auth_client, admin_token, "Guarded")
    _upload(auth_client, dataset["id"], "a.mp4", auth_header(admin_token))

    def account(email: str, role: str, member: bool) -> str:
        invitation = invite_user(auth_client, admin_token, email, role=role)
        user = accept_invitation(auth_client, invitation["token"], email.split("@")[0])
        if member:
            added = auth_client.post(
                f"/api/v1/datasets/{dataset['id']}/members",
                json={"user_id": user["user"]["id"]},
                headers=auth_header(admin_token),
            )
            assert added.status_code == 201, added.text
        return user["access_token"]

    annotator = account("ana@example.com", "annotator", member=True)
    outsider = account("out@example.com", "dataset_admin", member=False)
    manager = account("dana@example.com", "dataset_admin", member=True)
    url = f"/api/v1/datasets/{dataset['id']}"

    assert auth_client.delete(url).status_code == 401
    refused = auth_client.delete(url, headers=auth_header(annotator))
    assert refused.status_code == 403
    assert refused.json()["code"] == "FORBIDDEN"
    hidden = auth_client.delete(url, headers=auth_header(outsider))
    assert hidden.status_code == 404
    assert hidden.json()["code"] == "DATASET_NOT_FOUND"
    assert auth_client.get(url, headers=auth_header(admin_token)).status_code == 200

    assert auth_client.delete(url, headers=auth_header(manager)).status_code == 204
    assert auth_client.get(url, headers=auth_header(admin_token)).status_code == 404
    assert auth_client.delete("/api/v1/datasets/99999", headers=auth_header(admin_token)).status_code == 404
