"""Gemini grounding adapter: frame batching, parsing and error paths (no network)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from app.adapters import AdapterError, AdapterUnavailable, InvalidProposal, ProposalRequest
from app.adapters.gemini import GeminiAdapter


class _FakeModels:
    def __init__(self, text: str) -> None:
        self.text = text
        self.calls: list[dict] = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            text=self.text,
            usage_metadata=SimpleNamespace(
                prompt_token_count=1000,
                candidates_token_count=50,
                total_token_count=1050,
            ),
        )


class _FakeClient:
    def __init__(self, text: str) -> None:
        self.models = _FakeModels(text)


def _frames(_path: Path, _duration: float, _fps: float, _side: int, _max: int):
    return [(0.0, b"frame0"), (1.0, b"frame1"), (2.0, b"frame2"), (3.0, b"frame3")]


def _request(tmp_path: Path) -> ProposalRequest:
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"not-a-real-video")
    return ProposalRequest(
        video_path=video,
        duration_seconds=4.0,
        action_text="a red square moves across a blue background",
        max_candidates=10,
        min_duration_seconds=0.5,
        max_duration_seconds=3.0,
    )


def test_adapter_returns_normalized_intervals_and_usage(tmp_path: Path) -> None:
    text = json.dumps({
        "events": [
            {"start_seconds": 0, "end_seconds": 2, "confidence": 0.9, "description": "square moves"},
            {"start_seconds": 2, "end_seconds": 1, "description": "invalid order"},
            {"start_seconds": 3, "end_seconds": 100, "confidence": 2, "description": "clamped end"},
        ]
    })
    fake = _FakeClient(text)
    adapter = GeminiAdapter(
        api_key="test-key",
        model="test-model",
        client_factory=lambda: fake,
        frame_extractor=_frames,
    )
    intervals = adapter.propose(_request(tmp_path))
    assert [round(item.start_seconds) for item in intervals] == [0, 3]
    assert intervals[0].score == pytest.approx(0.9)
    assert intervals[0].notes == "square moves"
    assert intervals[1].end_seconds == 4.0
    # One short video = one batched request, with token accounting exposed.
    assert len(fake.models.calls) == 1
    assert adapter.last_requests == 1
    assert adapter.last_usage["total_token_count"] == 1050
    assert fake.models.calls[0]["model"] == "test-model"


def test_adapter_splits_frames_into_bounded_requests(tmp_path: Path) -> None:
    text = json.dumps({"events": []})
    fake = _FakeClient(text)
    adapter = GeminiAdapter(
        api_key="test-key",
        client_factory=lambda: fake,
        frame_extractor=_frames,
        frames_per_request=2,
    )
    adapter.propose(_request(tmp_path))
    assert len(fake.models.calls) == 2
    assert adapter.last_requests == 2
    assert adapter.last_usage["total_token_count"] == 2100


def test_adapter_rejects_invalid_json(tmp_path: Path) -> None:
    adapter = GeminiAdapter(
        api_key="test-key",
        client_factory=lambda: _FakeClient("not json"),
        frame_extractor=_frames,
    )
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
