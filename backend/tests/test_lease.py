"""Heartbeat lease: reaping, fencing, cancel of running jobs, worker heartbeat thread."""

from __future__ import annotations

import threading
import time
from datetime import timedelta

from app import db
from app.adapters import ProposedInterval
from app.models import (
    Candidate,
    DatasetExport,
    ExportStatus,
    JobKind,
    JobStatus,
    ProcessingJob,
)
from app.services.pipeline import (
    _now,
    cancel_job,
    claim_next_job,
    heartbeat,
    reap_stale_jobs,
)
from sqlalchemy import select, update
from tests.conftest import create_action, create_project, upload_video


def _queued_job(client) -> int:
    project = create_project(client)
    action = create_action(client, project["id"])
    video = upload_video(client, project["id"])
    response = client.post(f"/api/v1/videos/{video['id']}/jobs", json={"action_id": action["id"]})
    return response.json()["id"]


def _patch(job_id: int, **values) -> None:
    with db.SessionLocal() as other:
        other.execute(update(ProcessingJob).where(ProcessingJob.id == job_id).values(**values))
        other.commit()


def _row(job_id: int) -> ProcessingJob:
    with db.SessionLocal() as other:
        return other.get(ProcessingJob, job_id)


def _claim_and_age(job_id: int, seconds: float = 100.0) -> None:
    with db.SessionLocal() as session:
        assert claim_next_job(session).id == job_id
    _patch(job_id, updated_at=_now() - timedelta(seconds=seconds))


# --------------------------------------------------------------------------- #
# Reaper
# --------------------------------------------------------------------------- #


def test_stale_running_job_is_requeued_and_claimable_again(client) -> None:
    job_id = _queued_job(client)
    _claim_and_age(job_id)

    with db.SessionLocal() as session:
        assert reap_stale_jobs(session, stale_after_seconds=30) == 1
    row = _row(job_id)
    assert row.status == JobStatus.queued
    assert row.error_code == "WORKER_LOST"
    assert row.error_message == "worker stopped heart-beating; requeued"
    assert row.attempts == 1

    with db.SessionLocal() as session:
        claimed = claim_next_job(session)
        assert (claimed.id, claimed.attempts) == (job_id, 2)


def test_fresh_running_job_is_not_reaped(client) -> None:
    job_id = _queued_job(client)
    _claim_and_age(job_id, seconds=1.0)
    with db.SessionLocal() as session:
        assert reap_stale_jobs(session, stale_after_seconds=30) == 0
    assert _row(job_id).status == JobStatus.running


def test_stale_job_with_exhausted_attempts_fails_with_its_export(client) -> None:
    project_id = create_project(client)["id"]
    with db.SessionLocal() as session:
        export = DatasetExport(project_id=project_id, status=ExportStatus.queued)
        session.add(export)
        session.flush()
        job = ProcessingJob(
            kind=JobKind.dataset_export,
            project_id=project_id,
            export_id=export.id,
            available_at=_now(),
        )
        session.add(job)
        session.commit()
        export_id = job.id
    _claim_and_age(export_id)
    # onupdate would refresh updated_at, so re-age it in the same statement
    _patch(
        export_id,
        attempts=_row(export_id).max_attempts,
        updated_at=_now() - timedelta(seconds=100),
    )

    with db.SessionLocal() as session:
        assert reap_stale_jobs(session, stale_after_seconds=30) == 1
        row = session.get(ProcessingJob, export_id)
        assert (row.status, row.error_code) == (JobStatus.failed, "WORKER_LOST")
        assert row.finished_at is not None
        export = session.get(DatasetExport, row.export_id)
        assert export.status == ExportStatus.failed
        assert "heart-beating" in export.error_message


def test_reap_uses_the_given_clock(client) -> None:
    job_id = _queued_job(client)
    _claim_and_age(job_id, seconds=0.0)
    with db.SessionLocal() as session:
        assert reap_stale_jobs(session, 30, now=_now() + timedelta(seconds=10)) == 0
        assert reap_stale_jobs(session, 30, now=_now() + timedelta(seconds=60)) == 1


# --------------------------------------------------------------------------- #
# Heartbeat / fencing token
# --------------------------------------------------------------------------- #


