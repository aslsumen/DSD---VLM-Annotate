"""Synthetic, model-free tests for scripts/benchmark_kpis.py (Phase 5A)."""

from __future__ import annotations

import csv
import importlib.util
import json
import multiprocessing
import subprocess
import sys
import time
import venv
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
    assert agg["review_load"] == pytest.approx(40.0 / (100 + 300 * 2), abs=1e-6)
    assert agg["candidate_minutes_per_prompt_hour"] == pytest.approx(40 * 60 / 700, abs=1e-4)
    assert runtime["total_processing_seconds"] is None


@pytest.mark.parametrize("query", ["other", "unknown", None, ""])
def test_query_identity_before_greedy_matching(query):
    prompts = [{"query_id": "q"}, {"query_id": "other"}]
    gt = [_ev("q", 0, 5)]
    events = [_ev(query, 0, 5)]
    row = bk.score_unit({"events": events}, gt, prompts, 10)
    assert row["event_recall_iou03"] == row["temporal_miou"] == row["coverage"] == 0
    assert row["false_positives_iou03"] == 1
    assert row["complete_clip_rate"] is None
    assert row["present_prompt_candidates"] == 0
    assert row["absent_prompt_candidates"] == int(query == "other")
    events.append(_ev("q", 0, 4))
    row = bk.score_unit({"events": events}, gt, prompts, 10)
    assert row["temporal_miou"] == 0.8
    assert row["precision_at_iou03"] == 0.5


def test_missing_runtime_and_zero_counters(tmp_path):
    missing = bk._runtime_from_dirs(tmp_path, {})
    for key in ("oom_downgrades", "failed_window_attempts", "permanent_failed_windows"):
        assert missing[key] is None
    measured = {"total_processing_seconds": 5, "oom_downgrades": 0}
    row = {"video_duration_seconds": 10, "n_prompts": 1, "candidate_seconds": 5}
    agg, runtime = bk.aggregate_metrics([{**row, "runtime": r} for r in (measured, missing)])
    assert agg["review_load"] == 0.5
    assert agg["candidate_minutes_per_prompt_hour"] == 30
    for key in ("speed_ratio", "real_time_factor", "total_processing_seconds", "oom_downgrades"):
        assert runtime[key] is None
    _, complete = bk.aggregate_metrics([{**row, "runtime": measured}] * 2)
    assert complete["speed_ratio"] == 2
    assert complete["real_time_factor"] == 0.5
    assert complete["oom_downgrades"] == 0


def _hold_cache_lock(directory, ready):
    with bk._cache_lock(directory):
        ready.set()
        time.sleep(30)


def test_cache_lock_across_processes(tmp_path):
    directory = tmp_path / "Vidéos 例"
    directory.mkdir()
    alias = tmp_path / "VIDÉOS 例" if sys.platform == "win32" else directory
    ctx = multiprocessing.get_context("spawn")
    ready = ctx.Event()
    owner = ctx.Process(target=_hold_cache_lock, args=(directory, ready))
    owner.start()
    try:
        assert ready.wait(15), "child did not acquire the cache lock"
        with pytest.raises(bk.CacheBusyError):
            with bk._cache_lock(alias):
                pytest.fail("second process entered a locked cache")
    finally:
        owner.terminate()
        owner.join(10)
    assert not owner.is_alive()
    with bk._cache_lock(directory):
        pass
    with pytest.raises(RuntimeError, match="interrupted"):
        with bk._cache_lock(alias):
            raise RuntimeError("interrupted")
    with bk._cache_lock(directory):
        pass


def test_prediction_cache_inputs_and_force(tmp_path, monkeypatch):
    video, config, engine = [tmp_path / name for name in ("video", "config", "engine")]
    for path in (video, config, engine):
        path.write_bytes(b"first")
    unit = {"unit_id": "clip", "video_path": video, "duration_seconds": 10,
            "prompts": [{"query_id": "q", "text": "wave"}], "gt_events": []}
    monkeypatch.setattr(bk, "load_units", lambda *a, **kw: [unit])
    calls = []

    def scan(cmd, **kwargs):
        calls.append(cmd)
        dest = Path(cmd[cmd.index("--out") + 1])
        (dest / "events.json").write_text('{"events":[]}')
        return bk.subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(bk.subprocess, "run", scan)
    args = {
        "model": "videojev", "dataset": "demo", "prompt_mode": "raw", "algorithm_mode": "improved",
        "predictions_root": tmp_path, "engine_bin": str(engine), "engine_config": config,
    }
    bk.evaluate(**args, run=True)
    bk.evaluate(**args, run=True)
    assert len(calls) == 1
    for path in (video, config, engine):
        path.write_bytes(b"other")
        with pytest.raises(RuntimeError, match="changed prediction inputs"):
            bk.evaluate(**args, run=True)
        path.write_bytes(b"first")
    unit["prompts"][0]["text"] = "jump"
    with monkeypatch.context() as patch:
        def unexpected_digest(path):
            pytest.fail(f"hashed {path} despite a changed prompt")

        patch.setattr(bk, "_file_digest", unexpected_digest)
        for run in (False, True):
            with pytest.raises(RuntimeError, match="changed"):
                bk.evaluate(**args, run=run)
    assert len(calls) == 1
    bk.evaluate(**args, run=True, force=True)
    assert len(calls) == 2
    bk.evaluate(**args)

    dest = tmp_path / "videojev/demo/raw/improved/clip"
    (dest / "events.json").write_text('{"events":[], "scan_complete":false}')
    with pytest.raises(RuntimeError, match="changed"):
        bk.evaluate(**args, run=True)
    (dest / "prediction_inputs.json").write_text("broken")
    with pytest.raises(RuntimeError, match="invalid prediction provenance"):
        bk.evaluate(**args)


