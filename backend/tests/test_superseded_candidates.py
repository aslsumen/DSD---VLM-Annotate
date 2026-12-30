"""Issue #151: a search shows each prediction once, whatever happened to earlier attempts."""

from __future__ import annotations

import io
import json
import sqlite3
import zipfile
from contextlib import closing
from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from app import db
from app.adapters import ProposedInterval
from app.models import (
    Annotation,
    Candidate,
    ClipStatus,
    JobStatus,
    PendingDeletion,
    ProcessingJob,
    SearchVideo,
    SearchVideoStatus,
    utcnow,
)
from app.services import pipeline
from app.services.media import MediaError
from sqlalchemy import select, update
from tests.test_searches import (
    _create_dev_dataset,
    _job_by_video,
    _launch_search,
    _search_detail,
    _upload_dataset_video,
)

A, B, C = (1.0, 4.0), (6.0, 9.0), (12.0, 15.0)


class FixedAdapter:
    name, version = "mock", "fixed"

    def __init__(self) -> None:
        self.intervals = [A, B]

    def propose(self, request):
        return [ProposedInterval(start, end, 0.9, "") for start, end in self.intervals]


@pytest.fixture
def adapter(monkeypatch) -> FixedAdapter:
    fixed = FixedAdapter()
    monkeypatch.setattr("app.worker.get_adapter", lambda name, cfg: fixed)
    return fixed


@pytest.fixture
def at_clip(monkeypatch, extractor):
    """Run ``action`` once, while the worker is cutting its n-th preview clip."""

    def install(number: int, action) -> None:
        original, calls = extractor.extract, []

        def extract(source, destination, start, end):
            calls.append(destination)
            if len(calls) == number:
                action()
            return original(source, destination, start, end)

        monkeypatch.setattr(extractor, "extract", extract)

    return install


def _start(client, videos: int = 1) -> tuple[str, int]:
    dataset = _create_dev_dataset(client, "Superseded")
    for index in range(videos):
        _upload_dataset_video(client, dataset["id"], f"clip{index}.mp4")
    search = _launch_search(client, dataset["id"])
    return f"/api/v1/datasets/{dataset['id']}/searches/{search['id']}", search["id"]


def _post(client, url: str) -> dict:
    response = client.post(url)
    assert response.status_code in (200, 202), response.text
    return response.json()


def _listed(client, search_id: int) -> list[dict]:
    return client.get(f"/api/v1/searches/{search_id}/candidates").json()


def _intervals(rows: list[dict]) -> list[tuple[float, float]]:
    return [(row["start_seconds"], row["end_seconds"]) for row in rows]