def test_heartbeat_true_while_owned_false_after_cancel_or_reclaim(client) -> None:
    job_id = _queued_job(client)
    with db.SessionLocal() as session:
        attempts = claim_next_job(session).attempts
    _patch(job_id, updated_at=_now() - timedelta(seconds=100))

    with db.SessionLocal() as session:
        assert heartbeat(session, job_id, attempts) is True
    assert _row(job_id).updated_at > _now() - timedelta(seconds=10)

    with db.SessionLocal() as session:
        assert heartbeat(session, job_id, attempts + 1) is False  # another claim bumped attempts

    with db.SessionLocal() as session:
        cancel_job(session, session.get(ProcessingJob, job_id))
        assert heartbeat(session, job_id, attempts) is False


def test_cancel_endpoint_accepts_running_and_still_rejects_finished(client) -> None:
    job_id = _queued_job(client)
    _claim_and_age(job_id, seconds=0.0)
    response = client.post(f"/api/v1/jobs/{job_id}/cancel")
    assert response.status_code == 200
    assert response.json()["status"] == "canceled"
    assert _row(job_id).finished_at is not None

    again = client.post(f"/api/v1/jobs/{job_id}/cancel")
    assert again.status_code == 409
    assert again.json()["code"] == "JOB_NOT_CANCELABLE"


# --------------------------------------------------------------------------- #
# Worker: canceled / reclaimed mid-run, heartbeat keeps long jobs alive
# --------------------------------------------------------------------------- #


class HookAdapter:
    name = "mock"
    version = "test-hook"
    requires_gpu = False

    def __init__(self, hook) -> None:
        self._hook = hook

    def is_available(self) -> bool:
        return True

    def propose(self, request):
        self._hook()
        if request.progress:
            request.progress(0.5)
        return [ProposedInterval(1.0, 4.0, 0.9, "x")]


def _run_with(worker, monkeypatch, hook) -> None:
    monkeypatch.setattr("app.worker.get_adapter", lambda name, cfg: HookAdapter(hook))
    assert worker.run_once() is True


def _candidates(job_id: int) -> int:
    with db.SessionLocal() as other:
        video_id = other.get(ProcessingJob, job_id).video_id
        return len(other.scalars(select(Candidate).where(Candidate.video_id == video_id)).all())


def test_cancel_during_run_drops_result(client, worker, monkeypatch) -> None:
    job_id = _queued_job(client)
    _run_with(
        worker,
        monkeypatch,
        lambda: _patch(job_id, status=JobStatus.canceled, finished_at=_now()),
    )
    row = _row(job_id)
    assert row.status == JobStatus.canceled
    assert row.attempts == 1
    assert _candidates(job_id) == 0


def test_action_deleted_during_run_drops_result_cleanly(client, worker, monkeypatch, caplog) -> None:
    """Deleting the prompt removes the running job; the worker drops its result without errors."""
    job_id = _queued_job(client)
    with db.SessionLocal() as other:
        action_id = other.get(ProcessingJob, job_id).action_id

    def delete_action_mid_run() -> None:
        assert client.delete(f"/api/v1/actions/{action_id}").status_code == 204

    with caplog.at_level("INFO"):
        _run_with(worker, monkeypatch, delete_action_mid_run)
    with db.SessionLocal() as other:
        assert other.get(ProcessingJob, job_id) is None
        assert other.scalars(select(Candidate).where(Candidate.job_id == job_id)).all() == []
    assert not [record for record in caplog.records if record.levelname == "ERROR"]
    assert any("result dropped" in record.getMessage() for record in caplog.records)


def test_stale_worker_after_reclaim_does_not_overwrite(client, worker, monkeypatch) -> None:
    job_id = _queued_job(client)
    _run_with(worker, monkeypatch, lambda: _patch(job_id, attempts=2, progress=0.0))
    row = _row(job_id)
    assert (row.status, row.attempts, row.progress) == (JobStatus.running, 2, 0.0)
    assert _candidates(job_id) == 0


def test_heartbeat_keeps_a_long_silent_job_alive(
    client, settings, app, probe, extractor, monkeypatch
) -> None:
    from app.worker import JobWorker

    job_id = _queued_job(client)
    fast = settings.model_copy(update={"worker_heartbeat_seconds": 0.05})
    worker = JobWorker(fast, storage=app.state.storage, probe=probe, extractor=extractor)
    reaped: list[int] = []

    def long_silent_step() -> None:
        # No progress ticks for 10x the stale window; only the heartbeat thread touches the row.
        for _ in range(10):
            time.sleep(0.05)
            with db.SessionLocal() as other:
                reaped.append(reap_stale_jobs(other, stale_after_seconds=0.15))

    _run_with(worker, monkeypatch, long_silent_step)
    assert reaped == [0] * 10
    row = _row(job_id)
    assert (row.status, row.attempts) == (JobStatus.succeeded, 1)
    assert _candidates(job_id) == 1