def test_partial_stage_times_are_not_a_total(tmp_path):
    (tmp_path / "manifest.json").write_text('{"timings":{"scan_s":2}}')
    assert bk._runtime_from_dirs(tmp_path, {})["total_processing_seconds"] is None


def test_gemini_model_change_invalidates_cache(tmp_path, monkeypatch):
    from types import SimpleNamespace

    video = tmp_path / "clip.mp4"
    video.write_bytes(b"fixture")
    settings = SimpleNamespace(gemini_model="one")
    # Use synthetic settings for every supported request parameter.
    class FixtureSettings:
        def __getattr__(self, name):
            return getattr(settings, name, 1)

    monkeypatch.setitem(sys.modules, "app.config", SimpleNamespace(get_settings=FixtureSettings))
    unit = {"unit_id": "clip", "video_path": video, "duration_seconds": 10,
            "prompts": [{"query_id": "q", "text": "wave"}], "gt_events": []}
    monkeypatch.setattr(bk, "load_units", lambda *a, **kw: [unit])
    monkeypatch.setattr(bk, "_run_gemini", lambda _, dest, prompts: (dest / "events.json").write_text('{"events":[]}'))
    args = {"model": "gemini", "dataset": "demo", "prompt_mode": "raw", "algorithm_mode": "improved",
            "predictions_root": tmp_path, "run": True}
    monkeypatch.setattr(bk, "ROOT", tmp_path)
    adapter = tmp_path / "backend/app/adapters/gemini.py"
    adapter.parent.mkdir(parents=True)
    adapter.write_text("SYSTEM_PROMPT = 'first'")
    dependencies = [adapter.with_name(name) for name in ("registry.py", "__init__.py")]
    for dependency in dependencies:
        dependency.write_text("# original")
    bk.evaluate(**args)
    with monkeypatch.context() as patch:
        patch.setattr(bk, "_run_gemini", lambda *a: pytest.fail("unexpected Gemini call"))
        bk.evaluate(**args)
        for dependency in dependencies:
            dependency.write_text("# changed")
            with pytest.raises(RuntimeError, match="changed prediction inputs"):
                bk.evaluate(**args)
            dependency.write_text("# original")
    adapter.write_text("SYSTEM_PROMPT = 'second'")
    with pytest.raises(RuntimeError, match="changed prediction inputs"):
        bk.evaluate(**args)
    adapter.write_text("SYSTEM_PROMPT = 'first'")
    settings.gemini_model = "two"
    with pytest.raises(RuntimeError, match="changed prediction inputs"):
        bk.evaluate(**args)


def test_legacy_single_prompt_without_ids():
    event = {"start": 0, "end": 1}
    prompts = [{"query_id": "one"}]
    for pred in (event, {**event, "prompt_id": "one"}):
        row = bk.score_unit({"events": [pred]}, [event], prompts, 2)
        assert row["coverage"] == row["event_recall_iou03"] == row["complete_clip_rate"] == 1
    assert "query_id" not in event
    for extra in ({"query_id": "other"}, {"action": "different"}, {"query_id": None}):
        row = bk.score_unit({"events": [{**event, **extra}]}, [event], prompts, 2)
        assert row["matches_overlap0"] == 0
    ambiguous = bk.score_unit({"events": [event]}, [event], prompts + [{"query_id": "two"}], 2)
    assert ambiguous["matches_overlap0"] == 0


@pytest.mark.parametrize("missing", ["n_prompts", "video_duration_seconds"])
def test_partial_exposure(missing):
    row = {"candidate_seconds": 5, "video_duration_seconds": 10, "n_prompts": 1,
           "runtime": {"total_processing_seconds": 2}}
    agg, runtime = bk.aggregate_metrics([row, {**row, missing: 0}])
    assert agg["review_load"] is None and agg["candidate_minutes_per_prompt_hour"] is None
    if missing == "video_duration_seconds":
        assert runtime["speed_ratio"] is None and runtime["real_time_factor"] is None
    else:
        assert runtime["speed_ratio"] == 5