def _review(client, candidate_id: int, verdict: str = "true_positive", **extra) -> dict:
    response = client.put(
        f"/api/v1/candidates/{candidate_id}/annotation", json={"verdict": verdict, **extra}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _assert_current(client, search_id: int, count: int) -> list[dict]:
    """Every read agrees, every row belongs to the owning job and has its preview."""
    rows, detail = _listed(client, search_id), _search_detail(client, search_id)
    owners = _job_by_video(search_id)
    assert len(rows) == count
    assert detail["candidates_total"] == count
    assert detail["reviewed_total"] == sum(row["annotation"] is not None for row in rows)
    assert all(row["job_id"] == owners[row["video_id"]] for row in rows)
    assert {row["clip_status"] for row in rows} <= {"ready"}
    stats = {row["total"] for row in client.get("/api/v1/datasets/stats").json()}
    assert stats == {count}
    for owner in set(owners.values()):
        ranks = [row["rank"] for row in rows if row["job_id"] == owner]
        assert sorted(ranks) == list(range(1, len(ranks) + 1))
    return rows


def _files(app) -> set[str]:
    root = app.state.storage.path_for("clips")
    return {f"clips/{path.name}" for path in root.glob("*")} if root.exists() else set()


def _clip_keys() -> set[str]:
    with db.SessionLocal() as session:
        return set(session.scalars(select(Candidate.clip_storage_key)))


def test_retry_after_a_cancel_during_extraction_shows_each_prediction_once(
    client, worker, adapter, at_clip, app
) -> None:
    url, search_id = _start(client)
    seen: list[list[str]] = []

    def cancel() -> None:
        seen.append([row["clip_status"] for row in _listed(client, search_id)])
        _post(client, f"{url}/cancel")

    before = _files(app)
    at_clip(2, cancel)
    assert worker.run_once()
    assert seen == [["ready", "pending"]]
    old_job = next(iter(_job_by_video(search_id).values()))
    old_ids = {row["id"] for row in _listed(client, search_id)}
    with db.SessionLocal() as session:
        assert session.get(ProcessingJob, old_job).status is JobStatus.canceled

    restarted = _post(client, f"{url}/retry")
    assert restarted["candidates_total"] == 0
    assert _listed(client, search_id) == []

    assert worker.run_once()
    rows = _assert_current(client, search_id, 2)
    assert _intervals(rows) == [A, B]
    assert old_ids.isdisjoint(row["id"] for row in rows)
    assert _search_detail(client, search_id)["status"] == "done"
    assert client.get(f"/api/v1/jobs/{old_job}/candidates").json() == []
    # The preview of the replaced candidate and the file of the late worker are gone.
    worker.run_once()
    assert _files(app) - before == _clip_keys()
    with db.SessionLocal() as session:
        assert session.scalars(select(PendingDeletion)).all() == []


def test_a_late_worker_cannot_bring_its_candidates_back(client, worker, adapter, at_clip, app) -> None:
    """The old worker is still cutting a clip when the replacement has already finished."""
    url, search_id = _start(client)

    def cancel_retry_and_finish() -> None:
        _post(client, f"{url}/cancel")
        _post(client, f"{url}/retry")
        assert worker.run_once()

    before = _files(app)
    at_clip(2, cancel_retry_and_finish)
    assert worker.run_once()
    assert _intervals(_assert_current(client, search_id, 2)) == [A, B]
    worker.run_once()
    assert _files(app) - before == _clip_keys()


def test_repeated_interruptions_do_not_accumulate(
    client, worker, adapter, monkeypatch, extractor
) -> None:
    url, search_id = _start(client)
    original = extractor.extract
    for _ in range(3):
        def cancel(*args):
            _post(client, f"{url}/cancel")
            return original(*args)

        monkeypatch.setattr(extractor, "extract", cancel)
        assert worker.run_once()
        _post(client, f"{url}/retry")
    monkeypatch.setattr(extractor, "extract", original)
    assert worker.run_once()
    assert _intervals(_assert_current(client, search_id, 2)) == [A, B]


@pytest.mark.parametrize("restart", ["search", "job", "lease"])
def test_reviews_survive_every_kind_of_restart(client, worker, adapter, at_clip, restart) -> None:
    """Same id, decision, correction and ETag: an open review tab keeps working."""
    url, search_id = _start(client)
    saved: list[dict] = []

    def review_then_stop() -> None:
        first, second = _listed(client, search_id)
        saved.append(_review(client, first["id"], corrected_start_seconds=1.5,
                             corrected_end_seconds=3.5, note="checked"))
        # B has no preview yet: the next attempt must cut it.
        saved.append(_review(client, second["id"], "false_positive"))
        if restart == "lease":
            with db.SessionLocal() as session:
                session.execute(update(ProcessingJob).values(updated_at=utcnow() - timedelta(hours=1)))
                session.commit()
                assert pipeline.reap_stale_jobs(session, 60) == 1
        else:
            _post(client, f"{url}/cancel")

    at_clip(2, review_then_stop)
    assert worker.run_once()
    if restart == "search":
        waiting = _post(client, f"{url}/retry")
        # The decisions stay visible while the new attempt waits.
        assert (waiting["candidates_total"], waiting["reviewed_total"]) == (2, 2)
    elif restart == "job":
        _post(client, f"/api/v1/jobs/{saved[0]['job_id']}/retry")
    assert worker.run_once()

    rows = _assert_current(client, search_id, 2)
    for row, old in zip(rows, saved, strict=True):
        assert (row["id"], row["annotation"]) == (old["id"], old["annotation"])
    tag = f'"{saved[0]["review_version"]}"'
    kept = client.put(
        f"/api/v1/candidates/{saved[0]['id']}/annotation",
        json={"verdict": "false_positive"}, headers={"If-Match": tag},
    )
    assert kept.status_code == 200, kept.text


def test_a_reviewed_prediction_the_new_attempt_does_not_repeat_is_kept(
    client, worker, adapter, at_clip
) -> None:
    url, search_id = _start(client)
    reviewed: list[int] = []

    def review_then_cancel() -> None:
        reviewed.append(_listed(client, search_id)[1]["id"])
        _review(client, reviewed[0])
        _post(client, f"{url}/cancel")

    at_clip(2, review_then_cancel)
    assert worker.run_once()
    _post(client, f"{url}/retry")
    adapter.intervals = [A, C]
    assert worker.run_once()
    rows = _assert_current(client, search_id, 3)
    assert _intervals(rows) == [A, B, C]
    assert rows[1]["id"] == reviewed[0] and rows[1]["annotation"]["verdict"] == "true_positive"


@pytest.mark.parametrize("restart", ["search", "job"])
def test_export_tracks_the_attempt_that_predicted_each_interval(
    client, worker, adapter, at_clip, restart
) -> None:
    url, search_id = _start(client)
    original_job = next(iter(_job_by_video(search_id).values()))
    adapter.version = "model-v1"

    def interrupt() -> None:
        for row in _listed(client, search_id):
            _review(client, row["id"])
        _post(client, f"{url}/cancel")

    at_clip(2, interrupt)
    assert worker.run_once()
    retry = url if restart == "search" else f"/api/v1/jobs/{original_job}"
    _post(client, f"{retry}/retry")
    adapter.version = "model-v2"
    adapter.intervals = [A, C]
    assert worker.run_once()
    current_job = next(iter(_job_by_video(search_id).values()))
    assert (current_job != original_job) == (restart == "search")
    _assert_current(client, search_id, 3)

    # A was predicted again. B survives only because it was reviewed.
    dataset_url = url.split("/searches/")[0]
    created = client.post(f"{dataset_url}/exports", json={})
    assert created.status_code == 202, created.text
    export = created.json()["export"]
    assert worker.run_once()
    download = client.get(f"/api/v1/exports/{export['id']}/download")
    assert download.status_code == 200
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        items = json.loads(archive.read("manifest.json"))["items"]
    repeated, retained = items
    for item, interval, producer, version in (
        (repeated, A, current_job, "model-v2"),
        (retained, B, original_job, "model-v1"),
    ):
        assert item["proposal"]["start_seconds"] == interval[0]
        assert item["job"] == {"id": producer, "adapter_name": "mock", "adapter_version": version}
        assert item["provenance"]["adapter_version"] == version
        assert item["provenance"]["mock"] is True


def test_retry_leaves_completed_videos_alone(client, worker, adapter) -> None:
    url, search_id = _start(client, videos=2)
    assert worker.run_once()
    done = _listed(client, search_id)
    _review(client, done[0]["id"])
    done = _listed(client, search_id)
    _post(client, f"{url}/cancel")
    _post(client, f"{url}/retry")
    assert _listed(client, search_id) == done
    assert worker.run_once()
    rows = _assert_current(client, search_id, 4)
    assert [row for row in rows if row["video_id"] == done[0]["video_id"]] == done


def test_a_failed_preview_is_cut_again_for_a_reviewed_candidate(
    client, worker, adapter, monkeypatch, extractor
) -> None:
    url, search_id = _start(client)
    original = extractor.extract

    def fail(*args):
        rows = _listed(client, search_id)
        if rows[0]["clip_status"] == "failed":  # A failed; stop while B is being cut
            _review(client, rows[0]["id"])
            _post(client, f"{url}/cancel")
        raise MediaError("CLIP_EXTRACTION_FAILED", "synthetic")

    monkeypatch.setattr(extractor, "extract", fail)
    assert worker.run_once()
    monkeypatch.setattr(extractor, "extract", original)
    _post(client, f"{url}/retry")
    assert worker.run_once()
    rows = _assert_current(client, search_id, 2)
    assert rows[0]["annotation"] is not None and rows[0]["clip_error"] is None


@pytest.mark.parametrize("damage", ["missing", "empty"])
def test_retry_recuts_unavailable_ready_preview(client, worker, adapter, at_clip, app, damage):
    url, search_id = _start(client)

    def interrupt():
        _review(client, _listed(client, search_id)[0]["id"])
        _post(client, f"{url}/cancel")

    at_clip(2, interrupt)
    assert worker.run_once()
    original = _listed(client, search_id)[0]
    with db.SessionLocal() as session:
        key = session.get(Candidate, original["id"]).clip_storage_key
    storage = app.state.storage
    if damage == "missing":
        storage.delete(key)
    else:
        storage.path_for(key).write_bytes(b"")

    _post(client, f"{url}/retry")
    assert worker.run_once()
    worker.run_once()  # Drain the obsolete key.
    row = _assert_current(client, search_id, 2)[0]
    assert (row["id"], row["annotation"]) == (original["id"], original["annotation"])
    clip = client.get(f"/api/v1/candidates/{row['id']}/clip")
    assert clip.status_code == 200 and clip.content
    assert not storage.exists(key)


def test_cancel_before_replacement_runs_leaves_no_pending_preview(
    client, worker, adapter, at_clip
):
    url, search_id = _start(client)

    def interrupt():
        for row in _listed(client, search_id):
            _review(client, row["id"])
        _post(client, f"{url}/cancel")

    at_clip(2, interrupt)
    assert worker.run_once()
    first, second = _listed(client, search_id)
    assert (first["clip_status"], second["clip_status"]) == ("ready", "failed")
    # Also handle rows left pending by an older worker.
    with db.SessionLocal() as session:
        session.get(Candidate, second["id"]).clip_status = ClipStatus.pending
        session.commit()
    _post(client, f"{url}/retry")
    _post(client, f"{url}/cancel")
    assert not worker.run_once()
    kept, interrupted = _listed(client, search_id)
    assert kept["clip_status"] == "ready"
    assert interrupted["clip_status"] == "failed"
    assert "interrupted" in interrupted["clip_error"]
    _post(client, f"{url}/retry")
    assert worker.run_once()
    recovered = _assert_current(client, search_id, 2)[1]
    assert recovered["annotation"] == second["annotation"]
    assert recovered["clip_error"] is None


@pytest.mark.parametrize("exhausted", [True, False])
def test_worker_loss_only_fails_previews_on_the_final_attempt(
    client, worker, adapter, at_clip, exhausted
):
    _, search_id = _start(client)

    def lose_lease():
        with db.SessionLocal() as session:
            session.execute(
                update(ProcessingJob).values(
                    updated_at=utcnow() - timedelta(hours=1),
                    max_attempts=1 if exhausted else 2,
                )
            )
            session.commit()
            assert pipeline.reap_stale_jobs(session, 60) == 1

    at_clip(2, lose_lease)
    assert worker.run_once()
    first, second = _listed(client, search_id)
    assert first["clip_status"] == "ready"
    assert second["clip_status"] == ("failed" if exhausted else "pending")


def test_diagnostics_error_rolls_back_replacement(client, worker, adapter, at_clip, app):
    url, search_id = _start(client)

    def interrupt():
        _review(client, _listed(client, search_id)[1]["id"])
        _post(client, f"{url}/cancel")

    at_clip(2, interrupt)
    assert worker.run_once()
    before = _listed(client, search_id)
    files = _files(app)
    job_id = before[0]["job_id"]
    _post(client, f"/api/v1/jobs/{job_id}/retry")
    adapter.intervals = [A, C]
    adapter.last_diagnostics = {"provider_raw_count": "unknown"}
    assert worker.run_once()
    with db.SessionLocal() as session:
        job = session.get(ProcessingJob, job_id)
        assert job.error_code == "JOB_FAILED"
        assert "unknown" in job.error_message
        assert session.scalar(select(PendingDeletion)) is None
    assert _listed(client, search_id) == before
    assert _files(app) == files


def _older_attempt(client, search_id: int, *, reviewed: tuple = ()) -> dict[tuple, int]:
    """What the previous build left behind: a canceled job that still owns candidates."""
    with db.SessionLocal() as session:
        link = session.scalar(select(SearchVideo).where(SearchVideo.search_id == search_id))
        job = ProcessingJob(
            kind="candidate_proposal", status=JobStatus.canceled, video_id=link.video_id,
            adapter_name="mock", adapter_version="old",
        )
        session.add(job)
        session.flush()
        rows = [
            Candidate(
                job_id=job.id, search_id=search_id, video_id=link.video_id, rank=rank,
                proposal_job_id=job.id, proposal_adapter_name=job.adapter_name,
                proposal_adapter_version=job.adapter_version, score=0.15, model_notes="old attempt",
                start_seconds=start, end_seconds=end, preview_start_seconds=start,
                preview_end_seconds=end, clip_status=ClipStatus.pending,
            )
            for rank, (start, end) in enumerate((A, B, C), start=1)
        ]
        session.add_all(rows)
        session.commit()
        ids = {(row.start_seconds, row.end_seconds): row.id for row in rows}
    for interval in reviewed:
        _review(client, ids[interval])
    return ids


def test_the_worker_repairs_duplicates_left_by_older_builds(client, worker, adapter) -> None:
    _url, search_id = _start(client)
    assert worker.run_once()
    old = _older_attempt(client, search_id, reviewed=(B, C))
    assert len(_listed(client, search_id)) == 5

    with db.SessionLocal() as session:
        assert pipeline.reconcile_search_state(session) == 1
    rows = _listed(client, search_id)
    assert _intervals(rows) == [A, B, C]
    # Reviewed rows win over their unreviewed copy, and take its preview.
    assert [row["id"] for row in rows[1:]] == [old[B], old[C]]
    assert [row["clip_status"] for row in rows] == ["ready", "ready", "failed"]
    assert "interrupted" in rows[2]["clip_error"]
    assert (rows[1]["score"], rows[1]["model_notes"]) == (0.9, "")
    assert (rows[2]["score"], rows[2]["model_notes"]) == (0.15, "old attempt")
    assert {row["job_id"] for row in rows} == set(_job_by_video(search_id).values())
    assert _search_detail(client, search_id)["reviewed_total"] == 2
    clip = client.get(f"/api/v1/candidates/{old[B]}/clip")
    assert clip.status_code == 200

    with db.SessionLocal() as session:
        repeated = session.get(Candidate, old[B])
        retained = session.get(Candidate, old[C])
        assert repeated.proposal_job_id == repeated.job_id
        assert repeated.proposal_adapter_version == adapter.version
        assert retained.proposal_job_id != retained.job_id
        assert retained.proposal_adapter_version == "old"
        assert pipeline.reconcile_search_state(session) == 0


@pytest.mark.parametrize("current_available", [True, False])
def test_repair_checks_both_files_before_discarding_a_copy(
    client, worker, adapter, app, current_available
):
    _, search_id = _start(client)
    assert worker.run_once()
    current = _listed(client, search_id)[0]
    old = _older_attempt(client, search_id, reviewed=(A,))
    storage = app.state.storage
    with db.SessionLocal() as session:
        key = session.get(Candidate, current["id"]).clip_storage_key
        stale = session.get(Candidate, old[A])
        stale.clip_status = ClipStatus.ready
        stale.clip_storage_key = f"clips/{old[A]}-missing.mp4"
        session.commit()
    if not current_available:
        storage.delete(key)

    assert not worker.run_once()  # Repair and garbage collection on the same tick.
    retained = _listed(client, search_id)[0]
    assert retained["id"] == old[A] and retained["annotation"] is not None
    clip = client.get(f"/api/v1/candidates/{old[A]}/clip")
    if current_available:
        assert storage.exists(key)
        assert retained["clip_status"] == "ready"
        assert clip.status_code == 200 and clip.content
    else:
        assert retained["clip_status"] == "failed"
        assert clip.status_code == 404


def test_repair_defers_on_storage_error(client, worker, adapter, app, monkeypatch):
    _, search_id = _start(client)
    assert worker.run_once()
    old = _older_attempt(client, search_id, reviewed=(A,))
    before = _listed(client, search_id)
    storage = app.state.storage

    def unavailable(key):
        raise OSError("Temporary storage outage")

    with db.SessionLocal() as session:
        with monkeypatch.context() as patch:
            patch.setattr(storage, "path_for", unavailable)
            assert pipeline.reconcile_search_state(session, storage) == 0
        assert _listed(client, search_id) == before
        assert session.scalar(select(PendingDeletion)) is None
        assert pipeline.reconcile_search_state(session, storage) == 1
    assert client.get(f"/api/v1/candidates/{old[A]}/clip").status_code == 200


def test_the_repair_never_deletes_a_decision(client, worker, adapter) -> None:
    """Both copies were reviewed: keep both rather than choose for the reviewers."""
    _url, search_id = _start(client)
    assert worker.run_once()
    _review(client, _listed(client, search_id)[0]["id"], "false_positive")
    _older_attempt(client, search_id, reviewed=(A,))
    with db.SessionLocal() as session:
        pipeline.reconcile_search_state(session)
        assert len(session.scalars(select(Annotation)).all()) == 2
    assert _intervals(_listed(client, search_id)) == [A, A, B]


@pytest.mark.parametrize("stale_row", [None, SearchVideoStatus.done, SearchVideoStatus.failed])
@pytest.mark.parametrize("status", [SearchVideoStatus.queued, SearchVideoStatus.running])
def test_the_repair_does_not_touch_an_active_video(
    client, worker, adapter, status, stale_row
) -> None:
    """Not even when the row wrongly says that the video has settled."""
    _url, search_id = _start(client)
    _older_attempt(client, search_id)
    before = _listed(client, search_id)
    with db.SessionLocal() as session:
        job_status = JobStatus(status.value)
        session.execute(
            update(ProcessingJob)
            .where(ProcessingJob.id.in_(select(SearchVideo.job_id)))
            .values(status=job_status)
        )
        session.execute(update(SearchVideo).values(status=stale_row or status))
        session.commit()
        pipeline.reconcile_search_state(session)
        assert session.scalar(select(SearchVideo.status)) == status
    assert _listed(client, search_id) == before


def test_migration_snapshots_existing_predictions(
    client, worker, adapter, settings, tmp_path, monkeypatch
) -> None:
    _, search_id = _start(client)
    assert worker.run_once()
    candidate = _listed(client, search_id)[0]
    _review(client, candidate["id"])
    # Exercise both directions on an isolated copy with real jobs and decisions.
    database = tmp_path / "provenance.db"
    with db.engine.connect() as source, closing(sqlite3.connect(database)) as target:
        source.connection.driver_connection.backup(target)
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{database}")
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    command.stamp(config, "d7b1a5c9e342")
    command.downgrade(config, "a6d9c3e71b42")
    command.upgrade(config, "d7b1a5c9e342")
    with closing(sqlite3.connect(database)) as conn:
        row = conn.execute(
            "SELECT proposal_job_id, proposal_adapter_name, proposal_adapter_version "
            "FROM candidates JOIN annotations ON annotations.candidate_id = candidates.id "
            "WHERE candidates.id = ?", (candidate["id"],)
        ).fetchone()
        assert row == (candidate["job_id"], "mock", adapter.version)
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
