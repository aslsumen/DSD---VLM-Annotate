"""Synthetic, model-free tests for scripts/benchmark_kpis.py (Phase 5A)."""

from __future__ import annotations

import csv
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "benchmark_kpis.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("benchmark_kpis", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("benchmark_kpis", module)
    spec.loader.exec_module(module)
    return module


bk = _load_module()


def _ev(q, s, e, clip=None, score=0.8):
    c = clip or (s, e)
    return {"query_id": q, "event_start_sec": s, "event_end_sec": e,
            "clip_start_sec": c[0], "clip_end_sec": c[1], "raw_score_max": score}


def test_event_recall_coverage_ccr_false_positives_and_review_load():
    gt = [
        {"query_id": "q", "start_sec": 0.0, "end_sec": 10.0},
        {"query_id": "q", "start_sec": 20.0, "end_sec": 30.0},
    ]
    preds = [
        _ev("q", 0.5, 10.0, (0.0, 10.0)),    # IoU 9.5/10 = 0.95, complete
        _ev("q", 19.0, 29.0, (18.0, 30.0)),  # IoU 9/11, clips cover GT with <=2 s tolerance
        _ev("q", 100.0, 110.0),              # false positive
        _ev("z", 30.0, 35.0),                # absent prompt candidate
    ]
    prompts = [{"query_id": "q", "text": "a person waves"}, {"query_id": "z", "text": "absent"}]
    row = bk.score_unit({"events": preds}, gt, prompts, 100.0)
    assert row["event_recall_iou03"] == pytest.approx(1.0)
    assert row["event_recall_iou05"] == pytest.approx(1.0)
    assert row["event_recall_overlap0"] == pytest.approx(1.0)
    assert row["coverage"] == pytest.approx(1.0)
    assert row["matches_iou03"] == 2 and row["matches_overlap0"] == 2
    assert row["complete_clip_rate"] == pytest.approx(1.0)
    assert row["complete_clip_rate_85pct"] == pytest.approx(1.0)
    assert row["complete_clip_rate_strict"] == pytest.approx(1.0)
    assert row["precision_at_iou03"] == pytest.approx(2 / 4)
    assert row["precision_at_overlap0"] == pytest.approx(2 / 4)
    assert row["false_positives_iou03"] == 2
    assert row["false_positives_overlap0"] == 2
    assert row["absent_prompt_candidates"] == 1
    assert row["present_prompt_candidates"] == 3
    assert row["candidates_per_present_prompt"] == pytest.approx(3.0)
    assert row["candidates_per_absent_prompt"] == pytest.approx(1.0)
    assert row["temporal_iou_at_iou03_mean"] == pytest.approx((0.95 + 9 / 11) / 2)
    assert row["temporal_iou_matched_mean"] == pytest.approx((0.95 + 9 / 11) / 2)
    assert row["temporal_miou"] == pytest.approx((0.95 + 9 / 11) / 2)
    # The false positive [100, 110] is clipped at the 100 s video end and contributes 0 s.
    cand_sec = 9.5 + 10.0 + 0.0 + 5.0
    assert row["candidate_seconds"] == pytest.approx(cand_sec)
    assert row["review_load"] == pytest.approx(cand_sec / (100.0 * 2))
    assert row["candidate_minutes_per_video_hour"] == pytest.approx((cand_sec / 60) / (100 / 3600))
    assert row["candidate_minutes_per_prompt_hour"] == pytest.approx(
        (cand_sec / 60) / (100 / 3600) / 2
    )


def test_primary_recall_thresholds_iou05_and_overlap_only_are_distinct():
    gt = [{"query_id": "q", "start_sec": 0.0, "end_sec": 10.0},
          {"query_id": "q", "start_sec": 50.0, "end_sec": 60.0}]
    # [6, 13] has IoU 4/13 = 0.3077 but holds only 4 s of the 10 s GT, below the 50%
    # coverage rule; the second prediction has a tiny positive overlap (1/28).
    preds = [_ev("q", 6.0, 13.0), _ev("q", 59.0, 78.0)]
    row = bk.score_unit({"events": preds}, gt, [{"query_id": "q", "text": "x"}], 100.0)
    assert row["event_recall_iou03"] == pytest.approx(0.5)
    assert row["event_recall_iou05"] == pytest.approx(0.0)
    assert row["event_recall_overlap0"] == pytest.approx(1.0)
    assert row["coverage"] == pytest.approx(0.0)  # neither candidate holds >=50% of a GT span
    # [6, 13] misses 6 s at the start, beyond the 2 s complete-clip allowance.
    assert row["complete_clip_rate"] == pytest.approx(0.0)


