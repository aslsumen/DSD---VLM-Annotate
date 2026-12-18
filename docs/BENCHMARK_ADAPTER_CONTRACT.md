# Plug-and-Play Adapter Evaluation Contract

**Audience:** customer/ML engineers adding a future model; DSD team maintaining benchmarks.  
**Status:** stable MVP contract; current `--model` choices are `videojev` (local GPU) and `gemini` (live API). Adding a new model is an integration task (adapter + runner branch), never a spreadsheet exercise.

## 1. Adapter interface

Defined in `backend/app/adapters/__init__.py` (`VLMAdapter` protocol) and registered in `backend/app/adapters/registry.py` so `GET /api/v1/adapters` lists it for the UI and worker.

| Member | Type | Contract |
|---|---|---|
| `name` | `str` | Stable adapter id recorded on searches/jobs/exports (e.g. `videojev`, `gemini`, `mock`). |
| `version` | `str` | Adapter/model version string recorded in job metadata and export manifests. |
| `requires_gpu` | `bool` | True when the backend needs a local GPU worker; listed by `/api/v1/adapters`. |
| `is_available()` | `bool` | Reports whether credentials/engine are configured. A false value does not crash the API; queued work fails with an explicit adapter error. `mock` is never reported as real detection. |
| `propose(request)` | `list[ProposedInterval]` | Given one video + one action prompt, returns candidate intervals `[start_seconds, end_seconds)`, `score`, optional `notes`. |

**Request fields** (`ProposalRequest`): `video_path`, `duration_seconds`, `action_text`, `max_candidates`, `min_duration_seconds`, `max_duration_seconds`, `params`, `work_dir`, `progress`, `on_stage`, `feature_cache_dir`.

**Proposal fields** (`ProposedInterval`): `start_seconds`, `end_seconds`, `score`, `notes`.

Existing adapters:
- **`mock`** — deterministic synthetic placeholder for UI/workflow tests only; every export labels its items explicitly as mock/random, never as a real detection.
- **`videojev`** — local VideoJev-4B on WSL2 GPU; coarse/refine sampling, edge-weighted fusion, hysteresis, frame-accurate bounds; no video leaves the machine.
- **`gemini`** — live Gemini API with downscaled JPEG frame batches, JSON parsing and explicit error surfacing.

## 2. CLI entry point: `scripts/benchmark_kpis.py`

The harness runs an adapter over a dataset split, scores predictions deterministically without a model and writes JSON + CSV:

```bash
# Local GPU VideoJev run over the cooking split
python scripts/benchmark_kpis.py --model videojev --dataset cooking --prompt-mode raw --algorithm-mode improved --run

# Live Gemini run over the demo clip with cached auto-refined prompts
python scripts/benchmark_kpis.py --model gemini --dataset demo --prompt-mode refined \
  --refined-prompts eval_results/raw_to_refined.json --run

# Refresh the committed Admin Benchmarks snapshot after new verified runs
python scripts/build_benchmarks_snapshot.py
```

Key flags: `--model`, `--dataset` (`cooking|driving|long|demo`), `--prompt-mode raw|refined`, `--algorithm-mode baseline|improved`, `--max-videos`, `--run`, `--force`, `--refined-prompts`, `--predictions-root`, `--out-dir`, `--data-dir`, `--gt-dir`, `--tag`.

Outputs under the predictions root and output directory:
`kpi_<model>_<dataset>_<prompt_mode>_<algorithm_mode>.json`, matching `.csv`, `..._per_video.csv`, plus per-unit `events.json`, `manifest.json`, `metrics.json`.

### Adding a new model

1. Implement the adapter protocol under `backend/app/adapters/` and register it in `registry.py` (or provide a CLI emitting the same `events.json` contract).
2. Add its runner branch in `scripts/benchmark_kpis.py` and allow its `--model` id; preserve real-vs-mock labelling.
3. Run the CLI with `--dataset` / `--prompt-mode` / `--algorithm-mode`; the existing deterministic scorer emits KPI JSON/CSV automatically.
4. Run `scripts/build_benchmarks_snapshot.py` (or update the snapshot input) so the Admin **Benchmarks** tab shows the run on every fresh clone; local `eval_results/benchmark_kpis/` also appears as a separate allow-listed overlay.

This boundary is honest: the contract and harness are ready, but a new model still needs its adapter implementation and credentials/weights. No arbitrary model is auto-integrated.

## 3. KPI JSON schema (`kpi_benchmark_v1`)

Required sections: `config`, `aggregate`, `units`, `runtime`, `metric_definitions`, `errors`.

- **config:** `model`, `dataset`, `prompt_mode`, `algorithm_mode`, `max_videos`, `refined_prompts_map`, `tag`.
- **aggregate:** `n_units`, `video_seconds`, `prompts_evaluated`, `gt_events`, `predicted_events`, `event_recall_iou03`, `event_recall_iou05`, `event_recall_overlap0`, `coverage`, `temporal_miou`, `complete_clip_rate`, `complete_clip_rate_strict`, `false_positives_iou03`, `precision_at_iou03`, `candidate_seconds`, `review_load`, `candidate_minutes_per_video_hour`, `permanent_failed_windows`, `failed_window_attempts`.
- **runtime:** `cold_load_seconds`, `time_to_first_clip_seconds`, `total_processing_seconds`, `video_seconds`, `speed_ratio`, `real_time_factor`, `peak_vram_mb`, `oom_downgrades`, `failed_window_attempts`, `permanent_failed_windows`, `errors`.
- **units:** `unit_id`, `video_id`, `duration_seconds`, `prompt_count`, `gt_events`, `predicted_events`, `event_recall_iou03`, `temporal_miou`, `complete_clip_rate`, `false_positives_iou03`.

Scoring is deterministic and model-free; KPI definitions are repeated in each JSON's `metric_definitions` and in `video_grounding/docs/EVALUATION.md`.

## 4. Storage and privacy rules for benchmark outputs

- `eval_results/` is gitignored and must never contain credentials, reviewer PII or committed dataset media.
- KPI JSON/CSV written by the harness are raw local evidence; the committed Admin snapshot (`docs/benchmarks/latest_benchmarks_summary.json`) is a sanitised, **<50 KB** summary with no personal paths, keys or reviewer identities.
- The Admin endpoint (`GET /api/v1/admin/benchmarks`, Administrator only) reads the committed snapshot and may overlay allow-listed local `eval_results/benchmark_kpis/kpi_*.json` rows in a separately labelled read-only list. A fresh clone with no `eval_results/` serves the snapshot identically.
- Historical full-set figures must remain clearly labelled with their date and "not regenerated"; real-measured and mock outputs are never mixed.


Reference: [Acceptance Test Plan](ACCEPTANCE_TEST_PLAN_2026-12.md).


Reference: [Final MVP Scope and Future Work](FINAL_MVP_SCOPE_AND_FUTURE_WORK.md).


Reference: [Benchmark Adapter Evaluation Contract](BENCHMARK_ADAPTER_CONTRACT.md).
