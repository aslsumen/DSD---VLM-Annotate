# KPI and Pipeline - Jan 8 Check-in Slides (ready-to-paste notes)

**Purpose:** speaker notes and paste-ready tables for the three slides requested for the 8 January check-in (Gordan). Every measured number is traced to a JSON/CSV artifact under ignored `eval_results/`; see [ACCEPTANCE_TEST_REPORT_2026-12.md](ACCEPTANCE_TEST_REPORT_2026-12.md) for the full audit and limitations. **Scope warning to say out loud:** the full 53-video GPU rerun was not repeated in Session 2; the real numbers below are `demo_short` (40 s), a real 20 s cooking clip, a real 30 s driving clip, and (if completed) a 10-minute API/worker stress run. They are sample evidence, not a replacement for the 2026-12-04 held-out benchmark.

## Slide 1 - Datasets, matched subset and scope

| Dataset | Videos | Duration | Events / prompts | Provenance / local handling |
|---|---:|---:|---:|---|
| Cooking (YouCook2 held-out) | 33 | 3.65 h (13,151 s) | 300 events / 399 prompts | `heldout_youcook2.json`; downloaded to ignored `eval_datasets/cooking/`; public research licence |
| Driving (ROAD / Oxford RobotCar held-out) | 20 | 2.75 h (9,895 s) | 238 events / 7 global prompts | `heldout_road.json`; ignored `eval_datasets/driving/`; research-use terms |
| Long composites (10 / 20 / 30 min) | 3 | 0.5 / 1 / 1.5 h (total 1 h + 10 min) | 18+33+50 = 101 events; 28/50/67 prompts | Derived from YouCook2 sources with exact offsets/clipped GT; `eval_datasets/long_videos/long_*` |
| `demo_short` | 1 | 40.0 s | 1 event / 1 prompt | Real YouCook2 `4nxbRG6-sfw` 10-50 s; GT [5, 35] s |
| **Session-2 matched sample** | **3 real clips** | **40 + 20 + 30 = 90 s** | **3 events / 3 prompts** | demo_short, cooking clip `7D4uMKxLDT0` 62-82 s (GT [3,18]), driving clip `2014-06-25-16-45-34_stereo_centre_02` 65-95 s (GT [3.67,18.42]); plus 600 s `long_10min` API stress |

**Say:** "The full held-out sets are the evaluation target. Session 2 measured a matched real sample plus the earlier 53-video reference (2026-12-04) remains the large-set number. At 73.8 s for one 15-frame window on the 8 GB laptop, a 325 s 11-prompt video costs hours; the full rerun is scheduled, not silently skipped."

**Selection manifest:** `eval_results/matched_subset/manifest.json` (source order in GT files: cooking `7D4uMKxLDT0`, `4ZbNtfqKkiI`, `0hb6NShH9hY`; driving `2014-06-25-16-45-34_stereo_centre_02`, `2014-06-26-09-53-12_stereo_centre_02`); 3 cooking + 2 driving were selected for the full rerun, while the Session-2 executed sample is the 3 real clips above due GPU time.

## Slide 2 - Metrics, formulas and configuration

| KPI | Formula / definition | Target / role |
|---|---|---|
| Event Recall@IoU0.3 (primary) | One-to-one matched GT events (same query) with temporal IoU >= 0.3 / all GT events | Primary in Phase 5A harness; earlier docs used coverage as recall KPI; report both names explicitly |
| Event Recall@IoU0.5 / overlap>0 | Same at IoU >= 0.5; overlap>0 requires any positive time overlap | Strict boundary diagnostics |
| Coverage | Share of GT events with >=50% of their duration inside one candidate of the same query | Earlier recall KPI; target >=0.85 |
| Temporal mIoU | Mean best one-to-one IoU over GT events (matched mean shown too) | Diagnostic |
| CCR (complete clip rate) | Among IoU>=0.3 matches, share whose candidate covers GT with at most 2 s missing at either end | Target >=0.85 (primary CCR definition) |
| CCR_85pct / CCR_strict | Containment >=85% / exact containment among matches | Diagnostics |
| Precision@IoU0.3 / FP | matches / predicted candidates; false positives = predicted candidates not matched at IoU>=0.3 | Review waste; target TBD |
| Review load | Candidate seconds union / (video seconds x prompts), reported as candidate min per video hour | Target TBD |
| Runtime | Cold load (engine `model_load_s` per CLI process), time-to-first-clip (includes load), total processing (load+scan+refine+verify+export); speed ratio = video sec / total; RTF = 1 / speed ratio | Report both cold and warm separately; do not average multi-prompt totals as per-pair speed |
| VRAM / stability | Peak VRAM from engine metrics; OOM downgrades; failed/permanent windows; errors | Record failures honestly |

