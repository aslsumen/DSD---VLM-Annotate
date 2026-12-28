"""Phase 4: batch progress, progressive candidates and cancel/restart controls."""

from __future__ import annotations

from app import db
from app.models import JobStatus, SearchVideo
from sqlalchemy import select
from tests.test_dataset_export import _search_with_candidates
from tests.test_searches import (
    _create_dev_dataset,
    _job_by_video,
    _launch_search,
    _search_detail,
    _upload_dataset_video,
)


def _job_status(job_id: int) -> JobStatus:
    from app.models import ProcessingJob

    with db.SessionLocal() as session:
        return session.get(ProcessingJob, job_id).status


def test_batch_progress_and_progressive_candidates_while_running(client, worker) -> None:
    dataset = _create_dev_dataset(client, "Progressive")
    for index in range(2):
        _upload_dataset_video(client, dataset["id"], f"clip{index}.mp4")
    search = _launch_search(client, dataset["id"])

    before = _search_detail(client, search["id"])
    assert before["status"] == "queued"
    assert before["total_videos"] == 2 and before["done_videos"] == 0
    assert before["progress"] == 0.0
    assert before["started_at"] is None
    assert before["elapsed_seconds"] == 0.0
    assert client.get(f"/api/v1/searches/{search['id']}/candidates").json() == []

    # Exactly one video finishes: the batch is still active, yet its candidates
    # are already streamed to the review API while the other video is queued.
    assert worker.run_once() is True
    running = _search_detail(client, search["id"])
    assert running["status"] == "running"
    assert running["total_videos"] == 2
    assert running["done_videos"] == 1 and running["queued_videos"] == 1
    assert running["progress"] == 0.5
    assert running["started_at"] is not None
    assert running["elapsed_seconds"] >= 0.0
    jobs_by_video = _job_by_video(search["id"])
    done_video = next(
        video_id for video_id, job_id in jobs_by_video.items() if _job_status(job_id) == JobStatus.succeeded
    )
    ready = client.get(f"/api/v1/searches/{search['id']}/candidates").json()
    assert ready, "the completed video's candidates must be visible before the batch ends"
    assert {row["video_id"] for row in ready} == {done_video}
    # The completed video's job also exposes its stage history while running.
    job = client.get(f"/api/v1/jobs/{jobs_by_video[done_video]}").json()
    assert job["status"] == "succeeded"
    assert job["stages"] is not None and job["stages"]["live"] is None
    assert job["stages"]["plan"] == ["queued", "analyzing", "finalizing", "clips"]

    assert worker.run_once() is True
    final = _search_detail(client, search["id"])
    assert final["status"] == "done"
    assert final["done_videos"] == 2 and final["queued_videos"] == 0
    assert final["progress"] == 1.0
    assert final["elapsed_seconds"] >= running["elapsed_seconds"]
    all_candidates = client.get(f"/api/v1/searches/{search['id']}/candidates").json()
    assert {row["video_id"] for row in all_candidates} == set(jobs_by_video)
    assert len(all_candidates) > len(ready)


def test_search_retry_restarts_all_canceled_videos(client, worker) -> None:
    dataset = _create_dev_dataset(client, "Retry canceled")
    for index in range(2):
        _upload_dataset_video(client, dataset["id"], f"clip{index}.mp4")
    search = _launch_search(client, dataset["id"])
    old_jobs = _job_by_video(search["id"])

    canceled = client.post(f"/api/v1/datasets/{dataset['id']}/searches/{search['id']}/cancel")
    assert canceled.status_code == 200, canceled.text
    body = canceled.json()
    assert body["status"] == "failed" and body["failed_videos"] == 2
    assert all(_job_status(job_id) == JobStatus.canceled for job_id in old_jobs.values())
    retryable = client.post(f"/api/v1/datasets/{dataset['id']}/searches/{search['id']}/retry")
    # The existing search route is the restart entry point for canceled rows.
    assert retryable.status_code == 202, retryable.text
    restarted = retryable.json()
    assert restarted["status"] == "queued"
    assert restarted["queued_videos"] == 2 and restarted["failed_videos"] == 0
    assert restarted["started_at"] is None
    new_jobs = _job_by_video(search["id"])
    assert set(new_jobs.values()).isdisjoint(old_jobs.values())
    assert all(_job_status(job_id) == JobStatus.queued for job_id in new_jobs.values())
    assert all(_job_status(job_id) == JobStatus.canceled for job_id in old_jobs.values())

    assert worker.run_once() is True
    assert worker.run_once() is True
    done = _search_detail(client, search["id"])
    assert done["status"] == "done" and done["done_videos"] == 2
    assert len(client.get(f"/api/v1/searches/{search['id']}/candidates").json()) > 0


