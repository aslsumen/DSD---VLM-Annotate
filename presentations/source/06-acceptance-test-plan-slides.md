# Acceptance Test Plan — Slide-by-Slide Blueprint (10 slides, 16:9)

**Purpose:** assemble the **D-10 Acceptance Test Plan** PPTX in 15–20 minutes for the **Mon 2026-12-21 10:30–11:30**
team review, then upload by **2026-12-25 23:59**. No PPTX is generated in this repository by the remediation.
**Source documents:** `docs/ACCEPTANCE_TEST_PLAN_2026-12.md` (full plan), `docs/REQUIREMENTS.md` v1.4,
`docs/ACCEPTANCE_TEST_REPORT_2026-12.md` (executed evidence already available), `docs/evidence/`.
**Design:** clean 16:9, dark-blue/white or team template, title every slide, footer `VLM Annotate · Acceptance Test Plan · DSD 2026/27 · <slide no>`, facts only. Replace no evidence with estimates. **Do not mark any upload/submission as done.**

---

## Slide 1 — Title
- **Title:** Acceptance Test Plan — VLM Annotate
- **Subtitle:** Post-Beta release candidate · DSD 2026/27 · 18–19 December 2026
- **Content:** Team roles / owner placeholders (names PENDING TEAM CONFIRMATION); Reviewer: supervisor/customer evaluators; version 1.0 for Dec 25 submission.
- **Visual:** product wordmark or clean `eval_results/preflight_visual_qa/...` review screenshot (no mock label cropped out).
- **Speaker notes:** This plan states how the delivered self-hosted MVP will be accepted; the executed evidence is the separate Acceptance Test Report.

## Slide 2 — Scope, users and what is deliberately out of scope
- **Title:** What we will accept — and what we will not claim
- **Bullets:** Three global roles: Administrator, Dataset Administrator, Annotator; dataset-scoped access + independent per-reviewer annotations. End-to-end workflow: auth → dataset/video → search → review → export. Benchmarks/Verifier placeholder boundaries.
- **Table (2 columns):** **In scope for MVP acceptance:** local self-hosted API+worker+UI, SQLite/local storage, mock + optional Gemini + WSL2 VideoJev-4B, OpenLABEL/ActivityNet/THUMOS exports, privacy. **Out of scope / deferred:** AWS hosting/TLS, mail transport, existing-user deactivation/role change (`USR-7`), full Verifier UI, 50-video scheduler, arbitrary model zoo.
- **Visual:** simple four-box workflow (Upload → Async search → Human review → Export).
- **Speaker notes:** Explicitly separate MVP from future work; reference `FINAL_MVP_SCOPE_AND_FUTURE_WORK.md`.

## Slide 3 — Roles, responsibilities and entry/exit criteria
- **Title:** Who owns what, and when acceptance passes
- **Table:** Role | Owner | Responsibility: QA/test lead; Product/requirements owner (Judith); Backend/security owner (Antonio); Model/algorithm owner (DSD team, rotating); Frontend/UX owner; Supervisor/customer evaluators. Fill real names only if confirmed at meeting.
- **Entry criteria:** clean release SHA; isolated test data; dependencies present; DB backup/migrations ready; no open blocker/critical defect.
- **Exit criteria:** all mandatory cases PASS or explicitly PARTIAL/BLOCKED with owner; zero open critical/high defects in tested scope; evidence index complete; no unrecorded upload claimed.
- **Speaker notes:** Ask the team to confirm owners/capacity (currently PENDING TEAM CONFIRMATION) and public-holiday availability.

