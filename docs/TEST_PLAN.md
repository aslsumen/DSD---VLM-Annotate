# Test Plan and Evidence

**Version:** 2.0 · **Date:** 2026-12-19 · **Owner:** QA / release engineering (audit remediation)
**Related:** [REQUIREMENTS.md](REQUIREMENTS.md) · [API_CONTRACTS.md](API_CONTRACTS.md) · [ACCEPTANCE_TEST_PLAN_2026-12.md](ACCEPTANCE_TEST_PLAN_2026-12.md) · [ACCEPTANCE_TEST_REPORT_2026-12.md](ACCEPTANCE_TEST_REPORT_2026-12.md) · evidence in [`docs/evidence/`](evidence/)

This is the current multi-layer verification plan for the post-Beta release candidate. Historical run logs from
Sprint 2/3 remain in `IMPLEMENTATION_LOG.md`; old version-1.0 wording (234 tests, single-layer pytest) is superseded.

## 1. Strategy

| Layer | Scope | Tool / command | Environment |
|---|---|---|---|
| Backend unit + API integration | Validation, timestamp contract, storage/GC, jobs/worker/leases, searches/cancel/restart/progress, review ownership/ETags, independent annotations, exports, auth/RBAC, rate limiting, adapters, Admin Benchmarks | `pytest -q` from `backend/` | Windows root `.venv` (Python 3.14.4, no torch) or CI Python 3.12; isolated temp SQLite/storage |
| Security route matrix | Anonymous / annotator / dataset-admin member / non-member dataset-admin / administrator across datasets, searches, candidates, jobs, exports, admin/users, metadata, docs and legacy `/projects*` | `tests/test_security_matrix.py`, `test_dataset_authz.py`, `test_security.py`, `test_rate_limit.py` | Auth required profile (`auth_client`), plus explicit open profile fixtures |
| Frontend unit | Session lifecycle, independent review UI helpers, frame math, ETags/drafts, streaming/thumbnails, routes, benchmark formatting, export formats | `npm test` (`vitest run`) | Node 24; 27 files / 323 tests as of 2026-12-19 |
| Frontend type/build | Strict TypeScript + Vite production bundle | `npm run build` | Node 24; Vite pinned `7.3.8` (patched; `npm audit` 0 vulnerabilities at upgrade) |
| WSL2 GPU engine | Timebase/VFR, windows/coverage, fusion, hysteresis, resume/cache, OOM, held-out evaluator, KPIs, verify | `video_grounding/.venv/bin/python -m pytest -q video_grounding/tests` | WSL2 Ubuntu, Python 3.12.3, torch 2.8.0+cu128, RTX 4060 Laptop 8 GB |
| Real ffmpeg end-to-end | Synthesise a 2-minute H.264 video; ingest, probe, worker clips, review, export ZIP, inspect archive | `.venv/Scripts/python.exe scripts/smoke_e2e.py` | Isolated temporary DB in explicit open-profile mode; 26/26 checks |
| Real GPU smoke / KPI evidence | 40 s real clip through WSL API+worker; matched real clips; `long_10min` API+worker stress; historical 53-video baseline | `scripts/smoke_videojev.py`, `scripts/benchmark_kpis.py`, `eval_results/` | WSL2 GPU; **not rerun** on 2026-12-19 (evidence retained with dates and limitations) |
| Browser QA | Integration flows under explicit auth-required profile; independent reviewers, stale 412, UX, mobile 390×844, progress/cancel/export, plus visual preflight screenshots | `node frontend/qa/integration.cjs --beta`, `--review-integrity`, `--review-ux`, `node frontend/qa/session2-audit.cjs`, `node frontend/qa/session3_preflight.cjs` | Playwright + installed Chromium; workspace-ignored `tmp/` scratch, removed after runs |
| Opt-in live provider check | Live Gemini refinement contract only when key/network is available | `VLM_RUN_LIVE_GEMINI=1 pytest -q tests/test_prompt_refinement.py` | Never blocks CI; failures/skips reported honestly |

**Out of scope for this plan:** penetration testing/certification, load/soak beyond `long_10min`, multi-browser/device
matrix (Chromium desktop + emulated mobile only), full 53-video/20–30-minute GPU reruns, provider billing audit.

## 2. How to run

