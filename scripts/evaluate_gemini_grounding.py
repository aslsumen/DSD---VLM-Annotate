#!/usr/bin/env python
"""Controlled Gemini grounding evaluation: single batch vs time-windowed batches.

The script creates a synthetic 54 s, 128x128, 10 fps video in a system temporary
directory (deleted on exit), with a red square appearing 13 times at
[4k+1, 4k+3] for k=0..12. It then runs the Gemini adapter with the current
single-batch strategy and with short time windows, and reports recall,
retention, false positives, duplicates, boundary error, latency and token use.

It never writes video or API keys into the repository. The optional Markdown
summary is safe to commit because it contains only aggregate metrics.

Run from the repository root:
    python scripts/evaluate_gemini_grounding.py

Without a local GEMINI_API_KEY the script still builds the video and explains
what would run; use --skip-live to avoid the API call explicitly.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.adapters import ProposalRequest
from app.adapters.gemini import GeminiAdapter
from app.config import Settings

DURATION = 54.0
GT = [(4 * k + 1.0, 4 * k + 3.0) for k in range(13)]
ACTION = "a red square appears on a black background"


def _make_video(path: Path) -> None:
    import imageio_ffmpeg

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    enable = "+".join(f"between(t,{start},{end})" for start, end in GT)
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=128x128:r=10:d=54",
        "-vf",
        f"drawbox=x=44:y=44:w=40:h=40:color=red:t=fill:enable='{enable}'",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-y",
        str(path),
    ]
    import subprocess

    subprocess.run(command, check=True, capture_output=True, timeout=300)


def _overlap(a: tuple[float, float], b: tuple[float, float]) -> float:
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0]))


def _events(events: list[Any]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for event in events:
        if isinstance(event, dict):
            start, end = event.get("start_seconds"), event.get("end_seconds")
        else:
            start, end = event.start_seconds, event.end_seconds
        try:
            out.append((float(start), float(end)))
        except (TypeError, ValueError):
            continue
    return out


def _match(
    events: list[tuple[float, float]], ground_truth: list[tuple[float, float]]
) -> tuple[list[tuple[tuple[float, float], tuple[float, float]]], list[tuple[float, float]]]:
    """Greedy one-to-one overlap matching (at least 30% of the GT interval)."""
    matched: list[tuple[tuple[float, float], tuple[float, float]]] = []
    used: set[int] = set()
    for gt in ground_truth:
        best = None
        best_overlap = 0.0
        for index, event in enumerate(events):
            if index in used:
                continue
            overlap = _overlap(event, gt)
            if overlap >= 0.3 * max(0.1, gt[1] - gt[0]) and overlap > best_overlap:
                best, best_overlap = index, overlap
        if best is not None:
            used.add(best)
            matched.append((gt, events[best]))
    unmatched = [event for index, event in enumerate(events) if index not in used]
    return matched, unmatched


def _duplicates(events: list[tuple[float, float]]) -> int:
    count = 0
    for i, first in enumerate(events):
        for second in events[i + 1 :]:
            union = max(first[1], second[1]) - min(first[0], second[0])
            if union > 0 and _overlap(first, second) / union >= 0.5:
                count += 1
    return count


def _metrics(events: list[tuple[float, float]]) -> dict[str, Any]:
    matched, unmatched = _match(events, GT)
    boundary_error = [
        abs(predicted[0] - gt[0]) + abs(predicted[1] - gt[1]) for gt, predicted in matched
    ]
    return {
        "count": len(events),
        "recall": round(len(matched) / len(GT), 4),
        "matched": len(matched),
        "false_positives": len(unmatched),
        "duplicates": _duplicates(events),
        "mean_boundary_abs_error_seconds": round(
            sum(boundary_error) / len(boundary_error), 3
        ) if boundary_error else None,
        "events": events,
    }


def _run_mode(
    *,
    settings: Settings,
    video: Path,
    model: str,
    window_seconds: float | None,
    max_candidates: int,
    min_duration: float,
    max_duration: float,
    retries: int = 2,
) -> dict[str, Any]:
    adapter = GeminiAdapter(
        settings.gemini_api_key,
        model,
        timeout_seconds=settings.gemini_timeout_seconds,
        frame_fps=settings.gemini_frame_fps,
        max_frame_side=settings.gemini_max_frame_side,
        frames_per_request=settings.gemini_frames_per_request,
        max_frames=settings.gemini_max_frames,
        max_request_bytes=settings.gemini_max_request_bytes,
        window_seconds=window_seconds,
    )
    request = ProposalRequest(
        video_path=video,
        duration_seconds=DURATION,
        action_text=ACTION,
        max_candidates=max_candidates,
        min_duration_seconds=min_duration,
        max_duration_seconds=max_duration,
    )
    started = time.perf_counter()
    for attempt in range(1, retries + 1):
        try:
            intervals = adapter.propose(request)
            break
        except Exception as exc:
            if attempt == retries:
                raise
            print(
                f"{adapter.version} attempt {attempt}/{retries} failed: "
                f"{type(exc).__name__}: {exc}; retrying",
                file=sys.stderr,
            )
            time.sleep(5 * attempt)
    elapsed = round(time.perf_counter() - started, 3)
    raw_events = _events(adapter.last_provider_events)
    validated_events = _events(adapter.last_validated_intervals)
    provider = _metrics(raw_events)
    validated = _metrics(validated_events)
    # Every valid interval is expected to reach the worker without truncation.
    worker_ranked_count = len(intervals)
    return {
        "mode": "windowed" if window_seconds is not None else "single-batch",
        "window_seconds": window_seconds,
        "batches": adapter.last_diagnostics.get("adapter_batches"),
        "requests": adapter.last_requests,
        "provider_raw_count": adapter.last_diagnostics.get("provider_raw_count"),
        "adapter_validated_count": adapter.last_diagnostics.get("adapter_validated_count"),
        "worker_ranked_count": worker_ranked_count,
        "provider": provider,
        "adapter": validated,
        "adapter_retention": (
            round(validated["count"] / provider["count"], 4) if provider["count"] else 1.0
        ),
        "latency_seconds": elapsed,
        "token_usage": dict(adapter.last_usage),
    }


def _summary(results: list[dict[str, Any]], model: str) -> str:
    single = next(item for item in results if item["mode"] == "single-batch")
    windowed = next(item for item in results if item["mode"] == "windowed")
    delta_recall = windowed["adapter"]["recall"] - single["adapter"]["recall"]
    delta_tokens = (
        windowed.get("token_usage", {}).get("total_token_count", 0)
        - single.get("token_usage", {}).get("total_token_count", 0)
    )
    recommendation = (
        "windowed batching is a candidate for Beta **only if** it continues to match or beat "
        "single-batch recall on real footage while keeping requests inside the free-tier budget; "
        "the current default stays single-batch until that validation is done"
    )
    return f"""# Gemini grounding controlled evaluation

