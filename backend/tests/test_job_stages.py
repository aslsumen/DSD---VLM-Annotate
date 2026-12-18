"""Staged progress: the recorder, how the pipeline persists it, and what the API exposes."""

from __future__ import annotations

import json
import sqlite3
from datetime import timedelta
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config
from app import db, job_stages
from app.adapters import AdapterError, ProposedInterval
from app.job_stages import StageRecorder
from app.models import JobStatus, ProcessingJob
from app.services import pipeline
from app.services.pipeline import _now, cancel_job, claim_next_job, reap_stale_jobs, retry_job
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from tests.conftest import create_project
from tests.test_lease import _candidates, _claim_and_age, _patch, _queued_job, _row


def ev(stage, phase, **kw):
    base = dict(
        total=0,
        done=0,
        processed=0,
        skipped=0,
        failed=0,
        cut_s=0.0,
        model_s=0.0,
        cache_hits=0,
        oom_retries=0,
        pass_no=0,
        query_index=0,
        query_count=0,
        empty=False,
    )
    return SimpleNamespace(stage=stage, phase=phase, **{**base, **kw})


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class StagedAdapter:
    """Emits a scripted sequence of engine stage events; `hook` runs between them."""

    name = "mock"
    version = "test-staged"
    requires_gpu = False
    exhaustive = True
    staged = True

    def __init__(self, script, hook=None, boom=None):
        self.script, self.hook, self.boom = script, hook, boom

    def is_available(self):
        return True

    def propose(self, request):
        for step in self.script:
            request.on_stage(step)
            if self.hook:
                self.hook(step)
        if self.boom:
            raise self.boom
        request.progress(0.9)
        return [ProposedInterval(1.0, 4.0, 0.9, "x"), ProposedInterval(10.0, 14.0, 0.8, "y")]


SCAN = [
    ev("preparing", "start"),
    ev("preparing", "end"),
    ev("scanning", "start", total=4),
    ev("scanning", "tick", total=4, done=0),
    *[
        ev("scanning", "tick", total=4, done=i, processed=i, cut_s=i * 0.5, model_s=i * 2.0)
        for i in range(1, 5)
    ],
    ev("scanning", "end", total=4, done=4, processed=4, cut_s=2.0, model_s=8.0),
    ev("refining", "start", query_count=1),
    ev("refining", "end", empty=True, query_count=1),
    ev("finalizing", "start"),
    ev("finalizing", "end"),
]


def _run(worker, monkeypatch, adapter):
    monkeypatch.setattr("app.worker.get_adapter", lambda name, cfg: adapter)
    assert worker.run_once() is True


def _stages(job_id):
    return json.loads(_row(job_id).stages_json)


# --------------------------------------------------------------------------- #
# Recorder (pure)
# --------------------------------------------------------------------------- #


def test_recorder_throttles_ticks_but_not_transitions():
    clock = Clock()
    rec = StageRecorder(attempt=1, staged=True, queued_seconds=3.0, monotonic=clock)
    assert rec.take_payload() is not None  # first write
    rec.on_engine(ev("scanning", "start", total=100))
    assert rec.take_payload() is not None  # transition: not throttled
    for i in range(1, 6):
        clock.t += 0.1
        assert rec.on_engine(ev("scanning", "tick", total=100, done=i, processed=i)) is False
    assert rec.take_payload() is None  # within 1 s of the last write
    clock.t += 1.0
    payload = json.loads(rec.take_payload())
    assert payload["live"]["done"] == 5
    assert rec.take_payload() is None  # nothing changed
    assert (
        rec.on_engine(ev("scanning", "tick", total=100, done=100, processed=100)) is True
    )  # final done==total
    assert json.loads(rec.take_payload())["live"]["done"] == 100  # bypasses the throttle


def test_recorder_summary_and_resume_flag():
    rec = StageRecorder(attempt=1, staged=True, queued_seconds=12.34)
    for e in SCAN:
        rec.on_engine(e)
    rec.open_stage("clips", total=2)
    rec.update(done=2, processed=2)
    rec.finish()
    data = json.loads(rec.snapshot())
    assert data["live"] is None and data["resumed"] is False and data["attempt"] == 1
    s = data["summary"]
    assert s["queued"] == {"status": "done", "seconds": 12.3}
    assert (s["scanning"]["processed"], s["scanning"]["total"], s["scanning"]["model_s"]) == (
        4,
        4,
        8.0,
    )
    assert s["refining"]["status"] == "empty" and "processed" not in s["refining"]
    assert s["finalizing"]["status"] == "done" and s["clips"]["processed"] == 2
    assert list(s) == ["queued", "preparing", "scanning", "refining", "finalizing", "clips"]

    resumed = StageRecorder(attempt=1, staged=True)
    resumed.on_engine(ev("scanning", "tick", total=10, done=3, processed=0, skipped=3))
    assert resumed.resumed is True
    assert StageRecorder(attempt=2, staged=False).resumed is True


