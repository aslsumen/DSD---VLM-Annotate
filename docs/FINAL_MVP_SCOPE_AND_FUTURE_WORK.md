# Final MVP Scope and Future Work

**Status:** final scope for the January 2026 review · **Owner:** Antonio / DSD team · **For:** Judith (update Requirements & Design documents and send the final scope email to Gordan), Gordan and the client evaluators.
**Release:** `main` after merge of `feat/post-beta-rc1` (Session 3).

## 1. Delivered Final MVP

VLM Annotate is an end-to-end, self-hostable web application that proposes human-verifiable temporal action intervals in long single-view RGB videos using a pluggable vision-language model, then supports review, independent annotation and privacy-safe dataset export.

### 1.1 Access control, users and account security
- Three global roles: **Administrator**, **Dataset Administrator**, **Annotator**; enforced by API and route guards.
- **Fail-closed sign-in by default (2026-12-19):** `Settings.auth_required` defaults `true`, `.env.example` sets `VLM_AUTH_REQUIRED=true`, and both launchers enforce it unless the operator passes `-OpenLocal` / `--open-local` or explicitly sets `VLM_AUTH_REQUIRED=false`. PBKDF2-HMAC-SHA256 password hashing (260,000 iterations, per-user salt; opaque 256-bit session tokens stored hashed); optional static bearer API token authenticates as an API-only administrator (not a user session; R-18 media caveat); same-origin API calls with a media-only HttpOnly cookie for playback.
- **Full-route authorization:** dataset, search, review, export, admin/users and shared dataset-owned routes enforce anonymous 401 / annotator 403 where restricted / non-member 404 / manager allowed; **legacy `/projects*` and project-owned rows are manager-only under session auth** (previously an anonymous bypass). `/api/v1/health` is public and exposes only the DB dialect; `/api/v1/adapters` and `/api/v1/system/media` require auth and never expose local binary paths; API docs are 404 unless `VLM_EXPOSE_API_DOCS=true`.
- **Baseline security hardening:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`; configurable per-process sliding-window rate limit on login, reset request/confirm and prompt refinement (429 + `Retry-After`); Vite pinned `7.3.8` (patched advisory, `npm audit` 0 at upgrade).
- Admin-only user management: single-use invitation links (shown once for out-of-band delivery; no mail transport), **role selection at invitation**, existing-user role changes and deactivation/reactivation from the Users page (`USR-7`, added 2026-12-21; deactivation signs the person out everywhere and blocks sign-in), single-use password-reset links that revoke prior sessions and are displayed only once. Self-service `POST /auth/password-reset/request` returns **501 `EMAIL_DELIVERY_UNAVAILABLE`** by default because there is no transport; only the explicit `VLM_AUTH_DEV_LOG_RESET_TOKENS=true` local-dev flag enables logged dev tokens.
- Dataset membership: only assigned annotators/dataset administrators see a dataset; global Administrators always pass.
- Sliding **2-hour inactivity logout** with a readable notice (“You were signed out after 2 hours of inactivity…”), plus explicit Sign out.

### 1.2 Datasets, videos and asynchronous searches
- Dataset creation and membership management; video upload with MIME/size validation, ffprobe metadata, checksum and `uploaded → ready → failed` lifecycle; reference-safe delete protections.
- Search creation returns **202 Accepted** and runs on a separate worker process (`python -m app.worker --loop`) with lease-based claim, heartbeat and timeout recovery.
- Mock adapter is **explicitly synthetic** (`explicit mock`/“random synthetic placeholders”, never presented as AI detection); the unverified Qwen stub is removed from the selector and API.
- Staged, granular per-video/search progress (queued, preparing, scanning windows, refining, finalizing, clips) over **HTTP polling only (no SSE)**; **cooperative Cancel** → `failed` + `canceled_videos`, clearly shown as **Canceled** in history with separate **Retry canceled**; **Restart** retries failed/canceled work.
- **Progressive candidate review** during multi-video batches: completed videos' candidates are reviewable while remaining jobs continue; a refreshed/fresh client reconstructs state from the server.
- **Auto-Refine Prompt** built into New Search: one-click default VLM-optimized rewrite (Gemini 3.5-flash-lite, audited 3.1-flash-lite fallback), optional custom instruction, preview → Apply/Discard; user text is never silently overwritten; fallback to original prompt is explicit.

### 1.3 Model/algorithm pipeline and adapters
- One **plug-and-play adapter interface** (`VLMAdapter`): `name`, `version`, `requires_gpu`, `is_available()`, `propose(request) → list[ProposedInterval]`; adapters are listed with default/availability metadata.
- **Local VideoJev-4B** on-prem adapter: GPU probability curves per 30 s sliding window / 20 s stride, configurable coarse/refine frame sampling, edge-weighted fusion on a 0.5 s grid, 3-cell smoothing, hysteresis segmentation with `min_event_score`, boundary refinement, final-bound clip extraction. No video leaves the machine. **Runtime honesty:** `VideoJevAdapter.is_available()` requires `video_grounding` and `torch` importable in the running interpreter plus an existing config, so the Windows root `.venv` reports `available: false`, `videojev-4b-unavailable`; the WSL2 engine launcher recipe uses `video_grounding/.venv`.
- **Cloud Gemini 3.5-flash-lite** adapter: downscaled JPEG frame batches sent to the Gemini API, strict JSON interval parsing/validation, explicit error surfacing; audited fallback `gemini-3.1-flash-lite`. 34 models were audited live; 2.5-flash-lite/2.5-flash are 404-retired, several new flash/4 previews were unavailable or unreliable in the window.
- Two evidence-backed algorithm presets: `baseline` (coarse 0.5 fps/16 frames, refine 1 fps/32, threshold 0.9) and `improved` (coarse 1 fps/32, refine 2 fps/64, threshold 0.5; recall-first, ~44% more compute in prior ablations). Default remains conservative; the **baseline vs improved tuning decision is open** (real matched clips favour baseline; prior Charades-STA ablations favour improved recall).
- Deterministic, model-free KPI scoring and a reusable benchmark harness (`scripts/benchmark_kpis.py`); committed snapshot `docs/benchmarks/latest_benchmarks_summary.json`.

### 1.4 Human review and independent annotation
- Search/candidate views with thumbnails, rank, score, source prompt, stage/progress, review counts and filters.
- Review page: server-extracted thumbnails and clips; zoomable timeline with candidate and final bounds; **Play selected interval** vs **Play full context**; playback bounds enforced to the chosen scope; frame stepping `-1f`/`+1f` using real FPS; **Set Start** / **Set End**; frame-accurate bounds; verdict True Positive / False Positive; optional correction bounds; notes; save and reload persistence.
- **Independent per-reviewer annotations**: a real annotation row per `(candidate_id, reviewer_user_id)`; each reviewer sees only their own verdict/bounds/notes; a second reviewer starts `unreviewed` (zero cross-annotator bias); a reviewer may correct themselves via Clear and save again; legacy `reviewer_user_id IS NULL` rows remain supported for development.
- Optimistic concurrency: per-candidate ETag/precondition; stale tabs receive **412 Precondition Failed** without overwriting and keep their draft.
- Responsive UI: desktop and mobile (390×844 verified), touch controls ≥44 px, no horizontal overflow, accessible labels/landmarks/live regions, dark/light themes.

### 1.5 Exports and privacy
- Worker-built, downloadable ZIP per dataset:
  - **OpenLABEL 1.0.0 (primary)**: `manifest.json`, `labels.csv`, `openlabel.json`, `README.txt`, final-interval candidate clips;
  - **ActivityNet-style JSON** (`activitynet.json`) and **THUMOS-style CSV** (`thumos.csv`) variants share the same canonical label/polarity contract; no duplicated action names.
- Confirmed TP → `positive`; rejected FP remains in the export with **`label_polarity: "negative"`** and its clip (usable as hard negatives); unreviewed rows labelled `unreviewed` and included only when requested (`include_unreviewed`).
- **Consolidation for MVP:** one item per candidate chosen by latest saved decision (`reviewed_at = annotation.updated_at`, deterministic tie-break on highest annotation id); `annotation_count` only, no reviewer identities/emails.
- **Privacy:** no reviewer account identifiers, emails or `@` tokens in archives. The reviewer's free-text note is part of the MVP manifest/labels contract (our evidence uses generic non-PII notes); OpenLABEL JSON excludes it and the README explains the handling. No secrets, weights, DBs or original dataset media are bundled in git.
- Exports are idempotent for repeated creation; download only when ready; deletion allowed for non-running exports.

### 1.6 Admin Benchmarks tab (new in Session 3)
- Admin-only endpoint **`GET /api/v1/admin/benchmarks`** and Admin sidebar tab **Benchmarks** (`#/benchmarks`), read-only.
- Displays from a small committed PII/path-free snapshot (`docs/benchmarks/latest_benchmarks_summary.json`, ~34 KB, <50 KB):
  - 13 verified real KPI runs (VideoJev-4B baseline/improved/refined, live Gemini 3.5-flash-lite raw/refined on demo_short 40 s, cooking clip 20 s, driving clip 30 s) with R@IoU0.3/0.5, coverage, mIoU, CCR/strict, FP, review load, timings, VRAM/OOM;
  - visual recall/mIoU bar cards and tables;
  - live Gemini 34-model audit, selected primary/fallback and eliminated alternatives;
  - raw vs auto-refined prompt A/B examples (demo Gemini ΔIoU +0.690; VideoJev −0.017; driving +0.124 at +1 FP/CCR loss; cooking miss);
  - real `long_10min` API+worker timings (334.9 s job elapsed, 56.9 s queue wait, 30 coarse + 7 refine windows, peak 7,556.76 MB, 0 OOM/failures, 3 candidates, best IoU 0.467) and cooperative cancel→retry→done evidence;
  - the 2026-12-04 53-video full-set result clearly labelled **HISTORICAL REFERENCE ONLY — not regenerated**;
  - the **plug-and-play evaluation contract** (adapter interface, `scripts/benchmark_kpis.py` CLI entry point, KPI JSON schema, extension steps).