## Slide 4 — Requirement-to-test traceability (1/2): core workflow & security
- **Title:** Every Must requirement maps to a concrete test and evidence
- **Table (columns: Requirement → Test/evidence → Status target):** USR-1..5 auth/roles/invitations → `test_auth*`, `test_security_matrix.py`; DS-1..5 datasets/uploads/30-min → `test_datasets.py`, `test_validate*`, real upload smoke; PR-1/DET-2..4 search/background/progress/confidence → `test_searches.py`, `test_job_stages.py`, browser QA; REV-1..5 review/frame controls/reversible/independent/ETag → `test_review_*`, `test_frames.py`, browser QA; EXP-1/2 export formats/polarity/privacy → `test_export_*`, real ZIP inspection; NFR-8/11..14 security, hashing, logout, inactivity, lockout → `test_security_matrix.py`, `test_auth*`, `test_rate_limit.py`.
- **Visual:** compact traceability matrix; point to full matrix in `docs/ACCEPTANCE_TEST_PLAN_2026-12.md` §4.
- **Speaker notes:** Highlight the new fail-closed role matrix and rate limiter; don't read every row aloud.

## Slide 5 — Requirement-to-test traceability (2/2): model, KPI and operational boundaries
- **Title:** Real-model claims are tested with explicit limits
- **Table:** DET-1/ENG real VideoJev → engine unit tests + real 40 s smoke + matched real clips + 600 s `long_10min`; Gemini → audited 34-model report + cached real refined prompts + opt-in live tests; NFR-3/5/6 KPIs/model swap → `docs/benchmarks/latest_benchmarks_summary.json`, `kpi_benchmark_v1`; NFR-1/2/4/10 browsers/mobile/HD/clean install → Chromium desktop + 390×844 emulation, Windows/WSL2 docs, clean-machine checklist; NFR-7/9 paging/restart → `test_searches.py`, `test_phase4_progress_controls.py`.
- **Callout (amber):** Full 53-video held-out rerun and 20/30-minute GPU runs are **not executed**; 2026-12-04 is a labelled historical reference. Product-footage accuracy is not claimed.
- **Speaker notes:** State the honest boundary before anyone asks; propose Jan 8 Gordan decision on whether a full rerun window is required.

## Slide 6 — Multi-user, security and state scenarios
- **Title:** High-risk scenarios we will actively test
- **Table (Scenario | Expected result | Evidence):**
  - Anonymous / annotator / dataset-admin / non-member / admin across datasets, searches, candidates, jobs, exports, legacy `/projects*`, `/adapters`, `/system/media` → 401/403/404/200 per matrix; no anonymous legacy access; `test_security_matrix.py`.
  - Two reviewers on same candidate → each sees only own verdict/note; second starts unreviewed; export takes latest `reviewed_at`; browser QA + independent tests.
  - Stale tab saves after other edit/clear → 412 preserves draft; no silent overwrite; Playwright `--beta`/`--review-integrity`, concurrency tests.
  - Login / reset / refine flooding → 429 `RATE_LIMITED` + Retry-After; `test_rate_limit.py`.
  - Password reset request with no mail → 501 `EMAIL_DELIVERY_UNAVAILABLE`; Admin-generated single-use link works once, revokes sessions; browser QA.
  - 2 h inactivity → 401 notice; drafts retained; media-cookie playback works for signed-in users; tests + browser QA.
- **Visual:** small matrix icon/table; optional screenshot of login/reset modal from preflight.
- **Speaker notes:** These are the scenarios most likely to expose security or data-integrity regressions.

## Slide 7 — Real-model, long-video and quality scenarios
- **Title:** What “real AI” evidence means for acceptance
- **Bullets:** Real model path: upload real 40 s clip in WSL2 GPU API+worker → candidate, review, export; 2026-12-18 smoke PASSED (197.5 s, 1 candidate). Matched real GPU sample on 40 s demo + real 20 s cooking + 30 s driving clips; baseline vs improved comparison shows baseline matched/beat improved on this small sample; decision open. `long_10min`: real 600 s API+worker job completed 334.9 s, 0 OOM/failures, 3 candidates. Prior 2026-12-04 53-video held-out: coverage 0.903 cooking / 0.895 driving vs 0.85; driving chance 0.67 (weak over chance); IoU≥0.3 recall 0.863/0.475.
- **Amber callout:** No 20/30-min GPU runs, no 53-video rerun, no product-footage accuracy; historical numbers must stay labelled historical.
- **Speaker notes:** Acceptance tests real workflow and honest evidence, not SOTA; propose whether a full GPU window is needed before Jan 10/17.

