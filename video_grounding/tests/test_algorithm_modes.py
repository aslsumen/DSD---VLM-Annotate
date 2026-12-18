"""Evidence-backed algorithm presets and runtime instrumentation (no GPU)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import make_info, make_settings
from video_grounding.adapters.base import SyntheticBackend
from video_grounding.models import Query
from video_grounding.scheduler import run_scan
from video_grounding.settings import (
    ALGORITHM_PRESETS,
    apply_algorithm_mode,
    config_hash,
    load_settings,
)


def test_baseline_and_improved_presets_match_the_documented_ablation_triplet():
    base = make_settings()  # fusion.min_event_score=0.0 only for synthetic tests; mode overrides it
    baseline = apply_algorithm_mode(base, "baseline")
    improved = apply_algorithm_mode(base, "improved")
    assert (baseline.coarse.fps, baseline.coarse.max_frames) == (0.5, 16)
    assert (baseline.refine.fps, baseline.refine.max_frames) == (1.0, 32)
    assert baseline.fusion.min_event_score == 0.9
    assert (improved.coarse.fps, improved.coarse.max_frames) == (1.0, 32)
    assert (improved.refine.fps, improved.refine.max_frames) == (2.0, 64)
    assert improved.fusion.min_event_score == 0.5
    # Rejected ablations stay untouched: hysteresis, refine enablement and verify choice
    # are not part of the sampling/retention preset.
    for mode in ("baseline", "improved"):
        out = apply_algorithm_mode(base, mode)
        assert (out.fusion.high, out.fusion.low) == (base.fusion.high, base.fusion.low)
        assert out.refine.enabled == base.refine.enabled
        assert out.verify.enabled == base.verify.enabled
    assert config_hash(baseline) != config_hash(improved)
    assert ALGORITHM_PRESETS["improved"]["fusion"]["min_event_score"] == 0.5
    with pytest.raises(ValueError):
        apply_algorithm_mode(base, "turbo")  # type: ignore[arg-type]


def test_load_settings_applies_only_an_explicit_mode(tmp_path: Path) -> None:
    config = tmp_path / "cfg.yaml"
    config.write_text("fusion: {min_event_score: 0.7}\n", encoding="utf-8")
    plain = load_settings(config)
    assert plain.fusion.min_event_score == 0.7
    assert load_settings(config, algorithm_mode="improved").fusion.min_event_score == 0.5
    assert load_settings(config, algorithm_mode="baseline").fusion.min_event_score == 0.9
    # The repository's own configs already use the improved values.
    repo = Path(__file__).resolve().parents[1] / "configs"
    for name in ("default.yaml", "rtx3070.yaml"):
        loaded = load_settings(repo / name, algorithm_mode="improved")
        assert (loaded.coarse.fps, loaded.coarse.max_frames) == (1.0, 32)
        assert (loaded.refine.fps, loaded.refine.max_frames) == (2.0, 64)
        assert loaded.fusion.min_event_score == 0.5


def test_scan_records_load_and_total_runtime_timings(tmp_path: Path) -> None:
    settings = make_settings()  # verify off, synthetic backend, no clip cutting
    doc = run_scan(
        "v.mp4",
        [Query("q", "x")],
        settings,
        tmp_path / "run",
        video_info=make_info(120.0),
        backend=SyntheticBackend({"q": [(20, 26), (80, 88)]}),
    )
    assert doc["scan_complete"] is True
    manifest = json.loads((tmp_path / "run" / "manifest.json").read_text())
    timings = manifest["timings"]
    assert {"model_load_s", "scan_s", "refine_s", "export_s", "total_s"} <= set(timings)
    assert all(timings[k] >= 0.0 for k in ("model_load_s", "scan_s", "refine_s", "export_s", "total_s"))
    assert timings["total_s"] >= timings["model_load_s"]
