# Sprint 4 Retrospective — evidence-based reconstruction

**Sprint:** 4 (2026-11-30 → 2026-12-13) · **Retro written:** 2026-12-19 from repository facts
**Type:** archival presentation source → Markdown (PPTX not generated); no retrospective meeting, team sentiment or attendance is recorded.

## 1. What went well (verifiable)

| Observation | Evidence |
|---|---|
| Review integrity became a real tested contract: reversible decisions, per-reviewer ownership, ETag/412/409 and clocks | `1a4cdf0`, `1614fc9`, migrations/tests `test_review_*`, `test_independent_annotations.py` |
| Auth lifecycle strengthened: refresh rotation, password-reset single-use links, inactivity (2 h) | `ee3e9a2`, later `d69864f`, `095a851`; `test_auth_refresh_reset.py`, `test_session_inactivity.py` |
| Export capability broadened and verified on real ZIPs (OpenLABEL + ActivityNet JSON + THUMOS CSV, negative polarity) | exports in `eval_results/demo_bundle/precomputed_real_results/exports/`, `test_export_formats.py`; privacy inspection 2026-12-19 |
| CI and evidence discipline improved | `.github/workflows/backend-ci.yml` (Alembic+pytest), frontend CI; QA/operator evidence Dec 11–13 |
| Gemini refinement/cloud adapter and held-out scorer research landed | `e955e3e`, `e03c083`, `70639be` (4 Dec); 53-video archive `2026-12-04/heldout.json` |

## 2. What did not go well

| Problem | Evidence | Impact |
|---|---|---|
| Beta deck, upload and Sprint 4 retro missing; Sprint 3 artifacts also absent | `presentations/` has no Alpha/Beta deck; register stale; no minutes | Course presentation evidence unverified; accumulated compliance debt |
| No Dec 18 transcript/feedback recorded; rule confirmation not stored | Audit found no Zoom/Teams transcript on disk; 2 h rule noted as "goes to customer Dec 18" without reply | Cannot claim customer sign-off on the 2 h rule or late feedback |
| Security posture weaker than messaging | Audit found default auth off, anonymous legacy project routes under auth, public docs/paths, no rate limit | Required 2026-12-19 remediation (`778d5f3`) before any shared/production claim |
| Docs and registers drifted from code | Stale README/test counts/requirements/reset manual found in audit (`7c0d5e3`) | Trust and handover risk; truth pass cost time |
| Evidence hygiene issues | Hardcoded recording password literal, UTF-16/mixed evidence, test temp-tree leak | Fixed `e464e00`; UTF-8/cleanup scans now required |
| Unrealistic scope/time assumptions | 53-video/20–30-min/product footage remained unrun; capacity absent | Must keep historical/partial boundaries visible |

## 3. Root causes

1. Presentation/Scrum deliverables were not placed on the critical path before sprint end.
2. Feature velocity outpaced documentation, security defaults and process evidence.
3. External dependencies (customer availability, course login wall) were not tracked with fallback ownership.
4. Manual/local-only checks produced evidence in inconsistent encodings and with implicit dev defaults.

## 4. Actions and current status (2026-12-19)

| # | Action | Owner (role) | Status |
|---|---|---|---|
| A4-1 | Produce Beta deck + upload evidence; record Sprint 4 review/retro | Scrum Master / team | **OPEN** — S4 reports now Markdown; Beta blueprint exists; deck/upload PENDING HUMAN ACTION |
| A4-2 | Review auth boundary and production defaults | Security/backend lead | **DONE code** (`778d5f3`): fail-closed auth, legacy gating, metadata, rate limits, headers, Vite 7.3.8; evidence in `audit-remediation-*` |
| A4-3 | Reconcile docs/registers against code and evidence | Documentation owner | **DONE Markdown** (`7c0d5e3` + this commit); upload confirmations still human |
| A4-4 | Fix test/evidence hygiene | QA/backend | **DONE** (`e464e00`): conftest dispose+cleanup, ephemeral password, UTF-8 logs |
| A4-5 | Record capacity, names, supervisor access, course guidelines | Product Owner / Scrum Master | **OPEN / PENDING TEAM CONFIRMATION** |
| A4-6 | Keep honest model boundaries; decide baseline vs improved and full rerun at Jan 8 | ML lead + Gordan | **OPEN** — Jan 8 decision; no GPU reruns claimed |

## 5. Experiment for Sprint 5

Two-person checks on every deadline artifact: (a) author produces Markdown evidence + slide blueprint, (b) reviewer
assembles/checks PPTX and records human upload confirmation in the single register. First trial: Acceptance Test Plan
(blueprint `06-...`) due Dec 25. Team adoption is PENDING HUMAN CONFIRMATION.