def test_cache_hit_is_read_only_and_legacy_prompt_metadata(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"fixture")
    unit = {"unit_id": "clip", "video_path": video, "duration_seconds": 10,
            "prompts": [{"query_id": "1", "text": "wave"}], "gt_events": []}
    monkeypatch.setattr(bk, "load_units", lambda *a, **kw: [unit])
    args = {"model": "videojev", "dataset": "demo", "prompt_mode": "raw", "algorithm_mode": "improved",
            "predictions_root": tmp_path, "engine_config": video, "engine_bin": str(video)}
    dest = tmp_path / "videojev/demo/raw/improved/clip"
    dest.mkdir(parents=True)
    events = dest / "events.json"
    events.write_text('{"events":[]}')
    (dest / "prompts.json").write_text('[{"query_id":1,"text":"wave","label":"legacy"}]')
    with pytest.warns(UserWarning, match="legacy predictions"):
        bk.evaluate(**args)
    inputs = bk._prediction_inputs(unit, unit["prompts"], "videojev", "improved", video, str(video))
    (dest / "prediction_inputs.json").write_text(json.dumps({"inputs": inputs, "events": bk._file_digest(events)}))
    monkeypatch.setattr(Path, "write_text", lambda *a, **kw: pytest.fail("cache hit wrote files"))
    with pytest.warns(UserWarning, match="without verified runtime"):
        bk.evaluate(**args, run=True)


def test_interrupted_scan_does_not_authorize_partial_events(tmp_path, monkeypatch):
    video = tmp_path / "input"
    video.write_bytes(b"fixture")
    unit = {"unit_id": "clip", "video_path": video, "duration_seconds": 10,
            "prompts": [{"query_id": "1", "text": "wave"}], "gt_events": []}
    monkeypatch.setattr(bk, "load_units", lambda *a, **kw: [unit])

    def interrupt(_, dest, **kwargs):
        (dest / "events.json").write_text('{"events":[]}')
        raise RuntimeError("interrupted")

    monkeypatch.setattr(bk, "_run_videojev", interrupt)
    args = {"model": "videojev", "dataset": "demo", "prompt_mode": "raw", "algorithm_mode": "improved",
            "predictions_root": tmp_path, "engine_config": video, "engine_bin": str(video)}
    with pytest.raises(RuntimeError, match="interrupted"):
        bk.evaluate(**args, run=True)
    for run in (False, True):
        with pytest.raises(RuntimeError, match="changed"):
            bk.evaluate(**args, run=run)


@pytest.mark.parametrize(("end", "hits03", "hits05"), [(2.999, 0, 0), (3, 1, 0), (4.999, 1, 0), (5, 1, 1)])
def test_thresholds_numeric_ids_and_duplicate_predictions(end, hits03, hits05):
    event = _ev(0, 0, end)
    row = bk.score_unit({"events": [event, event]}, [_ev("0", 0, 10)], [{"query_id": 0}], 10)
    assert (row["matches_iou03"], row["matches_iou05"]) == (hits03, hits05)
    assert row["precision_at_iou03"] == hits03 / 2
    assert row["temporal_miou"] == pytest.approx(end / 10)
    assert row["false_positives_iou03"] == 2 - hits03
    assert row["coverage"] == hits05


def test_greedy_order_coverage_and_empty_inputs():
    gt = [_ev("q", 0, 5), _ev("q", 5, 10)]
    prompts = [{"query_id": "q"}]
    both = _ev("q", 0, 10)
    row = bk.score_unit({"events": [both]}, gt, prompts, 10)
    assert row["coverage"] == 1 and row["event_recall_iou05"] == 0.5
    assert bk._match_one_to_one([both], gt)[0][2] is gt[0]
    for preds in ([both, gt[0]], [gt[0], both]):
        row = bk.score_unit({"events": preds}, gt, prompts, 10)
        assert row["temporal_miou"] == 0.75
        assert row["review_load"] == 1.5  # overlapping review work is counted twice
    empty = bk.score_unit({"events": []}, gt, prompts, 10)
    assert empty["precision_at_iou03"] is None and empty["coverage"] == 0
    absent = bk.score_unit({"events": [both]}, [], prompts, 10)
    assert absent["absent_prompt_candidates"] == 1 and absent["event_recall_iou03"] is None
    assert bk.aggregate_metrics([])[0]["review_load"] is None


@pytest.mark.parametrize(("start", "end"), [(-2, -1), (2, 1), (2, 2), (0, float("nan")), (0, float("inf"))])
def test_bad_event_cannot_earn_recall(start, end):
    event = _ev("q", start, end)
    with pytest.raises(ValueError, match="interval"):
        bk.score_unit({"events": [event]}, [event], [{"query_id": "q"}], 10)


def test_precision_and_mixed_prompt_exposure():
    rows = [bk.score_unit({"events": [_ev(1, 0, 0.0004)]}, [], [{"query_id": 1}], 1),
            bk.score_unit({"events": [_ev(1, -1, 8)]}, [], [{"query_id": 1}, {"query_id": 2}], 2)]
    assert rows[1]["candidate_seconds"] == 2
    assert bk.aggregate_metrics(rows)[0]["review_load"] == pytest.approx(2.0004 / 5)


