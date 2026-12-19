# Sprint Backlog — Sprint 5 (2026-12-14 → 2026-12-27)

**Type:** living artifact (Markdown; refreshed 2026-12-19) · **Owner:** Scrum Master (role placeholder — names PENDING TEAM CONFIRMATION)
**Sprint goal:** *Deliver the audit-remediated release candidate on `main`, protect the 2026-12-25 Acceptance Test Plan upload, finish the testable MVP and holiday-aware acceptance preparation, and reach the 2026-12-27 MVP gate with honest evidence.*

**Capacity:** **PENDING TEAM CONFIRMATION** — no per-person availability or hours are supplied in the repository. Story points are provisional relative estimates, not measured team velocity. Public holidays/availability (e.g. 25 Dec, 1 Jan, 6 Jan) are **not assumed as working time**; the dates below state real deadlines and planned async/sync options. No meeting attendance is claimed.

## 1. Fixed dates / milestones in and after Sprint 5

| Date | Event | Owner / audience | Status in repo |
|---|---|---|---|
| 2026-12-14 | Sprint 5 starts; Beta deck upload deadline (Dec 14) / Beta presentation Dec 15 | Team | Beta deck/upload **PENDING HUMAN UPLOAD CONFIRMATION**; no upload recorded |
| 2026-12-18 | Session-3 delivery: Benchmarks, Verifier placeholder, evidence, subtitle video; live DB backup/upgrade to `a3d5c7e9b1f2` | Team | **DONE in repo**; merged `main` `1896816` |
| 2026-12-19 | Independent audit + remediation (security/hygiene/docs/deliverables) | Release/QA | Branch `fix/audit-remediation`; fresh Phase-5 evidence; merge/push report |
| **2026-12-21 10:30–11:30** | Acceptance Test Plan review/team walkthrough | DSD team | Plan Markdown + 10-slide blueprint ready; meeting attendance **not recorded** |
| **2026-12-25 23:59** | **Acceptance Test Plan upload deadline** (static slides) | QA/Scrum Master | Markdown plan + blueprint exist; **PPTX not generated; upload PENDING HUMAN UPLOAD CONFIRMATION** |
| **2026-12-27** | **Sprint 5 close / testable MVP gate** | Team + supervisor | In progress; acceptance/status evidence in report |
| **2026-12-28** | Async Sprint 5 retrospective on WhatsApp; Sprint 6 begins | Team | Planned; attendance not assumed |
| 2027-01-04 23:59 | Acceptance Test Report upload | QA | Markdown report + blueprint exist; PPTX/upload pending |
| 2027-01-08 | Check-in with Gordan | Team + Gordan | Planned; confirm default preset (baseline vs improved), 53-video/20–30-min/24 GB boundary, Jan-12 demo/logistics |
| 2027-01-10 | Sprint 6 / testable release candidate gate | Team | Planned |
| 2027-01-11 23:59 | Final presentation upload deadline | All owners | Planned |
| 2027-01-12 | Final presentation (live demo + video backup) | Team | Planned; split speaking parts, rehearse on own laptops |
| 2027-01-17 23:59 | Final product/source, installation docs, ≤20-page Final Report | All owners | Planned; `docs/FINAL_REPORT.md` not yet drafted |
## 2. Selected Sprint 5 tasks (evidence-linked)

