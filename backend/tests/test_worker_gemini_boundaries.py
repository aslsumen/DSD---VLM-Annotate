"""Worker boundary telemetry: provider, adapter and persisted/ranked candidates."""

from __future__ import annotations

import logging

from app.adapters import ProposedInterval
from tests.conftest import create_action, create_project, upload_video


class ExhaustiveBoundaryAdapter:
    name = "gemini"
    version = "test-boundary"
    requires_gpu = False
    exhaustive = True

    def __init__(
        self,
        proposals: list[ProposedInterval],
        *,
        provider_raw_count: int,
        adapter_validated_count: int,
    ) -> None:
        self.proposals = proposals
        self.provider_raw_count = provider_raw_count
        self.adapter_validated_count = adapter_validated_count
        self.last_diagnostics: dict[str, int] = {}

    def is_available(self) -> bool:
        return True

    def propose(self, request):
        self.last_diagnostics = {
            "provider_raw_count": self.provider_raw_count,
            "adapter_validated_count": self.adapter_validated_count,
            "worker_ranked_count": 0,
            "adapter_batches": 1,
            "provider_requests": 1,
            "token_usage": {"total_token_count": 1200},
        }
        return self.proposals


def _ready(client):
    project = create_project(client)
    action = create_action(client, project["id"])
    video = upload_video(client, project["id"])
    job = client.post(f"/api/v1/videos/{video['id']}/jobs", json={"action_id": action["id"]}).json()
    return project, action, video, job


def test_worker_keeps_13_exhaustive_candidates_and_ranks_high_confidence_late_event(
    client, worker, monkeypatch, caplog
) -> None:
    proposals = [
        ProposedInterval(start_seconds=2 * index, end_seconds=2 * index + 1, score=0.70)
        for index in range(12)
    ] + [ProposedInterval(start_seconds=24, end_seconds=25, score=0.99)]
    fake = ExhaustiveBoundaryAdapter(
        proposals, provider_raw_count=13, adapter_validated_count=13
    )
    monkeypatch.setattr("app.worker.get_adapter", lambda name, cfg: fake)
    _, _, _, job = _ready(client)

    caplog.set_level(logging.INFO, logger="app.services.pipeline")
    assert worker.run_once() is True

    candidates = client.get(f"/api/v1/jobs/{job['id']}/candidates").json()
    assert len(candidates) == 13
    assert candidates[0]["rank"] == 1
    assert candidates[0]["start_seconds"] == 24
    assert candidates[0]["score"] == 0.99

    body = client.get(f"/api/v1/jobs/{job['id']}").json()
    assert body["status"] == "succeeded"
    assert body["diagnostics"] == {
        "adapter_batches": 1,
        "adapter_name": "gemini",
        "adapter_validated_count": 13,
        "exhaustive": True,
        "provider_raw_count": 13,
        "provider_requests": 1,
        "token_usage": {"total_token_count": 1200},
        "worker_ranked_count": 13,
    }
    assert "provider_raw_count=13" in caplog.text
    assert "adapter_validated_count=13" in caplog.text
    assert "worker_ranked_count=13" in caplog.text


def test_worker_telemetry_distinguishes_adapter_drop_from_worker_ranking(
    client, worker, monkeypatch
) -> None:
    proposals = [
        ProposedInterval(start_seconds=float(index), end_seconds=float(index) + 0.5, score=0.8)
        for index in range(12)
    ]
    fake = ExhaustiveBoundaryAdapter(
        proposals, provider_raw_count=13, adapter_validated_count=12
    )
    monkeypatch.setattr("app.worker.get_adapter", lambda name, cfg: fake)
    _, _, _, job = _ready(client)

    assert worker.run_once() is True
    candidates = client.get(f"/api/v1/jobs/{job['id']}/candidates").json()
    assert len(candidates) == 12
    diagnostics = client.get(f"/api/v1/jobs/{job['id']}").json()["diagnostics"]
    assert diagnostics["provider_raw_count"] == 13
    assert diagnostics["adapter_validated_count"] == 12
    assert diagnostics["worker_ranked_count"] == 12
    assert fake.last_diagnostics["worker_ranked_count"] == 12