**Algorithm presets:** `baseline` = coarse 0.5 fps / 16 frames, refine 1 fps / 32 frames, `min_event_score` 0.9; `improved` = coarse 1 fps / 32, refine 2 fps / 64, `min_event_score` 0.5. Windows 30 s, stride 20 s, 0.5 s fusion grid, 3-cell smoothing, weighted-mean fusion; verify off. **Gemini:** 1 fps downscaled JPEG frames (microbench max side 384 px; benchmark adapter default 512), algorithm_mode is a label only, no VRAM readout; live 3.5-flash-lite (fallback 3.1-flash-lite). **Phase 5A Charades-STA paired ablations:** dense sampling + lower threshold recall 59.8% -> 67.2%, zero-candidate 21.3% -> 10.9%, CCR 84.6% -> 76.9%, +44% compute; threshold alone 69.0% -> 77.1%. Session-2 real clips: baseline matched/beat improved on demo + cooking; do not claim a universal win from the ablation alone.

## Slide 3 - Real results vs targets by dataset/model/prompt (with caveats)

| Run | R@IoU0.3 | R@IoU0.5 | Coverage | mIoU | CCR (2 s) | CCR strict | FP@0.3 / precision | Candidate sec / review load | Load / first clip / total s | peak VRAM / OOM | Errors |
|---|---:|---:|---:|---:|---:|---:|---|---:|---|---|---|
| demo_short 40 s / VideoJev baseline / raw | 1.00 | 1.00 | 1.00 | 0.857 | 1.00 | 1.00 | 0 / 1.00 | 35.0 s / 0.875 | 135.4 / 234.5 / 234.6 | 7557.3 MB / 0 | [] |
| demo_short 40 s / VideoJev improved / raw | 1.00 | 1.00 | 1.00 | 0.838 | 1.00 | 0.00 | 0 / 1.00 | 32.5 s / 0.812 | 250.0 / 385.9 / 386.0 | 7556.8 MB / 0 | [] |
| demo_short 40 s / VideoJev improved / refined | 1.00 | 1.00 | 1.00 | 0.821 | 1.00 | 0.00 | 0 / 1.00 | 31.0 s / 0.775 | 180.4 / 260.7 / 260.8 | 7471.4 MB / 0 | [] |
| demo_short 40 s / Gemini 3.5-lite / raw | 0.00 | 0.00 | 0.00 | 0.121 | - | - | 1 / 0.00 | 7.0 s / 0.175 | 0.0 / - / 16.8 | n/a / 0 | [] |
| demo_short 40 s / Gemini 3.5-lite / refined | 1.00 | 1.00 | 1.00 | 0.811 | 1.00 | 1.00 | 0 / 1.00 | 37.0 s / 0.925 | 0.0 / - / 5.7 | n/a / 0 | [] |
| cooking clip 20 s / VideoJev improved / raw | 1.00 | 0.00 | 0.00 | 0.433 | 0.00 | 0.00 | 0 / 1.00 | 6.5 s / 0.325 | 184.7 / 251.6 / 251.7 | 7471.8 MB / 0 | [] |
| cooking clip 20 s / VideoJev baseline / raw | 1.00 | 1.00 | 1.00 | 0.833 | 1.00 | 0.00 | 0 / 1.00 | 12.5 s / 0.625 | 195.9 / 266.6 / 266.8 | 7067.6 MB / 0 | [] |
| cooking clip 20 s / Gemini 3.5-lite / raw | 0.00 | 0.00 | 0.00 | 0.200 | - | - | 1 / 0.00 | 3.0 s / 0.150 | 0.0 / - / 6.4 | n/a / 0 | [] |
| cooking clip 20 s / Gemini 3.5-lite / refined | 0.00 | 0.00 | 0.00 | 0.267 | - | - | 1 / 0.00 | 4.0 s / 0.200 | 0.0 / - / 7.7 | n/a / 0 | [] |
| driving clip 30 s / VideoJev improved / raw | 1.00 | 0.00 | 1.00 | 0.492 | 1.00 | 1.00 | 0 / 1.00 | 30.0 s / 1.000 | 203.1 / 292.4 / 292.6 | 7556.8 MB / 0 | [] |
| driving clip 30 s / VideoJev baseline / raw | 1.00 | 0.00 | 1.00 | 0.492 | 1.00 | 1.00 | 0 / 1.00 | 30.0 s / 1.000 | 234.0 / 318.6 / 318.7 | 7323.0 MB / 0 | [] |
| driving clip 30 s / Gemini 3.5-lite / raw | 1.00 | 0.00 | 1.00 | 0.492 | 1.00 | 1.00 | 0 / 1.00 | 30.0 s / 1.000 | 0.0 / - / 5.6 | n/a / 0 | [] |
| driving clip 30 s / Gemini 3.5-lite / refined | 1.00 | 1.00 | 1.00 | 0.615 | 0.00 | 0.00 | 1 / 0.50 | 26.0 s / 0.867 | 0.0 / - / 5.0 | n/a / 0 | [] |

