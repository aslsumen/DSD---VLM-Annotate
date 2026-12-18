"""Read-only Admin Benchmarks summary: committed snapshot + optional local evidence overlay.

The committed snapshot (`docs/benchmarks/latest_benchmarks_summary.json`) makes the
Admin Benchmarks tab work identically on a fresh clone. The optional ignored overlay
under `eval_results/benchmark_kpis/` only adds compact, allow-listed local run rows;
no file paths, reviewer identities or secrets are returned.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..config import REPO_ROOT

SNAPSHOT_PATH = REPO_ROOT / "docs" / "benchmarks" / "latest_benchmarks_summary.json"
LOCAL_BENCHMARK_DIR = REPO_ROOT / "eval_results" / "benchmark_kpis"
MAX_OVERLAY_FILES = 64
MAX_OVERLAY_BYTES = 2 * 1024 * 1024


class BenchmarkSnapshotError(Exception):
    """The committed benchmark snapshot is missing or malformed."""


def load_snapshot(path: Path | None = None) -> dict[str, Any]:
    source = path or SNAPSHOT_PATH
    try:
        raw = source.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise BenchmarkSnapshotError(f"benchmark snapshot is unavailable: {type(exc).__name__}") from exc
    if not isinstance(data, dict) or data.get("schema") != "vlm-admin-benchmarks-v1":
        raise BenchmarkSnapshotError("benchmark snapshot has an unexpected schema")
    return data


def _local_run(path: Path) -> dict[str, Any] | None:
    try:
        if path.stat().st_size > MAX_OVERLAY_BYTES:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    config = data.get("config") if isinstance(data.get("config"), dict) else {}
    aggregate = data.get("aggregate") if isinstance(data.get("aggregate"), dict) else {}
    runtime = data.get("runtime") if isinstance(data.get("runtime"), dict) else {}
    return {
        "id": path.stem.removeprefix("kpi_"),
        "model": str(config.get("model", "unknown")),
        "dataset": str(config.get("dataset", "unknown")),
        "prompt_mode": str(config.get("prompt_mode", "unknown")),
        "algorithm_mode": str(config.get("algorithm_mode", "unknown")),
        "n_units": aggregate.get("n_units"),
        "event_recall_iou03": aggregate.get("event_recall_iou03"),
        "event_recall_iou05": aggregate.get("event_recall_iou05"),
        "temporal_miou": aggregate.get("temporal_miou"),
        "coverage": aggregate.get("coverage"),
        "complete_clip_rate": aggregate.get("complete_clip_rate"),
        "false_positives_iou03": aggregate.get("false_positives_iou03"),
        "total_processing_seconds": runtime.get("total_processing_seconds"),
        "peak_vram_mb": runtime.get("peak_vram_mb"),
        "errors": runtime.get("errors") if isinstance(runtime.get("errors"), list) else [],
    }


def local_overlay(local_dir: Path | None = None) -> list[dict[str, Any]]:
    """Compact overlay of local benchmark JSONs; missing/ignored dir is fine."""
    directory = local_dir or LOCAL_BENCHMARK_DIR
    if not directory.is_dir():
        return []
    try:
        files = sorted(directory.glob("kpi_*.json"), key=lambda item: item.name)[:MAX_OVERLAY_FILES]
    except OSError:
        return []
    runs: list[dict[str, Any]] = []
    for path in files:
        run = _local_run(path)
        if run is not None:
            runs.append(run)
    return runs


def get_benchmarks_summary(
    *, snapshot_path: Path | None = None, local_dir: Path | None = None
) -> dict[str, Any]:
    snapshot = load_snapshot(snapshot_path)
    runs = local_overlay(local_dir)
    return {
        **snapshot,
        "sources": {
            "snapshot": "docs/benchmarks/latest_benchmarks_summary.json",
            "local_overlay": "eval_results/benchmark_kpis (optional, ignored local evidence)",
            "local_overlay_count": len(runs),
        },
        "local_overlay": runs,
    }