def test_worker_persists_integer_rate_limit_retries_only(client, worker, monkeypatch) -> None:
    proposals = [ProposedInterval(start_seconds=1.0, end_seconds=2.0, score=0.9)]
    fake = ExhaustiveBoundaryAdapter(
        proposals, provider_raw_count=1, adapter_validated_count=1
    )

    orig_propose = fake.propose

    def propose_with_retries(request):
        out = orig_propose(request)
        fake.last_diagnostics["provider_requests"] = 3
        fake.last_diagnostics["rate_limit_retries"] = 2
        return out

    fake.propose = propose_with_retries
    monkeypatch.setattr("app.worker.get_adapter", lambda name, cfg: fake)
    _, _, _, job = _ready(client)

    assert worker.run_once() is True
    diagnostics = client.get(f"/api/v1/jobs/{job['id']}").json()["diagnostics"]
    assert diagnostics["provider_requests"] == 3
    assert diagnostics["rate_limit_retries"] == 2

    # Non-int / bool values must not be persisted as rate_limit_retries.
    def propose_with_bool_retries(request):
        out = orig_propose(request)
        fake.last_diagnostics["rate_limit_retries"] = True
        return out

    fake.propose = propose_with_bool_retries
    _, _, _, job2 = _ready(client)
    assert worker.run_once() is True
    diagnostics2 = client.get(f"/api/v1/jobs/{job2['id']}").json()["diagnostics"]
    assert "rate_limit_retries" not in diagnostics2


def _gemini_response(events: list[dict], *, total_tokens: int):
    import json
    from types import SimpleNamespace

    return SimpleNamespace(
        text=json.dumps({"events": events}),
        usage_metadata=SimpleNamespace(
            prompt_token_count=total_tokens,
            candidates_token_count=0,
            total_token_count=total_tokens,
        ),
    )


def test_worker_persists_partial_gemini_failure_telemetry_across_retries(
    client, worker, monkeypatch
) -> None:
    from types import SimpleNamespace

    from app import db
    from app.adapters.gemini import GeminiAdapter
    from app.models import ProcessingJob

    frames = [(float(i), f"frame{i}".encode()) for i in range(8)]
    calls = 0
    attempt_calls = 0

    class BatchTwoExhaustsModels:
        def generate_content(self, **kwargs):
            nonlocal calls, attempt_calls
            calls += 1
            attempt_calls += 1
            if attempt_calls == 1:
                return _gemini_response(
                    [{"start_seconds": 1.0, "end_seconds": 2.0, "confidence": 0.8}],
                    total_tokens=11,
                )
            raise RuntimeError("429 RESOURCE_EXHAUSTED: Please retry in 1s.")

    adapter = GeminiAdapter(
        api_key="test-key",
        client_factory=lambda: SimpleNamespace(models=BatchTwoExhaustsModels()),
        frame_extractor=lambda *_: frames,
        frames_per_request=4,
        rate_limit_max_retries=3,
        sleep_fn=lambda _: None,
    )
    monkeypatch.setattr("app.worker.get_adapter", lambda name, cfg: adapter)
    _, _, _, job = _ready(client)

    expected = {
        "adapter_batches": 2,
        "adapter_name": "gemini",
        "adapter_validated_count": 0,
        "exhaustive": True,
        "provider_raw_count": 1,
        "provider_requests": 5,
        "rate_limit_retries": 3,
        "succeeded_batches": 1,
        "token_usage": {
            "candidates_token_count": 0,
            "prompt_token_count": 11,
            "total_token_count": 11,
        },
        "worker_ranked_count": 0,
    }

    for expected_attempts, expected_status in ((1, "queued"), (2, "queued"), (3, "failed")):
        attempt_calls = 0
        with db.SessionLocal() as session:
            row = session.get(ProcessingJob, job["id"])
            row.available_at = row.created_at
            session.commit()
        assert worker.run_once() is True
        api_job = client.get(f"/api/v1/jobs/{job['id']}").json()
        assert api_job["attempts"] == expected_attempts
        assert api_job["status"] == expected_status
        assert api_job["diagnostics"] == expected
        with db.SessionLocal() as session:
            db_job = session.get(ProcessingJob, job["id"])
            assert db_job.diagnostics == expected

    assert calls == 15