**Read-out:**
- VideoJev and live Gemini both completed all three real clips; **Gemini returned in 5.0-16.8 s vs VideoJev 251.7-386.0 s total** (roughly 23-68x wall-clock in these samples) because VideoJev includes a 135-250 s local model load plus GPU scan; this is not a like-for-like compute benchmark, and Gemini has no local VRAM readout and is quota-bound.
- **Raw vs refined:** Gemini improved dramatically on demo (Recall 0.0 -> 1.0, mIoU 0.121 -> 0.811) but not consistently on clips: cooking still missed (mIoU 0.200 -> 0.267, R@0.3 0), driving gained R@0.5 and mIoU 0.492 -> 0.615 at the cost of one extra false candidate and CCR 1.0 -> 0.0. VideoJev demo already hit the event raw; refined slightly lowered mIoU (0.838 -> 0.821).
- **Baseline vs improved VideoJev:** baseline matched or beat improved on **all three** real clips: demo mIoU 0.857 vs 0.838 and strict CCR 1 vs 0; cooking mIoU 0.833 + R@0.5 1.0 + CCR 1.0 vs improved 0.433 / R@0.5 0 / CCR 0; driving identical [0,30] interval and mIoU 0.4917. The real sample does **not** demonstrate improved's recall-first trade-off; baseline is equal/stronger here, while the Phase-5A Charades-STA ablation (822 queries) is the larger prior evidence. Do not flip the default silently from 3 clips; flag the full-video tuning decision for Gordan.
- **Exports:** real app-exported ZIPs from the live detections verified with manifest, labels.csv, openlabel.json and ActivityNet/THUMOS variants; no account PII/emails (generic reviewer note appears in labels.csv/manifest; OpenLABEL JSON excludes it).

## Pipeline walkthrough (technical, for questions)

