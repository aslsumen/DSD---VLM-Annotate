# Alpha / Beta / Sprint 3–4 Archive Deck Outlines (Markdown only)

**Status:** historical reconstruction for course-record completeness, written 2026-12-19 from git history and stored
evidence. **No Alpha or Beta deck existed in the repository before this remediation; these outlines do not claim the
presentations occurred or were uploaded.** No PPTX/PDF is generated here. Assemble only if the team/course requires
archive decks; record any human upload confirmation in `docs/course/DSD_DELIVERABLES_REGISTER.md`.
**Related evidence-based reports:** `docs/weekly-reports/week-04..08.md`, `docs/sprint-reviews/sprint-03.md`/
`sprint-04.md`, `docs/retrospectives/sprint-03.md`/`sprint-04.md`; evidence `docs/evidence/`; `IMPLEMENTATION_LOG.md`.

## A. Alpha deck outline (~7 slides, for 2026-12-01 Alpha presentation archive)

1. **Title** — VLM Annotate Alpha prototype, DSD 2026/27, Sprint 3 (2026-11-16 → 11-29). Label as archival reconstruction; state real date/owner confirmation pending.
2. **Problem & goal** — long single-view video → verifiable temporal action dataset; AI proposes, humans decide; Alpha goal: sign-in/roles, datasets, prompt fan-out search, review, OpenLABEL export.
3. **What is real vs mock** — explicit mock adapter default (synthetic intervals labelled), real VideoJev-4B engine/adapter integrated for optional WSL2 GPU worker; Gemini optional; no accuracy claim on product footage; 2026-12-04 53-video run is later historical reference.
4. **Architecture/workflow** — FastAPI API + separate worker/queue + React SPA + SQLite/local storage; datasets → searches → fan-out jobs → candidates → review → ZIP; migrations `d03f1c4ffd30`, `e5b9c3d7a2f1` etc.; cite `ARCHITECTURE.md`, `ADR-0001`, `ADR-0007`.
5. **Sprint 3 delivered increment** — actual commits/PRs: auth/datasets (`fd73a94`), Search/SearchVideo (`acc2ead`, `e045196`), search progress/cancel/retry (`c37c1f8`, `1503292`), OpenLABEL 1.0.0 (`3db2481`), one-command start/admin CLI (`7135f03`); cite 203 passed/1 failing on 2026-11-30 in `week-05.md` as date-specific, not current.
6. **Known gaps at Alpha** — frontend login/dataset/search cutover incomplete; refresh/reset and dataset-scoped exports not yet; Alpha deck/upload missing; no 10–30 min validation; capacity/access/guidelines pending. Label honestly.
7. **Next → Beta** — Sprint 4 plan: UI cutover, independent review integrity, sessions/reset, exports, CI, QA/operator evidence. Reference `SPRINT_BACKLOG_SPRINT3.md`, `week-05.md`.

## B. Beta deck outline (~9 slides, for 2026-12-15 Beta presentation archive)

1. **Title** — VLM Annotate Beta (integrated testable beta), Sprint 4 close; archival reconstruction; attendance/upload unverified.
2. **From Alpha to Beta** — what changed: session refresh/reset (`ee3e9a2`), independent reviewer ownership/conditional writes (`1a4cdf0`, `1614fc9`), dataset exports/formats, paging/thumbnails/member removal, staged progress/cancel/restart, CI (`.github/workflows`).
3. **Workflow demo path** — sign in → dataset → upload → search → progress → review → export; use screenshots only from real app; label mock vs real; no invented UI.
4. **Independent review & concurrency** — per `(candidate, reviewer)` rows, annotation clocks, ETag/If-Match 412, own-only projection, latest-reviewed export consolidation; tests `test_review_ownership.py`, `test_independent_annotations.py`, `test_review_integrity_migration.py`.
5. **Exports & privacy** — OpenLABEL 1.0.0 primary + ActivityNet-style JSON + THUMOS CSV; rejected candidates as negatives; optional unreviewed; no reviewer account identifiers; note free-text note handling; real ZIP examples in `eval_results/demo_bundle/precomputed_real_results/exports/`.
6. **Real model evidence** — 40 s real smoke (Dec 18, later than Beta) 197.5 s; matched clips 40/20/30 s; audited Gemini models; 2026-12-04 53-video historical coverage 0.903/0.895; explicit boundaries (no 20/30-min, no rerun).
7. **Verification at Beta** — CI workflows; backend/frontend/operator evidence; browser QA; specific date testing vs later Session-3 counts; do not present 2026-12-19 numbers as measured Dec 13.
8. **Known gaps at Beta** — Beta deck/upload missing; Alpha deck/S3 retro missing; no capacity/supervisor access; full GPU rerun/product footage absent; docs register stale. State fixes/plans.
9. **Next → RC/acceptance** — Session-3 work (Admin Benchmarks, Verifier placeholder, preflight, video, audit remediation); acceptance plan Dec 25; report Jan 4; final Jan 12/17.

## C. Sprint 3 review + retrospective archive outline (~5 + 4 slides)

- **Review (5):** 1 Title/Sprint goal; 2 Delivered increment table (auth/datasets/search/OpenLABEL/one-command start/engine); 3 Not delivered (Alpha deck/upload/feedback, UI cutover, refresh/reset, dataset export, independent review, 10–30-min); 4 Evidence/limits (commits, tests dated; distinguish later work); 5 Verdict: technical prototype present, course Alpha package incomplete/unverified.
- **Retro (4):** 1 What went well (vertical slice, lifecycle hardening, engine/KPI research, packaging); 2 What didn't (missing deck/gate evidence, scope churn, UI lag, no capacity/guidelines); 3 Root causes/actions A3-1..A3-6 with status at 2026-12-19; 4 Experiment: plan deck/retro production as a sprint-exit deliverable (human adoption pending).
- Use source `docs/sprint-reviews/sprint-03.md`, `docs/retrospectives/sprint-03.md`.

## D. Sprint 4 review + retrospective archive outline (~5 + 4 slides)

- **Review (5):** 1 Title/Beta goal & gate; 2 Delivered increment (refresh/reset, review ownership/412, formats/polarity, paging/thumbnails/member removal, CI, operator QA); 3 Not delivered/unverified (Beta deck/upload, S4 retro, Dec18 transcript/confirmation, full GPU/20–30-min, capacity); 4 Verification state (CI/evidence dates; Session-3 work clearly after close); 5 Verdict: testable Beta yes; course presentation package incomplete/unverified.
- **Retro (4):** 1 What went well (review contract, auth lifecycle, exports, CI/evidence); 2 What didn't (missing Beta artifacts/transcript, security defaults, doc drift, evidence hygiene); 3 Root causes & actions A4-1..A4-6 with remediation status (778d5f3/e464e00/7c0d5e3); 4 Experiment: two-person check for deadlines, first trial Acceptance Plan Dec 25.
- Use source `docs/sprint-reviews/sprint-04.md`, `docs/retrospectives/sprint-04.md`.

> **Assembly note:** these are archive outlines only. A deck cannot retroactively prove a presentation or upload
> happened; leave attendance/upload fields truthfully `UNVERIFIED` / `PENDING HUMAN CONFIRMATION` unless a human
> supplies the evidence. Never paste future Session-3 results into a historical Sprint 3/4 deck without dating them.