def test_recorder_zero_candidates_is_an_empty_clips_stage():
    rec = StageRecorder(attempt=1, staged=False)
    rec.open_stage("finalizing")
    rec.open_stage("clips", total=0)
    rec.finish()
    assert json.loads(rec.snapshot())["summary"]["clips"] == {"status": "empty", "seconds": 0.0}


def test_fold_live_and_public_view():
    rec = StageRecorder(attempt=2, staged=True)
    rec.on_engine(ev("scanning", "tick", total=10, done=4, processed=4, model_s=9.0))
    raw = rec.snapshot()
    assert job_stages.public_view(raw, status="running", attempts=2)["live"]["stage"] == "scanning"
    for status, attempts in (("queued", 2), ("succeeded", 2), ("failed", 2), ("running", 3)):
        assert job_stages.public_view(raw, status=status, attempts=attempts)["live"] is None
    folded = json.loads(job_stages.fold_live(raw))
    assert folded["live"] is None
    assert folded["summary"]["scanning"]["status"] == "interrupted"
    assert folded["summary"]["scanning"]["processed"] == 4
    assert (
        job_stages.fold_live(None) is None
        and job_stages.public_view("not json", status="running", attempts=1) is None
    )


# --------------------------------------------------------------------------- #
# Pipeline persistence
# --------------------------------------------------------------------------- #


def test_staged_job_persists_summary_and_api_exposes_it(client, worker, monkeypatch):
    job_id = _queued_job(client)
    seen = []

    def hook(step):
        if step.stage == "scanning" and step.phase == "tick" and step.done == 2:
            # a mid-run read: the job is running, so the API shows the live stage
            body = client.get(f"/api/v1/jobs/{job_id}").json()
            seen.append(body)

    # the 1 s throttle holds back ticks; the done==0 batch tick is forced, so live is at least scanning
    _run(worker, monkeypatch, StagedAdapter(SCAN, hook))
    assert seen and seen[0]["status"] == "running"
    live = seen[0]["stages"]["live"]
    assert live["stage"] == "scanning" and live["total"] == 4
    assert seen[0]["stages"]["attempt"] == seen[0]["attempts"]
    assert "server_now" in seen[0]

    body = client.get(f"/api/v1/jobs/{job_id}").json()
    assert body["status"] == "succeeded"
    stages = body["stages"]
    assert stages["live"] is None and stages["plan"][-1] == "clips"
    s = stages["summary"]
    assert s["scanning"]["processed"] == 4 and s["scanning"]["cut_s"] == 2.0
    assert s["refining"]["status"] == "empty"
    assert s["clips"]["processed"] == 2 and s["clips"]["total"] == 2
    assert s["queued"]["seconds"] >= 0
    assert body["progress"] == 1.0


def test_generic_adapter_records_analyzing_finalizing_clips(client, worker, monkeypatch):
    job_id = _queued_job(client)
    _run(worker, monkeypatch, StagedAdapter([], None))  # staged=True but no events
    assert next(iter(_stages(job_id)["summary"])) == "queued"
    adapter = StagedAdapter([])
    adapter.staged = False
    job2 = _queued_job(client)
    _run(worker, monkeypatch, adapter)
    data = _stages(job2)
    assert data["plan"] == ["queued", "analyzing", "finalizing", "clips"]
    assert list(data["summary"]) == ["queued", "analyzing", "finalizing", "clips"]


def test_final_tick_of_a_stage_is_written_despite_throttle(client, worker, monkeypatch):
    job_id = _queued_job(client)
    rows = []

    def hook(step):
        if step.stage == "scanning" and step.phase == "tick" and step.done == step.total:
            rows.append(_stages(job_id)["live"])

    _run(worker, monkeypatch, StagedAdapter(SCAN, hook))
    assert rows[0]["done"] == 4 and rows[0]["processed"] == 4  # visible in the DB at once


def test_cancel_during_a_stage_event_stops_the_job_and_clears_live(client, worker, monkeypatch):
    job_id = _queued_job(client)

    def hook(step):
        if step.stage == "scanning" and step.phase == "start":
            with db.SessionLocal() as other:
                cancel_job(other, other.get(ProcessingJob, job_id))

    # the next event's fenced write raises JobInterrupted out of propose(); the worker drops the result
    _run(worker, monkeypatch, StagedAdapter(SCAN, hook))
    row = _row(job_id)
    assert row.status == JobStatus.canceled
    assert _candidates(job_id) == 0
    stages = json.loads(row.stages_json)
    assert stages["live"] is None
    assert stages["summary"]["scanning"]["status"] == "interrupted"


