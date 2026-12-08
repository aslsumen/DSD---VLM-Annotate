"""Gemini grounding adapter: exhaustive selection, batching and telemetry (no network)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from app.adapters import AdapterError, AdapterUnavailable, InvalidProposal, ProposalRequest
from app.adapters.gemini import GeminiAdapter


class _FakeModels:
    def __init__(self, *texts: str) -> None:
        self.texts = list(texts)
        self.calls: list[dict] = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        text = self.texts[min(len(self.calls) - 1, len(self.texts) - 1)]
        return SimpleNamespace(
            text=text,
            usage_metadata=SimpleNamespace(
                prompt_token_count=1000,
                candidates_token_count=50,
                total_token_count=1050,
            ),
        )


class _FakeClient:
    def __init__(self, *texts: str) -> None:
        self.models = _FakeModels(*texts)


def _frames(_path: Path, _duration: float, _fps: float, _side: int, _max: int):
    return [(float(i), f"frame{i}".encode()) for i in range(30)]


def _request(tmp_path: Path, *, duration: float = 30.0, max_candidates: int = 12) -> ProposalRequest:
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"not-a-real-video")
    return ProposalRequest(
        video_path=video,
        duration_seconds=duration,
        action_text="a red square appears on a black background",
        max_candidates=max_candidates,
        min_duration_seconds=0.5,
        max_duration_seconds=4.0,
    )


def _events(count: int, *, score: float = 0.70) -> list[dict]:
    return [
        {
            "start_seconds": 2 * index,
            "end_seconds": 2 * index + 1,
            "confidence": score,
            "description": f"event {index}",
        }
        for index in range(count)
    ]


def _event_json(events: list[dict]) -> str:
    return json.dumps({"events": events})


def _adapter(*texts: str, **kwargs) -> GeminiAdapter:
    return GeminiAdapter(
        api_key="test-key",
        model="test-model",
        client_factory=lambda: _FakeClient(*texts),
        frame_extractor=_frames,
        **kwargs,
    )


def test_exhaustive_returns_all_13_intervals_despite_max_candidates(tmp_path: Path) -> None:
    events = [
        *_events(12, score=0.70),
        {
            "start_seconds": 24,
            "end_seconds": 25,
            "confidence": 0.99,
            "description": "late high-confidence event",
        },
    ]
    adapter = _adapter(_event_json(events))
    intervals = adapter.propose(_request(tmp_path, max_candidates=12))

    assert len(intervals) == 13
    assert len({(item.start_seconds, item.end_seconds) for item in intervals}) == 13
    assert next(item for item in intervals if item.start_seconds == 24).score == pytest.approx(0.99)
    assert adapter.last_diagnostics["provider_raw_count"] == 13
    assert adapter.last_diagnostics["adapter_validated_count"] == 13
    assert adapter.last_diagnostics["worker_ranked_count"] == 0
    assert adapter.last_provider_events == events
    assert len(adapter.last_validated_intervals) == 13


@pytest.mark.parametrize("count", [0, 12])
def test_zero_and_exactly_twelve_valid_events_are_clean_successes(
    tmp_path: Path, count: int
) -> None:
    adapter = _adapter(_event_json(_events(count)))
    intervals = adapter.propose(_request(tmp_path))

    assert len(intervals) == count
    assert adapter.last_diagnostics["provider_raw_count"] == count
    assert adapter.last_diagnostics["adapter_validated_count"] == count
    assert adapter.last_requests == 1


def test_fractional_timestamps_and_batch_boundary_are_preserved(tmp_path: Path) -> None:
    frames = [(float(i), f"frame{i}".encode()) for i in range(8)]
    first = _event_json([
        {"start_seconds": 1.4, "end_seconds": 3.7, "confidence": 0.8},
    ])
    second = _event_json([
        {"start_seconds": 4.0, "end_seconds": 4.5, "confidence": 0.9},
    ])
    adapter = GeminiAdapter(
        api_key="test-key",
        client_factory=lambda: _FakeClient(first, second),
        frame_extractor=lambda *_: frames,
        frames_per_request=4,
    )
    intervals = adapter.propose(_request(tmp_path))

    assert [(item.start_seconds, item.end_seconds) for item in intervals] == [
        (1.4, 3.7),
        (4.0, 4.5),
    ]
    assert adapter.last_diagnostics["adapter_batches"] == 2
    assert adapter.last_diagnostics["provider_raw_count"] == 2
    assert adapter.last_diagnostics["adapter_validated_count"] == 2
    assert adapter.last_diagnostics["provider_requests"] == 2
    assert adapter.last_usage["total_token_count"] == 2100


def test_diagnostics_distinguish_provider_raw_from_adapter_validated(tmp_path: Path) -> None:
    # 13 provider events, one of them outside the video duration: the adapter retains 12.
    events = [
        *_events(12, score=0.70),
        {"start_seconds": 30, "end_seconds": 31, "confidence": 0.99},
    ]
    adapter = _adapter(_event_json(events))
    intervals = adapter.propose(_request(tmp_path, max_candidates=12))

    assert len(intervals) == 12
    assert adapter.last_diagnostics["provider_raw_count"] == 13
    assert adapter.last_diagnostics["adapter_validated_count"] == 12
    assert adapter.last_requests == 1
    assert len(adapter.last_provider_events) == 13


def test_windowed_batching_adds_time_bounded_requests(tmp_path: Path) -> None:
    adapter = GeminiAdapter(
        api_key="test-key",
        client_factory=lambda: _FakeClient(_event_json([])),
        frame_extractor=lambda *_: [(float(i), b"f") for i in range(10)],
        window_seconds=3.0,
    )
    adapter.propose(_request(tmp_path))

    # 0,1,2 | 3,4,5 | 6,7,8 | 9
    assert adapter.last_diagnostics["adapter_batches"] == 4
    assert adapter.last_requests == 4


def test_adapter_rejects_invalid_json(tmp_path: Path) -> None:
    adapter = _adapter("not json")
    with pytest.raises(InvalidProposal):
        adapter.propose(_request(tmp_path))


def test_adapter_is_unavailable_without_key() -> None:
    adapter = GeminiAdapter(api_key=None)
    assert adapter.is_available() is False
    with pytest.raises(AdapterUnavailable):
        adapter.propose(
            ProposalRequest(
                video_path=Path("missing.mp4"),
                duration_seconds=10,
                action_text="x",
                max_candidates=3,
                min_duration_seconds=0.5,
                max_duration_seconds=10,
            )
        )


def test_adapter_maps_transport_errors_as_retryable(tmp_path: Path) -> None:
    class FailingModels(_FakeModels):
        def generate_content(self, **kwargs):
            raise RuntimeError("connection reset")

    client = _FakeClient("{}")
    client.models = FailingModels("{}")
    adapter = GeminiAdapter(
        api_key="test-key",
        client_factory=lambda: client,
        frame_extractor=_frames,
    )
    with pytest.raises(AdapterError):
        adapter.propose(_request(tmp_path))