### 1. Ingest to candidates
1. **Upload/probe:** a dataset owns real MP4 videos; upload probes duration, FPS/frame count and makes a media-ready row. Searches target ready videos in the dataset (optionally explicit `video_ids`), one job per video, one adapter name (mock, gemini or videojev).
2. **Worker and stages:** the native worker claims jobs from SQLite; API and worker are independent processes, so reloads/other HTTP clients cannot kill a running job. Stages recorded for the UI: queued -> preparing -> scanning -> refining -> finalizing -> clips. Cooperative cancel raises `JobInterrupted` through the engine progress callback and the result is discarded; retry re-queues failed/canceled videos and leaves finished videos alone.
3. **Sampling/windows:** `plan_windows(duration, window_seconds=30, stride_seconds=20)` slides 30 s windows every 20 s so the windows overlap and cover `[0, duration]` without gaps. Baseline samples coarse at 0.5 fps (max 16 frames) and refine at 1 fps (max 32); improved samples coarse at 1 fps (max 32) and refine at 2 fps (max 64). Clips are cut from the source around each window; the model reads sampled frames, not the whole video on GPU at once.
4. **Fusion and localisation:** VideoJev returns a probability per sampled time cell. `fusion.fuse` builds a 0.5 s timeline, uses the densest sampling profile available at each cell, weights interior evidence more than window edges (triangular edge weight with floor 0.05) and takes a **weighted mean** across overlapping windows (overlap cannot inflate a score), then smooths with a 3-cell kernel. Hysteresis segmentation uses low/high thresholds; a valley below `low` splits events. `min_event_score` filters weak events (baseline 0.9, improved 0.5). Each event gets review flags (video start/end, near window edge, sparse sampling, coverage gap) and alignment status. There is no destructive Gemini verify stage (verify disabled).
5. **Clips/export:** final bounds are emitted on the fusion grid (0.5 s cells) and clipped to the video duration; preview clips are cut at final bounds with the configured margin (0.5 s) by ffmpeg; clips are stored separately and exported as a ZIP bundle with `manifest.json`, `labels.csv`, `openlabel.json` (OpenLABEL 1.0.0), plus optional `activitynet.json` or `thumos.csv`. Rejected candidates stay in exports labelled `label_polarity: "negative"`; accepted `positive`; unreviewed `unreviewed`; reviewer account identifiers are not copied, while the reviewer's free-text note appears in `labels.csv`/`manifest.json` (our real bundle uses generic non-PII notes; OpenLABEL JSON excludes it).

### 2. Algorithm tuning before/after (Phase 5A ablations on the engine benchmark)

| Change | Before | After | Effect recorded in Phase 5A |
|---|---|---|---|
| Dense sampling + lower threshold preset (`baseline` -> `improved`) | coarse 0.5 fps / 16 frames, refine 1 fps / 32 frames, `min_event_score` 0.9 | coarse 1 fps / 32 frames, refine 2 fps / 64 frames, `min_event_score` 0.5 | Recall 59.8% -> **67.2%**; zero-candidate queries 21.3% -> **10.9%**; CCR 84.6% -> 76.9%; about **+44%** compute |
| Retention threshold alone | 0.9 | 0.5 | Recall 69.0% -> **77.1%** |
| 4 fps refinement | - | 4 fps | No recall gain; rejected |
| Single-threshold segmentation | - | - | Rejected |
| Peak-relative trimming | - | - | Rejected |
| Destructive Gemini verify | - | - | Rejected; verify stays off |

Session-2 real check on `demo_short` did **not** show a recall gain from `improved` (both modes recalled the single event, R@0.3=1.0): baseline mIoU **0.857** vs improved **0.838**, baseline total **234.6 s** vs improved **386.0 s** (note the 250.0 s vs 135.4 s load difference from cold vs warm OS page cache). Baseline/improved clip results are in the table below; report the trade-off honestly instead of claiming a universal win from the ablations.

### 3. Prompt refinement pipeline
- One click (**Improve prompt**) sends the user's raw prompt to Gemini with the built-in strict-fidelity temporal-grounding rewrite instruction; an optional collapsible **Custom rewrite instruction** is sent only when the user fills it and never becomes part of the search prompt. The response is strict JSON (`refined_prompt`, `improvements`, `suggestions`), parsed defensively; the user edits/applies/discards it before running. Provider errors are surfaced with stable codes; no key is echoed.
- Live model audit selected `gemini-3.5-flash-lite` (primary) and `gemini-3.1-flash-lite` (fallback). Real refinement run: 40/40 unique matched-subset prompts, median 3.09 s; 6 ended on the fallback after transient primary trouble; 2 fidelity violations were caught by manual diff and corrected (Section 5 of the acceptance report).
- Refined prompts are cached in `eval_results/raw_to_refined.json`; `scripts/benchmark_kpis.py --prompt-mode refined --refined-prompts ...` uses them and records the map; without the map it explicitly records `local_normalise_fallback`, which was **not** used for any result here.