@pytest.mark.parametrize("bad", [-1, "bad", float("inf"), float("nan"), True, []])
def test_bad_measurements_are_unavailable(tmp_path, bad):
    (tmp_path / "manifest.json").write_text(json.dumps({"timings": {"total_s": bad}}))
    (tmp_path / "metrics.json").write_text(json.dumps({"peak_vram_bytes": bad, "permanent_failed": bad,
                                                       "failed_attempts": 2, "oom_downgrades": 0}))
    runtime = bk._runtime_from_dirs(tmp_path, {})
    assert runtime["permanent_failed_windows"] is runtime["total_processing_seconds"] is runtime["peak_vram_mb"] is None
    assert runtime["failed_window_attempts"] == 2 and runtime["oom_downgrades"] == 0
    agg, totals = bk.aggregate_metrics([{"candidate_seconds": bad, "video_duration_seconds": bad,
                                        "n_prompts": bad, "runtime": {"total_processing_seconds": bad}}])
    assert totals["real_time_factor"] is totals["speed_ratio"] is agg["review_load"] is None
    json.dumps([runtime, agg, totals], allow_nan=False)


def test_zero_processing_and_mixed_gpu_telemetry():
    local = {"total_processing_seconds": 0, "oom_downgrades": 1, "peak_vram_mb": 1500}
    api = {"total_processing_seconds": 0}
    _, totals = bk.aggregate_metrics([{"video_duration_seconds": 2, "runtime": r} for r in (local, api)])
    assert totals["speed_ratio"] is None and totals["real_time_factor"] == 0
    assert totals["oom_downgrades"] is None and totals["peak_vram_mb"] == 1500


@pytest.mark.parametrize("payload", [{}, {"events": [], "scan_complete": False}, {"events": [None]}])
def test_invalid_output_and_overlapping_scans(tmp_path, monkeypatch, payload):
    video = tmp_path / "video"
    video.write_bytes(b"fixture")
    unit = {"unit_id": "clip", "video_path": video, "duration_seconds": 10,
            "prompts": [{"query_id": "q", "text": "wave"}], "gt_events": []}
    monkeypatch.setattr(bk, "load_units", lambda *a, **kw: [unit])
    args = {"model": "videojev", "dataset": "demo", "prompt_mode": "raw", "algorithm_mode": "improved",
            "predictions_root": tmp_path, "engine_config": video, "engine_bin": str(video)}
    calls = []

    def scan(_, dest, **kwargs):
        calls.append(dest)
        if len(calls) == 1:
            with pytest.raises(bk.CacheBusyError, match="cache busy"):
                bk.evaluate(**args, run=True, force=True)
        (dest / "events.json").write_text(json.dumps(payload))

    monkeypatch.setattr(bk, "_run_videojev", scan)
    with pytest.raises(RuntimeError, match="scan_incomplete|invalid prediction|unreadable"):
        bk.evaluate(**args, run=True)
    assert len(calls) == 1
    assert "events" not in json.loads((calls[0] / "prediction_inputs.json").read_text())
    payload.update(events=[], scan_complete=True)
    bk.evaluate(**args, run=True, force=True)
    assert len(calls) == 2


def test_gemini_gpu_placeholders_are_inapplicable(tmp_path):
    (tmp_path / "manifest.json").write_text('{"backend":"gemini","timings":{"total_s":2,"model_load_s":0}}')
    (tmp_path / "metrics.json").write_text('{"oom_downgrades":0,"failed_attempts":0,"permanent_failed":0}')
    runtime = bk._runtime_from_dirs(tmp_path, {})
    assert runtime["total_processing_seconds"] == 2
    for field in ("cold_load_seconds", "oom_downgrades", "failed_window_attempts", "permanent_failed_windows"):
        assert runtime[field] is None


def test_missing_managed_result_does_not_use_stale_archive(tmp_path):
    (tmp_path / "run").mkdir()
    (tmp_path / "run/events.json").write_text('{"events":[]}')
    assert bk._find_prediction_dir(tmp_path, "clip") == tmp_path / "run"
    (tmp_path / "prediction_inputs.json").write_text("{}")
    assert bk._find_prediction_dir(tmp_path, "clip") is None


def test_mutated_video_during_inference_cannot_be_cached(tmp_path, monkeypatch):
    video = tmp_path / "video"
    video.write_bytes(b"before")
    unit = {"unit_id": "clip", "video_path": video, "duration_seconds": 10,
            "prompts": [{"query_id": "q", "text": "wave"}], "gt_events": []}
    monkeypatch.setattr(bk, "load_units", lambda *a, **kw: [unit])

    def scan(_, dest, **kwargs):
        video.write_bytes(b"after")
        (dest / "events.json").write_text('{"events":[]}')

    monkeypatch.setattr(bk, "_run_videojev", scan)
    with pytest.raises(RuntimeError, match="changed during inference"):
        bk.evaluate(model="videojev", dataset="demo", prompt_mode="raw", algorithm_mode="improved",
                    predictions_root=tmp_path, engine_config=video, engine_bin=str(video), run=True)


