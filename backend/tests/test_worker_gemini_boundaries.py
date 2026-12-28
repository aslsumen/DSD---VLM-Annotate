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