### 4. Real sample results in one view
- **VideoJev real GPU (RTX 4060 8 GB):** demo improved total 386.04 s incl 249.99 s load, peak 7,556.78 MB, 0 OOM, Recall 1.0, mIoU 0.838, CCR 1.0. Baseline 234.59 s incl 135.43 s warm load, peak 7,557.33 MB, Recall 1.0, mIoU 0.857, CCR 1.0. Cooking 20 s clip: improved mIoU 0.433 (R@0.5 0, CCR 0), baseline mIoU 0.833 (R@0.5 1, CCR 1). Driving clip: see table 5.2.
- **Live Gemini:** demo raw 16.83 s Recall 0.0/mIoU 0.121 -> refined 5.71 s Recall 1.0/mIoU 0.811; cooking raw/refined both R@0.3 0 (IoU 0.200 -> 0.267); driving raw IoU 0.492/R@0.5 0 -> refined IoU 0.615/R@0.5 1 but +1 FP and CCR 0. Gemini is API-only (no VRAM/cold load).
- **Model audit:** 34 listed; 3.5-flash-lite primary (Task B R@0.3 1.000, mean IoU 0.671, FP 0), 3.1-flash-lite fallback (0.667, 0.515, FP 1); older 2.5-lite 404, newer 3.6/3.7/3.8 flash 503/504 in window; helium/hydrogen slow or failed. 40/40 refined prompts generated; 2 hard fidelity additions caught and corrected.

### 5. Long-video API stress
Long 10-minute API+worker stress: search 6 on long_10min (600 s, 1 prompt, warm worker) finished **done** in **334.9 s** job elapsed (56.9 s queue wait); 30 coarse + 7 refine windows, 0 OOM, 0 failed, peak VRAM **7556.76 MB**; 3 candidates returned at completion (best IoU 0.467 vs GT [65,80], R@IoU0.3 1/1, plus 2 false positives). Cooperative Cancel+Restart on a real cooking-clip job: cancel HTTP 200 -> failed/canceled 1 -> retry 202 -> done in 10.8 s with candidate [10,16.5] s. 20/30-minute runs were not executed.

## Paste-ready talking points (short)

- **Built and audited on `feat/post-beta-rc1`** (base main `4d5f62c`, not pushed/merged): all fast gates pass - backend 501 passed / 9 skipped, frontend 323 tests + build, engine 97 passed, smoke_e2e 26/26, desktop+mobile Playwright suites including 15/15 Session-2 audit.
- **Zero open critical defects:** fixed canceled searches mislabelled as failed history, live model retirement (2.5-lite 404), strict-fidelity prompt drift (2 cases), stale QA ownership assertions, and legacy smoke path.
- **Gemini choice is measured:** 34 models discovered, 4 callable audited; 3.5-flash-lite primary (Task B 3/3, R@IoU0.3 1.000, mean IoU 0.671, 0 FP), 3.1-flash-lite fallback; real refined map 40/40 prompts.
- **Real GPU proof on 40 s demo:** Recall 1.0, mIoU 0.838, CCR 1.0, 0 OOM; peak VRAM 7,556.78 MB; 386 s total incl 250 s first-process load; baseline 234.6 s (warm load 135.4 s), mIoU 0.857 - baseline equal/better on this clear event.
- **Honest limits:** matched real clips (40 s demo + 20 s cooking + 30 s driving) and live Gemini/VideoJev comparisons are measured; full 325-500 s multi-prompt held-out reruns and 20/30-minute long runs are NOT done; full 53-video reference remains 2026-12-04.
- **Ask for Dec 25:** run Alembic on the real DB after backup, approve push/merge, and decide whether a full GPU benchmark window is required. **Jan 8 with Gordan:** review this sample evidence + plan full-video run; do not present sample numbers as held-out accuracy.