def test_force_interrupted_before_scan_never_resumes_old_job(tmp_path, monkeypatch):
    video = tmp_path / "input"
    video.write_bytes(b"new")
    unit = {"unit_id": "clip", "video_path": video, "duration_seconds": 2,
            "prompts": [{"query_id": "q", "text": "wave"}], "gt_events": []}
    monkeypatch.setattr(bk, "load_units", lambda *a, **kw: [unit])
    args = {"model": "videojev", "dataset": "demo", "prompt_mode": "raw", "algorithm_mode": "improved",
            "predictions_root": tmp_path, "engine_config": video, "engine_bin": str(video), "run": True}
    dest = tmp_path / "videojev/demo/raw/improved/clip"
    dest.mkdir(parents=True)
    (dest / "job.sqlite").write_bytes(b"unrelated old checkpoint")

    def interrupt(*args):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(bk, "_write_unit_context", interrupt)
        with pytest.raises(KeyboardInterrupt):
            bk.evaluate(**args, force=True)

    commands = []

    def scan(cmd, **kwargs):
        commands.append(cmd[1])
        (dest / "events.json").write_text('{"events":[]}')
        return bk.subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(bk.subprocess, "run", scan)
    bk.evaluate(**args)
    assert commands == ["scan"]


def test_busy_unit_cannot_produce_partial_summary(tmp_path, monkeypatch):
    units = [{"unit_id": name, "video_path": tmp_path / name, "duration_seconds": 2,
              "prompts": [{"query_id": "q", "text": "wave"}], "gt_events": []}
             for name in ("busy", "available")]
    monkeypatch.setattr(bk, "load_units", lambda *a, **kw: units)
    root = tmp_path / "videojev/demo/raw/improved"
    for unit in units:
        dest = root / unit["unit_id"]
        dest.mkdir(parents=True)
        (dest / "events.json").write_text('{"events":[]}')
    with bk._cache_lock(root / "busy"), pytest.raises(RuntimeError, match="cache busy"):
        bk.evaluate(model="videojev", dataset="demo", prompt_mode="raw", algorithm_mode="improved",
                    predictions_root=tmp_path)


def test_cli_strict_output_failure_preserves_previous_report(tmp_path, monkeypatch, capsys):
    config = {"model": "videojev", "dataset": "demo", "prompt_mode": "raw", "algorithm_mode": "improved"}
    summary = {"config": config, "runtime": {"speed_ratio": float("inf")}}
    monkeypatch.setattr(bk, "evaluate", lambda **kw: (summary, []))
    saved = tmp_path / "kpi_videojev_demo_raw_improved.json"
    saved.write_text("{}")
    result = bk.main(["--model", "videojev", "--dataset", "demo", "--out-dir", str(tmp_path)])
    assert result == 1
    assert "JSON" in capsys.readouterr().err
    assert saved.read_text() == "{}"


def test_short_disjoint_events_and_invalid_ground_truth():
    prompts = [{"query_id": "é 走"}]
    gt = [_ev("é 走", 0, 1e-7)]
    row = bk.score_unit({"events": [_ev("é 走", 1, 2)]}, gt, prompts, 2)
    assert row["coverage"] == row["event_recall_iou03"] == 0
    with pytest.raises(ValueError, match="outside"):
        bk.score_unit(
            {"events": [_ev("é 走", 2, 3)]}, [_ev("é 走", 2, 3)], prompts, 2
        )


@pytest.mark.parametrize("ids", [[" "], [1, "1"], [None], [True], [""]])
def test_invalid_prompt_identity(ids):
    prompts, _ = bk.prepare_prompts([{"query_id": i, "text": "test"} for i in ids], "raw", {})
    with pytest.raises(ValueError, match="prompt IDs"):
        bk.score_unit({"events": []}, [], prompts, 1)


@pytest.mark.parametrize("duration", [1e-321, 1e308])
def test_extreme_duration_normalized_metrics(duration):
    events = [_ev("q", 0, duration)]
    row = bk.score_unit({"events": events}, events, [{"query_id": "q"}], duration)
    agg, runtime = bk.aggregate_metrics([row, row])
    for result in (row, agg):
        assert result["review_load"] == result["temporal_miou"] == 1
        assert result["candidate_minutes_per_prompt_hour"] == 60
    json.dumps([row, agg, runtime], allow_nan=False)