def test_partial_cancel_retries_only_canceled_and_keeps_done_candidates(client, worker) -> None:
    dataset = _create_dev_dataset(client, "Retry partial")
    for index in range(2):
        _upload_dataset_video(client, dataset["id"], f"clip{index}.mp4")
    search = _launch_search(client, dataset["id"])
    assert worker.run_once() is True
    jobs = _job_by_video(search["id"])
    done_video = next(
        video_id for video_id, job_id in jobs.items() if _job_status(job_id) == JobStatus.succeeded
    )
    original_done = client.get(f"/api/v1/searches/{search['id']}/candidates").json()
    assert {row["video_id"] for row in original_done} == {done_video}

    canceled = client.post(f"/api/v1/datasets/{dataset['id']}/searches/{search['id']}/cancel")
    assert canceled.status_code == 200, canceled.text
    partial = canceled.json()
    assert partial["status"] == "partial"
    assert partial["done_videos"] == 1 and partial["failed_videos"] == 1

    retried = client.post(f"/api/v1/datasets/{dataset['id']}/searches/{search['id']}/retry")
    assert retried.status_code == 202, retried.text
    restarted = retried.json()
    assert restarted["done_videos"] == 1 and restarted["queued_videos"] == 1
    assert {row["id"] for row in original_done} <= {
        row["id"] for row in client.get(f"/api/v1/searches/{search['id']}/candidates").json()
    }
    assert _job_status(jobs[done_video]) == JobStatus.succeeded
    assert worker.run_once() is True
    done = _search_detail(client, search["id"])
    assert done["status"] == "done" and done["done_videos"] == 2
    kept = {row["id"] for row in client.get(f"/api/v1/searches/{search['id']}/candidates").json()}
    assert {row["id"] for row in original_done} <= kept


def test_job_retry_accepts_a_canceled_job_and_reopens_its_search(client, worker) -> None:
    dataset = _create_dev_dataset(client, "Retry job")
    _upload_dataset_video(client, dataset["id"], "one.mp4")
    search = _launch_search(client, dataset["id"])
    job_id = next(iter(_job_by_video(search["id"]).values()))
    canceled = client.post(f"/api/v1/jobs/{job_id}/cancel")
    assert canceled.status_code == 200 and canceled.json()["status"] == "canceled"
    assert _search_detail(client, search["id"])["status"] == "failed"

    retried = client.post(f"/api/v1/jobs/{job_id}/retry")
    assert retried.status_code == 202, retried.text
    assert retried.json()["status"] == "queued"
    reopened = _search_detail(client, search["id"])
    assert reopened["status"] == "queued"
    assert reopened["queued_videos"] == 1 and reopened["failed_videos"] == 0
    with db.SessionLocal() as session:
        row = session.scalar(select(SearchVideo).where(SearchVideo.search_id == search["id"]))
        assert row.status.value == "queued" and row.error_message is None
    assert worker.run_once() is True
    done = _search_detail(client, search["id"])
    assert done["status"] == "done" and done["done_videos"] == 1
    assert _job_status(job_id) == JobStatus.succeeded


def test_canceled_export_job_can_be_restarted(client, worker) -> None:
    dataset, _search, candidates = _search_with_candidates(client, worker)
    reviewed = client.put(
        f"/api/v1/candidates/{candidates[0]['id']}/annotation",
        json={"verdict": "true_positive"},
    )
    assert reviewed.status_code == 200
    created = client.post(
        f"/api/v1/datasets/{dataset['id']}/exports",
        json={"include_unreviewed": True, "format": "thumos"},
    )
    assert created.status_code == 202, created.text
    export_id, job_id = created.json()["export"]["id"], created.json()["job"]["id"]
    canceled = client.post(f"/api/v1/jobs/{job_id}/cancel")
    assert canceled.status_code == 200 and canceled.json()["status"] == "canceled"
    export = client.get(f"/api/v1/exports/{export_id}").json()
    assert export["status"] == "failed" and export["format"] == "thumos"

    retried = client.post(f"/api/v1/jobs/{job_id}/retry")
    assert retried.status_code == 202, retried.text
    assert retried.json()["status"] == "queued"
    assert client.get(f"/api/v1/exports/{export_id}").json()["status"] == "queued"
    assert worker.run_once() is True
    ready = client.get(f"/api/v1/exports/{export_id}").json()
    assert ready["status"] == "ready" and ready["item_count"] == len(candidates)
    assert ready["has_file"] is True


def test_elapsed_seconds_uses_only_currently_linked_jobs_after_retry(client, worker) -> None:
    from datetime import timedelta

    from app.models import ProcessingJob

    dataset = _create_dev_dataset(client, "Elapsed after retry")
    _upload_dataset_video(client, dataset["id"], "one.mp4")
    search = _launch_search(client, dataset["id"])
    old_job_id = next(iter(_job_by_video(search["id"]).values()))

    assert client.post(f"/api/v1/jobs/{old_job_id}/cancel").status_code == 200
    assert client.post(f"/api/v1/datasets/{dataset['id']}/searches/{search['id']}/retry").status_code == 202
    assert worker.run_once() is True

    new_job_id = next(iter(_job_by_video(search["id"]).values()))
    assert new_job_id != old_job_id
    with db.SessionLocal() as session:
        old_job = session.get(ProcessingJob, old_job_id)
        new_job = session.get(ProcessingJob, new_job_id)
        assert new_job.started_at is not None and new_job.finished_at is not None
        old_job.started_at = new_job.started_at - timedelta(minutes=10)
        new_job.finished_at = new_job.started_at + timedelta(seconds=12)
        session.commit()

    detail = _search_detail(client, search["id"])
    assert detail["elapsed_seconds"] == 12.0
