# Product Backlog — living (refreshed 2026-12-19)

**Type:** living artifact · **Owner:** Product Owner (role placeholder; team names PENDING TEAM CONFIRMATION)
**Access:** versioned in Git. Supervisor read access is **PENDING HUMAN CONFIRMATION** (`R-12`).
**Scope baseline:** [`FINAL_MVP_SCOPE_AND_FUTURE_WORK.md`](FINAL_MVP_SCOPE_AND_FUTURE_WORK.md) + [`REQUIREMENTS.md`](REQUIREMENTS.md) v1.4.
**Priority:** M / S / C (Must/Should/Could). Estimates are **not** recorded as team velocity; no capacity has been supplied.
**History:** the detailed November Sprint-2 backlog table remains in git history at `1896816`; this refreshed version reflects the verified post-Beta RC and 2026-12-19 audit remediation.

## 1. Epic status at 2026-12-19

| Epic | Goal | Status | Evidence / residual |
|---|---|---|---|
| E1 Foundation & configuration | Migrations, settings, adapters, CLI | **Done** | 15 migrations, head `a3d5c7e9b1f2`; fail-closed config; `test_cli_and_paths.py`, Alembic clean |
| E2 Media pipeline | Upload validation/probe, range streaming, storage/GC | **Done** | `test_api_videos.py`, `test_storage*.py`, `smoke_e2e` 26/26; signed media cookie for sessions |
| E3 Async processing & searches | Queue/worker/leases, fan-out, progress, cancel/restart, idempotency | **Done** | `test_searches.py`, `test_job_stages.py`, `test_lease.py`, `test_worker.py`, `test_phase4_progress_controls.py`; polling only (no SSE) |
| E4 Review & independent annotations | Frame-accurate review, reversible decisions, per-reviewer ownership/clocks, ETag/412, mobile | **Done** | `test_review_ownership.py`, `test_independent_annotations.py`, `test_frame_review_api.py`, browser QA; mobile emulated 390×844 only |
| E5 Exports | OpenLABEL 1.0.0 primary + ActivityNet JSON + THUMOS CSV, polarity, privacy, latest decision | **Done** | Export tests and ZIP inspection cover accepted candidates by default, optional negatives and optional unreviewed rows (EXP-1/EXP-2) |
| E6 Real VLM inference | VideoJev-4B real GPU adapter + audit/benchmark harness | **Done for local sample; full-scale validation partial** | 40 s real smoke, matched real clips, `long_10min`; historical 53-video 2026-12-04; no product-footage/20–30-min rerun; baseline vs improved OPEN |
| E7 Accounts, access, security | Roles, invitations, sessions, refresh/reset links, 2 h inactivity, lockout, fail-closed boundary, rate limits | **Done for MVP baseline; some Should/self-service deferred** | `test_auth*`, `test_security_matrix.py`, `test_rate_limit.py`; no mail transport; USR-7 deferral; self-service request 501 by default |
| E8 Hardening & operations | Security headers, path redaction, docs policy, dependency fix, CI | **Done baseline; production deployment deferred** | `778d5f3`; Vite 7.3.8; backend/frontend CI; no Docker/TLS/managed deployment; in-process limiter only |
| E9 Optional / future | Multi-model UI, active learning, tracking, semantic search, summaries/tags | **Deferred** | Out of MVP scope |
| E10 Admin Benchmarks & evaluation | Benchmarks tab/API, snapshot, KPI harness, adapter contract, Verifier placeholder | **Done** | `test_admin_benchmarks.py`, `benchmarks.test.ts`, preflight; Verifier is architectural placeholder only |
| E11 Course delivery & process | Weekly reports, reviews/retros, backlogs, burndown, registers, decks/uploads | **In progress — Markdown evidence prepared; human PPTX/upload actions pending** | `docs/weekly-reports/*` (01–08), Sprint 3/4 reports, registers, `presentations/source/*`; uploads PENDING HUMAN CONFIRMATION |

## 2. Open / residual backlog items (post-remediation)

| ID | Prio | Item | Status | Owner / next action |
|---|---|---|---|---|
| PB-A01 | M | Acceptance Test Plan PPTX assembly + Dec 21 review + Dec 25 upload + register confirmation | **OPEN** | QA/Scrum Master: build from `presentations/source/06-...`; upload; record confirmation |
| PB-A02 | M | Confirm past Vision/Requirements/Status/Alpha/Beta uploads; assemble archive decks if needed | **OPEN** | Scrum Master/team: use `presentations/source/04-...`; update register |
| PB-A03 | M | Sprint 5 close / MVP gate; async Sprint 5 retro Dec 28; Sprint 6 backlog | **OPEN (planned)** | Team; no attendance assumed |
| PB-A04 | M | Acceptance Test Report PPTX by Jan 4; final deck upload Jan 11; final presentation Jan 12 | **OPEN (planned)** | QA/team; blueprint `07-...`; record human uploads |
| PB-A05 | M | Final Report ≤20 pages + final installation package by Jan 17 | **NOT STARTED** | All owners; `docs/FINAL_REPORT.md` to create; use existing evidence/limitations |
| PB-A06 | M | Confirm capacity, names, supervisor access, official guidelines | **OPEN / PENDING TEAM CONFIRMATION** | Product Owner/Scrum Master |
| PB-A07 | S | Email transport for invitations/password reset (replace manual out-of-band links) | **DONE (2026-12-22)** | SMTP to the customer's server, off by default; `test_email_delivery.py`, browser QA `--email`; without configuration the reset request still returns 501 |
| PB-A08 | S | Existing-user deactivation/reactivation and role changes (`USR-7`) | **DONE (2026-12-21)** | `PATCH /auth/users/{id}` + Users page; `test_user_management.py`, `users.test.ts`, browser QA `--dataset-ui` |
| PB-A09 | S | Shared/distributed rate limiting and production deployment (TLS, managed infra) | **DEFERRED** | Local MVP uses per-process limiter and local SQLite; NFR-8 production review open |
| PB-A10 | M | Decide baseline vs improved default with evidence; decide 53-video/20–30-min rerun window | **OPEN — Jan 8 Gordan check-in** | ML lead + Gordan; keep 2026-12-04 historical label until a real rerun occurs |
| PB-A11 | S | Product-footage validation, physical mobile/multi-browser certification, ≥20-video UI scale | **DEFERRED / PARTIAL** | Evidence boundaries in `ACCEPTANCE_TEST_REPORT_2026-12.md` |
| PB-A12 | C | Full Verifier role/conflict UI; 50-video assignment scheduler; AWS hosting; summaries/tags/semantic search | **DEFERRED** | Explicitly out of MVP in `FINAL_MVP_SCOPE_AND_FUTURE_WORK.md` |
| PB-A13 | S | Strict user-interaction inactivity expiry (`NFR-13`) | **OPEN** | Distinguish user interaction from background polling so unattended sessions expire; verify polling screens and preserve unsaved review drafts |

## 3. Backlog hygiene

The backlog is refreshed from verified code/tests and current course deadlines. No story-point velocity or team
availability is fabricated; capacity remains PENDING TEAM CONFIRMATION. When a human confirms an upload or a team
meeting, record it in `docs/course/DSD_DELIVERABLES_REGISTER.md` / meeting minutes rather than treating a local file as
evidence of submission.