def test_reaper_runs_before_claim_in_run_once(client, settings, app, probe, extractor) -> None:
    from app.worker import JobWorker

    job_id = _queued_job(client)
    _claim_and_age(job_id)
    fast = settings.model_copy(update={"worker_heartbeat_seconds": 0.05})
    worker = JobWorker(fast, storage=app.state.storage, probe=probe, extractor=extractor)
    assert worker.run_once() is True  # reaps, then re-claims and completes
    row = _row(job_id)
    assert (row.status, row.attempts) == (JobStatus.succeeded, 2)


def test_engine_owns_most_of_the_progress_bar(client, worker, monkeypatch) -> None:
    job_id = _queued_job(client)
    seen: list[float] = []

    class Reporting(HookAdapter):
        def propose(self, request):
            for fraction in (0.0, 0.5, 1.0):
                request.progress(fraction)
                seen.append(_row(job_id).progress)
            return [ProposedInterval(1.0, 4.0, 0.9, "x")]

    monkeypatch.setattr("app.worker.get_adapter", lambda name, cfg: Reporting(lambda: None))
    assert worker.run_once() is True
    assert seen == [0.05, 0.45, 0.85]  # engine: 0.05 -> 0.85; clips and rows share the rest
    assert _row(job_id).progress == 1.0


def _queued_export(client) -> int:
    project_id = create_project(client)["id"]
    with db.SessionLocal() as session:
        export = DatasetExport(project_id=project_id, status=ExportStatus.queued)
        session.add(export)
        session.flush()
        job = ProcessingJob(
            kind=JobKind.dataset_export,
            project_id=project_id,
            export_id=export.id,
            available_at=_now(),
        )
        session.add(job)
        session.commit()
        return job.id


def test_export_lane_claims_export_while_proposal_runs(client, worker) -> None:
    from app.worker import CPU_LANE_KINDS, GPU_LANE_KINDS, JobWorker

    proposal_id = _queued_job(client)  # queued first: FIFO alone would hand it out first
    export_job_id = _queued_export(client)

    with db.SessionLocal() as session:
        assert claim_next_job(session, kinds=GPU_LANE_KINDS).id == proposal_id  # GPU lane busy now
        assert claim_next_job(session, kinds=GPU_LANE_KINDS) is None  # never takes the export

    cpu = JobWorker(
        worker.settings,
        storage=worker.storage,
        probe=worker.probe,
        extractor=worker.extractor,
        kinds=CPU_LANE_KINDS,
    )
    assert cpu.run_once() is True
    # It ran: with no reviewed items it may fail, but it is no longer waiting.
    assert _row(export_job_id).status != JobStatus.queued
    assert _row(proposal_id).status == JobStatus.running
    assert cpu.run_once() is False  # nothing else for the CPU lane


def test_lane_kinds_partition_every_job_kind() -> None:
    from app.worker import CPU_LANE_KINDS, GPU_LANE_KINDS

    assert set(JobKind) == CPU_LANE_KINDS | GPU_LANE_KINDS
    assert not CPU_LANE_KINDS & GPU_LANE_KINDS
    assert JobKind.candidate_proposal in GPU_LANE_KINDS  # the model never runs in the CPU lane


def test_claim_without_kinds_is_unchanged_and_empty_kinds_claim_nothing(client) -> None:
    proposal_id = _queued_job(client)
    with db.SessionLocal() as session:
        assert claim_next_job(session, kinds=[]) is None
        assert claim_next_job(session).id == proposal_id


def test_cpu_lane_heartbeats_and_fences_its_own_job(
    client, settings, app, probe, extractor, monkeypatch
) -> None:
    from app import worker as worker_module

    export_job_id = _queued_export(client)
    fast = settings.model_copy(update={"worker_heartbeat_seconds": 0.05})
    cpu = worker_module.JobWorker(
        fast,
        storage=app.state.storage,
        probe=probe,
        extractor=extractor,
        kinds=worker_module.CPU_LANE_KINDS,
    )
    reaped: list[int] = []

    def silent_export(session, job_id, **_kwargs) -> None:
        for _ in range(10):  # 10x the stale window with no progress ticks
            time.sleep(0.05)
            with db.SessionLocal() as other:
                reaped.append(reap_stale_jobs(other, stale_after_seconds=0.15))
        _patch(job_id, status=JobStatus.succeeded)

    monkeypatch.setattr(worker_module, "execute_job", silent_export)
    assert cpu.run_once() is True
    assert reaped == [0] * 10  # the CPU lane's beat thread kept the lease alive
    assert _row(export_job_id).status == JobStatus.succeeded


