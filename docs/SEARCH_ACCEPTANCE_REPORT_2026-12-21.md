# Search, Adapter Selector, Prompt Refinement & Long-Video Acceptance Report

**Date:** 2026-12-21  
**Tracking issue:** [aslsumen/DSD---VLM-Annotate#120](https://github.com/aslsumen/DSD---VLM-Annotate/issues/120)  
**Base commit:** `main` @ `55061ee`  
**Machine-readable evidence:** [docs/evidence/issue-120-search-acceptance-20261221.json](evidence/issue-120-search-acceptance-20261221.json)  
**Screenshot evidence:** [docs/evidence/issue-120-screenshots/](evidence/issue-120-screenshots/)

> **Historical evidence note:** The 2026-12-21 long-video benchmark runs below were collected against base `55061ee` (pre-merge revision) before the later Gemini HTTP status-code error-classification, permanent 4xx non-retryable, and request/retry telemetry fixes, and were not re-run on the current head. In those pre-fix-telemetry runs, `provider_requests` reflected succeeded batches only rather than total HTTP attempts including `rate_limit_retries`.

This report consolidates all empirical verification performed across the New Search page, Adapter Selector, Auto-Refine Prompt, Search Progress & Job Controls, Dataset Search History, 5-container video ingestion, and **real AI long-video runs (5, 10, 20, and 30 minutes)** on both **`Gemini 3.5 Flash-Lite`** (default `1.0 fps` with cooperative `429` backoff fix, plus `0.2 fps` Free-Tier comparison) and **`VideoJev-4B`** (real GPU worker on an **NVIDIA GeForce RTX 3070 Laptop GPU, 8 GB**).

All numbers below come directly from executed runs and committed JSON diagnostics. No API keys or workstation paths are included.

---

## 1. Executive Summary Matrix

| Workstream | Scope | Result | Key Evidence |
|---|---|---|---|
| **5-Format Video Matrix** | Real upload, `ffprobe`, clip extraction, thumbnails, Chromium playback & seek for `.mp4`, `.mov`, `.m4v`, `.webm`, `.mkv` | **PASS** (1 real bug fixed) | 5/5 pass in Chromium; Chrome sends `video/matroska` for `.mkv`, added to `backend/app/config.py`; frontend unlocked all 5 verified formats |
| **WS1 — New Search, Adapter Selector & Auto-Refine Prompt** | Clean selector (no Qwen stub), concise mock label, live Gemini vs VideoJev availability, default + custom `Improve prompt`, Apply/Discard, error handling, desktop/mobile layout | **PASS** | Live `gemini-3.5-flash-lite` default rewrite `4,855 ms`, custom rewrite `1,322 ms`; `429` preserves prompt; zero overflow at `1440x900` and `390x844` |
| **WS2 — Search Progress, Job Controls & Search History** | Multi-video staged progress, elapsed time, progressive candidate review, navigate-away/return persistence, `Canceled` in both views, `Retry canceled` → `Done`, copy polish | **PASS** | `frontend/qa/integration.cjs` 24/24 pass (2026-12-21 run); live multi-video & cancel/retry verified across `SearchPage` and `DatasetPage` |
| **WS3 — Real AI Long Videos (`Gemini 1.0 fps` on `gamebook`)** | Post-fix `10m`, `20m`, and `30m` runs of `CS106A` Lecture 01 at default **`1.0 fps`** (with close/reopen survival & cooperative `429` backoff) | **PASS** | **10m:** `42.5 s` (2 cands) · **20m:** `178.9 s` (40 cands, 1 backoff) · **30m:** `288.3 s` (71 cands, 2 backoffs); **0 failed jobs** |
| **WS3 — Real AI Long Videos (`VideoJev-4B` RTX 3070 on `gamebook`)** | Real GPU worker (`dev_low_vram`: 5 GiB GPU / 12 GiB CPU) across **`5m`, `10m`, `20m`, and `30m`** + GPU cancel/retry probe | **PASS** | **5m:** `6m38s` (5 cands) · **10m:** `5m51s` (6 cands) · **20m:** `13m01s` (8 cands) · **30m:** `17m43s` (13 cands); peak VRAM **`6.72–6.96 GB`**, **0 OOM**, **0 failed windows** |
| **WS4 — Large + Small Mixed Batch Controls** | `cooking_1m.mp4` (`60.06 s`, `6.34 MB`) + `cs106a_20m.mp4` (`1,200.07 s`, `323.89 MB`) progressive review, state persistence, mid-batch cancel & retry | **PASS** | Reviewed & accepted short-clip candidate while 20m stayed queued; state persisted after navigation; cancel → `Partial` / `1 canceled` → `Retry canceled` (`202`) → `Done` (11 cands) |

---

## 2. Empirical Fixes Made During Acceptance

1. **`.mkv` browser MIME type bug (`backend/app/config.py`)**: Uploading `.mkv` through Chrome/macOS sends `Content-Type: video/matroska`, whereas `Settings.allowed_video_content_types` previously listed only `video/x-matroska`. Added `"video/matroska"` and confirmed live browser file-picker upload of `.mov`, `.webm`, and `.mkv` succeeds end-to-end.
2. **Unlocked verified multi-format upload in UI (`frontend/src/pages/DatasetPage.tsx`, `NewSearchPage.tsx`, `frontend/qa/integration.cjs`)**: Replaced the hardcoded `.mp4`-only frontend gate with the 5 backend-supported, empirically verified formats (`.mp4`, `.mov`, `.m4v`, `.webm`, `.mkv`).
3. **Gemini multi-batch `429 RESOURCE_EXHAUSTED` cooperative backoff (`backend/app/adapters/gemini.py`, `backend/tests/test_gemini_adapter.py`)**: Previously, 20m (`2` batches) and 30m (`3` batches) runs at default `1.0 fps` failed cleanly with `ADAPTER_ERROR` when batch 2 hit Gemini Free Tier's `250,000 input tokens/minute` limit immediately after batch 1 succeeded. Added per-batch cooperative retry/backoff that parses provider retry hints (`Please retry in Xs` / `retryDelay` + 2 s safety cushion, capped at 90 s) while continuing to honor `JobInterrupted` cancellation in 1 s sleep chunks. Verified with 4 new unit tests **and** live `1.0 fps` 10m/20m/30m reruns on `gamebook`.
4. **Release-ready copy cleanup (`mockLabel.ts`, `NewSearchPage.tsx`, `SearchPage.tsx`, `DatasetPage.tsx`, `JobStages.tsx`)**:
   - Normalized adapter labels (`Mock (test)`, `VideoJev-4B · 0.1.0`, `Gemini · gemini-3.5-flash-lite`) — eliminated duplicate `videojev · videojev-4b-unavailable (unavailable)` and `gemini-gemini-` prefixes.
   - Removed oversized MVP/demo-stage boilerplate banners (replaced with concise one-line mock disclosures on `NewSearchPage` and `SearchPage`, removed the admin-only `"future Verifier extension point"` placeholder in `DatasetPage`, `"Tested profile"` / `"not validated yet"` caveats, and internal requirement IDs like `(DS-1)`).
   - Added distinct in-flight labels (`Canceling…` / `Retrying…`), elapsed time on finished searches (`elapsed across current jobs (includes idle time)` — earlier attempts replaced by manual retry are excluded because only currently linked jobs are aggregated), readable failure text on `failed`/`incomplete` rows, accessible warnings on `succeeded` jobs with `CLIP_EXTRACTION_PARTIAL` (while keeping raw error codes hidden beneath `Canceled` chips), and aligned history copy (`failed` instead of ambiguous `did not complete`).

---

## 3. 5-Format Real Video Compatibility Matrix

Source clip: 15-second segment extracted from `youcook2_potstickers` (`1280×720`, H.264/VP9). Every format was tested through **API upload → `ffprobe` → worker candidates & clip extraction → protected thumbnail → Chromium `<video>` decode & seek**:

| Extension | Browser MIME | Size | Probe Status | `frame_count` | Clips Ready | Thumbnail | Chromium Playback & Seek | Result |
|---|---|---|---|---|---|---|---|---|
| `.mp4` | `video/mp4` | 0.97 MB | `ready` | `450` | 6/6 | HTTP 200 | `readyState=4`, 1280×720, `seekOk=true` | **PASS** (frame mode) |
| `.mov` | `video/quicktime` | 0.97 MB | `ready` | `450` | 3/3 | HTTP 200 | `readyState=4`, 1280×720, `seekOk=true` | **PASS** (frame mode) |
| `.m4v` | `video/mp4` (`video/x-m4v`) | 0.97 MB | `ready` | `450` | 5/5 | HTTP 200 | `readyState=4`, 1280×720, `seekOk=true` | **PASS** (frame mode) |
| `.webm` | `video/webm` | 2.10 MB | `ready` | `null` | 6/6 | HTTP 200 | `readyState=4`, 1280×720, `seekOk=true` | **PASS** (seconds mode) |
| `.mkv` | `video/matroska` | 0.96 MB | `ready` | `null` | 6/6 | HTTP 200 | `readyState=4`, 1280×720, `seekOk=true` | **PASS** (after MIME fix; seconds mode) |

*Honest compatibility note:* Matroska/WebM containers do not produce a probe-time frame index (`frame_count=null`), so `ReviewPage` automatically uses seconds mode. `.mkv` decoded cleanly in Chromium, though native `<video>` playback may still vary in Safari/Firefox.

### Screenshots

| Dataset table (all 5 formats ready) | Browser file-picker upload (`.mov`, `.webm`, `.mkv`) |
|---|---|
| ![Dataset table showing all five video formats ready](evidence/issue-120-screenshots/formats_dataset_table.png) | ![Real browser file-picker upload of .mov, .webm, and .mkv](evidence/issue-120-screenshots/ws2_dataset_uploaded_nonmp4.png) |
| **Chromium playback & seek — `.webm`** | **Chromium playback & seek — `.mkv`** |
| ![Chromium ReviewPage playback for .webm](evidence/issue-120-screenshots/format_review_webm.png) | ![Chromium ReviewPage playback for .mkv](evidence/issue-120-screenshots/format_review_mkv.png) |

---

## 4. Workstream 1 — New Search Page, Adapter Selector & Auto-Refine Prompt

### Verification Findings
- **No Qwen stub:** `/api/v1/adapters` exposes only `mock`, `gemini`, and `videojev`.
- **Clean availability & labels:**
  - When only Gemini is configured: `["Mock (test)", "Gemini · gemini-3.5-flash-lite (default)", "VideoJev-4B (unavailable)"]`.
  - When only VideoJev is configured (`gamebook:8015`): `["Mock (test)", "Gemini · gemini-3.5-flash-lite (unavailable)", "VideoJev-4B · 0.1.0 (default)"]`.
  - When both are configured (`gamebook:8016`): all 3 adapters report `available: true`.
  - Concise helper copy below the dropdown reads: `"Unavailable models require server configuration."`
- **Live one-click `Improve prompt` (`gemini-3.5-flash-lite`):**
  - Default rewrite (omits `instructions`): `"the prof is holding some handouts in front of the board"` → `"The professor is holding handouts in front of the board."` (**`4,855 ms`**), showing `What changed` and 2 `Optional follow-ups`. **Discard** left the original prompt untouched.
  - Collapsible custom instruction (`"Rewrite as one concise visual sentence."`) → `"The professor holds handouts in front of the board."` (**`1,322 ms`**). **Apply to prompt** updated `#search-prompt` cleanly.
  - Error handling (`429 GEMINI_RATE_LIMITED`, `503 GEMINI_NOT_CONFIGURED`, `504 GEMINI_TIMEOUT`): displayed `"Prompt improvement failed — your prompt is unchanged"` and preserved the prompt text.
- **Responsive layout:** Zero horizontal overflow on desktop (`1440×900`) and mobile (`390×844`), zero console/page errors.

### Explaining the Pipeline to Riccardo, Gordan & Petar
- **Idempotent search launch:** Submitting sends `POST /api/v1/datasets/{id}/searches` with an `Idempotency-Key` so double-clicks or flaky retries never duplicate jobs. The API inserts one `Search` row plus one `ProcessingJob` per ready video and returns `202 Accepted` immediately.
- **One-click prompt refinement:** `POST /api/v1/prompts/refine` calls Gemini with a strict semantic-fidelity system prompt so no unmentioned actions/objects are invented. By default only `{ prompt }` is sent; optional custom instructions never leak into the final search prompt.
- **`VideoJev-4B` probabilities vs. `Gemini` JSON frames:**
  - **`VideoJev-4B` (local GPU):** Processes overlapping sliding windows locally, keeps the model loaded across jobs with a disk feature cache, and emits **dense continuous per-timestamp/cell probabilities** (`score_times` + `score_bounds`). The engine fuses windows, runs a refining pass, streams live stage progress, and returns exhaustive candidate intervals.
  - **`Gemini` (cloud API):** Uses `ffmpeg` to sample JPEG frames (default `1.0 fps`, max side `512 px`, bounded batches with explicit timestamps) and asks `generateContent` for **discrete structured JSON intervals** `{ start_seconds, end_seconds, confidence, description }`, which the adapter validates and clamps to video bounds.

### Screenshots

| All 3 adapters available (`gamebook` API) | VideoJev-4B `0.1.0` available & default |
|---|---|
| ![New Search with Mock, Gemini, and VideoJev-4B all available](evidence/issue-120-screenshots/all_three_adapters_available.png) | ![New Search showing VideoJev-4B 0.1.0 available and default](evidence/issue-120-screenshots/vj_new_search_available.png) |
| **Live default `Improve prompt` preview (`4,855 ms`)** | **Live custom instruction preview (`1,322 ms`)** |
| ![Live Gemini default Improve prompt preview](evidence/issue-120-screenshots/ws1_improve_prompt_default_live.png) | ![Live Gemini custom instruction Improve prompt preview](evidence/issue-120-screenshots/ws1_improve_prompt_custom_live.png) |
| **Rate-limit error handling (`429`, prompt preserved)** | **Mobile layout (`390×844`, zero overflow)** |
| ![Improve prompt 429 error keeping original prompt unchanged](evidence/issue-120-screenshots/ws1_improve_prompt_error_429.png) | ![New Search mobile layout at 390x844](evidence/issue-120-screenshots/ws1_new_search_gemini_mobile.png) |

---

## 5. Workstreams 2 & 4 — Search Progress, Job Controls, History & Large+Small Batch

Verified on a mixed real batch of **`cooking_1m.mp4` (`60.06 s`, `6.34 MB`)** + **`cs106a_20m.mp4` (`1,200.07 s`, `323.89 MB`)**, plus a live Gemini cancel/history check:

| Check | Result | Observed Evidence |
|---|---|---|
| Progress bar, batch elapsed time & expandable `Stages` | **PASS** | Showed `Running 50%`, `1 of 2 videos processed`, `00:00:02 elapsed`, expanded stage breakdown (`Queued`, `Analyzing`, `Finalizing`, `Clips 6/6`) |
| Progressive candidate review while 20m video is queued | **PASS** | Clicked **Review ready candidates** while `cs106a_20m.mp4` remained `Queued`; opened `cooking_1m.mp4` candidates and clicked **Accept** |
| Navigating away & returning without losing state | **PASS** | Navigated to `DatasetPage` and back to `SearchPage`; `1 of 2 videos processed` and `1 accepted` persisted accurately |
| Mid-run cancel (`Canceled` in both `SearchPage` & `DatasetPage` history) | **PASS** | Partial batch displayed **`Partial`** + `1 canceled`; all-canceled Gemini batch displayed **`Canceled`** + `2 canceled` in both `SearchPage` and `DatasetPage` history (zero internal error codes) |
| `Retry canceled` without stuck rows | **PASS** | Returned `HTTP 202`, re-queued only canceled video(s), drained cleanly to **`Done`** (`2 of 2`, `11` total candidates, `7.1 s` elapsed) |

### 4–5 Bullets for Presenting the Async Queue & Controls
- **Two-lane DB-backed queue:** The API only writes rows and returns `202`; a standalone worker atomically claims jobs, running GPU proposal jobs sequentially in one lane and dataset exports in a separate CPU lane so exports never block behind long searches.
- **Crash-safe leases & fencing:** Active workers renew a heartbeat lease (`updated_at`) guarded by an `attempts` fencing token; a stale-job reaper automatically requeues (or fails after `max_attempts`) silent jobs.
- **Per-video staged progress on server clock:** Jobs persist compact `stages_json` snapshots throttled to ~1 s (window/cache/resumed counts and cut vs. model split); UI elapsed time and ETA derive from `server_now` to avoid client clock skew.
- **Progressive review & state persistence:** Each video commits candidates as soon as its own job finishes, so reviewers can start accepting/rejecting completed clips immediately while longer videos continue running, and leave/return anytime.
- **Cooperative cancel & CAS retry:** Cancel immediately marks jobs `canceled` (running workers exit at the next fence check) and renders **Canceled** consistently across search detail and dataset history; **Retry canceled / Retry failed & canceled** uses compare-and-swap to restart only stopped videos.

### Screenshots

| `1m` done + `20m` queued: expanded `Stages` | Progressive review while `20m` stays queued |
|---|---|
| ![1m done and 20m queued with expanded Stages panel](evidence/issue-120-screenshots/ws4_short_done_long_queued_stages.png) | ![Reviewing 1m candidates while cs106a_20m.mp4 is still queued](evidence/issue-120-screenshots/ws4_progressive_review_while_20m_queued.png) |
| **Dataset history showing `Canceled` & `Partial`** | **Search detail showing `Canceled` & `Retry canceled`** |
| ![Dataset search history displaying Canceled and Partial](evidence/issue-120-screenshots/ws2_history_canceled.png) | ![Search detail displaying Search canceled and Retry canceled](evidence/issue-120-screenshots/ws2_search_canceled.png) |
| **Mid-batch cancel (`Partial`, `1 canceled`)** | **`Retry canceled` completed as `Done` (`11` cands)** |
| ![Mixed batch after mid-batch cancel showing Partial](evidence/issue-120-screenshots/ws4_after_midbatch_cancel.png) | ![Mixed batch completed as Done after Retry canceled](evidence/issue-120-screenshots/ws4_retry_done_20m.png) |

---

## 6. Workstream 3 — Real AI Long-Video Benchmarks (`gamebook` Host)

All primary long-video benchmarks below were executed on **`gamebook`** (`NVIDIA GeForce RTX 3070 Laptop GPU, 8192 MiB`, WSL2 Ubuntu, PyTorch `2.8.0+cu128`, `flash_attn 2.8.3`, `causal_conv1d 1.7.0`, `dev_low_vram` config `{0: 5GiB, cpu: 12GiB}`).

- Lecture prompt (10m / 20m / 30m `CS106A-lecture01.mp4`): **`"The professor holds paper handouts in his hand."`**
- Cooking prompt (5m `youcook2_potstickers.mp4`): **`"A person folds a dumpling wrapper in their hands."`**

### 6.1 Gemini 3.5 Flash-Lite (`1.0 fps` default, post-fix on `gamebook`)

| Video | Duration | Size | Status | Total Elapsed | Analyzing / Clips | Requests / Retries | Total Tokens | Survived Close/Reopen & Disconnect | Candidates & Honest Quality Spot-Check |
|---|---|---|---|---|---|---|---|---|---|
| `cs106a_10m.mp4` | `600.07 s` | `162.07 MB` | **DONE** | **`42.5 s`** | `39.5 s` / `2.9 s` | `1` req / `0` retries | `638,735` | **PASS** (`att=1`) | **2** cands (`[551, 568]`, `[570, 600]`). Spot-check `585 s`: empty-handed gesturing near `"4 handouts"` written on board (**FP / text-association bias**) |
| `cs106a_20m.mp4` | `1,200.07 s` | `323.89 MB` | **DONE** | **`178.9 s`** | `135.1 s` / `43.7 s` | `2` reqs / **`1` backoff (`56.4 s`)** | `1,279,137` | **PASS** (worker survived tunnel drop!) | **40** cands (`40/40 ready`). Spot-check **`334 s` (`[332, 336]`, `0.90`): TRUE HIT** visibly lifting curved white handout in hand |
| `cs106a_30m.mp4` | `1,800.07 s` | `485.75 MB` | **DONE** | **`288.3 s`** | `231 s` / `57 s` | `3` reqs / **`2` backoffs (`45.4 s` + `32.7 s`)** | `1,919,071` | **PASS** (`att=1`) | **71** cands (`71/71 ready`). Spot-check `480 s` (handouts on desk, **FP**), `968 s` (lecturing by URL board, **FP**) |

**Pre-fix baseline & `0.2 fps` Free-Tier comparison (macOS, same videos/prompt):**
- *Telemetry note:* In the pre-fix-telemetry runs above, the `Requests / Retries` column reports succeeded batches (`provider_requests`) alongside `rate_limit_retries` — total HTTP attempts were `cs106a_10m`: `1`, `cs106a_20m`: `2 + 1 = 3`, `cs106a_30m`: `3 + 2 = 5`.
- Before the `429` backoff fix, `1.0 fps` `cs106a_20m` and `cs106a_30m` both failed after 3 job retries with `ADAPTER_ERROR` (`429 RESOURCE_EXHAUSTED`, Free Tier `250K input tokens/minute`).
- At `VLM_GEMINI_FRAME_FPS=0.2` (1 request per video, TPM window cleared): `20m` succeeded in **`36.4 s`** (`255,607` prompt tokens, `17` cands; `19 s` title card **FP**, `31 s` empty-handed **FP**); `30m` succeeded in **`71.6 s`** (`383,287` prompt tokens, `9` cands; **`62 s` TRUE HIT** holding handouts, `25 s` desk **FP**).
- *Operational takeaway:* The new cooperative per-batch `429` backoff lets default `1.0 fps` complete even **30-minute** videos cleanly on the Free Tier. Note that `1.0 fps` produces more granular recall bursts (`40–71` candidates on long lectures), so human review handles false positives from handouts resting on the desk or mentioned on the chalkboard.

#### Visual Evidence — Gemini

| `cs106a_10m.mp4` (`1.0 fps`) — DONE (`42.5 s`, 2 cands) | `cs106a_20m.mp4` (`1.0 fps`) — DONE (`178.9 s`, 40 cands) |
|---|---|
| ![Gemini 1.0 fps 10m DONE on gamebook](evidence/issue-120-screenshots/gb_gemini_1fps_10m_done.png) | ![Gemini 1.0 fps 20m DONE on gamebook](evidence/issue-120-screenshots/gb_gemini_1fps_20m_done.png) |
| **`cs106a_30m.mp4` (`1.0 fps`) — DONE (`288.3 s`, 71 cands)** | **TRUE HIT — `20m` @ `334 s` (`1.0 fps`, lifting handout)** |
| ![Gemini 1.0 fps 30m DONE on gamebook](evidence/issue-120-screenshots/gb_gemini_1fps_30m_done.png) | ![Gemini 1.0 fps 20m candidate at 334s lifting white handout](evidence/issue-120-screenshots/gb_gem1fps_20m_c2_334s.jpg) |
| **TRUE HIT — `30m` @ `62 s` (`0.2 fps`, holding handouts)** | **FP — `10m` @ `585 s` (`1.0 fps`, `"4 handouts"` on board)** |
| ![Gemini 0.2 fps 30m candidate at 62s holding handouts](evidence/issue-120-screenshots/gemini_02fps_30m_cand2_62s.jpg) | ![Gemini 1.0 fps 10m false positive at 585s near board text](evidence/issue-120-screenshots/gb_gem1fps_10m_c2_585s.jpg) |
| **FP — `30m` @ `480 s` (`1.0 fps`, handouts on desk)** | |
| ![Gemini 1.0 fps 30m false positive at 480s handouts on desk](evidence/issue-120-screenshots/gb_gem1fps_30m_c1_480s.jpg) | |

### 6.2 VideoJev-4B (`gamebook` RTX 3070 Laptop GPU, 8 GB VRAM)

| Video | Duration | Size | Model State | Total Elapsed | Stage Split (`Prep / Scan / Refine / Clips`) | Windows (`Coarse / Refine`) | Peak VRAM | OOM / Failed | Candidates & Honest Quality Spot-Check |
|---|---|---|---|---|---|---|---|---|---|
| `cooking_5m.mp4` | `307.55 s` | `43.7 MB` | Cold load | **`402.5 s`** (`6m38s`) | `3:07 / 2:14 / 1:09 / 0:09` | `15 / 9` | **`6.96 GB`** (`6,633 MiB`) | `0 / 0` | **5** cands (`5/5 ready`). Top hit **`[100.5, 132.0]` (`0.9988`, `116 s`): TRUE HIT** close-up folding dumpling wrapper; 3 others flagged `boundary_near_window_edge` |
| `cs106a_10m.mp4` | `600.07 s` | `162.07 MB` | Warm | **`353.7 s`** (`5m51s`) | `0:00 / 2:34 / 3:01 / 0:16` | `30 / 29` | **`6.72 GB`** (`6,410 MiB`) | `0 / 0` | **6** cands (`6/6 ready`). Top hit **`[54.0, 260.0]` (`0.9986`, `157 s`): TRUE HIT** holding handouts; recall-first long spans include desk FPs |
| `cs106a_20m.mp4` | `1,200.07 s` | `323.89 MB` | Cache load | **`780.7 s`** (`13m01s`) | `0:37 / 5:39 / 6:23 / 0:22` | `60 / 59` | **`6.72 GB`** (`6,410 MiB`) | `0 / 0` | **8** cands (`8/8 ready`). Identical deterministic prefix (`[54, 260]`, `[332, 442]`, etc.) plus `[626, 1144.5]` & `[1178, 1200]` |
| `cs106a_30m.mp4` | `1,800.07 s` | `485.75 MB` | Warm | **`1,063.1 s`** (`17m43s`) | `0:00 / 7:39 / 9:26 / 0:38` | `90 / 89` | **`6.72 GB`** (`6,410 MiB`) | `0 / 0` | **13** cands (`13/13 ready`). Zero coverage gaps, deterministic prefix identical to 4 decimals across 10m/20m/30m |

- **GPU cooperative cancel/retry probe (`gamebook`, warm model):**
  - `POST /datasets/1/searches/3/cancel` → **HTTP `200`** in **`49 ms`** (`status: "failed"`, `canceled_videos: 1`, `error_message: "Job canceled"`).
  - `POST /datasets/1/searches/3/retry` → **HTTP `202`** in **`42 ms`** (`status: "queued"`, `queued_videos: 1`).
- **Close/reopen survival:** Browser contexts were closed and reopened mid-run on 20m and 30m VideoJev jobs and all Gemini jobs; all workers completed cleanly with zero dropped state.
- **Note on candidate readiness:** Both adapters currently persist candidates at job completion for a single video; progressive review operates at video granularity within multi-video batches.

#### Visual Evidence — VideoJev-4B

| `cooking_5m.mp4` — live GPU stages (cold load) | `cooking_5m.mp4` — DONE (`402.5 s`, 5 cands, `6.96 GB`) |
|---|---|
| ![VideoJev-4B cooking_5m live stages on RTX 3070](evidence/issue-120-screenshots/vj_cooking_5m_live_stages.png) | ![VideoJev-4B cooking_5m DONE on RTX 3070](evidence/issue-120-screenshots/vj_cooking_5m_done.png) |
| **`cs106a_20m.mp4` — DONE (`780.7 s`, 8 cands, `6.72 GB`)** | **`cs106a_30m.mp4` — DONE (`1,063.1 s`, 13 cands, `6.72 GB`)** |
| ![VideoJev-4B cs106a_20m DONE on RTX 3070](evidence/issue-120-screenshots/vj_cs106a_20m_done.png) | ![VideoJev-4B cs106a_30m DONE on RTX 3070](evidence/issue-120-screenshots/vj_cs106a_30m_done.png) |
| **TRUE HIT — `cooking_5m` @ `116 s` (folding dumpling)** | **TRUE HIT — `cs106a_10m/20m/30m` @ `157 s` (handouts)** |
| ![VideoJev-4B cooking_5m candidate at 116s folding dumpling wrapper](evidence/issue-120-screenshots/vj_cooking5m_cand2_116s.jpg) | ![VideoJev-4B cs106a candidate at 157s holding handouts](evidence/issue-120-screenshots/vj_cs106a_10m_cand2_157s.jpg) |

---

## 7. Known Boundaries & Follow-Ups

- `ReviewPage.tsx` and `ExportPage.tsx` still retain legacy Mock/Verifier notices (outside Issue #120 scope).
- Older local QA scripts `frontend/qa/session2-audit.cjs` and `frontend/qa/session3_preflight.cjs` need the gitignored `eval_datasets/demo_short/video.mp4` fixture and are not part of CI. On 2026-12-22 their assertions were updated to the current copy and both passed with a generated 40 s clip. That run also found and fixed a sideways overflow of the Export page on phones.
- VideoJev-4B is recall-first and produces long spans on repetitive lecture scenes (`[626, 1144.5]`); Gemini `1.0 fps` produces more granular spans (`40–71`) with higher false-positive count from background cues (chalkboard text `"4 handouts"`, papers on desk). Both rely on human review in the annotation workflow.
