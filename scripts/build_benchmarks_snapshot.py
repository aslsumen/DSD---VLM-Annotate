"""Build the committed, PII/path-free Admin Benchmarks snapshot from real evidence.

Run from the repo root:
    .venv/Scripts/python.exe scripts/build_benchmarks_snapshot.py

The snapshot is what `GET /api/v1/admin/benchmarks` serves on a fresh clone. It reads
only ignored Session-2 evidence under `eval_results/` (never required at runtime) and
writes `docs/benchmarks/latest_benchmarks_summary.json` (<50 KB, no personal paths,
no secrets, no dataset binaries, no reviewer identities).
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "benchmarks" / "latest_benchmarks_summary.json"

LABELS = {
    "demo_videojev_raw_baseline": ("demo_short", 40.0, "VideoJev-4B", "baseline", "raw", "real GPU (WSL)"),
    "demo_videojev_raw_improved": ("demo_short", 40.0, "VideoJev-4B", "improved", "raw", "real GPU (WSL)"),
    "demo_videojev_refined_improved": ("demo_short", 40.0, "VideoJev-4B", "improved", "refined", "real GPU (WSL)"),
    "demo_gemini_raw": ("demo_short", 40.0, "Gemini 3.5-flash-lite", "n/a (label only)", "raw", "live API"),
    "demo_gemini_refined": ("demo_short", 40.0, "Gemini 3.5-flash-lite", "n/a (label only)", "refined", "live API"),
    "cooking_clip_videojev_raw_improved": ("cooking clip (7D4uMKxLDT0 62-82 s)", 20.0, "VideoJev-4B", "improved", "raw", "real GPU (WSL)"),
    "cooking_clip_videojev_raw_baseline": ("cooking clip (7D4uMKxLDT0 62-82 s)", 20.0, "VideoJev-4B", "baseline", "raw", "real GPU (WSL)"),
    "cooking_clip_gemini_raw": ("cooking clip (7D4uMKxLDT0 62-82 s)", 20.0, "Gemini 3.5-flash-lite", "n/a (label only)", "raw", "live API"),
    "cooking_clip_gemini_refined": ("cooking clip (7D4uMKxLDT0 62-82 s)", 20.0, "Gemini 3.5-flash-lite", "n/a (label only)", "refined", "live API"),
    "driving_clip_videojev_raw_improved": ("driving clip (2014-06-25-16-45-34 65-95 s)", 30.0, "VideoJev-4B", "improved", "raw", "real GPU (WSL)"),
    "driving_clip_videojev_raw_baseline": ("driving clip (2014-06-25-16-45-34 65-95 s)", 30.0, "VideoJev-4B", "baseline", "raw", "real GPU (WSL)"),
    "driving_clip_gemini_raw": ("driving clip (2014-06-25-16-45-34 65-95 s)", 30.0, "Gemini 3.5-flash-lite", "n/a (label only)", "raw", "live API"),
    "driving_clip_gemini_refined": ("driving clip (2014-06-25-16-45-34 65-95 s)", 30.0, "Gemini 3.5-flash-lite", "n/a (label only)", "refined", "live API"),
}


def _load(rel: str):
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def main() -> None:
    index = _load("eval_results/demo_bundle/precomputed_real_results/kpi/kpi_index.json")
    audit = _load("eval_results/gemini_model_audit.json")
    examples = _load("eval_results/demo_bundle/precomputed_real_results/raw_vs_refined_examples.json")
    long = _load("eval_results/demo_bundle/precomputed_real_results/long_10min_stress.json")

    runs = []
    for key, item in index.items():
        video, duration, model, algorithm, prompt_mode, scope = LABELS[key]
        runs.append({
            "id": key, "video": video, "duration_seconds": duration,
            "model": model, "algorithm_mode": algorithm, "prompt_mode": prompt_mode, "evidence_scope": scope,
            "metrics": {
                "event_recall_iou03": item.get("event_recall_iou03"),
                "event_recall_iou05": item.get("event_recall_iou05"),
                "event_recall_overlap0": item.get("event_recall_overlap0"),
                "coverage": item.get("coverage"),
                "temporal_miou": item.get("temporal_miou"),
                "complete_clip_rate": item.get("complete_clip_rate"),
                "complete_clip_rate_strict": item.get("complete_clip_rate_strict"),
                "false_positives_iou03": item.get("false_positives_iou03"),
                "precision_at_iou03": item.get("precision_at_iou03"),
                "candidate_seconds": item.get("candidate_seconds"),
                "review_load": item.get("review_load"),
                "candidate_minutes_per_video_hour": item.get("candidate_minutes_per_video_hour"),
            },
            "runtime": {
                "cold_load_seconds": item.get("cold_load_seconds"),
                "time_to_first_clip_seconds": item.get("time_to_first_clip_seconds"),
                "total_processing_seconds": item.get("total_processing_seconds"),
                "real_time_factor": item.get("real_time_factor"),
                "peak_vram_mb": item.get("peak_vram_mb"),
                "oom_downgrades": item.get("oom_downgrades"),
                "failed_window_attempts": item.get("failed_window_attempts"),
                "permanent_failed_windows": item.get("permanent_failed_windows"),
                "errors": item.get("errors") or [],
            },
        })

    summary = audit["microbenchmark"]["summary"]
    probes = {p["model"]: p for p in audit["callability_probes"]}
    def candidate(model: str, role: str, decision: str, note: str) -> dict:
        s = summary.get(model, {})
        p = probes.get(model, {})
        return {
            "model": model, "role": role, "decision": decision,
            "listed": True, "callable": bool(p.get("callable", False)), "probe": p.get("probe", ""),
            "refine_success": s.get("refine_success"), "refine_attempts": s.get("refine_attempts"),
            "refine_median_latency_s": s.get("refine_median_latency_s"),
            "detect_success": s.get("detect_success"), "detect_attempts": s.get("detect_attempts"),
            "detect_median_latency_s": s.get("detect_median_latency_s"),
            "detect_recall_iou03": s.get("detect_recall_iou03"),
            "detect_recall_iou05": s.get("detect_recall_iou05"),
            "detect_mean_temporal_iou": s.get("detect_mean_temporal_iou"),
            "detect_false_positives": s.get("detect_false_positives"),
            "detect_precision": s.get("detect_precision"),
            "note": note,
        }
    selection = {
        "audited_at": audit.get("date"),
        "listed_model_count": audit.get("listed_model_count"),
        "primary": audit["decision"]["primary"],
        "fallback": audit["decision"]["fallback"],
        "method": audit.get("method"),
        "cost_note": audit["decision"]["cost_note"],
        "candidates": [
            candidate("gemini-3.5-flash-lite", "Primary", "Selected as primary",
                      "Won live detection quality (3/3 clips, R@IoU0.3 1.0, mean IoU 0.671, 0 false positives) and 5/5 refinement success."),
            candidate("gemini-3.1-flash-lite", "Fallback", "Selected as audited fallback",
                      "Faster (median refine 0.94 s vs 5.29 s) and reliable 3/3; lower mean IoU 0.515 and one false positive. Used automatically on transient primary errors."),
            candidate("gemini-helium", "Experimental", "Rejected: slow/flaky",
                      "Text probe OK, but 1/3 detection (demo 123.4 s; cooking connection reset; driving DNS error)."),
            candidate("gemini-4-hydrogen", "Experimental", "Rejected: slow/unreliable",
                      "0/5 refinements completed and 2/3 detection attempts completed; demo timeout 198.7 s."),
        ],
        "eliminated": [
            {"model": "gemini-2.5-flash-lite", "reason": "404: no longer available to new users"},
            {"model": "gemini-2.5-flash", "reason": "404: no longer available to new users"},
            {"model": "gemini-3.6-flash", "reason": "504 deadline exceeded during audit window"},
            {"model": "gemini-3.7-flash", "reason": "503 high demand / 504 deadline exceeded during audit window"},
            {"model": "gemini-3.8-flash", "reason": "504 deadline exceeded during audit window"},
            {"model": "gemini-4-argon", "reason": "404 no longer available"},
            {"model": "gemini-4-neon", "reason": "429 quota exceeded"},
        ],
    }

    adapter_contract = {
        "adapter_protocol": {
            "module": "backend/app/adapters/__init__.py (VLMAdapter protocol)",
            "members": [
                {"name": "name", "type": "str", "description": "Stable adapter id used by SearchCreate.adapter_name."},
                {"name": "version", "type": "str", "description": "Model/runtime version recorded on jobs and exports."},
                {"name": "requires_gpu", "type": "bool", "description": "Whether the backend needs a local GPU worker."},
                {"name": "is_available()", "type": "bool", "description": "Checks credentials/engine installation; the API still queues jobs when unavailable and the worker fails them explicitly."},
                {"name": "propose(request)", "type": "list[ProposedInterval]", "description": "Runs detection for one video and one prompt; worker adds ranking/fusion only where the adapter contract requires it."},
            ],
            "request_fields": ["video_path", "duration_seconds", "action_text", "max_candidates", "min_duration_seconds", "max_duration_seconds", "params", "work_dir", "progress", "on_stage", "feature_cache_dir"],
            "proposal_fields": ["start_seconds", "end_seconds", "score", "notes"],
            "current_adapters": ["mock (explicit synthetic placeholder; never real detection)", "gemini (cloud API, downscaled JPEG frame batches)", "videojev (local VideoJev-4B GPU probability curves)"],
            "register_in": "backend/app/adapters/registry.py and list it from GET /api/v1/adapters",
        },
        "benchmark_entry_point": {
            "script": "scripts/benchmark_kpis.py",
            "description": "Command-line benchmark harness and deterministic, model-free KPI scorer; writes JSON + CSV instead of manual spreadsheets.",
            "commands": [
                "python scripts/benchmark_kpis.py --model videojev --dataset cooking --prompt-mode raw --algorithm-mode improved --run",
                "python scripts/benchmark_kpis.py --model gemini --dataset demo --prompt-mode refined --refined-prompts eval_results/raw_to_refined.json --run",
                "python scripts/build_benchmarks_snapshot.py   # refresh docs/benchmarks/latest_benchmarks_summary.json after new runs",
            ],
            "flags": ["--model", "--dataset", "--prompt-mode raw|refined", "--algorithm-mode baseline|improved", "--max-videos", "--run", "--force", "--refined-prompts", "--predictions-root", "--out-dir", "--data-dir", "--gt-dir", "--tag"],
            "outputs": ["kpi_<model>_<dataset>_<prompt_mode>_<algorithm_mode>.json", "kpi_...csv", "kpi_..._per_video.csv", "per-unit events.json + manifest.json + metrics.json under the predictions root"],
            "extension_steps": [
                "1. Implement the adapter protocol for the new model under backend/app/adapters/ and register it.",
                "2. Add a runner branch in scripts/benchmark_kpis.py (or point --engine-bin at a CLI that emits the same events.json contract) and allow its --model id.",
                "3. Run the command with --dataset cooking|driving|long|demo and --run; the existing scorer emits the KPI JSON/CSV automatically.",
                "4. Rebuild the committed snapshot with scripts/build_benchmarks_snapshot.py; the Admin Benchmarks tab serves it on every fresh clone.",
            ],
        },
        "kpi_json_schema": {
            "version": "kpi_benchmark_v1",
            "required_sections": ["config", "aggregate", "units", "runtime", "metric_definitions", "errors"],
            "config_fields": ["model", "dataset", "prompt_mode", "algorithm_mode", "max_videos", "refined_prompts_map", "tag"],
            "aggregate_metrics": ["n_units", "video_seconds", "prompts_evaluated", "gt_events", "predicted_events", "event_recall_iou03", "event_recall_iou05", "event_recall_overlap0", "coverage", "temporal_miou", "complete_clip_rate", "complete_clip_rate_strict", "false_positives_iou03", "precision_at_iou03", "candidate_seconds", "review_load", "candidate_minutes_per_video_hour", "permanent_failed_windows", "failed_window_attempts"],
            "runtime_fields": ["cold_load_seconds", "time_to_first_clip_seconds", "total_processing_seconds", "video_seconds", "speed_ratio", "real_time_factor", "peak_vram_mb", "oom_downgrades", "failed_window_attempts", "permanent_failed_windows", "errors"],
            "unit_fields": ["unit_id", "video_id", "duration_seconds", "prompt_count", "gt_events", "predicted_events", "event_recall_iou03", "temporal_miou", "complete_clip_rate", "false_positives_iou03"],
            "scoring": "Deterministic model-free scorer; KPI semantics and formulas are repeated in the kpi JSON metric_definitions and video_grounding/docs/EVALUATION.md.",
        },
        "historical_boundary": "The contract exposes the harness and adapter interface; adding a future model still requires its adapter implementation plus credentials/weights. Current --model choices are videojev and gemini; the two-step extension path is in extension_steps.",
    }

    long_summary = {
        "dataset": "long_10min", "video_seconds": 600.0, "prompt": "mix egg whites and olive oil together",
        "gt_interval_s": [65.0, 80.0], "final_status": long.get("final", {}).get("status"),
        "queue_wait_s": long.get("queue_wait_s"), "job_elapsed_s": long.get("job_elapsed_s"),
        "stages": {k: {"seconds": v.get("seconds"), "processed": v.get("processed"), "total": v.get("total")} for k, v in long.get("stages_summary", {}).items()},
        "engine": {"window_counts": long.get("window_counts"), "inference_ms_total": long.get("engine_metrics", {}).get("inference_ms_total"), "peak_vram_mb": long.get("peak_vram_mb"), "oom_downgrades": long.get("oom_downgrades"), "failed_attempts": long.get("failed_window_attempts"), "permanent_failed_windows": long.get("permanent_failed_windows")},
        "candidates": long.get("candidate_eval_summary"),
        "cooperative_cancel_restart": {
            "search": "cooking clip 20 s", "cancel_http": 200, "after_cancel": {"status": "failed", "canceled_videos": 1, "error_message": "Job canceled"},
            "retry_http": 202, "retry_status": "done", "retry_elapsed_s": 10.8,
        },
        "limitations": "20-minute and 30-minute long runs were not executed. Progressive candidates for a single long job appear at completion; multi-video progressive review is verified in the Reviewer/QA path.",
    }

    doc = {
        "schema": "vlm-admin-benchmarks-v1",
        "generated_at": "2026-12-18T19:05:00Z",
        "title": "Verified model benchmarks and plug-and-play evaluation contract",
        "scope": "Session-2 real evidence on a matched sample of demo_short (40 s), a real 20 s cooking clip and a real 30 s driving clip, plus a real 10-minute API/worker stress run. The full 53-video held-out GPU rerun was not repeated; its 2026-12-04 result is retained as a clearly labelled historical reference.",
        "environment": {
            "gpu": "NVIDIA GeForce RTX 4060 Laptop GPU, 8,188 MiB",
            "engine_runtime": "WSL2 Ubuntu; Python 3.12.3; torch 2.8.0+cu128",
            "app_and_scoring": "Windows root .venv, Python 3.14.4, no torch; live Gemini via google-genai",
            "model": "VideoJev-4B (local weights, 8.4 GB, not committed); Gemini models via API key (never committed)",
            "cold_load_note": "First real GPU process: 249.99 s model load (cold OS page cache); subsequent processes 135.4-234.0 s (warm page cache). Warm/cold are not like-for-like.",
        },
        "kpi_runs": runs,
        "model_selection": selection,
        "tuning_note": {
            "status": "open for review",
            "summary": "On the three real Session-2 clips, VideoJev baseline matched or beat improved on every quality metric: demo mIoU 0.857 vs 0.838 (strict CCR 1 vs 0); cooking mIoU 0.833 + R@IoU0.5 1.0 + CCR 1.0 vs 0.433 / 0 / 0; driving identical [0,30] and mIoU 0.492 in both. No OOM, 0 failed windows. The prior Phase-5A Charades-STA paired ablations favour improved for recall on larger query sets (59.8% -> 67.2%; 822-query threshold rerun 69.0% -> 77.1%). Default was not flipped from three clips; confirm with a full-video benchmark.",
        },
        "raw_vs_refined_examples": [
            {
                "video_id": e["video_id"], "model": e["model"], "gt_interval_s": e["gt_interval_s"],
                "raw_prompt": e["raw_prompt"], "refined_prompt": e["refined_prompt"],
                "raw_prediction_s": e["raw_prediction_s"], "raw_iou": e["raw_iou"],
                "raw_recall_iou03": e["raw_recall_iou03"], "raw_recall_iou05": e["raw_recall_iou05"],
                "refined_prediction_s": e["refined_prediction_s"], "refined_iou": e["refined_iou"],
                "refined_recall_iou03": e["refined_recall_iou03"], "refined_recall_iou05": e["refined_recall_iou05"],
                "iou_delta": e["iou_delta"], "note": e.get("note", ""),
            }
            for e in examples
        ],
        "long_video_stress": long_summary,
        "historical_reference": {
            "label": "HISTORICAL REFERENCE ONLY — 2026-12-04 full 53-video held-out run; NOT regenerated in Session 2/3",
            "videos": 53,
            "cooking": {"videos": 33, "coverage": 0.903, "ci_low": 0.858, "chance": 0.208, "review_load": 0.21, "iou_recall_03": 0.863, "ccr": 0.79},
            "driving": {"videos": 20, "coverage": 0.895, "ci_low": 0.858, "chance": 0.673, "review_load": 0.591, "iou_recall_03": 0.475, "ccr": 0.87},
            "caveat": "Kept as prior held-out context; not comparable to the traceable real matched sample above. Driving coverage meets the 0.85 target on the number but is weak over chance.",
        },
        "adapter_contract": adapter_contract,
        "verifier_architecture": {
            "status": "deferred_to_future_work",
            "mvp_consolidation": "Each reviewer's verdict is stored independently per (candidate_id, reviewer_user_id). MVP export consolidates one decision per candidate by latest reviewed_at, tie-broken by highest annotation id; annotation_count and reviewer identities are handled per the PII contract.",
            "extension_hook": "backend/app/services/pipeline.py export consolidation step and backend/app/services/review.py latest_annotations_by_candidate; a future verifier adjudication strategy plugs in there and can add an adjudicated decision without changing storage.",
        },
        "evidence_notes": [
            "All numbers are from real GPU or live Gemini calls; mock output is never used in this snapshot.",
            "Provider billing is not exposed; token counts are the cost proxy. Gemini has no local VRAM or cold-load readout.",
            "Fresh-clone portability: this committed snapshot is served by the Admin Benchmarks API; local benchmark_kpis files may overlay extra runs without changing the committed evidence.",
        ],
    }
    OUT.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size} bytes, {len(runs)} real runs)")


if __name__ == "__main__":
    main()
