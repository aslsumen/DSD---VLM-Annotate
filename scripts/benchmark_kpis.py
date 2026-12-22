#!/usr/bin/env python
"""Benchmark KPIs for VLM Annotate / VideoJev and Gemini adapters.

The scorer is deterministic and model-free: it reads one ``events.json`` per evaluated
unit (video or composite) and writes a JSON summary plus flat CSV tables under
``eval_results/benchmark_kpis/``.  ``--run`` optionally executes the real model first
(videojev through the engine CLI, gemini through the backend adapter); unit tests and
Session-1 verification are synthetic and never load a model or call an API.

Examples (Session 2):
  # Score existing engine runs for the three 10/20/30-minute composites
  video_grounding/.venv/bin/python scripts/benchmark_kpis.py \
      --model videojev --dataset long --prompt-mode raw --algorithm-mode improved

  # Generate + score the first 3 cooking videos with the recall-first preset
  video_grounding/.venv/bin/python scripts/benchmark_kpis.py \
      --model videojev --dataset cooking --algorithm-mode improved \
      --max-videos 3 --run

Metric definitions are repeated in every JSON summary (``metric_definitions``).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import warnings
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = ROOT / "eval_datasets"
DEFAULT_GT_DIR = ROOT / "video_grounding" / "benchmarks"
DEFAULT_PRED_ROOT = ROOT / "eval_results" / "predictions"
DEFAULT_OUT_DIR = ROOT / "eval_results" / "benchmark_kpis"
DEFAULT_ENGINE_CONFIG = ROOT / "models" / "videojev-8gb.yaml"

METRIC_DEFINITIONS = {
    "event_recall_iou03": "one-to-one greedy temporal matches (same query_id) with IoU >= 0.3 / total GT events",
    "event_recall_iou05": "one-to-one greedy temporal matches with IoU >= 0.5 / total GT events",
    "event_recall_overlap0": "one-to-one greedy temporal matches with IoU > 0 / total GT events",
    "coverage": "GT events with >=50% of their duration inside one candidate of the same query / total GT events (not one-to-one; main docs' recall KPI)",
    "temporal_miou": "sum of IoU over all one-to-one matches (IoU>0) / total GT events (engine evaluation.py definition)",
    "temporal_iou_matched_mean": "mean IoU over one-to-one matched pairs (IoU>0)",
    "temporal_iou_at_iou03_mean": "mean IoU over matches with IoU >= 0.3",
    "complete_clip_rate": "among matches with IoU >= 0.3, share whose clip bounds cover the GT with up to 2.0 s tolerance at either end (heldout_bench.py definition; target >=85%)",
    "complete_clip_rate_85pct": "among matches with IoU >= 0.3, share whose clip covers >=85% of the GT duration (alternate containment diagnostic)",
    "complete_clip_rate_strict": "among matches with IoU >= 0.3, share whose clip fully contains [GT start, GT end] with no tolerance",
    "precision_at_iou03": "matches with IoU >= 0.3 / all predicted events",
    "precision_at_overlap0": "matches with IoU > 0 / all predicted events",
    "false_positives_iou03": "predicted events not matched at IoU >= 0.3",
    "false_positives_overlap0": "predicted events not matched at IoU > 0",
    "absent_prompt_candidates": "predictions for evaluated prompts without GT; unknown IDs count only as false positives",
    "review_load": "sum candidate seconds / sum of per-unit (video seconds * prompts evaluated); candidate spans clipped to the video",
    "candidate_minutes_per_video_hour": "sum candidate seconds / 60 / (video seconds / 3600)",
    "candidate_minutes_per_prompt_hour": "candidate minutes / sum of per-unit prompt hours",
    "cold_load_seconds": "mean manifest timing model_load_s across evaluated units (measured cold/stale process wall time; missing if not recorded)",
    "time_to_first_clip_seconds": "mean manifest timing first_clip_s (job start until first clip export; missing when clips are disabled or absent)",
    "total_processing_seconds": "sum manifest timing total_s (model load + scan + refine + verify + export) across units",
    "speed_ratio": "total video seconds / total processing seconds (x realtime; higher is faster)",
    "real_time_factor": "total processing seconds / total video seconds (lower is faster)",
    "peak_vram_mb": "maximum metrics.json peak_vram_bytes over units, in MiB",
    "oom_downgrades": "sum metrics.json oom_downgrades over units",
    "errors": "count of missing/incomplete result errors (details in summary.errors)",
}


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _load_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _measurement(value: Any, *, count: bool = False) -> float | int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value < 0 or value > sys.float_info.max or not math.isfinite(value):
        return None
    if count:
        return int(value) if int(value) == value else None
    return value


def _overlap(a: tuple[float, float], b: tuple[float, float]) -> float:
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0]))


def _iou(a: tuple[float, float], b: tuple[float, float]) -> float:
    inter = _overlap(a, b)
    union = max(a[1], b[1]) - min(a[0], b[0])  # union span for overlapping intervals
    return inter / union if union > 0 else 0.0


def _event_bounds(event: dict[str, Any]) -> tuple[float, float]:
    for sk, ek in (
        ("event_start_sec", "event_end_sec"),
        ("start_sec", "end_sec"),
        ("start_seconds", "end_seconds"),
        ("start", "end"),
    ):
        if sk in event and ek in event:
            return float(event[sk]), float(event[ek])
    raise ValueError(f"event has no start/end fields: {sorted(event)}")


def _clip_bounds(event: dict[str, Any]) -> tuple[float, float]:
    s, e = _event_bounds(event)
    cs = event.get("clip_start_sec", event.get("clip_start_seconds"))
    ce = event.get("clip_end_sec", event.get("clip_end_seconds"))
    try:
        return (float(cs) if cs is not None else s, float(ce) if ce is not None else e)
    except (TypeError, ValueError):
        return s, e


def _gt_bounds(event: dict[str, Any]) -> tuple[float, float]:
    return _event_bounds(event)


def _match_one_to_one(
    preds: list[dict[str, Any]], gts: list[dict[str, Any]]
) -> list[tuple[float, dict[str, Any], dict[str, Any]]]:
    """Greedy one-to-one matching by descending IoU, ties by prediction then GT order."""
    cand = sorted(
        (
            (_iou(_event_bounds(p), _gt_bounds(g)), i, j)
            for i, p in enumerate(preds)
            for j, g in enumerate(gts)
            if _event_query(p) == _event_query(g)
        ),
        key=lambda c: (-c[0], c[1], c[2]),
    )
    used_p: set[int] = set()
    used_g: set[int] = set()
    out: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
    for iou, i, j in cand:
        if iou <= 0 or i in used_p or j in used_g:
            continue
        used_p.add(i)
        used_g.add(j)
        out.append((iou, preds[i], gts[j]))
    return out


def _query_id(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    return str(value) if str(value).strip() else ""


def _prompt_ids(prompts: list[dict[str, Any]]) -> list[str]:
    return [_query_id(p["query_id"]) for p in prompts]


def _event_query(event: dict[str, Any]) -> str:
    value = event.get("query_id", event.get("prompt_id"))
    return _query_id(value)


def score_unit(
    prediction: dict[str, Any],
    gt_events: list[dict[str, Any]],
    prompts: list[dict[str, Any]],
    duration_seconds: float,
    *,
    runtime: dict[str, Any] | None = None,
    unit_id: str = "",
) -> dict[str, Any]:
    """Compute every accuracy/load KPI for one unit from raw prediction and GT events."""
    preds = prediction.get("events", [])
    if not isinstance(preds, list) or not all(isinstance(e, dict) for e in preds):
        raise ValueError("invalid prediction events")
    if not all(isinstance(g, dict) for g in gt_events):
        raise ValueError("invalid ground truth events")
    gts = gt_events
    duration = _measurement(duration_seconds or prediction.get("video_duration_sec")) or 0
    for event in [*preds, *gts]:
        start, end = _event_bounds(event)
        if not math.isfinite(start) or not math.isfinite(end) or end <= max(start, 0):
            raise ValueError("invalid event interval")
    if duration and any(_gt_bounds(g)[0] >= duration for g in gts):
        raise ValueError("ground truth starts outside the video")
    prompt_ids = _prompt_ids(prompts)
    prompt_set = set(prompt_ids)
    if len(prompt_set) != len(prompt_ids) or "" in prompt_set:
        raise ValueError("expected unique nonempty prompt IDs")
    # Older single-prompt files can omit identity altogether. Never override an
    # explicit (even invalid) identity or infer one for multi-prompt inputs.
    if len(prompt_ids) == 1 and prompt_ids[0]:
        def identify(event: dict[str, Any]) -> dict[str, Any]:
            if "query_id" in event or "prompt_id" in event or "action" in event:
                return event
            return {**event, "query_id": prompt_ids[0]}

        preds = [identify(event) for event in preds]
        gts = [identify(event) for event in gts]
    present_ids = prompt_set.intersection(_event_query(g) for g in gts) - {""}
    absent_ids = prompt_set - present_ids
    n_gt, n_pred = len(gts), len(preds)

    matches = _match_one_to_one(preds, [g for g in gts if _event_query(g) in present_ids])
    hits03 = [m for m in matches if m[0] >= 0.3 - 1e-12]
    hits05 = [m for m in matches if m[0] >= 0.5 - 1e-12]
    n_absent_pred = sum(1 for e in preds if _event_query(e) in absent_ids)
    n_present_pred = sum(1 for e in preds if _event_query(e) in present_ids)

    covered = 0
    for g in gts:
        gs, ge = _gt_bounds(g)
        gd = ge - gs
        q = _event_query(g)
        if gd <= 0 or q not in present_ids:
            continue
        if any(
            _event_query(p) == q
            and _overlap(_event_bounds(p), (gs, ge)) / gd >= 0.5 - 1e-12
            for p in preds
        ):
            covered += 1

    complete = complete85 = complete_strict = 0
    boundary_errors = []
    iou03_sum = 0.0
    for iou, p, g in hits03:
        ps, pe = _event_bounds(p)
        gs, ge = _gt_bounds(g)
        cs, ce = _clip_bounds(p)
        # heldout_bench.py: clip covers GT if at most 2 s is missing at either end.
        if cs - 2.0 - 1e-6 <= gs and ge <= ce + 2.0 + 1e-6:
            complete += 1
        gd = max(0.0, ge - gs)
        if gd > 0 and _overlap((cs, ce), (gs, ge)) / gd >= 0.85 - 1e-9:
            complete85 += 1
        if cs <= gs and ce >= ge:
            complete_strict += 1
        boundary_errors.extend((abs(ps - gs), abs(pe - ge)))
        iou03_sum += iou

    spans = [
        max(0.0, min(duration, _event_bounds(e)[1]) - max(0.0, _event_bounds(e)[0]))
        if duration > 0
        else max(0.0, _event_bounds(e)[1] - _event_bounds(e)[0])
        for e in preds
    ]
    cand_sec = _finite_sum(spans)
    prompt_count = len(prompt_ids)
    load = math.fsum(span / duration for span in spans) if duration else None
    temporal_iou_sum = math.fsum(iou for iou, _, _ in matches)
    matched_count = len(matches)

    result: dict[str, Any] = {
        "unit_id": unit_id,
        "video_duration_seconds": duration,
        "n_prompts": len(prompt_ids),
        "n_present_prompts": len(present_ids),
        "n_absent_prompts": len(absent_ids),
        "gt_events": n_gt,
        "predicted_events": n_pred,
        "present_prompt_candidates": n_present_pred,
        "absent_prompt_candidates": n_absent_pred,
        "matches_overlap0": matched_count,
        "matches_iou03": len(hits03),
        "matches_iou05": len(hits05),
        "covered_gt": covered,
        "complete_clips": complete,
        "complete_clips_85pct": complete85,
        "complete_clips_strict": complete_strict,
        "event_recall_iou03": len(hits03) / n_gt if n_gt else None,
        "event_recall_iou05": len(hits05) / n_gt if n_gt else None,
        "event_recall_overlap0": matched_count / n_gt if n_gt else None,
        "coverage": covered / n_gt if n_gt else None,
        "temporal_miou": temporal_iou_sum / n_gt if n_gt else None,
        "temporal_iou_matched_mean": temporal_iou_sum / matched_count if matched_count else None,
        "temporal_iou_at_iou03_mean": iou03_sum / len(hits03) if hits03 else None,
        "complete_clip_rate": complete / len(hits03) if hits03 else None,
        "complete_clip_rate_85pct": complete85 / len(hits03) if hits03 else None,
        "complete_clip_rate_strict": complete_strict / len(hits03) if hits03 else None,
        "precision_at_iou03": len(hits03) / n_pred if n_pred else None,
        "precision_at_overlap0": matched_count / n_pred if n_pred else None,
        "false_positives_iou03": n_pred - len(hits03),
        "false_positives_overlap0": n_pred - matched_count,
        "boundary_adjust_mean": math.fsum(err / len(boundary_errors) for err in boundary_errors) if hits03 else None,
        "candidate_seconds": cand_sec,
        "candidate_minutes_per_video_hour": load * 60 if duration else None,
        "candidate_minutes_per_prompt_hour": load * 60 / prompt_count if duration and prompt_count else None,
        "review_load": load / prompt_count if duration and prompt_count else None,
        "candidates_per_present_prompt": (
            n_present_pred / len(present_ids) if present_ids else None
        ),
        "candidates_per_absent_prompt": (
            n_absent_pred / len(absent_ids) if absent_ids else None
        ),
    }
    if runtime is not None:
        result["runtime"] = runtime
    return result


def _finite_sum(values: list[float]) -> float | None:
    try:
        return _measurement(math.fsum(values))
    except OverflowError:
        return None


def _ratio(num: float, den: float, digits: int = 6) -> float | None:
    return _measurement(round(float(num) / float(den), digits)) if den else None


def aggregate_metrics(unit_rows: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Micro-aggregate per-unit KPI rows and runtime records."""
    sum_keys = (
        "gt_events",
        "predicted_events",
        "present_prompt_candidates",
        "absent_prompt_candidates",
        "matches_overlap0",
        "matches_iou03",
        "matches_iou05",
        "covered_gt",
        "complete_clips",
        "complete_clips_85pct",
        "complete_clips_strict",
        "false_positives_iou03",
        "false_positives_overlap0",
    )
    s = {k: sum(int(r.get(k, 0) or 0) for r in unit_rows) for k in sum_keys}
    gt = s["gt_events"]
    pred = s["predicted_events"]
    hits03 = s["matches_iou03"]
    # Weighted means from per-unit values.
    temporal_sum = math.fsum((r.get("temporal_miou") or 0.0) * (r.get("gt_events") or 0) for r in unit_rows)
    matched_count = s["matches_overlap0"]
    matched_mean = None
    if matched_count:
        matched_mean = sum(
            (r.get("temporal_iou_matched_mean") or 0.0) * (r.get("matches_overlap0") or 0)
            for r in unit_rows
        ) / matched_count
    iou03_mean = None
    if hits03:
        iou03_mean = sum(
            (r.get("temporal_iou_at_iou03_mean") or 0.0) * (r.get("matches_iou03") or 0)
            for r in unit_rows
        ) / hits03
    boundary_mean = None
    if hits03:
        boundary_mean = math.fsum(
            (r.get("boundary_adjust_mean") or 0.0) * ((r.get("matches_iou03") or 0) / hits03)
            for r in unit_rows
        )
    durations = [_measurement(r.get("video_duration_seconds")) for r in unit_rows]
    counts = [_measurement(r.get("n_prompts"), count=True) for r in unit_rows]
    candidates = [_measurement(r.get("candidate_seconds")) for r in unit_rows]
    total_video_sec = _finite_sum([d or 0 for d in durations])
    total_prompt_count = sum(n or 0 for n in counts)
    total_cand_sec = _finite_sum(candidates) if None not in candidates else None
    durations_known = bool(unit_rows) and all(durations)
    # Scale both sides equally so exposure ratios survive extreme durations.
    video_load = prompt_load = None
    if durations_known and None not in candidates:
        scale = max(durations)
        seconds = math.fsum(c / scale for c in candidates)
        video_load = seconds / math.fsum(d / scale for d in durations)
        if all(counts):
            exposure = math.fsum(d / scale * n for d, n in zip(durations, counts, strict=True))
            prompt_load = seconds / exposure
    aggregate = {
        "n_units": len(unit_rows),
        "video_seconds": total_video_sec,
        "prompts_evaluated": total_prompt_count,
        **{k: s[k] for k in sum_keys},
        "event_recall_iou03": _ratio(hits03, gt),
        "event_recall_iou05": _ratio(s["matches_iou05"], gt),
        "event_recall_overlap0": _ratio(matched_count, gt),
        "coverage": _ratio(s["covered_gt"], gt),
        "temporal_miou": _ratio(temporal_sum, gt),
        "temporal_iou_matched_mean": round(matched_mean, 6) if matched_mean is not None else None,
        "temporal_iou_at_iou03_mean": round(iou03_mean, 6) if iou03_mean is not None else None,
        "complete_clip_rate": _ratio(s["complete_clips"], hits03),
        "complete_clip_rate_85pct": _ratio(s["complete_clips_85pct"], hits03),
        "complete_clip_rate_strict": _ratio(s["complete_clips_strict"], hits03),
        "precision_at_iou03": _ratio(hits03, pred),
        "precision_at_overlap0": _ratio(matched_count, pred),
        "boundary_adjust_mean": round(boundary_mean, 4) if boundary_mean is not None else None,
        "candidate_seconds": total_cand_sec,
        "candidate_minutes_per_video_hour": _measurement(round(video_load * 60, 4)) if video_load is not None else None,
        "candidate_minutes_per_prompt_hour": _measurement(round(prompt_load * 60, 4)) if prompt_load is not None else None,
        "review_load": _measurement(round(prompt_load, 6)) if prompt_load is not None else None,
    }

    runtimes = [r["runtime"] for r in unit_rows if isinstance(r.get("runtime"), dict)]

    def complete_sum(key: str) -> float | None:
        values = [_measurement(r.get(key), count=key != "total_processing_seconds") for r in runtimes]
        if not values or len(values) != len(unit_rows) or None in values:
            return None
        return _finite_sum(values) if key == "total_processing_seconds" else _measurement(sum(values))

    def measured(key: str) -> list[float]:
        return [v for r in runtimes if (v := _measurement(r.get(key))) is not None]

    total_proc = complete_sum("total_processing_seconds")
    cold_vals = measured("cold_load_seconds")
    ttc_vals = measured("time_to_first_clip_seconds")
    vram_vals = measured("peak_vram_mb")
    runtime_agg = {
        "cold_load_seconds": round(math.fsum(v / len(cold_vals) for v in cold_vals), 4) if cold_vals else None,
        "time_to_first_clip_seconds": round(math.fsum(v / len(ttc_vals) for v in ttc_vals), 4) if ttc_vals else None,
        "total_processing_seconds": total_proc,
        "video_seconds": total_video_sec,
        "speed_ratio": _ratio(total_video_sec, total_proc, 4) if durations_known and total_video_sec and total_proc else None,
        "real_time_factor": _ratio(total_proc, total_video_sec) if durations_known and total_video_sec and total_proc is not None else None,
        "peak_vram_mb": round(max(vram_vals), 2) if vram_vals else None,
        "oom_downgrades": complete_sum("oom_downgrades"),
        "failed_window_attempts": complete_sum("failed_window_attempts"),
        "permanent_failed_windows": complete_sum("permanent_failed_windows"),
    }
    return aggregate, runtime_agg


