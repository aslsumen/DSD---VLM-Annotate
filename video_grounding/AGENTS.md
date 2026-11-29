# video_grounding/ — zero-shot event-grounding engine

Standalone Python package `video-grounding` (≥3.11, hatchling, `src/` layout, `uv.lock`). **A library + debug/eval CLI; no HTTP service, review UI or dataset building**; in the product it is called by the worker only via `backend/app/adapters/videojev.py` (one job = 1 video × 1 prompt). Requires Linux/WSL2 + NVIDIA CUDA + ffmpeg/ffprobe; not for Windows. Full docs are in `docs/` (`USAGE`, `API`, `CONTRACTS`, `COMPATIBILITY`, `EVALUATION`, `PERFORMANCE`, some with zh-CN).

## Pipeline

```
video + prompts → probe → VideoJev coarse scan (window 30 s / stride 20 s) → candidate fusion → VideoJev refinement (Stage B/C)
              → [Gemini verification, optional] → events.json + clip export
```
- The same flow applies to all video types; no per-domain branching.
- Gemini verification (`verifier.py`, Decision 1) is on in `default.yaml`/`rtx3070.yaml` but **forced off by the product adapter**: on the driving set it dropped 9/34 true positives (on the cooking set it kept almost all and cut false positives sharply); in the product a human reviewer replaces it, and footage does not leave the machine.
- A failed window is never treated as "no event"; it becomes a coverage gap and sets `scan_complete=false`.

## Key files (`src/video_grounding/`)

| File | Role |
|---|---|
| `models.py` | All shared data contracts; time = "global seconds" (source-stream PTS − video-stream start_time, 0.0 = first frame) |
| `scheduler.py` | `run_scan` / `resume` / `export`, SQLite is the single source of truth, crash-recoverable; `progress` callback |
| `persistence.py` | SQLite job store (`job.sqlite`) |
| `sampler.py` / `refinement.py` / `fusion.py` | Window planning / refinement and boundary-expansion span planning / probabilistic fusion + hysteresis + completeness hints (pure numpy, deterministic) |
| `adapters/base.py` | Backend protocol + GPU-free synthetic (tests) and replay (re-run fusion) backends |
| `adapters/videojev.py` | VideoJev-4B backend (torch/transformers lazy-loaded); reduces frame count after OOM |
| `feature_cache.py` | On-disk visual-feature cache (key = clip content + sampling params, **independent of the prompt**), global LRU (`feature_cache.max_gb`, default 50); product directory `data/storage/engine/features/video-<id>/`, deleted along with the video |
| `verifier.py` | Gemini verification (`GEMINI_API_KEY` from the environment or `.env`, never written to disk) |
| `cutter.py` / `probe.py` | ffmpeg re-encoding clip cutter (mind the container start_time offset) / ffprobe |
| `evaluation.py` / `cli.py` | Evaluation against GT or review results / CLI: `probe | scan | resume | export | eval` |
| `configs/` | `default.yaml` (24GB+ reference GPU), `rtx3070.yaml` (8GB, CPU offload, correctness validation only), `replay.yaml`; the model is pinned to a specific revision of `ZhuYuhan/VideoJev-4B` |
| `scripts/` | Evaluation: `heldout_bench.py` (YouCook2 + ROAD, 5–30 min, **the main KPI source**), `composite_bench.py` (concatenated set), `charades_sta.py` (VideoJev's training domain, reference only), `smoke_demo.py`/`inspect_model.py` (GPU box) |
| `benchmarks/` | Clip-selection lists and `results/2026-11-22/` |
| `tests/` | 48 cases (verified via `--collect-only`), using the synthetic/replay backends + mock Gemini, no GPU needed |

## Commands (under `video_grounding/`; source `README.md`, `docs/USAGE.md`)

```bash
uv sync --group dev && uv run pytest                          # unit tests
uv pip install -p .venv/bin/python -e '.[videojev,gemini]'    # real inference deps (install torch/flash-attn first per docs/COMPATIBILITY.md)
.venv/bin/video-grounding scan --video V --prompt 'P' --config configs/local.yaml --out runs/demo
.venv/bin/video-grounding resume --job runs/demo                # resume (--job is the job directory); use a new directory for a new task
```
The CLI entry is the console script `video-grounding` (`python -m video_grounding.cli` prints nothing).

## Conventions and pitfalls

- Passing unit tests does **not** mean a real GPU / real Gemini works; for real-world validity see the integration checks in `docs/USAGE.md` and `docs/PERFORMANCE.md`.
- Evaluation is based on held-out long videos (ROAD driving + YouCook2 cooking); Charades-STA is the training domain, so do not use it to prove generalization.
- `docs/CONTRACTS.md` is the authority for time semantics, fusion and module signatures; changing fields in `models.py` requires updating it and `docs/API.md`.
- The cache key does not include the prompt, so the same video with a different prompt can hit; changing the model/revision/sampling params invalidates it; the first search only writes, never reads. Deleting the cache directory is always safe (only costs speed).
- `run_scan`'s job directory must be separate for every new task; `resume` checks the source-video fingerprint, model revision and config hash, and raises `ResumeMismatch` on a mismatch (the adapter wipes the directory and starts over).
- Model loading takes tens of seconds: in the product the backend caches it in-process (`keep_loaded=True`), while the CLI reloads every time.
- Progress callback: `scheduler._report` is monotonic and never goes backwards (`_Job.last_progress`); phase weights `_phase_ends` (verification off: scan 0–0.45, refine 0.45–1.0; verification on: 0.4 / 0.85, the remainder for verification), the refinement segment is split evenly across queries, and each Stage-C round only covers the remaining half — the weights come from measured timings and **affect only the progress bar, not the results**.