def test_failure_requeue_clears_live_but_keeps_what_finished(client, worker, monkeypatch):
    job_id = _queued_job(client)
    adapter = StagedAdapter(SCAN[:6], boom=AdapterError("gpu fell over"))
    _run(worker, monkeypatch, adapter)
    row = _row(job_id)
    assert row.status == JobStatus.queued and row.progress == 0.0
    data = json.loads(row.stages_json)
    assert data["live"] is None
    assert data["summary"]["preparing"]["status"] == "done"
    assert data["summary"]["scanning"]["status"] == "interrupted"
    assert client.get(f"/api/v1/jobs/{job_id}").json()["stages"]["live"] is None


def test_second_attempt_starts_a_fresh_record_marked_resumed(client, worker, monkeypatch):
    job_id = _queued_job(client)
    _run(worker, monkeypatch, StagedAdapter(SCAN[:6], boom=AdapterError("once")))
    _patch(job_id, available_at=_now() - timedelta(seconds=1))
    _run(worker, monkeypatch, StagedAdapter(SCAN))
    data = _stages(job_id)
    assert data["attempt"] == 2 and data["resumed"] is True and data["live"] is None
    assert data["summary"]["scanning"]["status"] == "done"


def test_reclaim_and_retry_clear_live(client):
    job_id = _queued_job(client)
    _claim_and_age(job_id)
    rec = StageRecorder(attempt=1, staged=True)
    rec.on_engine(ev("scanning", "tick", total=10, done=4, processed=4))
    _patch(job_id, stages_json=rec.snapshot(), updated_at=_now() - timedelta(seconds=100))
    with db.SessionLocal() as session:
        assert reap_stale_jobs(session, stale_after_seconds=30) == 1
    row = _row(job_id)
    assert row.status == JobStatus.queued and row.progress == 0.0
    assert json.loads(row.stages_json)["live"] is None
    assert json.loads(row.stages_json)["summary"]["scanning"]["status"] == "interrupted"

    # failed -> retry
    _patch(job_id, status=JobStatus.failed, stages_json=rec.snapshot())
    with db.SessionLocal() as session:
        retry_job(session, session.get(ProcessingJob, job_id))
    assert json.loads(_row(job_id).stages_json)["live"] is None


def test_stale_attempt_is_not_shown_live_by_the_api(client):
    job_id = _queued_job(client)
    _claim_and_age(job_id, seconds=0.0)
    rec = StageRecorder(attempt=1, staged=True)
    _patch(job_id, stages_json=rec.snapshot())
    assert client.get(f"/api/v1/jobs/{job_id}").json()["stages"]["live"]["stage"] == "preparing"
    _patch(job_id, attempts=2)  # a later claim: the stored live part belongs to attempt 1
    assert client.get(f"/api/v1/jobs/{job_id}").json()["stages"]["live"] is None


def test_busy_database_only_costs_the_stage_detail(client, worker, monkeypatch):
    job_id = _queued_job(client)
    real_fence = pipeline._fence
    state = {"armed": False, "hit": 0}

    def flaky(session, job):
        if state["armed"] and state["hit"] == 0:
            state["hit"] += 1
            raise OperationalError("UPDATE", {}, Exception("database is locked"))
        return real_fence(session, job)

    monkeypatch.setattr(pipeline, "_fence", flaky)

    def hook(step):
        state["armed"] = step.stage == "scanning" and step.phase == "start"

    _run(worker, monkeypatch, StagedAdapter(SCAN, hook))
    row = _row(job_id)
    assert row.status == JobStatus.succeeded and state["hit"] == 1
    assert (
        json.loads(row.stages_json)["summary"]["scanning"]["processed"] == 4
    )  # caught up at the next write


def test_engine_stages_outside_the_plan_are_ignored():
    """The CLI-only verify stage (and anything unknown) never reaches the recorded stages."""
    rec = StageRecorder(attempt=1, staged=True)
    rec.on_engine(ev("scanning", "start", total=2))
    before = rec.snapshot()
    for phase in ("start", "tick", "end"):
        assert rec.on_engine(ev("verifying", phase, total=3, done=1)) is False
    assert rec.on_engine(ev("mystery", "start")) is False
    assert rec.snapshot() == before and rec.live["stage"] == "scanning"
    generic = StageRecorder(
        attempt=1, staged=False
    )  # engine stages mean nothing to a generic adapter
    assert generic.on_engine(ev("scanning", "start", total=2)) is False
    assert generic.live["stage"] == "analyzing"