def _runtime_from_dirs(out_dir: Path, prediction: dict[str, Any] | None) -> dict[str, Any]:
    manifest = _load_json(out_dir / "manifest.json", {}) or {}
    metrics = _load_json(out_dir / "metrics.json", {}) or {}
    timings = manifest.get("timings", {}) if isinstance(manifest, dict) else {}
    if not isinstance(timings, dict):
        timings = {}
    if not isinstance(metrics, dict):
        metrics = {}
    timings = {k: v for k, v in timings.items() if _measurement(v) is not None}
    api_run = (prediction or {}).get("backend") == "gemini" or (
        isinstance(manifest, dict) and manifest.get("backend") == "gemini"
    )
    load_s = None if api_run else timings.get("model_load_s", _measurement(metrics.get("model_load_s")))
    total_s = timings.get("total_s")
    stages = ("model_load_s", "scan_s", "refine_s", "verify_s", "export_s")
    if total_s is None and all(k in timings for k in stages):
        total_s = _measurement(sum(timings[k] for k in stages))
    peak_bytes = None if api_run else _measurement(metrics.get("peak_vram_bytes"))
    return {
        "cold_load_seconds": round(float(load_s), 4) if isinstance(load_s, (int, float)) else None,
        "time_to_first_clip_seconds": (
            round(float(timings["first_clip_s"]), 4)
            if isinstance(timings.get("first_clip_s"), (int, float))
            else None
        ),
        "total_processing_seconds": total_s,
        "peak_vram_mb": round(float(peak_bytes) / (1024 * 1024), 2) if isinstance(peak_bytes, (int, float)) else None,
        "oom_downgrades": None if api_run else _measurement(metrics.get("oom_downgrades"), count=True),
        "failed_window_attempts": None if api_run else _measurement(metrics.get("failed_attempts"), count=True),
        "permanent_failed_windows": None if api_run else _measurement(metrics.get("permanent_failed"), count=True),
        "timings": timings,
    }