```powershell
# Windows, from the repository root (backend pytest config lives in backend/)
cd backend
..\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
..\.venv\Scripts\python.exe -m ruff check app tests --no-cache
..\.venv\Scripts\python.exe -m alembic heads; ..\.venv\Scripts\python.exe -m alembic current; ..\.venv\Scripts\python.exe -m alembic check
cd ..
.\.venv\Scripts\python.exe scripts\smoke_e2e.py
cd frontend; npm test; npm run build
# Browser QA (fresh evidence in docs/evidence/audit-remediation-*.txt; workspace tmp/ scratch removed afterwards)
$env:TEMP = (Join-Path (Get-Location) 'tmp\qa-final'); $env:TMP = $env:TEMP; $env:TMPDIR = $env:TEMP
node frontend/qa/integration.cjs --beta
node frontend/qa/integration.cjs --review-integrity
node frontend/qa/integration.cjs --review-ux
node frontend/qa/session2-audit.cjs
node frontend/qa/session3_preflight.cjs
```
```bash
# WSL2 Ubuntu GPU engine suite (no downloads; never install torch into the root Windows .venv)
video_grounding/.venv/bin/python -m pytest -q video_grounding/tests
```

Safety notes for test runs:

- `backend/tests/conftest.py` pins an isolated temporary data dir/database, `VLM_AUTH_REQUIRED=false` for legacy
  unit fixtures and `VLM_RATE_LIMIT_ENABLED=false` for the shared suite. The dedicated `auth_client` fixture and
  `test_security_matrix.py` exercise the fail-closed (`VLM_AUTH_REQUIRED=true`) profile. `pytest_sessionfinish` +
  `atexit` dispose the engine and remove the temporary test tree.
- Frontend QA scripts explicitly pass `VLM_AUTH_REQUIRED=true`, isolated DB/data dirs and disable the rate limiter
  for multi-context test storms; the limiter itself is covered by `tests/test_rate_limit.py`.
- `smoke_e2e.py` sets an explicit open development profile in its own process and temporary workspace; it never
  points at `data/vlm_annotate.db`.
- Live Gemini tests are skipped unless `VLM_RUN_LIVE_GEMINI=1` and `GEMINI_API_KEY` are supplied.

## 3. Current suite inventory (2026-12-19)

| Suite | Files / paths | Current role |
|---|---|---|
| Backend core | `backend/tests/test_validation.py`, `test_storage.py`, `test_storage_gc.py`, `test_frames.py`, `test_frame_index.py`, `test_frame_cut_groundtruth.py`, `test_timebase_vfr.py` | Timestamp/frame math, upload/range/storage/GC invariants |
| Backend lifecycle | `test_api_projects.py`, `test_api_videos.py`, `test_flow.py`, `test_worker.py`, `test_lease.py`, `test_delete_action.py`, `test_job_stages.py`, `test_phase4_progress_controls.py`, `test_canceled_search_display.py`, `test_searches.py` | Legacy project API (explicit open profile), jobs/leases/heartbeats, searches/fan-out, progressive review, cancel/restart and idempotency |
| Review & exports | `test_review_reversible.py`, `test_review_ownership.py`, `test_independent_annotations.py`, `test_review_filters.py`, `test_review_integrity_migration.py`, `test_annotations_migration.py`, `test_dataset_export.py`, `test_export_formats.py`, `test_export_openlabel.py` | Reversible decisions, independent per-reviewer rows, ETag/412 concurrency, ownership migration, ZIP/manifest/OpenLABEL/ActivityNet/THUMOS and privacy |
| Auth, datasets, security | `test_auth.py`, `test_auth_refresh_reset.py`, `test_password_reset_links.py`, `test_session_inactivity.py`, `test_media_cookie.py`, `test_datasets.py`, `test_dataset_authz.py`, `test_security.py`, **`test_security_matrix.py`**, **`test_rate_limit.py`** | Sessions/roles/lockout/reset/inactivity, media cookie, dataset membership/roles, full-route matrix, public metadata/docs policy, static API token semantics, sliding-window limits |
| Models & benchmarks | `test_videojev.py`, `test_gemini_adapter.py`, `test_prompt_refinement.py`, `test_admin_benchmarks.py`, `test_worker_gemini_boundaries.py` | Adapter registry/availability truthfulness, mock labels, VideoJev/Gemini boundaries, prompt refinement, benchmark snapshot/contract |
| CLI/paths | `test_cli_and_paths.py` | Runtime path resolution, env-file selection and CLI entry points |
| Frontend unit | `frontend/src/lib/*.test.ts` (27 files) | Session lifecycle, review bounds/reversal, frames/playback, review drafts, thumbnails/media sessions, candidate paging, routing, benchmark/verifier/export formats, prompt refinement, account/reset API validation |
| Engine | `video_grounding/tests/` (20 files, 97 tests) | Grounding pipeline, timebase, coverage, fusion, caching/resume, OOM/memory, adapters, acceptance/held-out evaluators, KPI scorer |
| Browser QA | `frontend/qa/integration.cjs`, `session2-audit.cjs`, `session3_preflight.cjs`; evidence `docs/evidence/audit-remediation-browser-qa-20261219.txt`, `audit-remediation-preflight-20261219.json` | Real Chromium flows against isolated auth-required servers; 25 screenshots in ignored `eval_results/preflight_visual_qa_audit/` |