def test_complete_clip_variants_capture_containment_definition():
    gt = [{"query_id": "q", "start_sec": 100.0, "end_sec": 110.0}]
    preds = [_ev("q", 102.0, 120.0, (102.0, 120.0))]  # IoU 0.4, covers 80% of GT
    row = bk.score_unit({"events": preds}, gt, [{"query_id": "q", "text": "x"}], 200.0)
    assert row["coverage"] == pytest.approx(1.0)  # overlap 8 >= 5
    assert row["matches_iou03"] == 1
    # heldout_bench tolerance: start is 2 s late, end covers -> inside the 2 s allowance.
    assert row["complete_clip_rate"] == pytest.approx(1.0)
    assert row["complete_clip_rate_85pct"] == pytest.approx(0.0)  # 80% < 85%
    assert row["complete_clip_rate_strict"] == pytest.approx(0.0)

    late = [_ev("q", 103.0, 120.0, (103.0, 120.0))]
    row2 = bk.score_unit({"events": late}, gt, [{"query_id": "q", "text": "x"}], 200.0)
    assert row2["coverage"] == pytest.approx(1.0)  # overlap 7 >= 5
    assert row2["complete_clip_rate"] == pytest.approx(0.0)  # 3 s missing at the start
    assert row2["complete_clip_rate_85pct"] == pytest.approx(0.0)

    contained = [_ev("q", 98.0, 112.0, (98.0, 112.0))]
    row3 = bk.score_unit({"events": contained}, gt, [{"query_id": "q", "text": "x"}], 200.0)
    assert row3["complete_clip_rate_strict"] == pytest.approx(1.0)
    assert row3["complete_clip_rate_85pct"] == pytest.approx(1.0)


def test_prompt_modes_use_mapping_or_local_fallback(tmp_path: Path):
    prompts = [{"query_id": "q1", "text": "  a  person waves  "}, {"query_id": "q2", "text": "a car turns"}]
    raw, stats = bk.prepare_prompts(prompts, "raw", {"a person waves": "ignored"})
    assert raw[0]["text"] == "  a  person waves  " and stats == {"mapped": 0, "fallback": 0}
    refined, stats = bk.prepare_prompts(prompts, "refined", {"a  person waves": "A person waves."})
    assert refined[0]["text"] == "A person waves." and refined[1]["text"] == "a car turns"
    assert stats == {"mapped": 1, "fallback": 1}
    assert refined[0]["query_id"] == "q1"
    tmp_map = tmp_path / "refined.json"
    tmp_map.write_text(json.dumps({"prompts": {"a car turns": "A car turns left."}}), encoding="utf-8")
    assert bk.load_refined_map(tmp_map) == {"a car turns": "A car turns left."}
    fallback, stats2 = bk.prepare_prompts(prompts, "refined", {})
    assert fallback[0]["text"] == "a person waves" and stats2 == {"mapped": 0, "fallback": 2}