| ID | Task | Refs | Est. SP | Owner (role) | Status 2026-12-19 | Evidence / next action |
|---|---|---|---:|---|---|---|
| S5-01 | Beta/Alpha/Sprint3-4 archive decks and upload confirmations | D-07..D-10 | 3 | Scrum Master | **OPEN — PENDING HUMAN ACTION** | `presentations/source/04-alpha-05-beta-archive-outlines.md`; confirm what was previously uploaded; assemble/deploy archive decks if required |
| S5-02 | Acceptance Test Plan (final, slides + upload) | D-10, A1–A27 | 5 | QA + Scrum Master | **PARTIAL — Markdown/blueprint complete; PPTX/upload pending** | `docs/ACCEPTANCE_TEST_PLAN_2026-12.md`, `presentations/source/06-acceptance-test-plan-slides.md`; review Dec 21; upload Dec 25 |
| S5-03 | Admin Benchmarks tab/API + committed snapshot + contract | A24 | 3 | Backend/Frontend | **DONE 2026-12-18** | `29eb007`; `test_admin_benchmarks.py`, `benchmarks.test.ts`, preflight screenshots |
| S5-04 | Verifier architectural placeholder (no role/workflow) | A25 | 1 | Backend/UX | **DONE 2026-12-18** | `pipeline.py` hook, `verifier.ts`, Export/Dataset notes; tests/docs |
| S5-05 | Preflight visual audit, benchmark float fix, evidence | A27 | 3 | QA/Frontend | **DONE 2026-12-18; fresh 2026-12-19 audit run** | `36318a2`; 14 checks/25 screenshots; fresh `audit-remediation-preflight-20261219.json`, `eval_results/preflight_visual_qa_audit/` |
| S5-06 | Subtitled demo video pipeline + 3 deliverables + SRT + QA frames | A26 | 3 | QA/video | **DONE 2026-12-18 (not re-recorded in remediation)** | `be5be78`; gitignored `eval_results/demo_video/` verified hashes/durations/SRT |
| S5-07 | Independent audit remediation: fail-closed auth, legacy route gating, metadata/headers/rate limits, reset-501, adapter honesty | audit findings | 8 | Security/backend | **DONE in code/tests (`778d5f3`)** | `test_security_matrix.py`, `test_rate_limit.py`; fresh isolated probes in `audit-remediation-*` |
| S5-08 | Vite 7.3.7 → 7.3.8 (Dependabot #36) + lockfile/build | audit finding | 1 | Frontend | **DONE (`778d5f3`)** | `package.json`/lock; `npm test` 323; `npm run build`; `npm audit` 0 at upgrade; confirm GitHub alert closed after push |
| S5-09 | Hygiene: test temp cleanup, ephemeral demo password, clean UTF-8 evidence | audit findings | 2 | QA/backend | **DONE (`e464e00`)** | conftest dispose+cleanup, `node --check`; UTF-8 scan |
| S5-10 | Documentation truth pass | audit findings | 3 | Documentation owner | **DONE (`7c0d5e3`)** | README, TEST_PLAN v2.0, INSTALLATION_MANUAL, REQUIREMENTS v1.4, FINAL_SCOPE, API_CONTRACTS, RELEASE_NOTES, LOG, report |
| S5-11 | Missing Scrum/evidence Markdown: Week 04 final/06–08, Sprint 3/4 reviews+retros, refreshed backlogs/burndown, registers | roadmap Weeks 6–8, audit | 3 | Scrum Master | **DONE as Markdown (this commit)**; human review/upload pending | Files under `docs/weekly-reports`, `docs/sprint-reviews`, `docs/retrospectives`, `docs/course`, `presentations/source` |
| S5-12 | Fresh final-tree verification, cleanup, security/binary/UTF-8 scan, push/merge, CI/Dependabot status | release gate | 3 | QA/release | **IN PROGRESS → completed in Phase 5** | `docs/evidence/audit-remediation-*`; final report |
| S5-13 | Optional live-Gemini smoke if key/network available; decide boundary for GPU reruns | A1–A4/A20 | 2 | ML/QA | **OPT-IN / NOT REQUIRED**; report honest pass/fail/skip | Never substitute for offline gates; 20/30-min & 53-video rerun remain outside this sprint unless team/Gordan requests a GPU window |
| S5-14 | Sprint 5 retro (async 2026-12-28) + Sprint 6 planning | D-09 | 1 | Scrum Master | **PLANNED after close** | Team sentiment/attendance must come from real team, not harness |
| S5-15 | Confirm names, capacity, supervisor access, official guidelines | R-01/R-12 | 1 | Product Owner | **OPEN / PENDING TEAM CONFIRMATION** | Human action; not verifiable in repo |

## 3. Explicitly not in Sprint 5 scope

Full 53-video held-out GPU rerun, 20/30-minute GPU runs, product-footage accuracy study, AWS/managed deployment/TLS,
mail transport, existing-user deactivation/role changes (`USR-7`), full Verifier workflow, 50-video assignment
scheduler. No such claims are made; Jan 8 check-in decides whether a GPU window is required for Jan 10–17.