def test_upkeep_runs_in_one_lane_at_a_time(client, worker, monkeypatch) -> None:
    from app import worker as worker_module

    active = 0
    peak = 0
    calls = 0
    guard = threading.Lock()

    def slow_upkeep(self, session) -> None:
        nonlocal active, peak, calls
        with guard:
            active += 1
            calls += 1
            peak = max(peak, active)
        time.sleep(0.1)
        with guard:
            active -= 1

    monkeypatch.setattr(worker_module.JobWorker, "_upkeep", slow_upkeep)
    lanes = [
        worker_module.JobWorker(worker.settings, kinds=worker_module.CPU_LANE_KINDS),
        worker_module.JobWorker(worker.settings, kinds=worker_module.GPU_LANE_KINDS),
    ]
    threads = [threading.Thread(target=lane.run_once) for lane in lanes]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert peak == 1  # the second lane skipped the tick instead of overlapping
    assert calls == 1

    # A lane that skips upkeep still claims work.
    proposal_id = _queued_job(client)
    with worker_module._upkeep_lock:
        assert lanes[1].run_once() is True
    assert calls == 1
    assert _row(proposal_id).status != JobStatus.queued


def _wait_for(predicate, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_loop_runs_export_while_gpu_job_is_busy_and_stops_cleanly(
    client, settings, monkeypatch
) -> None:
    from app import worker as worker_module

    first = _queued_job(client)
    second = _queued_job(client)
    export_job_id = _queued_export(client)
    release = threading.Event()
    gpu_busy = threading.Event()
    lock = threading.Lock()
    running_gpu = 0
    peak_gpu = 0
    lanes_seen: dict[int, str] = {}

    def fake_execute(session, job_id, **_kwargs) -> None:
        nonlocal running_gpu, peak_gpu
        kind = session.get(ProcessingJob, job_id).kind
        lanes_seen[job_id] = threading.current_thread().name
        if kind == JobKind.candidate_proposal:
            with lock:
                running_gpu += 1
                peak_gpu = max(peak_gpu, running_gpu)
            gpu_busy.set()
            try:
                assert release.wait(10)
            finally:
                with lock:
                    running_gpu -= 1
        _patch(job_id, status=JobStatus.succeeded)

    monkeypatch.setattr(worker_module, "execute_job", fake_execute)
    fast = settings.model_copy(update={"worker_poll_interval_seconds": 0.02})
    stop = threading.Event()
    loop = threading.Thread(target=worker_module.run_lanes, args=(fast, stop))
    loop.start()
    try:
        assert gpu_busy.wait(10)
        # The GPU lane is parked inside the first proposal; the export still completes.
        assert _wait_for(lambda: _row(export_job_id).status == JobStatus.succeeded)
        assert _row(second).status == JobStatus.queued  # one GPU job at a time
        assert lanes_seen[export_job_id] == "worker-cpu-lane"
        assert lanes_seen[first] != "worker-cpu-lane"
    finally:
        release.set()
    assert _wait_for(lambda: _row(second).status == JobStatus.succeeded)
    assert peak_gpu == 1
    assert lanes_seen[second] != "worker-cpu-lane"  # the CPU lane never took a proposal

    stop.set()
    loop.join(10)
    assert not loop.is_alive()
    assert not any(t.name == "worker-cpu-lane" for t in threading.enumerate())


def test_loop_stops_cpu_lane_when_gpu_lane_dies(client, settings, monkeypatch) -> None:
    import pytest
    from app import worker as worker_module

    original = worker_module.JobWorker.run_forever

    def run_forever(self, stop) -> None:
        if self.kinds == worker_module.GPU_LANE_KINDS:
            raise RuntimeError("gpu lane crashed")
        original(self, stop)

    monkeypatch.setattr(worker_module.JobWorker, "run_forever", run_forever)
    stop = threading.Event()
    fast = settings.model_copy(update={"worker_poll_interval_seconds": 0.02})
    with pytest.raises(RuntimeError, match="gpu lane crashed"):
        worker_module.run_lanes(fast, stop)
    assert stop.is_set()
    assert not any(t.name == "worker-cpu-lane" for t in threading.enumerate())
