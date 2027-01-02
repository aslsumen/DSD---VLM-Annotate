"""Gemini API adapter for zero-shot temporal action grounding.

Gemini's free AI Studio tier is request/token constrained, so this adapter does
not upload the whole video and hope for the best.  It samples small JPEG frames
(1 fps by default, max side 512 px ≈ 258 tokens per image), sends a bounded
batch of frames per ``generateContent`` call, and gives the model the frame
timestamps.  A short video therefore costs one request and roughly
``frames * 258`` input tokens, staying within typical free-tier TPM limits
(250K-1M TPM depending on model/account, 1,500 RPD).  The SDK is imported lazily;
without ``GEMINI_API_KEY`` the adapter reports itself unavailable and the mock
adapter remains the default.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import re
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import (
    AdapterError,
    AdapterUnavailable,
    InvalidProposal,
    JobInterrupted,
    NonRetryableAdapterError,
    ProposalRequest,
    ProposedInterval,
)

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You are a temporal action localization model. You receive chronological video frames,
each with its timestamp in seconds, and one event description. Find every occurrence of
exactly that event and return its global start and end times in seconds.
Return strict JSON only:
{"events": [{"start_seconds": number, "end_seconds": number,
             "confidence": number, "description": string}]}
Rules: one object per occurrence; start_seconds >= 0; end_seconds > start_seconds;
end_seconds <= the video duration; no overlapping duplicates; an empty list when the
event never occurs. confidence is 0..1. Do not add markdown or commentary.
"""

_JSON_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_RETRY_IN_SECONDS = re.compile(r"Please retry in (\d+(?:\.\d+)?)s", re.IGNORECASE)
_RETRY_IN_MS = re.compile(r"Please retry in (\d+(?:\.\d+)?)ms", re.IGNORECASE)
_RETRY_DELAY_FIELD = re.compile(r"""['"]retryDelay['"]\s*:\s*['"](\d+(?:\.\d+)?)s['"]""", re.IGNORECASE)
# Gemini bills an image at roughly this many input tokens up to 512x512 px.
IMAGE_TOKENS = 258


# Leading HTTP status code in stringified exceptions without a `.code` attribute
# (e.g. "403 Permission denied...", "HTTP 400 Invalid value 429 for parameter").
_LEADING_HTTP_CODE = re.compile(r"^\s*(?:HTTP(?:/\d\.\d)?\s+)?([1-5]\d{2})(?=[\s:.,-]|$)", re.IGNORECASE)
# Whole phrases only: a bare "rate" also matches "generateContent" and "temperature",
# which would make permanent errors wait through every retry.
_RATE_LIMIT_TEXT = re.compile(r"\b429\b|resource_exhausted|quota|rate[ _-]?limit|too many requests")


def _http_status_code(exc: Exception) -> int | None:
    """Return an authoritative HTTP status code when the exception carries one."""
    for attr in ("code", "status_code"):
        value = getattr(exc, attr, None)
        if isinstance(value, int) and not isinstance(value, bool) and 100 <= value <= 599:
            return value
    match = _LEADING_HTTP_CODE.match(str(exc))
    if match:
        return int(match.group(1))
    return None


def _is_rate_limit_error(exc: Exception) -> bool:
    code = _http_status_code(exc)
    if code is not None:
        return code == 429
    text = str(exc).lower()
    return _RATE_LIMIT_TEXT.search(text) is not None


def _is_permanent_client_error(exc: Exception) -> bool:
    """True for non-retryable 4xx responses (excluding 408 timeout and 429 rate limit)."""
    code = _http_status_code(exc)
    return code is not None and 400 <= code < 500 and code not in (408, 429)


def _parse_retry_delay_seconds(message: str, attempt: int) -> float:
    """Parse provider retry hints with a 2 s safety cushion for TPM refill.

    Precedence (first matching hint wins, then ``delay + 2.0`` clamped to ``[5.0, 90.0]``):
      1. Structured ``retryDelay`` field (e.g. ``{"retryDelay": "60s"}``)
      2. Free-text seconds hint (``Please retry in Xs``)
      3. Free-text milliseconds hint (``Please retry in Xms``)
      4. Backoff fallback (``min(90.0, 35.0 * (attempt + 1))``)
    """
    delay: float | None = None
    if (match := _RETRY_DELAY_FIELD.search(message)) or (match := _RETRY_IN_SECONDS.search(message)):
        delay = float(match.group(1))
    elif match := _RETRY_IN_MS.search(message):
        delay = float(match.group(1)) / 1000.0
    if delay is not None:
        return min(90.0, max(5.0, delay + 2.0))
    return min(90.0, 35.0 * (attempt + 1))


