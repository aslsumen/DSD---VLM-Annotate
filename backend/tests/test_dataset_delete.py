"""Deleting a dataset with its videos, searches, decisions and exports."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from app import db
from app.api import datasets, exports, searches, videos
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
from sqlalchemy import event, func, insert, select
from tests.conftest import (
    accept_invitation,
    auth_header,
    bootstrap_admin,
    create_dataset,
    invite_user,
    make_engine_dirs,
    make_video_bytes,
)


def _delete(client, dataset):
    return client.delete(
        f"/api/v1/datasets/{dataset['id']}", headers={"If-Match": dataset["deletion_etag"]}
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

    response = _delete(client, doomed["dataset"])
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

    refused = _delete(client, dataset)
    assert refused.status_code == 409
    body = refused.json()
    assert body["code"] == "DATASET_BUSY"
    assert body["details"] == {"searches": 1, "jobs": 1, "exports": 0}
    assert client.get(f"/api/v1/searches/{search['id']}").status_code == 200
    assert _count(PendingDeletion) == 0

    canceled = client.post(f"/api/v1/datasets/{dataset['id']}/searches/{search['id']}/cancel")
    assert canceled.status_code == 200, canceled.text
    assert _delete(client, dataset).status_code == 204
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

    refused = _delete(client, dataset)
    assert refused.status_code == 409
    assert refused.json()["details"] == {"searches": 0, "jobs": 0, "exports": 1}
    assert client.get(f"/api/v1/datasets/{dataset['id']}").status_code == 200


def test_delete_an_empty_dataset(client) -> None:
    dataset = client.post("/api/v1/datasets", json={"name": "Empty", "description": ""}).json()
    assert _delete(client, dataset).status_code == 204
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
    assert auth_client.get("/api/v1/datasets/stats", headers=auth_header(outsider)).json() == []
    stats = auth_client.get("/api/v1/datasets/stats", headers=auth_header(annotator)).json()
    assert [row["deletion_etag"] for row in stats] == [dataset["deletion_etag"]]

    assert auth_client.delete(url).status_code == 401
    refused = auth_client.delete(url, headers=auth_header(annotator))
    assert refused.status_code == 403
    assert refused.json()["code"] == "FORBIDDEN"
    hidden = auth_client.delete(url, headers=auth_header(outsider))
    assert hidden.status_code == 404
    assert hidden.json()["code"] == "DATASET_NOT_FOUND"
    assert auth_client.get(url, headers=auth_header(admin_token)).status_code == 200

    assert auth_client.delete(url, headers={**auth_header(manager), "If-Match": dataset["deletion_etag"]}).status_code == 204
    assert auth_client.get(url, headers=auth_header(admin_token)).status_code == 404
    assert auth_client.delete("/api/v1/datasets/99999", headers=auth_header(admin_token)).status_code == 404


def test_delete_requires_current_generation_even_for_same_name(client):
    url = "/api/v1/datasets"
    original = client.post(url, json={"name": "Same"}).json()
    path = f"{url}/{original['id']}"
    assert client.delete(path).status_code == 428
    assert client.delete(path, headers={"If-Match": "*"}).status_code == 412
    assert _delete(client, original).status_code == 204
    replacement = client.post(url, json={"name": "Same"}).json()
    # IDs are never reused, so the stale confirmation targets a missing dataset.
    assert replacement["id"] != original["id"]
    assert _delete(client, original).status_code == 404
    stale = dict(replacement, deletion_etag=original["deletion_etag"])
    response = _delete(client, stale)
    assert response.status_code == 412
    assert response.json()["code"] == "DATASET_CHANGED"
    assert client.get(f"{url}/{replacement['id']}").json() == replacement


@pytest.mark.parametrize("operation", ["upload", "search", "export"])
def test_delete_blocks_new_work_during_inventory(client, monkeypatch, operation):
    dataset = client.post("/api/v1/datasets", json={"name": "Race"}).json()
    path = f"/api/v1/datasets/{dataset['id']}"
    directory = client.app.state.storage.path_for(f"videos/dataset-{dataset['id']}")
    previous = {path for path in directory.rglob("*") if path.is_file()}
    _upload(client, dataset["id"], "before.mp4")
    inventory = Event()
    writing = Event()
    record = datasets.record_deletions
    lock = datasets.lock_dataset

    def pause_inventory(*args, **kwargs):
        inventory.set()
        assert writing.wait(10)
        return record(*args, **kwargs)

    def signal_write(*args, **kwargs):
        writing.set()
        return lock(*args, **kwargs)

    monkeypatch.setattr(datasets, "record_deletions", pause_inventory)
    module = {"upload": videos, "search": searches, "export": exports}[operation]
    monkeypatch.setattr(module, "lock_dataset", signal_write)
    with ThreadPoolExecutor(max_workers=1) as pool:
        deletion = pool.submit(_delete, client, dataset)
        assert inventory.wait(10)
        if operation == "upload":
            response = client.post(
                path + "/videos", files={"file": ("during.mp4", make_video_bytes(), "video/mp4")}
            )
        elif operation == "search":
            response = client.post(path + "/searches", json={"prompt": "wave"})
        else:
            response = client.post(path + "/exports", json={})
        assert deletion.result(timeout=10).status_code == 204
    assert response.status_code == 404, response.text
    assert response.json()["code"] == "DATASET_NOT_FOUND"
    assert _count(ProcessingJob) == 0
    assert {path for path in directory.rglob("*") if path.is_file()} == previous


def test_delete_large_dataset_bounds_cleanup(client):
    dataset = client.post("/api/v1/datasets", json={"name": "Large"}).json()
    # More than one inventory batch. Simulate a low SQLite bind limit without
    # making every CI run create tens of thousands of files.
    with db.SessionLocal() as session:
        session.execute(insert(Video), [
            dict(dataset_id=dataset["id"], original_filename="test.mp4",
                 storage_key=f"videos/{index}.mp4", content_type="video/mp4",
                 size_bytes=128, checksum_sha256="0" * 64)
            for index in range(1100)
        ])
        session.commit()
    reads = []

    def parameters(conn, cursor, statement, params, context, many):
        if statement.lstrip().startswith("SELECT"):
            reads.append(len(params))

    event.listen(db.engine, "before_cursor_execute", parameters)
    try:
        assert _delete(client, dataset).status_code == 204
    finally:
        event.remove(db.engine, "before_cursor_execute", parameters)
    assert max(reads) < 1000
    assert _count(Video) == 0
    assert _count(PendingDeletion) == 2200 - 32


def test_cleanup_failure_does_not_change_success(client, monkeypatch):
    dataset = client.post("/api/v1/datasets", json={"name": "Deferred"}).json()
    _upload(client, dataset["id"], "old.mp4")
    flush = datasets.flush_pending_deletions

    def unavailable(*args, **kwargs):
        raise RuntimeError("sweep unavailable")

    monkeypatch.setattr(datasets, "flush_pending_deletions", unavailable)
    assert _delete(client, dataset).status_code == 204
    assert _count(PendingDeletion) == 2
    with db.SessionLocal() as session:
        assert flush(session, client.app.state.storage) == 2


def test_failed_inventory_rolls_back_delete(client, monkeypatch):
    dataset = client.post("/api/v1/datasets", json={"name": "Rollback"}).json()
    _upload(client, dataset["id"], "keep.mp4")
    record = datasets.record_deletions

    def interrupted(session, **kwargs):
        record(session, **kwargs)
        session.flush()
        raise RuntimeError("inventory interrupted")

    monkeypatch.setattr(datasets, "record_deletions", interrupted)
    with pytest.raises(RuntimeError, match="inventory interrupted"):
        _delete(client, dataset)
    assert _count(PendingDeletion) == 0
    assert _count(Video) == 1
    assert client.get(f"/api/v1/datasets/{dataset['id']}").status_code == 200


def test_dataset_stats_are_scoped_to_viewer(client, worker):
    data = _reviewed_dataset(client, worker, "Stats")
    stats = client.get("/api/v1/datasets/stats")
    assert stats.status_code == 200, stats.text
    assert stats.json() == [{
        "deletion_etag": data["dataset"]["deletion_etag"],
        "videos": 2, "searches": 1, "reviewed": 1, "total": _count(Candidate),
    }]


def test_delete_refuses_queued_video_job_without_search(client):
    from app.services.pipeline import enqueue_candidate_job

    dataset = client.post("/api/v1/datasets", json={"name": "Processing"}).json()
    video = _upload(client, dataset["id"], "pending.mp4")
    with db.SessionLocal() as session:
        enqueue_candidate_job(
            session,
            video=session.get(Video, video["id"]),
            action=None,
            adapter_name="mock",
            params={},
            idempotency_key=None,
            max_attempts=1,
        )
        session.commit()
    response = _delete(client, dataset)
    assert response.status_code == 409
    assert response.json()["details"] == {"searches": 0, "jobs": 1, "exports": 0}
    assert _count(PendingDeletion) == 0
    assert _count(Video) == 1


@pytest.mark.parametrize("operation", ["upload", "search"])
def test_delete_rechecks_confirmed_counts_under_lock(client, operation):
    dataset = client.post("/api/v1/datasets", json={"name": "Changed"}).json()
    path = f"/api/v1/datasets/{dataset['id']}"
    if operation == "upload":
        _upload(client, dataset["id"], "later.mp4")
    else:
        assert client.post(path + "/searches", json={"prompt": "wave"}).status_code == 202
    headers = {"If-Match": dataset["deletion_etag"]}
    stale = client.delete(path, headers=headers, params={"expected_videos": 0, "expected_searches": 0})
    assert stale.status_code == 412 and stale.json()["code"] == "DATASET_CHANGED"
    assert client.get(path).status_code == 200
    assert _count(PendingDeletion) == 0
    counts = {"expected_videos": int(operation == "upload"), "expected_searches": int(operation == "search")}
    assert client.delete(path, headers=headers, params=counts).status_code == 204


@pytest.mark.parametrize("interrupted_unlink", [False, True])
def test_export_canceled_after_copy_leaves_no_archive(client, worker, monkeypatch, interrupted_unlink):
    from app.services.storage_gc import purge_storage

    dataset = client.post("/api/v1/datasets", json={"name": "Interrupted export"}).json()
    path = f"/api/v1/datasets/{dataset['id']}"
    _upload(client, dataset["id"], "source.mp4")
    assert client.post(path + "/searches", json={"prompt": "wave"}).status_code == 202
    assert worker.run_once()
    job = client.post(path + "/exports", json={"include_unreviewed": True}).json()["job"]
    storage = client.app.state.storage
    save = storage.save_stream
    copied = []

    def cancel_after_copy(*args, **kwargs):
        stored = save(*args, **kwargs)
        archive = storage.path_for(stored.key)
        with db.SessionLocal() as session:
            purge_storage(session, storage, grace_seconds=0)
        # Another worker must leave a live publication alone, even at zero grace.
        if archive.exists():
            copied.append(archive)
        assert client.post(f"/api/v1/jobs/{job['id']}/cancel").status_code == 200
        assert _delete(client, dataset).status_code == 204
        return stored

    def locked(key):
        raise PermissionError(key)

    monkeypatch.setattr(storage, "save_stream", cancel_after_copy)
    if interrupted_unlink:
        monkeypatch.setattr(storage, "delete", locked)
    assert worker.run_once()
    assert client.get(path).status_code == 404
    assert len(copied) == 1
    assert copied[0].exists() == interrupted_unlink
    with db.SessionLocal() as session:
        purge_storage(session, storage, grace_seconds=0)
    assert not copied[0].exists()


@pytest.mark.parametrize("endpoint", ["search", "job"])
def test_delete_after_cancel_before_job_reload(client, monkeypatch, endpoint):
    from app.services import pipeline

    dataset = client.post("/api/v1/datasets", json={"name": "Cancel"}).json()
    path = f"/api/v1/datasets/{dataset['id']}"
    _upload(client, dataset["id"], "source.mp4")
    search = client.post(path + "/searches", json={"prompt": "wave"}).json()
    settle = pipeline._settle_search_status

    def settle_then_delete(*args, **kwargs):
        result = settle(*args, **kwargs)
        assert _delete(client, dataset).status_code == 204
        return result

    monkeypatch.setattr(pipeline, "_settle_search_status", settle_then_delete)
    if endpoint == "search":
        response = client.post(f"{path}/searches/{search['id']}/cancel")
    else:
        response = client.post(f"/api/v1/jobs/{search['videos'][0]['job_id']}/cancel")
    assert response.status_code == 404
    assert response.json()["code"] == f"{endpoint.upper()}_NOT_FOUND"


def test_empty_search_response_survives_delete_after_commit(client, monkeypatch):
    from sqlalchemy.orm import Session

    dataset = client.post("/api/v1/datasets", json={"name": "Empty"}).json()
    path = f"/api/v1/datasets/{dataset['id']}"
    commit = Session.commit

    def commit_then_delete(session):
        commit(session)
        monkeypatch.setattr(Session, "commit", commit)
        assert _delete(client, dataset).status_code == 204

    monkeypatch.setattr(Session, "commit", commit_then_delete)
    response = client.post(path + "/searches", json={"prompt": "wave"})
    assert response.status_code == 202
    assert response.json()["status"] == "done"
    assert response.json()["videos"] == []
    assert client.get(path).status_code == 404