- Fresh-clone portable: the endpoint and UI work after `git pull` with no `eval_results/`; an optional allow-listed read-only overlay lists local `eval_results/benchmark_kpis/` runs on a developer machine.
- Security: Administrator role only (Dataset Administrators/Annotators 403); snapshot contains no personal paths, secrets, reviewer names or credentials.

### 1.7 Supporting deliverables
- Docs: `ACCEPTANCE_TEST_PLAN_2026-12.md`, `ACCEPTANCE_TEST_REPORT_2026-12.md`, `KPI_AND_PIPELINE_SLIDES_JAN8.md`, `BENCHMARK_ADAPTER_CONTRACT.md`, `FINAL_MVP_SCOPE_AND_FUTURE_WORK.md`, `FINAL_DEMO_VIDEO_SCRIPT.md`, runbook/installation/user manual updates.
- Real demo bundle (gitignored, local): `eval_results/demo_bundle/` with real smoke output, real clips/exports/KPIs and checksums. Course/Scrum Markdown reports, registers and slide-by-slide blueprints for the remaining presentations are in `docs/` and `presentations/source/`; **no PPTX/PDF/Office binaries are generated by the remediation**, and course-page uploads remain manual human actions marked `PENDING HUMAN UPLOAD CONFIRMATION`.
- Subtitled walkthrough video (gitignored): `eval_results/demo_video/` with HD subtitled, HD clean and WhatsApp-size MP4 plus editable `.srt` and reusable recording/assembly scripts committed in the repo.