def _unit_error(prediction: dict[str, Any], out_dir: Path, unit_id: str) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    gaps = prediction.get("coverage_gaps")
    if isinstance(gaps, list) and gaps:
        errors.append({"unit": unit_id, "error": f"coverage_gaps={len(gaps)}"})
    metrics = _load_json(out_dir / "metrics.json", {}) or {}
    failed = _measurement(metrics.get("permanent_failed"), count=True) if isinstance(metrics, dict) else None
    if failed:
        errors.append({"unit": unit_id, "error": f"permanent_failed_windows={failed}"})
    return errors


def _refined_fallback(text: str) -> str:
    return " ".join(text.split()).strip()


def load_refined_map(path: str | Path | None) -> dict[str, str]:
    """Load raw-text -> refined-text mapping (JSON object, nested under ``prompts``, or list of pairs)."""
    if not path:
        return {}
    data = _load_json(Path(path), None)
    if data is None:
        raise ValueError(f"cannot read refined prompts JSON: {path}")
    if isinstance(data, dict) and isinstance(data.get("prompts"), dict):
        data = data["prompts"]
    out: dict[str, str] = {}
    if isinstance(data, dict):
        for raw, refined in data.items():
            if isinstance(refined, str) and refined.strip():
                out[str(raw).strip()] = refined.strip()
            elif isinstance(refined, dict):
                val = refined.get("refined_prompt") or refined.get("refined")
                if isinstance(val, str) and val.strip():
                    out[str(raw).strip()] = val.strip()
    elif isinstance(data, list):
        for row in data:
            if isinstance(row, dict):
                raw = row.get("raw") or row.get("prompt") or row.get("text")
                refined = row.get("refined") or row.get("refined_prompt")
                if isinstance(raw, str) and isinstance(refined, str) and refined.strip():
                    out[raw.strip()] = refined.strip()
    return out