def test_evaluate_long_fixture_runtime_errors_and_csv_outputs(tmp_path: Path, monkeypatch):
    data = tmp_path / "data"
    unit_dir = data / "long_videos" / "long_10min"
    unit_dir.mkdir(parents=True)
    (unit_dir / "video.mp4").write_bytes(b"")
    prompts = [{"query_id": "v:s0", "text": "mix the eggs"}]
    (unit_dir / "prompts.json").write_text(json.dumps(prompts), encoding="utf-8")
    gt = {
        "duration_sec": 600.0,
        "prompts": prompts,
        "events": [{"query_id": "v:s0", "start_sec": 10.0, "end_sec": 20.0}],
    }
    (unit_dir / "gt.json").write_text(json.dumps(gt), encoding="utf-8")
    preds_root = tmp_path / "preds"
    out_dir = preds_root / "videojev" / "long" / "raw" / "improved" / "long_10min"
    out_dir.mkdir(parents=True)
    pred = {"video_duration_sec": 600.0, "scan_complete": True, "coverage_gaps": [],
            "events": [_ev("v:s0", 11.0, 21.0, (10.5, 21.5))]}
    (out_dir / "events.json").write_text(json.dumps(pred), encoding="utf-8")
    (out_dir / "manifest.json").write_text(
        json.dumps({"timings": {"model_load_s": 12.0, "scan_s": 30.0, "refine_s": 20.0,
                                "verify_s": 0.0, "export_s": 8.0, "first_clip_s": 45.0, "total_s": 70.0}}),
        encoding="utf-8",
    )
    (out_dir / "metrics.json").write_text(
        json.dumps({"peak_vram_bytes": 4 * 1024 * 1024, "oom_downgrades": 1, "permanent_failed": 0,
                    "failed_attempts": 2, "coverage_gaps": 0}),
        encoding="utf-8",
    )
    summary, rows = bk.evaluate(
        model="videojev", dataset="long", prompt_mode="raw", algorithm_mode="improved",
        data_dir=data, predictions_root=preds_root,
    )
    assert summary["aggregate"]["n_units"] == 1
    assert summary["aggregate"]["event_recall_iou03"] == pytest.approx(1.0)
    assert summary["aggregate"]["coverage"] == pytest.approx(1.0)
    assert summary["aggregate"]["complete_clip_rate"] == pytest.approx(1.0)
    runtime = summary["runtime"]
    assert runtime["cold_load_seconds"] == pytest.approx(12.0)
    assert runtime["time_to_first_clip_seconds"] == pytest.approx(45.0)
    assert runtime["total_processing_seconds"] == pytest.approx(70.0)
    assert runtime["speed_ratio"] == pytest.approx(600.0 / 70.0, rel=1e-4)
    assert runtime["real_time_factor"] == pytest.approx(70.0 / 600.0, abs=1e-6)
    assert runtime["peak_vram_mb"] == pytest.approx(4.0)
    assert runtime["oom_downgrades"] == 1 and runtime["failed_window_attempts"] == 2
    assert summary["errors"] == []
    assert rows[0]["unit_id"] == "long_10min"

    # CLI writes JSON + summary CSV + per-video CSV and honours --max-videos.
    rc = bk.main([
        "--model", "videojev", "--dataset", "long", "--prompt-mode", "raw",
        "--algorithm-mode", "improved", "--data-dir", str(data),
        "--predictions-root", str(preds_root), "--out-dir", str(tmp_path / "out"),
        "--max-videos", "1",
    ])
    assert rc == 0
    json_path = tmp_path / "out" / "kpi_videojev_long_raw_improved_n1.json"
    csv_path = tmp_path / "out" / "kpi_videojev_long_raw_improved_n1.csv"
    per_path = tmp_path / "out" / "kpi_videojev_long_raw_improved_n1_per_video.csv"
    assert json_path.is_file() and csv_path.is_file() and per_path.is_file()
    saved = json.loads(json_path.read_text(encoding="utf-8"))
    assert saved["config"]["algorithm_mode"] == "improved" and saved["config"]["max_videos"] == 1
    assert "event_recall_iou03" in saved["metric_definitions"]
    csv_rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    assert len(csv_rows) == 1 and float(csv_rows[0]["event_recall_iou03"]) == pytest.approx(1.0)
    assert csv_rows[0]["runtime_oom_downgrades"] == "1"
    per_rows = list(csv.DictReader(per_path.open(encoding="utf-8")))
    assert per_rows[0]["unit_id"] == "long_10min"

    # A missing prediction is reported as an error (and no rows -> RuntimeError).
    empty = tmp_path / "empty_preds"
    with pytest.raises(RuntimeError):
        bk.evaluate(
            model="gemini", dataset="long", prompt_mode="raw", algorithm_mode="improved",
            data_dir=data, predictions_root=empty,
        )


def test_aggregate_is_micro_weighted_across_units():
    rows = [
        {"gt_events": 1, "predicted_events": 1, "matches_overlap0": 1, "matches_iou03": 1,
         "matches_iou05": 1, "covered_gt": 1, "complete_clips": 1, "complete_clips_85pct": 1,
         "complete_clips_strict": 1, "false_positives_iou03": 0, "false_positives_overlap0": 0,
         "present_prompt_candidates": 1, "absent_prompt_candidates": 0,
         "temporal_miou": 0.9, "temporal_iou_matched_mean": 0.9, "temporal_iou_at_iou03_mean": 0.9,
         "boundary_adjust_mean": 1.0, "candidate_seconds": 10.0, "video_duration_seconds": 100.0,
         "n_prompts": 1, "n_present_prompts": 1, "n_absent_prompts": 0},
        {"gt_events": 3, "predicted_events": 3, "matches_overlap0": 1, "matches_iou03": 1,
         "matches_iou05": 0, "covered_gt": 2, "complete_clips": 0, "complete_clips_85pct": 0,
         "complete_clips_strict": 0, "false_positives_iou03": 2, "false_positives_overlap0": 2,
         "present_prompt_candidates": 3, "absent_prompt_candidates": 0,
         "temporal_miou": 0.1, "temporal_iou_matched_mean": 0.3, "temporal_iou_at_iou03_mean": 0.3,
         "boundary_adjust_mean": 0.0, "candidate_seconds": 30.0, "video_duration_seconds": 300.0,
         "n_prompts": 2, "n_present_prompts": 2, "n_absent_prompts": 0},
    ]
    agg, runtime = bk.aggregate_metrics(rows)
    assert agg["n_units"] == 2
    assert agg["event_recall_iou03"] == pytest.approx(2 / 4)
    assert agg["event_recall_iou05"] == pytest.approx(1 / 4)
    assert agg["event_recall_overlap0"] == pytest.approx(2 / 4)
    assert agg["coverage"] == pytest.approx(3 / 4)
    assert agg["complete_clip_rate"] == pytest.approx(1 / 2)
    assert agg["precision_at_iou03"] == pytest.approx(2 / 4)
    assert agg["temporal_miou"] == pytest.approx((0.9 + 0.1 * 3) / 4)
    assert agg["temporal_iou_matched_mean"] == pytest.approx((0.9 + 0.3) / 2)
    assert agg["review_load"] == pytest.approx(40.0 / (400.0 * 3), abs=1e-6)
    assert runtime["total_processing_seconds"] == 0.0