## 2. Architectural Entry Points / Placeholders (deliberately not full workflows)

These are extension seams, not delivered features. They are documented, visible where useful, and tested as placeholders so future work does not require redesign.

| Entry point | Location | What exists today | What future work adds |
|---|---|---|---|
| **Verifier / adjudication strategy hook** | `backend/app/services/pipeline.py` (export consolidation, `adjudication_strategy = "latest_reviewed_at"` comment block); `backend/app/services/review.py`; read-only UI note in Export and admin Dataset views; copy in `frontend/src/lib/verifier.ts` | Independent per-reviewer rows are preserved; MVP export picks one decision per candidate by latest `reviewed_at` (tie: highest annotation id) and returns only `annotation_count`. A future strategy can plug in before items are assembled and return an adjudicated verdict/bounds with provenance without changing storage or export format code. UI explains this is deferred; no verifier role/button/workflow exists. | Verifier global role, assignment/queue, side-by-side annotation comparison, conflict-resolution UI, adjudication audit trail, tests, export provenance fields. |
| **Plug-and-play Benchmarks contract** | `backend/app/adapters/__init__.py` + `registry.py`; `scripts/benchmark_kpis.py`; `scripts/build_benchmarks_snapshot.py`; `GET /api/v1/admin/benchmarks`; `frontend/src/pages/BenchmarksPage.tsx`; `docs/BENCHMARK_ADAPTER_CONTRACT.md` | Adapter protocol, existing adapters, deterministic KPI scorer, CLI outputs JSON/CSV, committed snapshot, Admin tab. Extension steps documented; no claim that an arbitrary model auto-registers. | Generalised runner invocation for any third-party adapter/CLI (e.g. external command contract), per-model configuration UI, upload/registration endpoint, live benchmark job queue, customer-managed benchmark datasets. |
| **Dataset/export note mechanism** | `frontend/src/lib/verifier.ts` + Admin note components | Read-only explanation of current consolidation and extension point. | Dynamic adjudication status/verifier metadata when a real workflow is enabled. |

