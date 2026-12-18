"""Typed settings. One YAML file -> Settings; config_hash(settings) pins a job's configuration."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


AlgorithmMode = Literal["baseline", "improved"]

# Evidence-backed presets from docs/EVALUATION.md §3.1 (Charades-STA paired ablations,
# 56 videos / 174 queries and 300 videos / 822 queries):
#   * dense sampling + lower retention threshold improved recall from 59.8% to 67.2%
#     (zero-candidate queries 21.3% -> 10.9%), at the cost of complete-clip rate
#     84.6% -> 76.9% and +44% coarse+refine compute; adopted as the recall-first
#     trade-off.
#   * min_event_score 0.9 -> 0.5 improved recall 69.0% -> 77.1% and zero-candidate
#     queries 12.3% -> 1.1% on a full 822-query rerun.
# The baseline preset restores the pre-ablation sampling/threshold triplet.
# Rejected ablations are deliberately not enabled: 4 fps refine, single-threshold
# fusion, peak-relative trimming, and destructive Gemini post-verification.
ALGORITHM_PRESETS: dict[str, dict[str, dict[str, float | int]]] = {
    "baseline": {
        "coarse": {"fps": 0.5, "max_frames": 16},
        "refine": {"fps": 1.0, "max_frames": 32},
        "fusion": {"min_event_score": 0.9},
    },
    "improved": {
        "coarse": {"fps": 1.0, "max_frames": 32},
        "refine": {"fps": 2.0, "max_frames": 64},
        "fusion": {"min_event_score": 0.5},
    },
}


def apply_algorithm_mode(settings: "Settings", mode: AlgorithmMode) -> "Settings":
    """Return a copy with the documented baseline/improved sampling and score preset."""
    if mode not in ALGORITHM_PRESETS:
        raise ValueError(f"unknown algorithm mode {mode!r}; expected one of {sorted(ALGORITHM_PRESETS)}")
    preset = ALGORITHM_PRESETS[mode]
    out = settings.model_copy(deep=True)
    out.coarse = out.coarse.model_copy(update=preset["coarse"])
    out.refine = out.refine.model_copy(update=preset["refine"])
    out.fusion = out.fusion.model_copy(update=preset["fusion"])
    return out


class Runtime(_Section):
    profile: Literal["dev_low_vram", "reference_gpu", "replay"] = "reference_gpu"
    backend: Literal["videojev", "replay", "synthetic"] = "videojev"
    device_map: str | dict = "auto"
    max_memory: dict[int | str, str] | None = None
    attn_implementation: str = "flash_attention_2"
    replay_path: str | None = None


class ModelCfg(_Section):
    id: str = "ZhuYuhan/VideoJev-4B"
    revision: str = "b614f1a6248ba1f169cd3bec9e4392758b566e5d"
    local_path: str | None = None


class Coarse(_Section):
    window_seconds: float = 30
    stride_seconds: float = 20
    fps: float = 1.0
    max_frames: int = 32
    grounding_threshold: float = 0.25
    context_tokens: int = 8192
    min_candidate_seconds: float = 0.5


class Refine(_Section):
    enabled: bool = True
    fps: float = 2.0
    max_frames: int = 64
    window_seconds: float = 30
    expand_min_seconds: float = 5
    max_span_seconds: float = 180


class Verify(_Section):
    """Stage V: Gemini confirms each event clip after refine. Needs GEMINI_API_KEY (see verifier.py)."""
    enabled: bool = False
    model: str = "gemini-decision-1"
    fps: float = 2.0
    max_height: int = 480


class Fusion(_Section):
    grid_seconds: float = 0.5
    smooth_cells: int = 3
    high: float = 0.25
    low: float = 0.15
    edge_weight_floor: float = 0.05
    sparse_spacing_sec: float = 1.5  # VideoJev: 1 score per frame pair → 1 s cells @2 FPS (refine), 2 s @1 FPS (coarse)
    # drop events whose raw_score_max is lower (before refine and export); chosen on Charades-STA with VideoJev-4B
    # (docs/EVALUATION.md Charades sweep); provisional: Charades may be in-domain for VideoJev (unverified), so
    # re-check on the held-out composites (scripts/composite_bench.py), and again when the model or sampling changes
    min_event_score: float = 0.5


class Export(_Section):
    cut_clips: bool = True
    pre_roll: float = 0.5
    post_roll: float = 0.5
    crf: int = 20
    preset: str = "fast"


class Retry(_Section):
    max_attempts: int = 3
    oom_ladder: list[int] = [48, 32, 24, 16, 12, 8, 4]


class FeatureCacheCfg(_Section):
    dir: str | None = "~/.cache/video_grounding/features"  # None disables the cache
    max_gb: float = 50.0


class Settings(_Section):
    runtime: Runtime = Runtime()
    model: ModelCfg = ModelCfg()
    coarse: Coarse = Coarse()
    refine: Refine = Refine()
    verify: Verify = Verify()
    fusion: Fusion = Fusion()
    export: Export = Export()
    retry: Retry = Retry()
    feature_cache: FeatureCacheCfg = FeatureCacheCfg()


def load_settings(
    path: str | Path, *, algorithm_mode: AlgorithmMode | None = None
) -> Settings:
    loaded = Settings.model_validate(yaml.safe_load(Path(path).read_text()) or {})
    return apply_algorithm_mode(loaded, algorithm_mode) if algorithm_mode else loaded


def dump_settings(s: Settings) -> str:
    return yaml.safe_dump(s.model_dump(), sort_keys=False)


def config_hash(s: Settings) -> str:
    # mode="json" stringifies dict keys, so {0: "6GiB", "cpu": ..} sorts without a TypeError
    # verify only adds verdicts on top of events: changing it must not block resume or change event ids
    # feature_cache never changes results, so it must not block resume or change event ids either
    canon = json.dumps(s.model_dump(mode="json", exclude={"verify", "feature_cache"}), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()