Generated: {datetime.now(UTC).isoformat(timespec="seconds")}  
Model: `{model}`  
Synthetic video: {DURATION:.0f} s, 128x128, 10 fps, red square at `[4k+1, 4k+3]` for k=0..12.  
No video, key or temporary file is stored in the repository.

## Results

| mode | provider raw | adapter validated | worker ranked | provider recall | adapter recall | retention | false positives | duplicates | boundary MAE (s) | latency (s) | total tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| single-batch | {single['provider_raw_count']} | {single['adapter_validated_count']} | {single['worker_ranked_count']} | {single['provider']['recall']:.1%} | {single['adapter']['recall']:.1%} | {single['adapter_retention']:.1%} | {single['adapter']['false_positives']} | {single['adapter']['duplicates']} | {single['adapter']['mean_boundary_abs_error_seconds']} | {single['latency_seconds']} | {single.get('token_usage', {}).get('total_token_count', 0)} |
| windowed | {windowed['provider_raw_count']} | {windowed['adapter_validated_count']} | {windowed['worker_ranked_count']} | {windowed['provider']['recall']:.1%} | {windowed['adapter']['recall']:.1%} | {windowed['adapter_retention']:.1%} | {windowed['adapter']['false_positives']} | {windowed['adapter']['duplicates']} | {windowed['adapter']['mean_boundary_abs_error_seconds']} | {windowed['latency_seconds']} | {windowed.get('token_usage', {}).get('total_token_count', 0)} |

## Recommendation

Delta adapter recall windowed-minus-single: **{delta_recall:+.1%}**.  
Delta total tokens windowed-minus-single: **{delta_tokens:+d}**.  
{recommendation}.

## Raw machine-readable result

```json
{json.dumps(results, indent=2, sort_keys=True)}
```
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-live", action="store_true", help="build the video but do not call Gemini")
    parser.add_argument(
        "--output",
        default=str(ROOT / "docs" / "evidence" / "gemini-controlled-eval-2026-12-08.md"),
    )
    parser.add_argument("--max-candidates", type=int, default=12)
    parser.add_argument("--window-seconds", type=float, default=12.0)
    parser.add_argument(
        "--model",
        default=None,
        help="Gemini Flash model override; default is VLM_GEMINI_MODEL",
    )
    parser.add_argument("--retries", type=int, default=2)
    args = parser.parse_args(argv)

    settings = Settings()
    model = args.model or settings.gemini_model
    if not settings.gemini_api_key and not args.skip_live:
        print("No GEMINI_API_KEY configured; use --skip-live or set it in the environment.")
        return 2

    with tempfile.TemporaryDirectory(prefix="gemini-controlled-eval-") as raw:
        video = Path(raw) / "synthetic-54s.mp4"
        _make_video(video)
        print(f"synthetic video: {video} ({video.stat().st_size} bytes)")
        if args.skip_live:
            print("--skip-live: refusing to call Gemini; video was created and removed by TemporaryDirectory.")
            return 0
        results = [
            _run_mode(
                settings=settings,
                video=video,
                model=model,
                window_seconds=None,
                max_candidates=args.max_candidates,
                min_duration=0.5,
                max_duration=6.0,
                retries=args.retries,
            ),
            _run_mode(
                settings=settings,
                video=video,
                model=model,
                window_seconds=args.window_seconds,
                max_candidates=args.max_candidates,
                min_duration=0.5,
                max_duration=6.0,
                retries=args.retries,
            ),
        ]

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(_summary(results, model), encoding="utf-8")
    print(json.dumps(results, indent=2, sort_keys=True))
    print(f"summary written to {output.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