## 3. Explicitly Deferred to Future Work

The following are **out of MVP scope** and must not be claimed as delivered:

1. **AWS cloud hosting / managed deployment** — MVP runs locally (Windows/Linux/WSL) with a local SQLite DB, local storage and a separately launched API + worker (plus optional on-prem GPU engine). No AWS infrastructure, autoscaling, S3, RDS, managed queues, TLS ingress or production observability is included. A deployment guide is future work.
2. **Full Verifier role and conflict-resolution workflow** — no verifier-role account, assignment, adjudication UI, multi-reviewer reconciliation policy beyond latest-decision MVP export, or verifier audit trail. Only the storage model, documented export hook and read-only architectural note exist.
3. **50-video overlap assignment scheduler** — no generalized work allocation/scheduling service for assigning overlapping videos across annotators in batches of 50, load balancing, quotas or progress dashboards. Current membership and review sampling reflect MVP demo scale; schedulers/assignment policies are future work.
4. **Full 53-video 24 GB GPU benchmark and full-length long-video suite** — Session 2/3 evidence is the real matched sample (40 s demo, 20 s cooking clip, 30 s driving clip, 10 min stress) plus the historical 2026-12-04 reference. A full 53-video rerun, 20-minute and 30-minute long runs, multi-prompt full videos and 24 GB-class GPU budgets were not executed; at 73.8 s per 15-frame window on the 8 GB RTX 4060, full-set runs are multi-hour/multi-day work. The 2026-12-04 numbers remain historical reference only.
5. **Provider billing/cost telemetry and live model auto-discovery** — Gemini API key is configuration; token counts are the cost proxy; provider billing is not exposed. New Gemini models require a rerun of the audit (`scripts/audit_gemini_models.py`) and a configuration update; they are not auto-enabled.
6. **Mail transport, SSO/SCIM, fine-grained per-dataset roles, full audit log UI** — invitation/reset links are shown once for manual out-of-band delivery; roles are global; no SSO, MFA, SCIM, billing or compliance dashboard.
7. **Browser-native recording/streaming pipeline, live voiceover tooling and content management** — the delivered video scripts are reusable local automation; no LMS, CDN, analytics or auto-caption service is included.
8. **Full external model zoo** — local VideoJev-4B and cloud Gemini are integrated. Adding another model requires implementing/registering an adapter and a benchmark runner branch per the contract; arbitrary third-party weights are not bundled or auto-downloaded.

## 4. Handover notes

- Branch `feat/post-beta-rc1` → merged to `main`; see final release report for commit SHA, CI and local DB migration (`a3d5c7e9b1f2`).
- Every teammate must be able to run the live demo on their machine (`scripts/vlm.ps1` / `scripts/vlm.sh`, or WSL API+worker) because a pre-recorded video is a backup, not a guarantee it will be played. The Jan 12 presentation should split speaking parts across the team and explain the algorithm/VLM pipeline, not just UI.
- References: `docs/ACCEPTANCE_TEST_PLAN_2026-12.md`, `docs/ACCEPTANCE_TEST_REPORT_2026-12.md`, `docs/KPI_AND_PIPELINE_SLIDES_JAN8.md`, `docs/BENCHMARK_ADAPTER_CONTRACT.md`.


Reference: [Acceptance Test Plan](ACCEPTANCE_TEST_PLAN_2026-12.md).


Reference: [Benchmark Adapter Evaluation Contract](BENCHMARK_ADAPTER_CONTRACT.md).