def test_job_with_verify_events_records_no_verifying_stage(client, worker, monkeypatch):
    job_id = _queued_job(client)
    script = [*SCAN[:-2], ev("verifying", "start"), ev("verifying", "end"), *SCAN[-2:]]
    _run(worker, monkeypatch, StagedAdapter(script))
    assert "verifying" not in _stages(job_id)["summary"]
    assert _row(job_id).status == JobStatus.succeeded


def _running_job_with_recorder(client):
    """A claimed job whose session holds a recorder with a stage write that is due now."""
    job_id = _queued_job(client)
    session = db.SessionLocal()
    job = claim_next_job(session)
    assert job.id == job_id
    recorder = StageRecorder(attempt=job.attempts, staged=True, interval=0.0)
    inspect(job).info[pipeline._STAGE_RECORDER] = recorder
    recorder.on_engine(ev("scanning", "start", total=4))
    recorder.take_payload()
    recorder.on_engine(
        ev("scanning", "tick", total=4, done=2, processed=2)
    )  # dirty, interval 0: due
    return job_id, session, job, recorder


def _fail_first_commit(monkeypatch, session, message):
    real_commit, calls = session.commit, []

    def commit():
        calls.append(1)
        if len(calls) == 1:
            raise OperationalError("UPDATE", {}, Exception(message))
        real_commit()

    monkeypatch.setattr(session, "commit", commit)
    return calls


def test_locked_commit_on_the_progress_path_costs_only_the_stage_detail(client, monkeypatch):
    job_id, session, job, recorder = _running_job_with_recorder(client)
    with session:
        calls = _fail_first_commit(monkeypatch, session, "database is locked")
        pipeline._set_progress(session, job, 0.3, stage_write_optional=True)
        assert len(calls) == 2
    row = _row(job_id)
    assert row.progress == 0.3
    assert row.stages_json is None  # the detail was not written
    assert recorder.take_payload() is not None  # and it is retried at the next write


def test_non_busy_operational_error_on_the_progress_path_propagates(client, monkeypatch):
    job_id, session, job, _recorder = _running_job_with_recorder(client)
    with session:
        _fail_first_commit(monkeypatch, session, "disk I/O error")
        with pytest.raises(OperationalError):
            pipeline._set_progress(session, job, 0.3, stage_write_optional=True)
    assert _row(job_id).progress == 0.0


def test_non_busy_operational_error_in_a_stage_flush_propagates(client, monkeypatch):
    _job_id, session, job, _recorder = _running_job_with_recorder(client)
    with session:
        _fail_first_commit(monkeypatch, session, "no such table: processing_jobs")
        with pytest.raises(OperationalError):
            pipeline._flush_stages(session, job)


def test_cancel_during_the_clips_stage_stops_the_job(client, worker, extractor, monkeypatch):
    job_id = _queued_job(client)
    real_extract, calls = extractor.extract, []

    def extract(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            with db.SessionLocal() as other:
                cancel_job(other, other.get(ProcessingJob, job_id))
        return real_extract(*args, **kwargs)

    monkeypatch.setattr(extractor, "extract", extract)
    _run(worker, monkeypatch, StagedAdapter(SCAN))
    row = _row(job_id)
    assert row.status == JobStatus.canceled
    assert len(calls) == 1  # the next fenced write stopped the clip loop
    stages = json.loads(row.stages_json)
    assert stages["live"] is None
    assert stages["summary"]["clips"]["status"] == "interrupted"


def test_job_without_stages_returns_null_through_the_api(client):
    job_id = _queued_job(client)
    assert _row(job_id).stages_json is None
    body = client.get(f"/api/v1/jobs/{job_id}").json()
    assert body["stages"] is None and body["server_now"]
    _patch(
        job_id, status=JobStatus.running, stages_json="not json"
    )  # unreadable is treated as absent
    assert client.get(f"/api/v1/jobs/{job_id}").json()["stages"] is None


def test_no_stages_for_export_jobs(client):
    from app.models import DatasetExport, ExportStatus, JobKind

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
        job_id = job.id
    assert client.get(f"/api/v1/jobs/{job_id}").json()["stages"] is None


# --------------------------------------------------------------------------- #
# Migration
# --------------------------------------------------------------------------- #


def test_migration_adds_and_drops_the_column(tmp_path, monkeypatch, settings):
    config = Config(output_buffer=StringIO())
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    database = tmp_path / "m.sqlite"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{database}")
    command.upgrade(config, "head")

    def columns():
        with sqlite3.connect(database) as conn:
            return [r[1] for r in conn.execute("PRAGMA table_info(processing_jobs)")]

    assert "stages_json" in columns()
    command.downgrade(config, "f2a7b3c9d1e4")
    assert "stages_json" not in columns()
    command.upgrade(config, "head")
    assert "stages_json" in columns()