## Session-3 additions for the Jan 8 check-in

- **Admin Benchmarks tab (new):** Admin → Benchmarks (`#/benchmarks`, admin-only) shows the committed evidence snapshot: 13 real VideoJev/Gemini KPI runs, recall/mIoU bars, the 34-model Gemini audit (primary 3.5-flash-lite, audited fallback 3.1-flash-lite), four real raw→auto-refined A/B examples (demo Gemini ΔIoU +0.690; VideoJev −0.017; driving +0.124 at +1 FP/CCR loss; cooking miss), real 10-min stress (334.9 s job, 0 OOM, peak 7,556.76 MB), cooperative cancel→retry→done, and the historical 2026-12-04 full-set reference clearly labelled **not regenerated**. It works on a fresh clone from `docs/benchmarks/latest_benchmarks_summary.json` (<50 KB); optional local runs overlay separately.
- **Plug-and-play evaluation contract:** adapter protocol (`VLMAdapter`), `scripts/benchmark_kpis.py` CLI, deterministic `kpi_benchmark_v1` JSON schema and extension steps are visible in the tab and in `docs/BENCHMARK_ADAPTER_CONTRACT.md`. Be honest in Q&A: adding a future model still needs its adapter + runner branch; no arbitrary model auto-registers.
- **Review consolidation; adjudication deferred:** independent per-reviewer rows are consolidated by latest `reviewed_at` for MVP export; a pipeline hook comment and a read-only Export/admin Dataset note explain that each candidate is exported once using its latest saved verdict and that multi-reviewer adjudication is not part of this release. Deferred items are listed in `docs/FINAL_MVP_SCOPE_AND_FUTURE_WORK.md` (AWS hosting, full Verifier UI, 50-video overlap scheduler, full 53-video/24 GB GPU benchmark, 20/30-min long runs).
- **Talking point:** the subtitled walkthrough video is produced and verified — **4:18.8**, 1280×720 30 fps H.264 yuv420p, **38.4% dedicated AI/algorithm/benchmark focus**, 60 readable subtitle cues (≤2 lines, ≤18.9 chars/s), WhatsApp export **6.86 MB**; outputs are in ignored `eval_results/demo_video/` (`_subtitled`, `_clean`, `_whatsapp`, `.srt`, 16 QA frames), scripts in `frontend/qa/record_demo_video.cjs`, `frontend/qa/render_demo_cards.cjs`, `scripts/build_demo_video.py`, storyboard `docs/FINAL_DEMO_VIDEO_SCRIPT.md`. It is a zero-risk backup/demo aid; everyone must still be able to run the app live and split speaking parts across the team on Jan 12, emphasizing algorithm/VLM logic over UI.

## Source artifacts
- Matched subset selection/manifest: `eval_results/matched_subset/` (3 cooking + 2 driving selected; GT sha256 in manifest).
- KPI JSON/CSV: `eval_results/benchmark_kpis/` and `eval_results/matched_subset/kpi/`.
- Model audit: `eval_results/gemini_model_audit.json`, `eval_results/gemini_microbench_raw.json`.
- Refined map: `eval_results/raw_to_refined.json`.
- Real bundle: `eval_results/demo_bundle/` (`README.md`, `live_short_demo/`, `precomputed_real_results/`).
- Full definitions: `video_grounding/docs/EVALUATION.md`; prior 53-video reference: `docs/MODEL_EVALUATION.md` and `video_grounding/docs/EVALUATION.md`.


Reference: [Acceptance Test Plan](ACCEPTANCE_TEST_PLAN_2026-12.md).


Reference: [Final MVP Scope and Future Work](FINAL_MVP_SCOPE_AND_FUTURE_WORK.md).


Reference: [Benchmark Adapter Evaluation Contract](BENCHMARK_ADAPTER_CONTRACT.md).
