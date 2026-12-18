"""Deleting a prompt (action) removes everything it produced."""

from __future__ import annotations

from app import db
from app.models import Candidate
from sqlalchemy import select
from tests.conftest import create_action, create_project, make_engine_dirs, upload_video


def _run_search(client, worker, project_id: int, action_id: int) -> list[dict]:
    video = upload_video(client, project_id)
    job = client.post(f"/api/v1/videos/{video['id']}/jobs", json={"action_id": action_id}).json()
    assert worker.run_once() is True
    candidates = client.get(f"/api/v1/jobs/{job['id']}/candidates").json()
    assert candidates
    return candidates


def test_delete_action_removes_jobs_candidates_annotations_and_clips(client, worker) -> None:
    project = create_project(client)
    kept = create_action(client, project["id"], name="kept")
    doomed = create_action(client, project["id"], name="doomed")
    kept_candidates = _run_search(client, worker, project["id"], kept["id"])
    doomed_candidates = _run_search(client, worker, project["id"], doomed["id"])
    with db.SessionLocal() as session:
        clip_keys = dict(
            session.execute(select(Candidate.id, Candidate.clip_storage_key)).all()
        )

    # A review decision on a candidate of the deleted search.
    reviewed = client.put(
        f"/api/v1/candidates/{doomed_candidates[0]['id']}/annotation",
        json={"verdict": "true_positive", "reviewer": "ana"},
    )
    assert reviewed.status_code == 200

    storage = client.app.state.storage
    clip = client.get(f"/api/v1/candidates/{doomed_candidates[0]['id']}/clip")
    assert clip.status_code == 200
    doomed_job_id = doomed_candidates[0]["job_id"]

    response = client.delete(f"/api/v1/actions/{doomed['id']}")
    assert response.status_code == 204

    remaining = client.get(f"/api/v1/projects/{project['id']}/candidates").json()
    assert {c["id"] for c in remaining} == {c["id"] for c in kept_candidates}
    assert all(c["action_id"] == kept["id"] for c in remaining)
    assert client.get(f"/api/v1/candidates/{doomed_candidates[0]['id']}").status_code == 404
    assert client.get(f"/api/v1/jobs/{doomed_job_id}").status_code == 404

    stats = client.get(f"/api/v1/projects/{project['id']}/stats").json()
    assert stats["candidates_total"] == len(kept_candidates)
    assert stats["reviewed_total"] == 0

    # Clip files of the deleted search are gone; the other search keeps its clips.
    # Check the recorded storage keys rather than filename prefixes: the shared
    # test storage root can contain stale clip files from earlier tests whose
    # candidate ids were allocated by a separate fresh database.
    for candidate in doomed_candidates:
        key = clip_keys[candidate["id"]]
        assert key and not storage.exists(key)
    for candidate in kept_candidates:
        key = clip_keys[candidate["id"]]
        assert key and storage.exists(key)
    assert client.get(f"/api/v1/candidates/{kept_candidates[0]['id']}/clip").status_code == 200


def test_delete_action_without_jobs(client) -> None:
    project = create_project(client)
    action = create_action(client, project["id"])
    assert client.delete(f"/api/v1/actions/{action['id']}").status_code == 204
    assert client.get(f"/api/v1/projects/{project['id']}/actions").json() == []
    assert client.delete(f"/api/v1/actions/{action['id']}").status_code == 404


def test_queued_job_of_a_deleted_action_is_never_executed(client, worker) -> None:
    project = create_project(client)
    action = create_action(client, project["id"])
    video = upload_video(client, project["id"])
    job = client.post(f"/api/v1/videos/{video['id']}/jobs", json={"action_id": action["id"]}).json()
    assert client.delete(f"/api/v1/actions/{action['id']}").status_code == 204
    assert client.get(f"/api/v1/jobs/{job['id']}").status_code == 404
    assert worker.run_once() is False


def test_delete_action_removes_job_dirs_but_keeps_video_features(client) -> None:
    project = create_project(client)
    action = create_action(client, project["id"])
    video = upload_video(client, project["id"])
    job_id = client.post(
        f"/api/v1/videos/{video['id']}/jobs", json={"action_id": action["id"]}
    ).json()["id"]
    storage = client.app.state.storage
    make_engine_dirs(storage, [job_id], [video["id"]])

    assert client.delete(f"/api/v1/actions/{action['id']}").status_code == 204
    assert not storage.path_for(f"engine/job-{job_id}").exists()
    assert storage.path_for(f"engine/features/video-{video['id']}").is_dir()