@pytest.mark.parametrize("fault", [
    "csv", "replace", "partial", "after_rename",
    pytest.param("open_file", marks=pytest.mark.skipif(sys.platform != "win32", reason="Windows sharing rules")),
])
def test_failed_report_preserves_complete_files(tmp_path, monkeypatch, fault):
    cfg = {"model": "videojev", "dataset": "demo", "prompt_mode": "raw", "algorithm_mode": "improved",
           "prompt_refinement": {"mode": "raw"}, "units": 2, "requested_units": 2}
    summary = {"config": cfg, "generated_at": "original", "runtime": {}, "aggregate": {}}
    paths = bk._write_outputs(summary, [{"unit": 1}, {"unit": 2}], tmp_path)
    before = {p: p.read_bytes() for p in paths}
    summary["generated_at"] = "new"
    if fault == "open_file":
        # Windows denies replacement of the open JSON, after both CSVs were replaced.
        with paths[0].open("rb"), pytest.raises(PermissionError):
            bk._write_outputs(summary, [{"unit": 3}], tmp_path)
        assert {p: p.read_bytes() for p in tmp_path.iterdir()} == before
        bk._write_outputs(summary, [{"unit": 3}], tmp_path)
        assert paths[0].read_bytes() != before[paths[0]]
        return
    if fault == "csv":
        def fail(*args):
            raise OSError("injected CSV failure")
        monkeypatch.setattr(csv.DictWriter, "writerows", fail)
    elif fault in ("replace", "after_rename"):
        replace = Path.replace

        def fail_json(source, target):
            if fault == "replace" and target == paths[0]:
                raise PermissionError("injected replacement failure")
            result = replace(source, target)
            if fault == "after_rename" and source.name == paths[2].name:
                raise KeyboardInterrupt
            return result

        monkeypatch.setattr(Path, "replace", fail_json)
    else:
        cfg["units"] = 1
    with pytest.raises(KeyboardInterrupt if fault == "after_rename" else (OSError, ValueError)):
        bk._write_outputs(summary, [{"unit": 3}], tmp_path)
    assert {p: p.read_bytes() for p in tmp_path.iterdir()} == before


@pytest.fixture
def cache_case(tmp_path, monkeypatch):
    video = tmp_path / "input"
    video.write_bytes(b"fixture")
    unit = {"unit_id": "clip", "video_path": video, "duration_seconds": 10,
            "prompts": [{"query_id": "q", "text": "wave"}], "gt_events": []}
    monkeypatch.setattr(bk, "load_units", lambda *a, **kw: [unit])
    args = dict(model="videojev", dataset="demo", prompt_mode="raw", algorithm_mode="improved",
                predictions_root=tmp_path, engine_bin=str(video), engine_config=video)
    dest = tmp_path / "videojev/demo/raw/improved/clip"
    dest.mkdir(parents=True)
    return args, dest