## Slide 8 — KPI targets, metrics and reporting rules
- **Title:** How KPIs are scored and what counts as a pass
- **Table (KPI | Definition | Target/rule):** Event Recall@IoU0.3 / @IoU0.5; Coverage (recall KPI; ≥0.85 with CI/chance context); mean temporal IoU; Complete Clip Rate (±2 s both ends); FP@0.3/precision/review load; candidate & review load; latency, RTF, peak VRAM, OOM; matched-sample comparisons; historical vs current labels.
- **Bullets:** Bootstrap 95% CI; report chance/review-load alongside coverage; no cherry-picked single run; timings measured with same instrumentation; every reported number traceable to JSON/CSV under `eval_results/` or committed snapshot.
- **Visual:** tiny bar/table from `KPI_AND_PIPELINE_SLIDES_JAN8.md`; do not invent new values.
- **Speaker notes:** KPI acceptance ≠ full held-out rerun; list PARTIAL/BLOCKED explicitly.

## Slide 9 — Execution schedule, holiday-aware plan and owners
- **Title:** From plan to Jan 17 — realistic, holiday-aware schedule
- **Table (Date | Activity | Owner/audience | Output):**
  - Mon **Dec 21, 10:30–11:30** — review plan/walkthrough — DSD team — final PPTX ready.
  - Dec 21–24 — fast/browser/security/acceptance execution on final `main`; log deviations — QA + backend/frontend owners.
  - **Dec 25, 23:59** — **upload Acceptance Test Plan** (holiday; no working session assumed) — Antonio/QA.
  - **Dec 27** — Sprint 5 close / testable MVP gate — team; **Dec 28** async Sprint 5 retro on WhatsApp.
  - Dec 28–Jan 3 — execute acceptance cases, capture fresh evidence, triage defects — QA/team.
  - **Jan 4, 23:59** — upload Acceptance Test Report — QA; **Jan 8** — Gordan check-in (baseline vs improved, GPU rerun/24 GB boundary); **Jan 11** — final deck upload; **Jan 12** — final presentation; **Jan 17** — final assets/report.
- **Callout:** No work assumed on public holidays/weekends without explicit team confirmation. Team capacity/attendance PENDING TEAM CONFIRMATION.
- **Speaker notes:** Ask for named owners and confirm who can upload on Dec 25 and Jan 4; schedule async checks instead of holiday meetings.

## Slide 10 — Open sign-off questions and decisions requested
- **Title:** What we need agreed today (Dec 21)
- **Decisions/requests:**
  1. Owners/capacity confirmed for Dec 21–Jan 17; who uploads Dec 25 and Jan 4.
  2. Is the tested MVP scope (local self-hosted; same matched real evidence; 53-video/20–30-min not rerun) acceptable for Dec 27 / Jan 4?
  3. Does the reviewer require a full 53-video or 20/30-minute GPU window before sign-off? If yes, book GPU/owner/time; if no, record the boundary as accepted PARTIAL/BLOCKED.
  4. Confirm baseline vs improved default at Jan 8 (current evidence favours **baseline** on real matched clips; prior ablations favour improved recall — do not flip silently).
  5. Confirm `USR-7` (deactivation/role change), email transport and full Verifier remain future work (not acceptance blockers).
- **Closing:** Evidence index path `docs/evidence/`; questions/risks to owners; next gate Dec 25 upload, Dec 27 close.
- **Speaker notes:** Record decisions and owners in the register/meeting notes; do not mark approvals you did not hear.
