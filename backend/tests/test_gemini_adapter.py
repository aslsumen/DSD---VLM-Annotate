"""Gemini grounding adapter: exhaustive selection, batching and telemetry (no network)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from app.adapters import (
    AdapterError,
    AdapterUnavailable,
    InvalidProposal,
    JobInterrupted,
    NonRetryableAdapterError,
    ProposalRequest,
)
from app.adapters.gemini import (
    GeminiAdapter,
    _is_permanent_client_error,
    _is_rate_limit_error,
    _parse_retry_delay_seconds,
)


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


def test_parse_retry_delay_seconds_handles_hints_and_fallback() -> None:
    assert _parse_retry_delay_seconds("Please retry in 12.5s.", 0) == pytest.approx(14.5)
    assert _parse_retry_delay_seconds("{'retryDelay': '38s'}", 0) == pytest.approx(40.0)
    assert _parse_retry_delay_seconds("Please retry in 250ms.", 0) == pytest.approx(5.0)
    assert _parse_retry_delay_seconds("{'retryDelay': '120s'}", 0) == pytest.approx(90.0)
    assert _parse_retry_delay_seconds("{'retryDelay': '1s'}", 0) == pytest.approx(5.0)
    assert _parse_retry_delay_seconds("no hint", 0) == pytest.approx(35.0)
    assert _parse_retry_delay_seconds("no hint", 2) == pytest.approx(90.0)


def test_parse_retry_delay_seconds_conflicting_hint_precedence() -> None:
    # Structured retryDelay field always beats free-text seconds/ms hints.
    assert _parse_retry_delay_seconds(
        'Please retry in 2s {"retryDelay":"60s"}', 0
    ) == pytest.approx(62.0)
    assert _parse_retry_delay_seconds(
        'Please retry in 3ms {"retryDelay":"60s"}', 0
    ) == pytest.approx(62.0)
    # Seconds hint beats ms hint when no structured field is present.
    assert _parse_retry_delay_seconds(
        "Please retry in 12s. Please retry in 3000ms.", 0
    ) == pytest.approx(14.0)


def test_multibatch_recovers_from_transient_429_rate_limit(tmp_path: Path) -> None:
    sleeps: list[float] = []
    frames = [(float(i), f"frame{i}".encode()) for i in range(8)]
    first = _event_json([{"start_seconds": 1.0, "end_seconds": 2.0, "confidence": 0.8}])
    second = _event_json([{"start_seconds": 5.0, "end_seconds": 6.0, "confidence": 0.9}])

    class FlakyRateLimitModels:
        def __init__(self) -> None:
            self.calls = 0

        def generate_content(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                text = first
            elif self.calls == 2:
                raise RuntimeError("429 RESOURCE_EXHAUSTED: Please retry in 12.5s.")
            else:
                text = second
            return SimpleNamespace(
                text=text,
                usage_metadata=SimpleNamespace(
                    prompt_token_count=1000, candidates_token_count=50, total_token_count=1050
                ),
            )

    models = FlakyRateLimitModels()
    client = SimpleNamespace(models=models)
    adapter = GeminiAdapter(
        api_key="test-key",
        client_factory=lambda: client,
        frame_extractor=lambda *_: frames,
        frames_per_request=4,
        rate_limit_max_retries=2,
        sleep_fn=sleeps.append,
    )
    intervals = adapter.propose(_request(tmp_path))

    assert [(i.start_seconds, i.end_seconds) for i in intervals] == [(1.0, 2.0), (5.0, 6.0)]
    assert sleeps == [pytest.approx(14.5)]
    assert models.calls == 3
    assert adapter.last_requests == 3
    assert adapter.last_diagnostics["adapter_batches"] == 2
    assert adapter.last_diagnostics["succeeded_batches"] == 2
    assert adapter.last_diagnostics["rate_limit_retries"] == 1
    assert adapter.last_diagnostics["provider_requests"] == 3
    assert adapter.last_usage["total_token_count"] == 2100


def test_rate_limit_exhausted_raises_adapter_error(tmp_path: Path) -> None:
    sleeps: list[float] = []

    class Always429Models:
        def __init__(self) -> None:
            self.calls = 0

        def generate_content(self, **kwargs):
            self.calls += 1
            raise RuntimeError("429 RESOURCE_EXHAUSTED: Please retry in 10s.")

    models = Always429Models()
    client = SimpleNamespace(models=models)
    adapter = GeminiAdapter(
        api_key="test-key",
        client_factory=lambda: client,
        frame_extractor=_frames,
        rate_limit_max_retries=2,
        sleep_fn=sleeps.append,
    )
    with pytest.raises(AdapterError, match="Gemini quota or rate limit") as exc_info:
        adapter.propose(_request(tmp_path))
    assert exc_info.value.retryable is True
    assert len(sleeps) == 2
    assert models.calls == 3
    assert adapter.last_requests == 3
    assert adapter.last_diagnostics["provider_requests"] == 3
    assert adapter.last_diagnostics["succeeded_batches"] == 0
    assert adapter.last_diagnostics["rate_limit_retries"] == 2
    assert adapter.last_diagnostics["token_usage"] == {}


def test_partial_batch_failure_preserves_attempt_counts_and_succeeded_usage(tmp_path: Path) -> None:
    sleeps: list[float] = []
    frames = [(float(i), f"frame{i}".encode()) for i in range(8)]
    first = _event_json([{"start_seconds": 1.0, "end_seconds": 2.0, "confidence": 0.8}])

    class SecondBatchExhaustsModels:
        def __init__(self) -> None:
            self.calls = 0

        def generate_content(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return SimpleNamespace(
                    text=first,
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=400, candidates_token_count=20, total_token_count=420
                    ),
                )
            raise RuntimeError("429 RESOURCE_EXHAUSTED: Please retry in 5s.")

    models = SecondBatchExhaustsModels()
    adapter = GeminiAdapter(
        api_key="test-key",
        client_factory=lambda: SimpleNamespace(models=models),
        frame_extractor=lambda *_: frames,
        frames_per_request=4,
        rate_limit_max_retries=1,
        sleep_fn=sleeps.append,
    )
    with pytest.raises(AdapterError, match="Gemini quota or rate limit"):
        adapter.propose(_request(tmp_path))

    assert models.calls == 3
    assert adapter.last_requests == 3
    assert adapter.last_diagnostics["adapter_batches"] == 2
    assert adapter.last_diagnostics["succeeded_batches"] == 1
    assert adapter.last_diagnostics["provider_requests"] == 3
    assert adapter.last_diagnostics["rate_limit_retries"] == 1
    assert adapter.last_diagnostics["token_usage"] == {
        "prompt_token_count": 400,
        "candidates_token_count": 20,
        "total_token_count": 420,
    }


@pytest.mark.parametrize(
    "message",
    [
        "404 NOT_FOUND: models/x is not found or is not supported for generateContent.",
        "400 INVALID_ARGUMENT: temperature must be in the range [0.0, 2.0]",
        "403 Permission denied on quota project",
        "400 Invalid value 429 for parameter",
        "HTTP 401 Unauthorized: API key not valid for quota project",
    ],
)
def test_other_provider_errors_are_not_treated_as_rate_limits(tmp_path: Path, message: str) -> None:
    sleeps: list[float] = []

    class FailingModels:
        def __init__(self) -> None:
            self.calls = 0

        def generate_content(self, **kwargs):
            self.calls += 1
            raise RuntimeError(message)

    models = FailingModels()
    adapter = GeminiAdapter(
        api_key="test-key",
        client_factory=lambda: SimpleNamespace(models=models),
        frame_extractor=_frames,
        sleep_fn=sleeps.append,
    )
    with pytest.raises(NonRetryableAdapterError, match="Gemini request failed") as exc_info:
        adapter.propose(_request(tmp_path))
    assert exc_info.value.retryable is False
    assert sleeps == []
    assert models.calls == 1
    assert adapter.last_diagnostics["provider_requests"] == 1
    assert adapter.last_diagnostics["rate_limit_retries"] == 0


def test_structured_status_code_takes_precedence_over_text_regex(tmp_path: Path) -> None:
    from google.genai.errors import ClientError, ServerError

    err_403 = ClientError(403, {"error": {"code": 403, "message": "Permission denied on quota project"}})
    err_400 = ClientError(400, {"error": {"code": 400, "message": "Invalid value 429 for parameter"}})
    err_429 = ClientError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "wait"}})
    err_408 = ClientError(408, {"error": {"code": 408, "message": "Request timeout"}})
    err_503 = ServerError(503, {"error": {"code": 503, "message": "Service unavailable"}})
    text_only_429 = RuntimeError("RESOURCE_EXHAUSTED: quota exceeded")

    assert _is_rate_limit_error(err_403) is False
    assert _is_rate_limit_error(err_400) is False
    assert _is_rate_limit_error(err_429) is True
    assert _is_rate_limit_error(err_408) is False
    assert _is_rate_limit_error(err_503) is False
    assert _is_rate_limit_error(text_only_429) is True

    assert _is_permanent_client_error(err_403) is True
    assert _is_permanent_client_error(err_400) is True
    assert _is_permanent_client_error(err_429) is False
    assert _is_permanent_client_error(err_408) is False
    assert _is_permanent_client_error(err_503) is False

    # End-to-end through propose(): 403 fails immediately without retry/backoff.
    sleeps: list[float] = []

    class QuotaProject403Models:
        def __init__(self) -> None:
            self.calls = 0

        def generate_content(self, **kwargs):
            self.calls += 1
            raise err_403

    models = QuotaProject403Models()
    adapter = GeminiAdapter(
        api_key="test-key",
        client_factory=lambda: SimpleNamespace(models=models),
        frame_extractor=_frames,
        sleep_fn=sleeps.append,
    )
    with pytest.raises(NonRetryableAdapterError) as exc_info:
        adapter.propose(_request(tmp_path))
    assert exc_info.value.retryable is False
    assert models.calls == 1
    assert sleeps == []

    # 408/503 stay retryable at the worker level without rate-limit sleeping.
    for transient in (err_408, err_503):
        sleeps.clear()

        class TransientModels:
            def __init__(self, err: Exception) -> None:
                self._err = err
                self.calls = 0

            def generate_content(self, **kwargs):
                self.calls += 1
                raise self._err

        tmodels = TransientModels(transient)
        tadapter = GeminiAdapter(
            api_key="test-key",
            client_factory=lambda models=tmodels: SimpleNamespace(models=models),
            frame_extractor=_frames,
            sleep_fn=sleeps.append,
        )
        with pytest.raises(AdapterError) as t_exc:
            tadapter.propose(_request(tmp_path))
        assert t_exc.value.retryable is True
        assert tmodels.calls == 1
        assert sleeps == []


def test_text_only_rate_limit_fallback_retries_and_recovers(tmp_path: Path) -> None:
    sleeps: list[float] = []

    class TextOnlyFlakyModels:
        def __init__(self) -> None:
            self.calls = 0

        def generate_content(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("RESOURCE_EXHAUSTED: quota exceeded")
            return SimpleNamespace(text=_event_json([]), usage_metadata=None)

    models = TextOnlyFlakyModels()
    adapter = GeminiAdapter(
        api_key="test-key",
        client_factory=lambda: SimpleNamespace(models=models),
        frame_extractor=_frames,
        rate_limit_max_retries=1,
        sleep_fn=sleeps.append,
    )
    assert adapter.propose(_request(tmp_path)) == []
    assert models.calls == 2
    assert len(sleeps) == 1
    assert adapter.last_diagnostics["provider_requests"] == 2
    assert adapter.last_diagnostics["rate_limit_retries"] == 1
    assert adapter.last_diagnostics["token_usage"] == {}


def test_job_interrupted_during_rate_limit_backoff_propagates(tmp_path: Path) -> None:
    calls = 0

    def cancel_on_second_progress(_value: float) -> None:
        nonlocal calls
        calls += 1
        if calls >= 2:
            raise JobInterrupted("canceled")

    class Always429Models:
        def generate_content(self, **kwargs):
            raise RuntimeError("429 RESOURCE_EXHAUSTED: Please retry in 10s.")

    client = SimpleNamespace(models=Always429Models())
    adapter = GeminiAdapter(
        api_key="test-key",
        client_factory=lambda: client,
        frame_extractor=_frames,
        rate_limit_max_retries=2,
        sleep_fn=lambda _s: None,
    )
    req = _request(tmp_path)
    req = ProposalRequest(**{**req.__dict__, "progress": cancel_on_second_progress})
    with pytest.raises(JobInterrupted):
        adapter.propose(req)
