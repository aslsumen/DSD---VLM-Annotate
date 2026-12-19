# Sprint 4 Review — evidence-based reconstruction

**Sprint:** 4 (2026-11-30 → 2026-12-13) · **Review written:** 2026-12-19 from git/evidence
**Type:** archival static presentation source → Markdown (PPTX not generated); blueprint `presentations/source/04-alpha-05-beta-archive-outlines.md`

> No Sprint 4 review meeting minutes, attendance or Beta presentation/upload confirmation exist in the repository. No
> December 18 Zoom/Teams transcript or minutes was found on disk during the 2026-12-19 audit; customer items here come
> only from recorded written decisions (`docs/customer/CUSTOMER_DECISIONS.md`, `REVIEW_API_CONTRACT.md`, requirements).
> The 2-hour inactivity rule had a recorded plan to go to the customer on Dec 18; **no confirmation message is stored**,
> so customer acceptance of that specific rule remains UNVERIFIED.

## 1. Sprint goal and Beta gate

From the Sprint 4 plan/week 06–07: deliver a testable integrated Beta by **2026-12-13** — real video ingestion,
asynchronous candidate processing, persistent project/dataset/search/candidate data, review UI, independent annotations,
dataset-scoped exports — and prepare the Beta presentation for **2026-12-15** (upload 2026-12-14).

## 2. Delivered increment (verified commits/tests/evidence)

| Item | Evidence | State |
|---|---|---|
| Reversible review decisions | `1a4cdf0`; `test_review_reversible.py` | Done |
| Independent per-reviewer annotations, ownership, ETag/412 and annotation clocks | `1614fc9` (#97), migrations `e7c1a4d9b2f6`, `f3c8b1a6d4e2`, `b9e4d2c6a7f1`; `test_review_ownership.py`, `test_independent_annotations.py`, `test_review_integrity_migration.py`, `test_security_matrix.py` | Done (2026-12-13/18; browser QA later) |
| Session refresh rotation + reset API/UI links | `ee3e9a2` (#95); migration `f2a7b3c9d1e4`; later `d69864f` fixes; `test_auth_refresh_reset.py`, `test_password_reset_links.py` | Done; self-service request later returns 501 (no mail) |
| Dataset-scoped exports, formats, rejection polarity, privacy | `test_dataset_export.py`, `test_export_formats.py`, `test_export_openlabel.py`; real ZIPs in `eval_results/demo_bundle/`; 2026-12-18 `d69864f` completion | Done; all reviewed candidates exported (rejected as negative) |
| Progress across every engine phase, cancel/retry/restart, candidate paging/thumbnails/member removal | `c37c1f8`, `c2273e3`, PRs #79/#88 etc.; current `test_searches.py`, `test_job_stages.py`, `test_phase4_progress_controls.py` | Done; later browser QA |
| CI workflows (backend/frontend) and QA operator evidence | `9a1bdb2` (12-12); `.github/workflows/`; `docs/evidence/` | Implemented; actual GitHub run status verified after remediation push |
| Gemini prompt refinement + cloud adapter; real model audit + 40 s GPU smoke (Session 3, after Beta) | `e955e3e`; `eval_results/gemini_model_audit.json`; `docs/evidence/smoke-videojev-real-20261218.log` | Landed after Sprint 4 close; not Sprint-4 completion evidence |
| Admin Benchmarks, Verifier placeholder, preflight QA, demo video (Session 3, after Beta) | `29eb007`, `36318a2`, `be5be78` (all 2026-12-18) | Landed in Sprint 5; clearly not claimed as Sprint 4 output |

## 3. Not delivered / unverified

- **Beta presentation deck/source/upload** and Beta presentation attendance/feedback: **MISSING / UNVERIFIED**. No deck in
  `presentations/`; checklist unchecked. Archive outline now available; not a delivered presentation.
- **Sprint 4 retrospective**: was missing; evidence-based Markdown created 2026-12-19. No team sentiment recorded.
- **Dec 18 customer feedback/transcript:** absent; cannot claim feedback received. Written decisions stop at the
  recorded 4/10 Dec items. `long_10min` stress, real GPU smoke and 34-model audit were performed 2026-12-18 in Session 3.
- **20/30-minute GPU validation and 53-video rerun:** not done (also not done in Sprint 3). The 2026-12-04 held-out result
  is a stored historical reference only.
- **Capacity, hours, supervisor access, guideline compliance:** PENDING TEAM CONFIRMATION.

## 4. Verdict at Beta gate

**Testable integrated Beta: YES** in the repository at 2026-12-13 with strong automated/operator evidence for that period
(CI workflows added; session/review/export tests). **Course Beta presentation package: NO / UNVERIFIED** — deck, upload
evidence and Sprint 4 retro were missing. Session-3 work (after the Beta date) hardened and extended the product; the
current release state is documented in `ACCEPTANCE_TEST_REPORT_2026-12.md`.