def test_retry_resets_stale_diagnostics_and_replaces_with_failure_telemetry(
    client, worker, monkeypatch
) -> None:
    from types import SimpleNamespace

    from app import db
    from app.adapters.gemini import GeminiAdapter
    from app.models import ProcessingJob
    from app.services.pipeline import cancel_job
    from google.genai.errors import ClientError

    frames = [(float(i), f"frame{i}".encode()) for i in range(8)]
    phase = "first"
    phase_calls = {"first": 0, "second": 0}

    class CancelThen403Models:
        def generate_content(self, **kwargs):
            phase_calls[phase] += 1
            if phase == "first":
                if phase_calls["first"] == 1:
                    return _gemini_response(
                        [{"start_seconds": 1.0, "end_seconds": 3.0, "confidence": 0.9}],
                        total_tokens=11,
                    )
                if phase_calls["first"] == 2:
                    raise RuntimeError("429 RESOURCE_EXHAUSTED: Please retry in 1s.")
                return _gemini_response(
                    [{"start_seconds": 5.0, "end_seconds": 7.0, "confidence": 0.85}],
                    total_tokens=11,
                )
            raise ClientError(
                403, {"error": {"code": 403, "message": "Permission denied on quota project"}}
            )

    adapter = GeminiAdapter(
        api_key="test-key",
        client_factory=lambda: SimpleNamespace(models=CancelThen403Models()),
        frame_extractor=lambda *_: frames,
        frames_per_request=4,
        rate_limit_max_retries=2,
        sleep_fn=lambda _: None,
    )
    monkeypatch.setattr("app.worker.get_adapter", lambda name, cfg: adapter)
    _, _, _, job = _ready(client)

    real_extract = worker.extractor.extract
    canceled_once = False

    def cancel_on_clip(*args, **kwargs):
        nonlocal canceled_once
        if not canceled_once:
            canceled_once = True
            with db.SessionLocal() as session:
                cancel_job(session, session.get(ProcessingJob, job["id"]))
        return real_extract(*args, **kwargs)

    monkeypatch.setattr(worker.extractor, "extract", cancel_on_clip)
    assert worker.run_once() is True

    first_job = client.get(f"/api/v1/jobs/{job['id']}").json()
    assert first_job["status"] == "canceled"
    assert phase_calls["first"] == 3
    assert first_job["diagnostics"]["provider_requests"] == 3
    assert first_job["diagnostics"]["rate_limit_retries"] == 1
    assert first_job["diagnostics"]["succeeded_batches"] == 2
    assert first_job["diagnostics"]["token_usage"]["total_token_count"] == 22

    # Manual retry clears stale diagnostics immediately.
    retried = client.post(f"/api/v1/jobs/{job['id']}/retry")
    assert retried.status_code in (200, 202)
    assert retried.json()["diagnostics"] == {}
    with db.SessionLocal() as session:
        assert session.get(ProcessingJob, job["id"]).diagnostics == {}

    phase = "second"
    assert worker.run_once() is True
    failed_job = client.get(f"/api/v1/jobs/{job['id']}").json()
    assert failed_job["status"] == "failed"
    assert phase_calls["second"] == 1
    expected_second = {
        "adapter_batches": 2,
        "adapter_name": "gemini",
        "adapter_validated_count": 0,
        "exhaustive": True,
        "provider_raw_count": 0,
        "provider_requests": 1,
        "rate_limit_retries": 0,
        "succeeded_batches": 0,
        "token_usage": {},
        "worker_ranked_count": 0,
    }
    assert failed_job["diagnostics"] == expected_second
    with db.SessionLocal() as session:
        assert session.get(ProcessingJob, job["id"]).diagnostics == expected_second