def _parse_events(text: str) -> list[dict[str, Any]]:
    cleaned = _JSON_FENCE.sub("", (text or "").strip()).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        raise InvalidProposal("Gemini did not return a JSON object.")
    try:
        payload = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError as exc:
        raise InvalidProposal(f"Gemini returned invalid JSON: {exc}") from exc
    events = payload.get("events") if isinstance(payload, dict) else None
    if not isinstance(events, list):
        raise InvalidProposal("Gemini JSON has no `events` list.")
    return [event for event in events if isinstance(event, dict)]


def _usage(response: Any) -> dict[str, int]:
    usage = getattr(response, "usage_metadata", None)
    if usage is None:
        return {}
    keys = (
        "prompt_token_count",
        "candidates_token_count",
        "total_token_count",
    )
    out: dict[str, int] = {}
    for key in keys:
        value = getattr(usage, key, None)
        if isinstance(value, int):
            out[key] = value
    return out


class GeminiAdapter:
    name = "gemini"
    requires_gpu = False
    exhaustive = True

    def __init__(
        self,
        api_key: str | None,
        model: str = "gemini-3.5-flash-lite",
        *,
        timeout_seconds: float = 120.0,
        frame_fps: float = 1.0,
        max_frame_side: int = 512,
        frames_per_request: int = 600,
        max_frames: int = 3600,
        max_request_bytes: int = 12 * 1024 * 1024,
        window_seconds: float | None = None,
        rate_limit_max_retries: int = 3,
        sleep_fn: Callable[[float], None] | None = None,
        client_factory: Callable[[], Any] | None = None,
        frame_extractor: Callable[[Path, float, float, int, int], list[tuple[float, bytes]]] | None = None,
    ) -> None:
        self._api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.frame_fps = max(0.05, frame_fps)
        self.max_frame_side = max(64, max_frame_side)
        self.frames_per_request = max(1, frames_per_request)
        self.max_frames = max(1, max_frames)
        self.max_request_bytes = max(1, max_request_bytes)
        self.window_seconds = None if window_seconds is None else max(0.1, window_seconds)
        self.rate_limit_max_retries = max(0, rate_limit_max_retries)
        self._sleep_fn = sleep_fn
        self._client_factory = client_factory
        self._frame_extractor = frame_extractor
        self.version = f"gemini-{model}"
        # Filled by the last propose() call so the worker/tests can inspect token use.
        self.last_usage: dict[str, int] = {}
        self.last_requests = 0
        self._effective_fps = self.frame_fps
        self.last_diagnostics: dict[str, Any] = {}
        self.last_provider_events: list[dict[str, Any]] = []
        self.last_validated_intervals: list[ProposedInterval] = []

    def is_available(self) -> bool:
        if not self._api_key:
            return False
        return self._client_factory is not None or importlib.util.find_spec("google.genai") is not None

    def _client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        try:
            from google import genai
            from google.genai import types as genai_types
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise AdapterUnavailable(f"google-genai is not installed: {exc}") from exc
        return genai.Client(
            api_key=self._api_key,
            http_options=genai_types.HttpOptions(timeout=int(self.timeout_seconds * 1000)),
        )

    def _ffmpeg_frames(
        self,
        video_path: Path,
        duration: float,
        fps: float,
        max_side: int,
        max_frames: int,
    ) -> list[tuple[float, bytes]]:
        """Extract small JPEG frames with ffmpeg (no OpenCV/torch dependency)."""
        try:
            import imageio_ffmpeg
        except ImportError as exc:  # pragma: no cover - required runtime dependency
            raise AdapterUnavailable(f"imageio-ffmpeg is not installed: {exc}") from exc
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        with tempfile.TemporaryDirectory(prefix="gemini-frames-") as raw:
            out = Path(raw)
            command = [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(video_path),
                "-vf",
                f"fps={fps:.6f},scale={max_side}:{max_side}:force_original_aspect_ratio=decrease",
                "-q:v",
                "6",
                "-frames:v",
                str(max_frames),
                str(out / "frame-%06d.jpg"),
            ]
            try:
                subprocess.run(command, check=True, capture_output=True, timeout=300)
            except (OSError, subprocess.SubprocessError) as exc:
                raise AdapterError(f"could not sample video frames: {exc}") from exc
            frames: list[tuple[float, bytes]] = []
            for index, path in enumerate(sorted(out.glob("frame-*.jpg"))):
                frames.append((index / fps, path.read_bytes()))
            return frames

    def _frames(self, request: ProposalRequest) -> list[tuple[float, bytes]]:
        duration = max(0.0, request.duration_seconds)
        fps = self.frame_fps
        if duration * fps > self.max_frames:
            fps = max(1.0 / max(duration, 1.0), self.max_frames / max(duration, 1.0))
        self._effective_fps = fps
        if self._frame_extractor is not None:
            return self._frame_extractor(
                request.video_path, duration, fps, self.max_frame_side, self.max_frames
            )
        return self._ffmpeg_frames(request.video_path, duration, fps, self.max_frame_side, self.max_frames)

    @staticmethod
    def _frame_prompt(frame_count: int, fps: float, offset: float) -> str:
        return (
            f"Video duration: see frames. Frames are chronological, sampled at {fps:.3f} fps.\n"
            f"The first frame of this batch is at t={offset:.3f} s; frame k in this batch is at "
            f"t={offset:.3f} + k/{fps:.3f} s.\n"
            f"Number of frames in this request: {frame_count}.\n"
            "Find every occurrence of the event and return the JSON contract."
        )

    def _batches(self, frames: list[tuple[float, bytes]]) -> list[list[tuple[float, bytes]]]:
        """Bound frame count, inline payload size and optional time windows."""
        batches: list[list[tuple[float, bytes]]] = []
        current: list[tuple[float, bytes]] = []
        size = 0
        for frame in frames:
            frame_size = len(frame[1])
            if current and (
                len(current) >= self.frames_per_request
                or size + frame_size > self.max_request_bytes
                or (
                    self.window_seconds is not None
                    and frame[0] - current[0][0] >= self.window_seconds
                )
            ):
                batches.append(current)
                current, size = [], 0
            current.append(frame)
            size += frame_size
        if current:
            batches.append(current)
        return batches

    def _generate_batch(
        self,
        client: Any,
        genai_types: Any,
        batch: list[tuple[float, bytes]],
        action_text: str,
    ) -> tuple[list[dict[str, Any]], dict[str, int]]:
        frames = [genai_types.Part.from_bytes(data=data, mime_type="image/jpeg") for _, data in batch]
        prompt = self._frame_prompt(len(batch), self._effective_fps, batch[0][0])
        response = client.models.generate_content(
            model=self.model,
            contents=[*frames, f"Event to localize: {action_text}\n{prompt}"],
            config=genai_types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                temperature=0.0,
                response_mime_type="application/json",
            ),
        )
        return _parse_events(getattr(response, "text", "") or ""), _usage(response)

    def _sleep_cooperative(
        self,
        seconds: float,
        progress_cb: Callable[[float], None] | None,
        fraction: float,
    ) -> None:
        """Sleep before retrying a 429 while still honoring job cancellation."""
        if self._sleep_fn is not None:
            self._sleep_fn(seconds)
            if progress_cb is not None:
                progress_cb(fraction)
            return
        remaining = max(0.0, seconds)
        elapsed = 0.0
        while remaining > 0.0:
            step = min(1.0, remaining)
            time.sleep(step)
            remaining -= step
            elapsed += step
            if progress_cb is not None and (elapsed >= 2.0 or remaining <= 0.0):
                progress_cb(fraction)
                elapsed = 0.0

    def propose(self, request: ProposalRequest) -> list[ProposedInterval]:
        self.last_usage = {}
        self.last_requests = 0
        self.last_diagnostics = {}
        self.last_provider_events = []
        self.last_validated_intervals = []
        if not self._api_key and self._client_factory is None:
            raise AdapterUnavailable(
                "Gemini adapter is not configured: set GEMINI_API_KEY in the environment or .env."
            )
        try:
            from google.genai import types as genai_types
        except ImportError:  # pragma: no cover - only without the optional dependency
            genai_types = None

        client = self._client()
        self.last_diagnostics = {
            "provider_raw_count": 0,
            "adapter_validated_count": 0,
            "worker_ranked_count": 0,
            "adapter_batches": 0,
            "succeeded_batches": 0,
            "provider_requests": 0,
            "rate_limit_retries": 0,
        }
        self.last_provider_events = []
        self.last_validated_intervals = []
        try:
            frames = self._frames(request)
            if not frames:
                raise InvalidProposal("Gemini adapter could not extract any video frame.")
            events: list[dict[str, Any]] = []
            batches = self._batches(frames)
            self.last_diagnostics["adapter_batches"] = len(batches)
            processed = 0
            for batch_index, batch in enumerate(batches):
                fraction = min(0.9, processed / max(len(frames), 1))
                if request.progress:
                    request.progress(fraction)
                for attempt in range(self.rate_limit_max_retries + 1):
                    self.last_requests += 1
                    self.last_diagnostics["provider_requests"] = self.last_requests
                    try:
                        parsed, usage = self._generate_batch(
                            client, genai_types, batch, request.action_text
                        )
                        break
                    except (AdapterUnavailable, InvalidProposal, JobInterrupted):
                        raise
                    except Exception as exc:
                        if not _is_rate_limit_error(exc) or attempt >= self.rate_limit_max_retries:
                            raise
                        delay = _parse_retry_delay_seconds(str(exc), attempt)
                        self.last_diagnostics["rate_limit_retries"] += 1
                        logger.warning(
                            "Gemini batch %s/%s hit rate limit (retry %s/%s); waiting %.1fs",
                            batch_index + 1,
                            len(batches),
                            attempt + 1,
                            self.rate_limit_max_retries,
                            delay,
                        )
                        self._sleep_cooperative(delay, request.progress, fraction)
                events.extend(parsed)
                self.last_diagnostics["provider_raw_count"] += len(parsed)
                self.last_diagnostics["succeeded_batches"] += 1
                for key, value in usage.items():
                    self.last_usage[key] = self.last_usage.get(key, 0) + value
                processed += len(batch)
        except (AdapterUnavailable, InvalidProposal, JobInterrupted):
            raise
        except Exception as exc:  # network/quota/decoding are retryable model failures
            name = type(exc).__name__
            if _is_rate_limit_error(exc):
                raise AdapterError(f"Gemini quota or rate limit: {name}: {exc}") from exc
            if _is_permanent_client_error(exc):
                raise NonRetryableAdapterError(f"Gemini request failed: {name}: {exc}") from exc
            raise AdapterError(f"Gemini request failed: {name}: {exc}") from exc
        finally:
            self.last_diagnostics["provider_requests"] = self.last_requests
            self.last_diagnostics["token_usage"] = dict(self.last_usage)

        intervals: list[ProposedInterval] = []
        for event in events:
            try:
                start = float(event["start_seconds"])
                end = float(event["end_seconds"])
            except (KeyError, TypeError, ValueError):
                continue
            if start < 0.0 or start >= request.duration_seconds or end <= start:
                continue
            end = min(end, request.duration_seconds)
            if end - start < request.min_duration_seconds:
                continue
            if end - start > request.max_duration_seconds:
                end = min(request.duration_seconds, start + request.max_duration_seconds)
            try:
                score = min(1.0, max(0.0, float(event.get("confidence", 0.0))))
            except (TypeError, ValueError):
                score = 0.0
            intervals.append(
                ProposedInterval(
                    start_seconds=start,
                    end_seconds=end,
                    score=score,
                    notes=str(event.get("description", ""))[:500],
                )
            )
        intervals.sort(key=lambda item: (item.start_seconds, item.end_seconds))
        self.last_provider_events = events
        self.last_validated_intervals = intervals
        self.last_diagnostics.update(
            {
                "adapter_validated_count": len(intervals),
                "provider_requests": self.last_requests,
                "token_usage": dict(self.last_usage),
            }
        )
        # Exhaustive by contract: every validated interval goes to the worker.
        # Ranking (by confidence) and any cap belong to the worker/non-exhaustive path.
        return intervals