@pytest.mark.parametrize("mode", ["default", "-s", "-P", "PYTHONSAFEPATH", "-I"])
def test_cache_engine_matches_import(tmp_path, monkeypatch, mode):
    # No pip or engine installation. Only -I needs a package inside the virtual environment.
    monkeypatch.delenv("PYTHONSAFEPATH", raising=False)
    if mode == "PYTHONSAFEPATH":
        monkeypatch.setenv("PYTHONSAFEPATH", "1")
    flags = [mode] if mode.startswith("-") else []
    python = sys.executable
    adjacent = tmp_path / "video_grounding"
    external = tmp_path / "external" / "video_grounding"
    monkeypatch.setenv("PYTHONPATH", str(external.parent))
    if mode == "-I":
        env = tmp_path / "isolated"
        venv.EnvBuilder(with_pip=False).create(env)
        python = str(env / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python"))
        external = next(env.rglob("site-packages")) / "video_grounding"
    for package in (adjacent, external):
        package.mkdir(parents=True)
        (package / "__init__.py").touch()
    launcher = tmp_path / "video-grounding"
    launcher.write_text(
        "#!" + " ".join([python, *flags]) + "\nimport video_grounding; print(video_grounding.__file__)\n",
        encoding="utf-8",
    )
    imported = Path(subprocess.check_output([python, *flags, str(launcher)], text=True).strip())
    assert imported.parent == (adjacent if mode in ("default", "-s") else external)
    other = external if imported.parent == adjacent else adjacent
    before = bk._engine_digest(launcher)
    (other / "fusion.py").write_text("threshold = 1")
    assert bk._engine_digest(launcher) == before
    if mode == "-P":
        adjacent.rename(tmp_path / "unused")
        assert bk._engine_digest(launcher) == before
    imported.write_text("threshold = 2")
    assert bk._engine_digest(launcher) != before


def test_cache_engine_missing_package(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTHONPATH", raising=False)
    launcher = tmp_path / "video-grounding"
    launcher.write_text(f"#!{sys.executable} -I -S\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="cannot resolve video_grounding"):
        bk._engine_digest(launcher)


def test_cache_engine_package_change(cache_case, tmp_path, monkeypatch):
    args, dest = cache_case
    monkeypatch.delenv("PYTHONSAFEPATH", raising=False)
    launcher = tmp_path / "video-grounding"
    launcher.write_text(f"#!{sys.executable}\nfrom video_grounding.cli import main\n", encoding="utf-8")
    package = tmp_path / "video_grounding"
    package.mkdir()
    (package / "__init__.py").write_text("raise AssertionError('must not import the engine')")
    implementation = package / "fusion.py"
    implementation.write_text("threshold = 1")
    args["engine_bin"] = str(launcher)
    monkeypatch.setattr(bk, "_run_videojev", lambda *a, **kw: (dest / "events.json").write_text('{"events":[]}'))
    bk.evaluate(**args, run=True)
    with monkeypatch.context() as patch:
        patch.setattr(bk, "_run_videojev", lambda *a, **kw: pytest.fail("unexpected scan"))
        bk.evaluate(**args, run=True)
    extra = package / "extra.py"
    extra.write_text("enabled = True")
    added = bk._engine_digest(launcher)
    renamed = extra.rename(package / "other.py")
    assert bk._engine_digest(launcher) != added
    renamed.unlink()
    assert bk._engine_digest(launcher) != added
    implementation.write_text("threshold = 2")
    with pytest.raises(RuntimeError, match="changed prediction inputs"):
        bk.evaluate(**args, run=True)
    launcher.unlink()
    bk.evaluate(**args)


def test_cache_resume_and_force(cache_case, monkeypatch):
    args, dest = cache_case
    commands = []

    def scan(cmd, **kwargs):
        commands.append(cmd[1])
        if len(commands) <= 2:
            (dest / "job.sqlite").touch()
            return bk.subprocess.CompletedProcess(cmd, 1)
        if cmd[1] == "scan":
            assert not (dest / "clips").exists()
        (dest / "events.json").write_text('{"events":[]}')
        (dest / "manifest.json").write_text('{"timings":{"total_s":2,"first_clip_s":1}}')
        return bk.subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(bk.subprocess, "run", scan)
    for _ in range(2):
        with pytest.raises(RuntimeError, match="scan failed"):
            bk.evaluate(**args, run=True)
    for run in (True, True, False):
        summary, rows = bk.evaluate(**args, run=run)
        assert rows[0]["runtime"]["total_processing_seconds"] is None
        assert rows[0]["runtime"]["time_to_first_clip_seconds"] is None
        assert rows[0]["resumed"] and summary["runtime"]["speed_ratio"] is None
    resumed_row = rows[0]
    summary, rows = bk.evaluate(**args, run=True, force=True)
    assert not rows[0]["resumed"] and summary["runtime"]["speed_ratio"] == 5
    assert commands == ["scan", "resume", "resume", "scan"]
    rows[0]["runtime"]["time_to_first_clip_seconds"] = 0
    _, mixed = bk.aggregate_metrics([resumed_row, rows[0]])
    assert mixed["time_to_first_clip_seconds"] == 0
    assert mixed["total_processing_seconds"] is mixed["speed_ratio"] is mixed["real_time_factor"] is None


def test_cache_force_removes_clips(cache_case, monkeypatch):
    args, dest = cache_case
    (dest / "clips").mkdir()
    (dest / "clips/old.mp4").touch()

    def scan(cmd, **kwargs):
        assert not (dest / "clips").exists()
        (dest / "events.json").write_text('{"events":[]}')
        return bk.subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(bk.subprocess, "run", scan)
    with monkeypatch.context() as patch:
        def blocked(path):
            raise PermissionError("locked clips")

        patch.setattr(bk.shutil, "rmtree", blocked)
        with pytest.raises(RuntimeError, match="locked clips"):
            bk.evaluate(**args, run=True, force=True)
        assert not (dest / "prediction_inputs.json").exists()
    bk.evaluate(**args, run=True, force=True)


@pytest.mark.parametrize("filename", ["manifest.json", "metrics.json"])
def test_cache_runtime_provenance(cache_case, monkeypatch, filename):
    args, dest = cache_case
    monkeypatch.setattr(bk, "_run_videojev", lambda *a, **kw: (dest / "events.json").write_text('{"events":[]}'))
    path = dest / filename
    path.write_text("{}")
    bk.evaluate(**args, run=True)
    for value in ('{"timings":{"total_s":1},"oom_downgrades":1}', None):
        if value is None:
            path.unlink()
        else:
            path.write_text(value)
        for run in (True, False):
            with pytest.raises(RuntimeError, match="changed prediction"):
                bk.evaluate(**args, run=run)
    bk.evaluate(**args, run=True, force=True)
    assert json.loads((dest / "prediction_inputs.json").read_text())["runtime"][filename] is None
    path.write_text("{}")
    with pytest.raises(RuntimeError, match="changed prediction"):
        bk.evaluate(**args)


def test_cache_orphan_clips_after_interruption(cache_case, monkeypatch):
    args, dest = cache_case
    clips = dest / "clips"
    clips.mkdir()
    with bk._cache_lock(dest), pytest.raises(bk.CacheBusyError):
        bk.evaluate(**args, run=True, force=True)
    assert clips.exists()

    def interrupt(*a, **kw):
        assert not clips.exists()
        clips.mkdir()
        (clips / "partial.mp4").touch()
        raise KeyboardInterrupt

    monkeypatch.setattr(bk, "_run_videojev", interrupt)
    with pytest.raises(KeyboardInterrupt):
        bk.evaluate(**args, run=True, force=True)
    with pytest.raises(RuntimeError, match="force"):
        bk.evaluate(**args, run=True)

    def retry(*a, **kw):
        assert not clips.exists()
        (dest / "events.json").write_text('{"events":[]}')

    monkeypatch.setattr(bk, "_run_videojev", retry)
    bk.evaluate(**args, run=True, force=True)


@pytest.mark.parametrize("bad", ["", "{", "[]"])
def test_cache_malformed_runtime(cache_case, monkeypatch, bad):
    args, dest = cache_case
    def scan(*a, **kw):
        (dest / "events.json").write_text('{"events":[]}')
        (dest / "manifest.json").write_text(bad)
    monkeypatch.setattr(bk, "_run_videojev", scan)
    with pytest.raises(RuntimeError, match="manifest.json"):
        bk.evaluate(**args, run=True)
    assert "events" not in json.loads((dest / "prediction_inputs.json").read_text())


def test_cache_runtime_metadata_loss(cache_case, monkeypatch):
    args, dest = cache_case
    monkeypatch.setattr(bk, "_run_videojev", lambda *a, **kw: (dest / "events.json").write_text('{"events":[]}'))
    bk.evaluate(**args, run=True)
    path = dest / "prediction_inputs.json"
    saved = json.loads(path.read_text())
    for key in ("runtime", "resumed"):
        path.write_text(json.dumps({k: v for k, v in saved.items() if k != key}))
        with pytest.raises(RuntimeError, match="provenance"):
            bk.evaluate(**args)

def test_cache_unreadable_runtime(cache_case, monkeypatch):
    args, dest = cache_case
    monkeypatch.setattr(bk, "_run_videojev", lambda *a, **kw: (dest / "events.json").write_text('{"events":[]}'))
    metrics = dest / "metrics.json"
    metrics.write_text('{"oom_downgrades":0}')
    bk.evaluate(**args, run=True)
    read = Path.read_bytes

    def denied(path):
        if path == metrics:
            raise PermissionError("locked metrics")
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", denied)
    for run in (True, False):
        with pytest.raises(RuntimeError, match="locked metrics"):
            bk.evaluate(**args, run=run)


@pytest.mark.parametrize("safe_path", [False, True])
def test_cache_symlinked_launcher(cache_case, tmp_path, monkeypatch, safe_path):
    args, dest = cache_case
    real = tmp_path / "real"
    alternate = tmp_path / "alternate"
    env = tmp_path / "env"
    for index, root in enumerate((real, alternate, env), 1):
        package = root / "video_grounding"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text(f"count = {index}")
    monkeypatch.setenv("PYTHONPATH", str(env))
    monkeypatch.delenv("PYTHONSAFEPATH", raising=False)
    if safe_path:
        monkeypatch.setenv("PYTHONSAFEPATH", "1")
    launcher = tmp_path / "video-grounding"
    for root in (real, alternate):
        (root / launcher.name).write_text(
            f"#!{sys.executable}\nimport video_grounding as engine\nprint(engine.count)\n", encoding="utf-8",
        )
    try:
        # Windows stores relative link targets verbatim, so use native separators.
        launcher.symlink_to(Path("real") / launcher.name)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows runner lacks symbolic link privileges")
        raise

    assert launcher.samefile(real / launcher.name)

    def imported_count():
        return int(subprocess.check_output([sys.executable, str(launcher)]))

    calls = []

    def scan(*a, **kw):
        calls.append(imported_count())
        event = _ev("q", 0, 1)
        (dest / "events.json").write_text(json.dumps({"events": [event] * calls[-1]}))

    monkeypatch.setattr(bk, "_run_videojev", scan)
    args.update(engine_bin=str(launcher), run=True)
    initial = imported_count()
    assert initial == (3 if safe_path or sys.platform == "win32" else 1)
    assert bk.evaluate(**args)[1][0]["predicted_events"] == initial
    active, unused = (real, env) if initial == 1 else (env, real)
    (unused / "video_grounding/__init__.py").write_text("count = 44")
    bk.evaluate(**args)
    assert calls == [initial]
    (active / "video_grounding/__init__.py").write_text("count = 222")
    assert imported_count() == 222
    with pytest.raises(RuntimeError, match="changed prediction inputs"):
        bk.evaluate(**args)
    assert bk.evaluate(**args, force=True)[1][0]["predicted_events"] == 222
    launcher.unlink()
    launcher.symlink_to(Path("alternate") / launcher.name)
    assert launcher.samefile(alternate / launcher.name)
    assert imported_count() == (2 if initial == 1 else 222)
    if initial == 1:
        with pytest.raises(RuntimeError, match="changed prediction inputs"):
            bk.evaluate(**args)
    else:
        assert bk.evaluate(**args)[1][0]["predicted_events"] == 222
    assert calls == [initial, 222]