def test_canceled_job_drops_failure_path_diagnostics(client, worker, monkeypatch) -> None:
    from types import SimpleNamespace

    from app import db
    from app.adapters.gemini import GeminiAdapter
    from app.models import ProcessingJob
    from app.services.pipeline import cancel_job

    frames = [(float(i), f"frame{i}".encode()) for i in range(4)]
    _, _, _, job = _ready(client)

    class CancelThenErrorModels:
        def generate_content(self, **kwargs):
            with db.SessionLocal() as session:
                cancel_job(session, session.get(ProcessingJob, job["id"]))
            raise RuntimeError("500 internal error after cancel")

    adapter = GeminiAdapter(
        api_key="test-key",
        client_factory=lambda: SimpleNamespace(models=CancelThenErrorModels()),
        frame_extractor=lambda *_: frames,
        sleep_fn=lambda _: None,
    )
    monkeypatch.setattr("app.worker.get_adapter", lambda name, cfg: adapter)
    assert worker.run_once() is True

    body = client.get(f"/api/v1/jobs/{job['id']}").json()
    assert body["status"] == "canceled"
    assert body["diagnostics"] == {}


def test_reused_unconfigured_gemini_adapter_does_not_leak_previous_diagnostics(
    client, worker, monkeypatch
) -> None:
    from types import SimpleNamespace

    from app.adapters.gemini import GeminiAdapter

    frames = [(float(i), f"frame{i}".encode()) for i in range(4)]

    class OkModels:
        def generate_content(self, **kwargs):
            return _gemini_response(
                [{"start_seconds": 1.0, "end_seconds": 2.0, "confidence": 0.9}],
                total_tokens=15,
            )

    adapter = GeminiAdapter(
        api_key="test-key",
        client_factory=lambda: SimpleNamespace(models=OkModels()),
        frame_extractor=lambda *_: frames,
        sleep_fn=lambda _: None,
    )
    monkeypatch.setattr("app.worker.get_adapter", lambda name, cfg: adapter)
    _, _, _, job1 = _ready(client)
    assert worker.run_once() is True
    assert client.get(f"/api/v1/jobs/{job1['id']}").json()["diagnostics"]["provider_requests"] == 1

    # Simulate the reused adapter losing configuration before the next job.
    adapter._api_key = ""
    adapter._client_factory = None
    _, _, _, job2 = _ready(client)
    assert worker.run_once() is True
    body2 = client.get(f"/api/v1/jobs/{job2['id']}").json()
    assert body2["status"] == "failed"
    assert body2["diagnostics"] == {}


def test_reap_stale_job_requeue_clears_stale_diagnostics(client, worker, monkeypatch) -> None:
    from datetime import timedelta

    from app import db
    from app.models import JobStatus, ProcessingJob
    from app.services.pipeline import _now, claim_next_job, reap_stale_jobs

    _, _, _, job = _ready(client)
    with db.SessionLocal() as session:
        claimed = claim_next_job(session)
        assert claimed is not None and claimed.id == job["id"]
        claimed.diagnostics_json = '{"provider_requests":3,"rate_limit_retries":1}'
        claimed.updated_at = _now() - timedelta(minutes=10)
        session.commit()
        reaped = reap_stale_jobs(session, stale_after_seconds=60)
        assert reaped == 1
        refreshed = session.get(ProcessingJob, job["id"])
        assert refreshed.status == JobStatus.queued
        assert refreshed.diagnostics == {}