def prepare_prompts(
    prompts: list[dict[str, Any]],
    prompt_mode: str,
    refined_map: dict[str, str],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Return prompts with the requested text mode and mapping statistics."""
    if prompt_mode == "raw":
        return [{"query_id": _query_id(p["query_id"]), "text": str(p["text"])} for p in prompts], {
            "mapped": 0,
            "fallback": 0,
        }
    mapped = fallback = 0
    out: list[dict[str, Any]] = []
    for p in prompts:
        raw = str(p["text"])
        refined = refined_map.get(raw.strip())
        if refined:
            mapped += 1
            text = refined
        else:
            fallback += 1
            text = _refined_fallback(raw)
        out.append({"query_id": _query_id(p["query_id"]), "text": text})
    return out, {"mapped": mapped, "fallback": fallback}


def _int_list(value: Any) -> int:
    return int(value or 0)


def load_units(
    dataset: str,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    gt_dir: Path = DEFAULT_GT_DIR,
    max_videos: int | None = None,
) -> list[dict[str, Any]]:
    """Build deterministic unit records from the held-out selection / prepared eval data."""
    units: list[dict[str, Any]] = []
    if dataset == "cooking":
        selection = _load_json(gt_dir / "heldout_youcook2.json", None)
        if not selection:
            raise FileNotFoundError(f"missing cooking GT selection under {gt_dir}")
        for v in selection["videos"]:
            units.append({
                "unit_id": str(v["id"]),
                "dataset": "cooking",
                "video_path": data_dir / "cooking" / "videos" / f"{v['id']}.mp4",
                "duration_seconds": float(v["duration"]),
                "prompts": [{"query_id": _query_id(p["query_id"]), "text": p["text"]} for p in v["prompts"]],
                "gt_events": list(v["events"]),
            })
    elif dataset == "driving":
        selection = _load_json(gt_dir / "heldout_road.json", None)
        if not selection:
            raise FileNotFoundError(f"missing driving GT selection under {gt_dir}")
        prompts = [{"query_id": str(k), "text": str(v)} for k, v in selection["prompts"].items()]
        for v in selection["videos"]:
            units.append({
                "unit_id": str(v["id"]),
                "dataset": "driving",
                "video_path": data_dir / "driving" / "videos" / f"{v['id']}.mp4",
                "duration_seconds": float(v["duration"]),
                "prompts": [dict(p) for p in prompts],
                "gt_events": list(v["events"]),
            })
    elif dataset == "long":
        long_root = data_dir / "long_videos"
        dirs = sorted(
            [p for p in long_root.glob("long_*") if p.is_dir()],
            key=lambda p: (int("".join(ch for ch in p.name if ch.isdigit()) or "0"), p.name),
        )
        for d in dirs:
            prompts = _load_json(d / "prompts.json", None)
            gt = _load_json(d / "gt.json", None)
            if not prompts or not gt:
                raise FileNotFoundError(f"missing prompts.json/gt.json in {d}")
            units.append({
                "unit_id": d.name,
                "dataset": "long",
                "video_path": d / "video.mp4",
                "duration_seconds": float(gt.get("duration_sec") or gt.get("video_sec") or 0.0),
                "prompts": [{"query_id": _query_id(p["query_id"]), "text": p["text"]} for p in prompts],
                "gt_events": list(gt.get("events", [])),
            })
    elif dataset == "demo":
        d = data_dir / "demo_short"
        prompts = _load_json(d / "prompts.json", None)
        gt = _load_json(d / "gt.json", None)
        if not prompts or not gt:
            raise FileNotFoundError(f"missing demo_short prompts.json/gt.json under {d}")
        units.append({
            "unit_id": "demo_short",
            "dataset": "demo",
            "video_path": d / "video.mp4",
            "duration_seconds": float(gt.get("duration_sec") or gt.get("video_sec") or 0.0),
            "prompts": [{"query_id": _query_id(p["query_id"]), "text": p["text"]} for p in prompts],
            "gt_events": list(gt.get("events", [])),
        })
    else:
        raise ValueError(f"unknown dataset {dataset!r}")
    if max_videos is not None:
        if max_videos < 1:
            raise ValueError("--max-videos must be >= 1")
        units = units[:max_videos]
    if not units:
        raise ValueError(f"dataset {dataset!r} has no evaluation units")
    return units


def prediction_unit_dir(
    predictions_root: Path, model: str, dataset: str, prompt_mode: str, algorithm_mode: str, unit_id: str
) -> Path:
    return predictions_root / model / dataset / prompt_mode / algorithm_mode / unit_id


def _find_prediction_dir(root: Path, unit_id: str) -> Path | None:
    if (root / "events.json").is_file():
        return root
    if (root / "prediction_inputs.json").exists():
        # A missing managed result must not fall through to an older nested archive.
        return None
    candidate = root / "run"
    if (candidate / "events.json").is_file():
        return candidate
    return None


class CacheBusyError(RuntimeError):
    """Stop the whole evaluation rather than replacing a report with a partial one."""


@contextmanager
def _cache_lock(directory: Path):
    """Exclude competing scans and readers until scoring finishes. OS releases on exit."""
    if os.name == "nt":
        import msvcrt

        key = hashlib.sha256(os.fsencode(os.path.normcase(directory.resolve()))).hexdigest()
        with (Path(tempfile.gettempdir()) / f"benchmark-{key}.lock").open("a+b") as lock:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except PermissionError as exc:
                raise CacheBusyError(f"prediction cache busy: {directory}") from exc
            try:
                yield
            finally:
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fd = os.open(directory, os.O_RDONLY)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise CacheBusyError(f"prediction cache busy: {directory}") from exc
            yield
        finally:
            os.close(fd)


def _file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _write_provenance(path: Path, payload: dict[str, Any]) -> None:
    encoded = json.dumps(payload, allow_nan=False)
    with tempfile.TemporaryDirectory(dir=path.parent) as work:
        pending = Path(work) / path.name
        pending.write_text(encoded, encoding="utf-8")
        pending.replace(path)


def _runtime_digests(directory: Path) -> dict[str, str | None]:
    digests: dict[str, str | None] = {}
    for name in ("manifest.json", "metrics.json"):
        try:
            raw = (directory / name).read_bytes()
        except FileNotFoundError:
            digests[name] = None
            continue
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError as exc:
            raise ValueError(f"invalid {name}; use --run --force") from exc
        if not isinstance(data, dict):
            raise ValueError(f"invalid {name}; use --run --force")
        digests[name] = hashlib.sha256(raw).hexdigest()
    return digests


def _cached_inputs(
    provenance: Path, events: Path | None, unit: dict[str, Any], prompts: list[dict[str, Any]],
    model: str, algorithm_mode: str,
) -> tuple[dict[str, Any], bool]:
    """Reject cheap mismatches before reading a potentially large source video."""
    saved = _load_json(provenance)
    if not isinstance(saved, dict) or not isinstance(saved.get("inputs"), dict):
        raise TypeError("invalid prediction provenance; use --run --force")
    inputs = saved["inputs"]
    if (inputs.get("prompts") != prompts or inputs.get("duration") != unit["duration_seconds"]
            or inputs.get("model") != model or inputs.get("algorithm") != algorithm_mode
            or (events is not None and saved.get("events") != _file_digest(events))):
        raise ValueError("changed prediction inputs or output; use --run --force")
    if events is not None:
        if "runtime" not in saved and "resumed" not in saved:
            warnings.warn(f"{events}: legacy provenance without verified runtime", stacklevel=2)
        elif not isinstance(saved.get("resumed"), bool) or "runtime" not in saved:
            raise ValueError("incomplete prediction provenance; use --run --force")
        elif saved["runtime"] != _runtime_digests(events.parent):
            raise ValueError("changed prediction runtime files; use --run --force")
    return inputs, saved.get("resumed") is True


def _engine_digest(launcher: Path) -> str:
    """Fingerprint the console script and the package its interpreter resolves, without importing it."""
    # CPython uses the real script directory on POSIX and the full launch path on Windows.
    launcher = launcher.absolute() if os.name == "nt" else launcher.resolve(strict=True)
    with launcher.open("rb") as stream:
        first = stream.readline(4096)
    python = launcher.with_name("python.exe" if os.name == "nt" else "python")
    python_script = first.startswith(b"#!") and b"python" in first
    options = []
    if python_script:
        interpreter = os.fsdecode(first[2:].strip()).removeprefix("/usr/bin/env ").removeprefix("-S ")
        # Preserve spaces in executable paths and respect Python launch flags.
        executable, _, flags = interpreter.partition(" -")
        python = Path(executable)
        if flags:
            options = ("-" + flags).split()
    if python_script or python.is_file():
        # Only ordinary -c invocations prepend an empty script-directory entry.
        probe = """
import importlib.util, sys
if not sys.flags.safe_path:
    sys.path[0] = sys.argv[1]
spec = importlib.util.find_spec("video_grounding")
if not spec or not spec.submodule_search_locations:
    sys.exit("cannot resolve video_grounding")
print(spec.submodule_search_locations[0])
"""
        try:
            location = subprocess.check_output(
                [str(python), *options, "-c", probe, str(launcher.parent)], text=True,
                stderr=subprocess.PIPE, timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(f"cannot resolve video_grounding with {python} for {launcher}") from exc
        package = Path(location.strip())
        if not package.is_absolute():
            raise RuntimeError(f"cannot resolve video_grounding with {python} for {launcher}")
    else:
        # A standalone executable has no associated Python package to probe.
        return _file_digest(launcher)
    sources = sorted(package.rglob("*.py"))
    if not sources:
        raise ValueError("cannot fingerprint video_grounding package sources")
    digest = hashlib.sha256(_file_digest(launcher).encode())
    for source in sources:
        digest.update(source.relative_to(package).as_posix().encode())
        digest.update(_file_digest(source).encode())
    return digest.hexdigest()


def _prediction_inputs(
    unit: dict[str, Any], prompts: list[dict[str, Any]], model: str, algorithm_mode: str,
    engine_config: Path, engine_bin: str | None,
) -> dict[str, Any]:
    inputs = {
        "video": _file_digest(unit["video_path"]),
        "duration": unit["duration_seconds"],
        "prompts": prompts,
        "model": model,
        "algorithm": algorithm_mode,
    }
    if model == "videojev":
        inputs["config"] = _file_digest(engine_config)
        if not engine_bin:
            raise ValueError("missing engine executable")
        inputs["engine"] = _engine_digest(Path(shutil.which(engine_bin) or engine_bin))
    else:
        sys.path.insert(0, str(ROOT / "backend"))
        try:
            from app.config import get_settings
        finally:
            sys.path.pop(0)
        settings = get_settings()
        inputs["adapter"] = {
            name: _file_digest(ROOT / "backend/app/adapters" / name)
            for name in ("gemini.py", "registry.py", "__init__.py")
        }
        inputs["config"] = {key: getattr(settings, key) for key in (
            "gemini_model", "gemini_fallback_models", "gemini_frame_fps", "gemini_max_frame_side",
            "gemini_frames_per_request", "gemini_max_frames", "gemini_max_request_bytes",
            "gemini_timeout_seconds", "max_candidates_per_job", "candidate_min_duration_seconds",
            "candidate_max_duration_seconds", "clip_padding_seconds",
        )}
    return inputs


def _write_unit_context(dest: Path, unit: dict[str, Any], prompts: list[dict[str, Any]]) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "prompts.json").write_text(json.dumps(prompts, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    gt = {
        "events": unit["gt_events"],
        "prompts": prompts,
        "video_duration_sec": unit["duration_seconds"],
        "unit_id": unit["unit_id"],
    }
    (dest / "gt.json").write_text(json.dumps(gt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _resolve_engine_bin(explicit: str | None) -> str:
    if explicit:
        return explicit
    local = ROOT / "video_grounding" / ".venv" / "bin" / "video-grounding"
    if local.is_file():
        return str(local)
    found = shutil.which("video-grounding")
    if found:
        return found
    raise RuntimeError(
        "video-grounding executable not found; pass --engine-bin or run inside the WSL engine venv"
    )


def _run_videojev(
    unit: dict[str, Any],
    dest: Path,
    *,
    engine_bin: str,
    engine_config: Path,
    algorithm_mode: str,
    resumed: bool,
) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    if not unit["video_path"].is_file():
        raise FileNotFoundError(f"video missing: {unit['video_path']}")
    if not engine_config.is_file():
        raise FileNotFoundError(f"engine config missing: {engine_config}")
    prompts_path = dest / "prompts.json"
    if resumed:
        cmd = [engine_bin, "resume", "--job", str(dest)]
    else:
        cmd = [
            engine_bin,
            "scan",
            "--video",
            str(unit["video_path"]),
            "--prompt-file",
            str(prompts_path),
            "--out",
            str(dest),
            "--config",
            str(engine_config),
            "--algorithm-mode",
            algorithm_mode,
        ]
    proc = subprocess.run(cmd, capture_output=True, text=True, env=os.environ.copy(), check=False)
    if proc.returncode != 0 or not (dest / "events.json").is_file():
        tail = (proc.stderr or proc.stdout or "")[-900:]
        raise RuntimeError(f"videojev scan failed ({proc.returncode}): {tail.strip()}")


def _run_gemini(unit: dict[str, Any], dest: Path, prompts: list[dict[str, Any]]) -> None:
    """Run the backend Gemini adapter for one unit and write an engine-compatible events.json."""
    backend = ROOT / "backend"
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    try:
        from app.adapters import ProposalRequest
        from app.adapters.registry import get_adapter
        from app.config import get_settings
    except Exception as exc:  # pragma: no cover - depends on optional backend extras
        raise RuntimeError(f"cannot import backend Gemini adapter: {type(exc).__name__}: {exc}") from exc
    settings = get_settings()
    if not settings.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured; set it in .env before --run with --model gemini")
    adapter = get_adapter("gemini", settings)
    if not unit["video_path"].is_file():
        raise FileNotFoundError(f"video missing: {unit['video_path']}")
    t0 = time.perf_counter()
    events: list[dict[str, Any]] = []
    errors: list[str] = []
    for p in prompts:
        try:
            intervals = adapter.propose(
                ProposalRequest(
                    video_path=unit["video_path"],
                    duration_seconds=float(unit["duration_seconds"]),
                    action_text=p["text"],
                    max_candidates=settings.max_candidates_per_job,
                    min_duration_seconds=settings.candidate_min_duration_seconds,
                    max_duration_seconds=settings.candidate_max_duration_seconds,
                    params={},
                    work_dir=dest,
                )
            )
        except Exception as exc:  # noqa: BLE001 - record per-prompt errors and keep going
            errors.append(f"{p['query_id']}: {type(exc).__name__}: {exc}")
            continue
        pad = float(getattr(settings, "clip_padding_seconds", 0.5) or 0.0)
        for idx, interval in enumerate(intervals):
            s, e = float(interval.start_seconds), float(interval.end_seconds)
            events.append({
                "event_id": f"gemini-{p['query_id']}-{idx}",
                "query_id": p["query_id"],
                "query": p["text"],
                "event_start_sec": s,
                "event_end_sec": e,
                "clip_start_sec": round(max(0.0, s - pad), 3),
                "clip_end_sec": round(min(float(unit["duration_seconds"]), e + pad), 3),
                "raw_score_max": float(interval.score),
                "score": float(interval.score),
                "notes": getattr(interval, "notes", ""),
            })
    elapsed = round(time.perf_counter() - t0, 3)
    doc = {
        "job_id": f"gemini-{unit['unit_id']}",
        "video": str(unit["video_path"]),
        "video_duration_sec": float(unit["duration_seconds"]),
        "backend": "gemini",
        "model_id": settings.gemini_model,
        "scan_complete": not errors,
        "queries": [{"query_id": p["query_id"], "query": p["text"]} for p in prompts],
        "events": events,
        "coverage_gaps": [],
    }
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "events.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    timings = {"model_load_s": 0.0, "scan_s": elapsed, "refine_s": 0.0, "verify_s": 0.0, "export_s": 0.0, "total_s": elapsed}
    (dest / "manifest.json").write_text(json.dumps({"backend": "gemini", "timings": timings}, indent=2) + "\n", encoding="utf-8")
    (dest / "metrics.json").write_text(
        json.dumps({"errors": errors}, indent=2) + "\n",
        encoding="utf-8",
    )
    if errors:
        raise RuntimeError("gemini prompt errors: " + "; ".join(errors)[:900])


def evaluate(
    *,
    model: str,
    dataset: str,
    prompt_mode: str,
    algorithm_mode: str,
    max_videos: int | None = None,
    data_dir: Path = DEFAULT_DATA_DIR,
    gt_dir: Path = DEFAULT_GT_DIR,
    predictions_root: Path = DEFAULT_PRED_ROOT,
    refined_prompts: str | Path | None = None,
    run: bool = False,
    force: bool = False,
    engine_bin: str | None = None,
    engine_config: Path = DEFAULT_ENGINE_CONFIG,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Load units, optionally run the model, score predictions and return (summary, per_video_rows)."""
    units = load_units(dataset, data_dir=data_dir, gt_dir=gt_dir, max_videos=max_videos)
    refined_map = load_refined_map(refined_prompts) if prompt_mode == "refined" else {}
    resolved_engine = _resolve_engine_bin(engine_bin) if (run and model == "videojev") else None
    errors: list[dict[str, Any]] = []
    unit_rows: list[dict[str, Any]] = []
    refinement_stats = {"mapped": 0, "fallback": 0}
    for unit in units:
        prompts, stats = prepare_prompts(unit["prompts"], prompt_mode, refined_map)
        refinement_stats["mapped"] += stats["mapped"]
        refinement_stats["fallback"] += stats["fallback"]
        out_dir = prediction_unit_dir(
            predictions_root, model, dataset, prompt_mode, algorithm_mode, unit["unit_id"]
        )
        if not run and not out_dir.is_dir():
            errors.append({"unit": unit["unit_id"], "error": f"missing events.json under {out_dir}"})
            continue
        try:
            if run:
                out_dir.mkdir(parents=True, exist_ok=True)
            with _cache_lock(out_dir):
                resumed = False
                if run:
                    provenance = out_dir / "prediction_inputs.json"
                    events = out_dir / "events.json"
                    cached = events.is_file() and not force
                    checkpoint = out_dir / "job.sqlite"
                    previous = None
                    if not force and (cached or checkpoint.exists()):
                        previous, resumed = _cached_inputs(
                            provenance, events if cached else None, unit, prompts, model, algorithm_mode,
                        )
                    inputs = _prediction_inputs(unit, prompts, model, algorithm_mode, engine_config, resolved_engine)
                    if previous is not None and previous != inputs:
                        raise ValueError("changed prediction inputs; use --run --force")
                    if force and model == "videojev":
                        # Clear exports before discarding the previous checkpoint and input identity.
                        clips = out_dir / "clips"
                        if clips.exists():
                            shutil.rmtree(clips)
                        checkpoint.unlink(missing_ok=True)
                        for name in ("events.json", "manifest.json", "metrics.json"):
                            (out_dir / name).unlink(missing_ok=True)
                    if not cached:
                        # Mark unfinished runs before inference so partial output cannot become a cache hit.
                        resumed = model == "videojev" and checkpoint.is_file()
                        clips = out_dir / "clips"
                        if model == "videojev" and not resumed and clips.is_dir() and any(clips.iterdir()):
                            raise ValueError("orphaned clips without checkpoint; use --run --force")
                        _write_provenance(provenance, {"inputs": inputs, "resumed": resumed})
                        _write_unit_context(out_dir, unit, prompts)
                        if model == "videojev":
                            _run_videojev(
                                unit,
                                out_dir,
                                engine_bin=resolved_engine or "",
                                engine_config=engine_config,
                                algorithm_mode=algorithm_mode,
                                resumed=resumed,
                            )
                        elif model == "gemini":
                            _run_gemini(unit, out_dir, prompts)
                        else:
                            raise ValueError(f"unknown model {model!r}")
                found = _find_prediction_dir(out_dir, unit["unit_id"])
                if found is None:
                    errors.append({"unit": unit["unit_id"], "error": f"missing events.json under {out_dir}"})
                    continue
                if not run:
                    # Offline scoring may intentionally use archived predictions without a model installation.
                    provenance = found / "prediction_inputs.json"
                    if not provenance.exists():
                        legacy_path = found / "prompts.json"
                        legacy_prompts = _load_json(legacy_path)
                        if legacy_path.exists() and legacy_prompts is None:
                            raise ValueError("unreadable legacy prompts")
                        if isinstance(legacy_prompts, list) and all(
                            isinstance(p, dict) and "query_id" in p and "text" in p for p in legacy_prompts
                        ):
                            legacy_prompts, _ = prepare_prompts(legacy_prompts, "raw", {})
                        if legacy_prompts is not None and legacy_prompts != prompts:
                            errors.append({"unit": unit["unit_id"], "error": "legacy prediction prompts changed"})
                            continue
                        warnings.warn(f"{found}: legacy predictions without verified provenance", stacklevel=2)
                    else:
                        inputs, resumed = _cached_inputs(
                            provenance, found / "events.json", unit, prompts, model, algorithm_mode,
                        )
                        if model == "videojev" and engine_config.is_file() and inputs.get("config") != _file_digest(engine_config):
                            raise ValueError("prediction configuration changed")
                        video = unit["video_path"]
                        if video.is_file() and inputs.get("video") != _file_digest(video):
                            raise ValueError("prediction video changed")
                pred = _load_json(found / "events.json", None)
                if not isinstance(pred, dict) or not isinstance(pred.get("events"), list):
                    raise TypeError(f"unreadable events.json under {found}")
                if pred.get("scan_complete") is False:
                    raise ValueError("scan_incomplete")
                runtime = _runtime_from_dirs(found, pred)
                if resumed:
                    # The scheduler resets its clock at resume, so these are only partial timings.
                    runtime["total_processing_seconds"] = runtime["time_to_first_clip_seconds"] = None
                row = score_unit(
                    pred, unit["gt_events"], prompts, unit["duration_seconds"], runtime=runtime, unit_id=unit["unit_id"],
                )
                row["resumed"] = resumed
                errors.extend(_unit_error(pred, found, unit["unit_id"]))
                if run and not cached:
                    if inputs != _prediction_inputs(unit, prompts, model, algorithm_mode, engine_config, resolved_engine):
                        raise ValueError("prediction inputs changed during inference")
                    _write_provenance(provenance, {
                        "inputs": inputs, "events": _file_digest(events),
                        "runtime": _runtime_digests(found), "resumed": resumed,
                    })
        except CacheBusyError:
            raise
        except Exception as exc:  # noqa: BLE001 - record failures per unit and continue scoring
            errors.append({"unit": unit["unit_id"], "error": f"{type(exc).__name__}: {exc}"})
            continue
        row["prediction_dir"] = str(found)
        unit_rows.append(row)

    if not unit_rows:
        raise RuntimeError("no prediction unit could be scored; " + "; ".join(e["error"] for e in errors[:5]))
    aggregate, runtime_agg = aggregate_metrics(unit_rows)
    aggregate["permanent_failed_windows"] = runtime_agg["permanent_failed_windows"]
    aggregate["failed_window_attempts"] = runtime_agg["failed_window_attempts"]
    errors_count = len(errors)
    runtime_agg["errors"] = errors_count
    refinement_mode = "raw"
    if prompt_mode == "refined":
        refinement_mode = (
            "mapping" if refinement_stats["mapped"] and not refinement_stats["fallback"]
            else "mapping_with_fallback" if refinement_stats["mapped"]
            else "local_normalise_fallback"
        )
    summary = {
        "schema_version": 1,
        "generated_at": _now_iso(),
        "config": {
            "model": model,
            "dataset": dataset,
            "prompt_mode": prompt_mode,
            "algorithm_mode": algorithm_mode,
            "max_videos": max_videos,
            "units": len(unit_rows),
            "requested_units": len(units),
            "data_dir": str(data_dir),
            "gt_dir": str(gt_dir),
            "predictions_root": str(predictions_root),
            "run": run,
            "engine_config": str(engine_config),
            "prompt_refinement": {
                "mode": refinement_mode,
                "mapped_prompts": refinement_stats["mapped"],
                "fallback_prompts": refinement_stats["fallback"],
                "mapping_file": str(refined_prompts) if refined_prompts else None,
            },
            "algorithm_note": (
                "videojev passes --algorithm-mode to the engine preset (evidence: docs/EVALUATION.md §3.1); "
                "gemini adapter has no engine fusion preset and records the label only"
                if model == "gemini"
                else "videojev engine preset from docs/EVALUATION.md §3.1; baseline = 0.5fps/16 coarse, 1fps/32 refine, min_event_score 0.9; improved = 1fps/32, 2fps/64, 0.5"
            ),
        },
        "metric_definitions": METRIC_DEFINITIONS,
        "aggregate": aggregate,
        "runtime": runtime_agg,
        "errors": errors,
        "per_video": unit_rows,
    }
    return summary, unit_rows


def _write_outputs(
    summary: dict[str, Any],
    per_video: list[dict[str, Any]],
    out_dir: Path,
    *,
    tag: str | None = None,
) -> tuple[Path, Path, Path]:
    """Stage all files before replacing a report. Publish the JSON consumed by the UI last."""
    out_dir.mkdir(parents=True, exist_ok=True)
    with _cache_lock(out_dir), tempfile.TemporaryDirectory(dir=out_dir) as work:
        staging = Path(work)
        staged = _stage_outputs(summary, per_video, staging, tag=tag)
        targets = tuple(out_dir / path.name for path in staged)
        config = summary["config"]
        if config.get("units", 0) < config.get("requested_units", 0) and targets[0].exists():
            raise ValueError("partial evaluation; keeping existing report (use a different --tag to save separately)")
        replaced = []
        try:
            for source, target in reversed(list(zip(staged, targets, strict=True))):
                backup = staging / (target.name + ".previous") if target.exists() else None
                if backup is not None:
                    shutil.copy2(target, backup)
                # Record the operation before rename: an interrupt can arrive on return.
                replaced.append((source, target, backup))
                source.replace(target)
        except BaseException:
            for source, target, backup in reversed(replaced):
                if source.exists():  # The failed rename left its destination untouched.
                    continue
                if backup is None:
                    target.unlink(missing_ok=True)
                else:
                    backup.replace(target)
            raise
        return targets


def _stage_outputs(
    summary: dict[str, Any],
    per_video: list[dict[str, Any]],
    out_dir: Path,
    *,
    tag: str | None = None,
) -> tuple[Path, Path, Path]:
    cfg = summary["config"]
    stem = f"kpi_{cfg['model']}_{cfg['dataset']}_{cfg['prompt_mode']}_{cfg['algorithm_mode']}"
    if cfg.get("max_videos"):
        stem += f"_n{cfg['max_videos']}"
    if tag:
        stem += f"_{tag}"
    if Path(stem).name != stem:
        raise ValueError("report name must not contain directory separators")
    json_path = out_dir / f"{stem}.json"
    csv_path = out_dir / f"{stem}.csv"
    per_path = out_dir / f"{stem}_per_video.csv"
    json_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    row: dict[str, Any] = {
        "generated_at": summary["generated_at"],
        "model": cfg["model"],
        "dataset": cfg["dataset"],
        "prompt_mode": cfg["prompt_mode"],
        "algorithm_mode": cfg["algorithm_mode"],
        "max_videos": cfg.get("max_videos") or "",
        "units": cfg.get("units"),
        "prompt_refinement_mode": cfg["prompt_refinement"]["mode"],
    }
    for k, v in summary["aggregate"].items():
        row[k] = v
    for k, v in summary["runtime"].items():
        row[f"runtime_{k}"] = v
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    per_rows: list[dict[str, Any]] = []
    for r in per_video:
        flat: dict[str, Any] = {}
        for k, v in r.items():
            if k == "runtime" and isinstance(v, dict):
                for rk, rv in v.items():
                    if rk != "timings":
                        flat[f"runtime_{rk}"] = rv
            elif isinstance(v, (dict, list)):
                continue
            else:
                flat[k] = v
        per_rows.append(flat)
    if per_rows:
        keys: list[str] = []
        for flat in per_rows:
            for k in flat:
                if k not in keys:
                    keys.append(k)
        with per_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(per_rows)
    return json_path, csv_path, per_path


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", choices=["videojev", "gemini"], default="videojev")
    ap.add_argument("--dataset", choices=["cooking", "driving", "long", "demo"], default="cooking")
    ap.add_argument("--prompt-mode", choices=["raw", "refined"], default="raw")
    ap.add_argument("--algorithm-mode", choices=["baseline", "improved"], default="improved")
    ap.add_argument("--max-videos", type=int, default=None, help="score/run only the first N units (positive)")
    ap.add_argument("--run", action="store_true", help="execute real inference before scoring (Session 2 only)")
    ap.add_argument("--force", action="store_true", help="re-run units even if events.json already exists")
    ap.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    ap.add_argument("--gt-dir", type=Path, default=DEFAULT_GT_DIR)
    ap.add_argument("--predictions-root", type=Path, default=DEFAULT_PRED_ROOT)
    ap.add_argument("--predictions-dir", dest="predictions_root", type=Path,
                    help="alias for --predictions-root")
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    ap.add_argument("--refined-prompts", type=Path, default=None, help="JSON mapping raw prompt -> refined prompt")
    ap.add_argument("--engine-bin", default=None, help="video-grounding executable (default: venv or PATH)")
    ap.add_argument("--engine-config", type=Path, default=DEFAULT_ENGINE_CONFIG)
    ap.add_argument("--tag", default=None, help="optional filename suffix")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.max_videos is not None and args.max_videos < 1:
        print("--max-videos must be >= 1", file=sys.stderr)
        return 2
    try:
        summary, per_video = evaluate(
            model=args.model,
            dataset=args.dataset,
            prompt_mode=args.prompt_mode,
            algorithm_mode=args.algorithm_mode,
            max_videos=args.max_videos,
            data_dir=args.data_dir,
            gt_dir=args.gt_dir,
            predictions_root=args.predictions_root,
            refined_prompts=args.refined_prompts,
            run=args.run,
            force=args.force,
            engine_bin=args.engine_bin,
            engine_config=args.engine_config,
        )
        json_path, csv_path, per_path = _write_outputs(summary, per_video, args.out_dir, tag=args.tag)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"benchmark_kpis: {exc}", file=sys.stderr)
        return 1
    agg = summary["aggregate"]
    print(json.dumps({
        "json": str(json_path), "csv": str(csv_path), "per_video_csv": str(per_path),
        "units": agg["n_units"],
        "event_recall_iou03": agg["event_recall_iou03"],
        "event_recall_iou05": agg["event_recall_iou05"],
        "event_recall_overlap0": agg["event_recall_overlap0"],
        "coverage": agg["coverage"],
        "temporal_miou": agg["temporal_miou"],
        "complete_clip_rate": agg["complete_clip_rate"],
        "runtime": summary["runtime"],
        "errors": len(summary["errors"]),
    }, indent=2))
    return 0 if summary["aggregate"]["n_units"] > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