**Counts (final audit-remediation tree, 2026-12-19):** backend **511 passed, 9 skipped in 190.71 s** (4 opt-in live-Gemini tests run separately with `VLM_RUN_LIVE_GEMINI=1`: **15 passed in 6.76 s**; 5 Windows symlink host limits skipped); frontend **27 files / 323 tests** + Vite 7.3.8 build; engine **97 passed in 46.10 s** (WSL2); `smoke_e2e.py` **26/26**; four Playwright suites + 14/14 preflight **PASS**; isolated fail-closed probe **PASS**.
Parametrised tests mean collected functions and passed counts differ; quote pytest's summary.

## 4. Fresh results (2026-12-19 audit remediation)

| Gate | Command | Actual result | Evidence |
|---|---|---|---|
| Backend lint | `ruff check app tests --no-cache` | **PASS — All checks passed** | recorded in final audit-remediation evidence |
| Backend suite | `pytest -q -p no:cacheprovider` (root `.venv`, Python 3.14.4, torch absent) | **PASS — 511 passed, 9 skipped in 190.71 s** | `docs/evidence/audit-remediation-final-zero-regression.txt` |
| Alembic | `alembic heads` / `current` / `check` | **PASS — single head `a3d5c7e9b1f2`; no new upgrade operations** | `docs/evidence/audit-remediation-*.txt`; live DB unchanged at `a3d5c7e9b1f2` |
| Frontend unit | `npm test` | **PASS — 27 files / 323 tests** | 2026-12-19 run |
| Frontend build | `npm run build` | **PASS — tsc --noEmit + Vite 7.3.8 build** | output hashes in final evidence |
| Engine | WSL2 `.venv` pytest | **PASS — 97 passed in 46.10 s** | `docs/evidence/audit-remediation-engine-wsl-pytest-20261219.txt` |
| `smoke_e2e.py` | isolated real-ffmpeg flow | **PASS — 26/26** | `docs/evidence/audit-remediation-smoke-e2e-20261219.json` |
| Browser QA | four browser suites + preflight | **PASS — all five commands RC 0**, preflight 14/14, 25 screenshots | `docs/evidence/audit-remediation-browser-qa-20261219.txt`, `audit-remediation-preflight-20261219.json` |
| Live Gemini opt-in | `VLM_RUN_LIVE_GEMINI=1 pytest -q tests/test_prompt_refinement.py` | **PASS — 15 passed in 6.76 s** (all 4 opt-in live tests executed) | `docs/evidence/audit-remediation-final-zero-regression.txt`; not required for offline gates |
| Real GPU evidence | existing stored artifacts | 40 s real smoke PASS; 53-video 2026-12-04 historical reference; **not rerun** 2026-12-19 | `docs/evidence/smoke-videojev-real-20261218.log`, `eval_results/`, `video_grounding/docs/EVALUATION.md` |

## 5. Known gaps / not exercised

- Full 53-video held-out GPU rerun; 20-minute and 30-minute GPU runs; full 24 GB-class benchmark.
- Product-footage accuracy (site/warehouse footage) beyond the matched public clips.
- Multi-browser (Firefox/Edge/Safari) and physical mobile devices; Chromium desktop + emulated 390×844 only.
- Email transport, SSO/MFA/SCIM, deactivation/role-change flows (`USR-7`), managed production deployment/TLS.
- Distributed rate limiting (the included limiter is per-process), penetration/load certification.
- Earlier historical test counts in `IMPLEMENTATION_LOG.md` describe the state at their timestamps and are not current.

## 6. Entry/exit criteria for release gates

Entry: clean worktree; dependencies/Node versions present; isolated test data; no live DB touched.
Exit: backend + frontend + engine suites green (or skips explicitly identified), build green, smoke 26/26, browser
QA and visual preflight green on the final tree, Alembic clean, secret/binary scan clean, live DB integrity `ok`.
Any unexecuted boundary is listed as **PARTIAL/BLOCKED/UNVERIFIED** in the acceptance report, never as passed.


## Final release record

- Verified `main` code tree: `1bdb47d6bf975665ddfb8c0f6d7269207ed24f1e` (merged 2026-12-19). GitHub Actions on it: Frontend CI run 50515724356 success, Backend CI run 50515724354 success, Push on main/CodeQL run 50515723930 success. Dependabot #36 (GHSA-p4f5-76q4-ffq7, vite) **fixed** at 2026-12-19T17:12:47Z.
