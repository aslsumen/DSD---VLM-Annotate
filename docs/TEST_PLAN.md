# Test Plan and Evidence

**Version:** 1.0 · **Date:** 2026-11-05 · **Owner:** QA (role placeholder)
**Related:** [REQUIREMENTS.md](REQUIREMENTS.md) · [API_CONTRACTS.md](API_CONTRACTS.md) · evidence files in
[`docs/evidence/`](evidence/)

## 1. Strategy

| Level | Scope | Tool | Runs where |
|---|---|---|---|
| Unit | Timestamp math, storage safety, mock adapter determinism, retry semantics | pytest | No GPU, no network, <10 s |
| API integration | Every endpoint incl. validation failures, auth, range requests | pytest + FastAPI `TestClient` | In-process, temp SQLite + temp storage |
| End-to-end slice | Upload → job → worker → clips → review → export → unzip | `scripts/smoke_e2e.py` with **real ffmpeg** | Local Windows, ~10 s for a 2-min video |
| Build checks | TypeScript compile + Vite production build, ESLint-level checks | `npm run build` | Node 24 |
| Manual/exploratory | Responsive review UX, keyboard flow, job polling, error display | Browser | Before each demo |
| Acceptance | Course acceptance test cases | see Acceptance Test Plan (Dec) | Sprint 6 |

**Out of scope for this plan:** load/performance testing, penetration testing, multi-browser matrix,
real-model accuracy (handled by the model evaluation protocol and `video_grounding/docs/EVALUATION.md`), accessibility certification.

## 2. How to run

```powershell
# from the repository root
.\.venv\Scripts\python.exe -m pytest backend -q                 # 234 collected (233 run, 1 skipped without GEMINI_API_KEY)
.\.venv\Scripts\python.exe -m ruff check backend\app backend\tests
.\.venv\Scripts\python.exe scripts\smoke_e2e.py                 # real ffmpeg, writes evidence JSON
cd frontend; npm ci; npm run build; npm test
```

## 3. Test inventory

| Suite | File | Covers | Count |
|---|---|---|---|
| Timestamp contract | `backend/tests/test_validation.py` | FR-14, FR-16, NFR-03 | 12 |
| Storage safety | `backend/tests/test_storage.py` | FR-03/05, NFR-04/05 | 10 (5 functions; `test_path_for_rejects_traversal` is parametrised ×6) |
| Projects/actions API | `backend/tests/test_api_projects.py` | FR-01, FR-02, NFR-13 | 9 |
| Video API | `backend/tests/test_api_videos.py` | FR-03…FR-07, NFR-02 | 10 |
| End-to-end flow | `backend/tests/test_flow.py` | FR-08, FR-14…FR-26 | 7 |
| Worker/retry | `backend/tests/test_worker.py` | FR-09…FR-13 | 9 (6 functions; `test_only_failed_jobs_are_retryable` is parametrised ×4) |
| Security/adapters | `backend/tests/test_security.py` | FR-28, FR-21, adapter gating | 5 |
| VideoJev adapter | `backend/tests/test_videojev.py` (fake engine, no torch) | exhaustive pipeline, batch endpoint, resume, cancel | 15 |
| Heartbeat lease | `backend/tests/test_lease.py` | PB-28 / R-07 | 12 |
| Auth and sessions | `backend/tests/test_auth.py` | bootstrap, login, invitations, session expiry/revocation, RBAC | 9 |
| Datasets | `backend/tests/test_datasets.py` | name-only creation, list/get, members, video upload/listing | 3 |
| Dataset exports | `backend/tests/test_dataset_export.py` | `POST/GET /datasets/{id}/exports`, download, OpenLABEL contents | 5 |
| OpenLABEL export | `backend/tests/test_export_openlabel.py` | OpenLABEL 1.0.0 shape, multi-interval actions, unreviewed guard | 3 |
| Action delete | `backend/tests/test_delete_action.py` | action delete removes its jobs, candidates, clips and engine dirs, keeps the video feature cache | 4 |
| Prompt refinement | `backend/tests/test_prompt_refinement.py` | `/prompts/refine` contract, `503 GEMINI_NOT_CONFIGURED`, live-Gemini contract | 7 (1 skipped without `GEMINI_API_KEY`) |
| Gemini adapter | `backend/tests/test_gemini_adapter.py` | exhaustive adapter, zero events succeed, error/quota mapping | 5 |
| Reversible review | `backend/tests/test_review_reversible.py` | a saved annotation can be replaced or removed | 1 |
| CLI and paths | `backend/tests/test_cli_and_paths.py` | adapter CLI entry points and storage path resolution | 8 |
| Searches | `backend/tests/test_searches.py` | search fan-out, status aggregation, role + dataset scoping, dataset search listing (`GET /datasets/{id}/searches`, paging + `status` filter), `Idempotency-Key` replay/conflict, job-lifecycle sync (cancel / reaper requeue+exhausted / retry / video delete), concurrent completion, job/SearchVideo/Search consistency (fenced start, single-transaction mirror, `reconcile_search_state` sweep), video deletion atomicity and the job cascade, idempotency request scope (stored snapshot, must-match fields, legacy fallback), search-level cancel / restart, concurrent search restart, reconcile re-checking its observation and settling stale terminal parents, a preflight adapter failure that must not resurrect a canceled job, candidate paging (offset without gaps or duplicates, offsets past the end, offset applied after filters, the documented total order) | added 2026-11-21 (S3-06/S3-16), extended 2026-11-24 (20 tests), extended 2026-11-25 (35 tests), extended 2026-11-26 (51 tests), extended 2026-11-27 (59 tests), extended 2026-12-08 (65 functions, 66 collected — `test_reconcile_settles_a_terminal_parent_after_interrupted_retry` is parametrised ×2) |
| Review filters | `backend/tests/test_review_filters.py` | `review_state` and `verdict` combined on both candidate listings; verdict alone; `unreviewed + verdict` stays empty | added 2026-11-25 (3 tests) |
| Storage cleanup | `backend/tests/test_storage_gc.py` | durable deletion queue (intent rows in the deleting transaction), a crash after the commit, the worker sweep, a post-delete preview clip, the grace period, ownership vs. age for the engine directories, an unusable key, and a rolled-back delete | added 2026-11-27, extended 2026-12-08 (13 tests) |
| Dataset authorization | `backend/tests/test_dataset_authz.py` | 401/404/403 matrix on the shared legacy routes (`/videos/{id}`, `/jobs/*`, `/candidates/*`) for administrator, `dataset_admin` member, annotator member, non-member and anonymous; refused mutations leave row, file and status untouched; project-owned rows keep their unauthenticated behaviour; candidate thumbnails (JPEG, dataset-scoped, 404 for a missing candidate, extraction failure reported not 500) and membership revocation (revoked access, role guard, annotations kept) | added 2026-11-25, extended 2026-12-08 (18 tests) |
| Frontend unit | `frontend/src/lib/*.test.ts` (12 spec files) | timestamp/byte formatting, router, polling, search helpers, session lifecycle, review bounds and reversal, prompt-refine call, dataset search operations | run `npm test` in `frontend/`; see the frontend report for the number |
| Members and invitations (unit) | `frontend/src/lib/members.test.ts` | invitable roles, link, suggestions, membership need, removal rules and messages, error messages, member requests (add, list, remove) | added 2026-12-07, extended 2026-12-09 (26 tests) |
| Candidate paging (unit) | `frontend/src/lib/candidatePages.test.ts` | one page, exactly full, several pages with `offset`, every review status listed, a row added between pages, a row added between pages (read again, then reported if the list keeps changing, including a 3,005-row list where every read reaches the last page, and a page failing after a shift still reports `changed`), a new read that fails (rows kept on 5xx/network, load fails on 401/403/404 or cancellation), server/network/access failures of a later page, interrupted bodies, cancellation, saved decisions after a refresh | added 2026-12-07, rewritten 2026-12-09 for `offset` (35 tests) |
| Thumbnails (unit) | `frontend/src/lib/thumbnails.test.ts` | protected thumbnail route, JPEG to data URL (byte-exact, large pictures), unavailable frame, non-image reply, queue concurrency, cache, cancellation (including a picture that arrives after its read was canceled), fallback, pause on reload | added 2026-12-07, rewritten 2026-12-09 for the server route (15 tests) |
| Dialog focus (unit) | `frontend/src/lib/focus.test.ts` | Tab and Shift+Tab order inside a modal dialog, wrap at both ends, focus brought back from outside, all controls disabled, single control | added 2026-12-10 (6 tests) |
| Password policy (unit) | `frontend/src/lib/passwordPolicy.test.ts` | length in code points like the API (an emoji counts once), 8 and 200 bounds in ASCII and with an emoji, mismatch | added 2026-12-16 (5 tests) |
| Dataset UI (browser) | `frontend/qa/dataset-ui.cjs` | administrator / dataset administrator / annotator member flows, invitation to assignment, member removal (confirm, cancel, keyboard-driven dialog: focus kept inside, on the dialog while a removal runs, back on the opening button after Escape, on the e-mail field after a removal; "Removing…" without "Adding…", invitation dialog kept open while its request runs and sent once on a second Enter, already removed, role limits, server 403), thumbnail pixels and authorization, fallbacks, failed clip still pictured, 1,005-candidate queue fully listed, candidate inserted between two pages, new read failing with 503 (rows kept, Retry), list changing during every read (loaded count only, in the notice, title and Done step), new read failing after a change (no "Showing X of Y"), refreshed verdicts, failed later page, removal of an Administrator member (access kept, wording) | added 2026-12-07, extended 2026-12-09 (11 checks, run by `npm run test:browser`) |

## 4. Coverage of the riskiest behaviours

| Behaviour | Why it matters | Test |
|---|---|---|
| Unreviewed ≠ negative | Dataset contamination | `test_review_labels_and_unreviewed_export_guard`, `test_include_unreviewed_export_is_explicit` |
| Proposal/preview/correction separation | Auditability and model evaluation | `test_preview_window_keeps_original_boundaries_untouched`, export manifest assertions |
| Interval bounds | Crashes/wrong clips | `test_validate_interval_*`, clamped candidates assertion |
| Atomic job claim | Duplicate processing | `test_claiming_an_empty_queue_returns_false` + conditional UPDATE review |
| Concurrent search completion | Search stuck `running` for ever | `test_concurrent_completion_settles_the_search` |
| Cancel reap race with job start | Canceled video resurrected to `running`, search stranded | `test_execute_job_does_not_resurrect_a_canceled_video` |
| Drift repair | Job and `SearchVideo` disagree after a crash; search never settles | `test_reconcile_repairs_a_video_left_running_by_a_crashed_job`, `test_reconcile_repairs_a_requeued_job_and_settles_an_idle_search` |
| Stale aggregate after a kill | Child rows committed, aggregate never derived; reaper cannot see it (no stale job) | `test_reconcile_settles_a_search_whose_videos_all_finished`, `test_reconcile_settles_a_parent_left_failed_by_an_interrupted_retry` |
| Repair overwriting a newer result | Sweep paused after its read, video finishes, sweep drags `done`/`done` back to `running`/`running` | `test_reconcile_does_not_overwrite_a_newer_result`, `test_reconcile_still_repairs_other_rows_after_a_skipped_observation` |
| Video deletion atomicity | Crash mid-delete leaves the video alive but its search `done` with zero videos | `test_video_delete_rolls_back_with_its_search_settle` |
| Deletion under a running job | Job stranded `running` with no video, then `PendingRollbackError` | `test_deleting_a_video_mid_run_does_not_strand_the_job`, `test_deleting_a_video_cascades_its_jobs_and_candidates` |
| Idempotent replay after a delete | Identical request starts returning 409 because its video is gone | `test_idempotent_replay_survives_deleting_the_selected_video`, `test_legacy_search_without_a_stored_scope_still_replays` |
| Idempotency request identity | Same key with changed params/scope silently reusing the old search | `test_idempotency_key_reuse_with_different_params_conflicts`, `test_idempotency_key_reuse_switching_from_subset_to_all_conflicts`, `test_idempotency_key_reuse_with_different_adapter_conflicts`, `test_idempotency_key_conflict_lists_every_mismatched_field` |
| Search cancel / restart | Frontend cannot stop a run or restart only the failures | `test_search_cancel_cancels_every_video_and_settles_the_search`, `test_search_retry_requeues_only_the_failed_videos`, `test_search_retry_without_failures_is_refused`, `test_search_cancel_and_retry_respect_the_dataset_boundary` |
| Concurrent search restart | Two retries released together leave two queued jobs and one orphan; the replaced job can still be retried | `test_concurrent_search_retry_queues_one_replacement_per_video`, `test_job_retry_refuses_a_superseded_search_job`, `test_search_retry_after_a_lost_race_returns_the_restarted_search`, `test_search_retry_still_refuses_when_no_video_failed` |
| Concurrent cancellation | Worker resumes a job whose search was canceled mid-claim and un-settles it | `test_search_cancel_wins_against_a_worker_that_already_claimed` |
| Preflight after cancel | Adapter lookup fails after the job was canceled, and the preflight failure overwrites `canceled` with `failed` | `test_preflight_failure_does_not_resurrect_a_canceled_job` |
| Deletion crash after the commit | Rows gone, bytes and clips stranded with no row left to name them (reviewer 3A) | `test_interrupted_delete_leaves_recoverable_intents`, `test_worker_tick_purges_intents_from_a_dead_process` |
| Late preview clip | Extractor paused, video deleted, clip written afterwards and never referenced (reviewer 3B) | `test_late_clip_written_after_the_delete_is_collected` |
| Cleanup queue vs. row state | A rolled-back delete unlinking a surviving file, or a failed delete leaving an order behind | `test_queued_deletions_roll_back_with_the_row`, `test_failed_delete_queues_nothing` |
| Review filter combination | `review_state` + `verdict` → 500 | `test_project_candidates_filter_by_review_state_and_verdict`, `test_search_candidates_filter_by_review_state_and_verdict` |
| Candidate paging | "Load more" past 1 000 candidates repeats or skips rows when the order has ties | `test_candidate_list_pages_without_gaps_or_duplicates`, `test_candidate_list_offset_past_the_end_is_empty`, `test_candidate_list_offset_applies_after_filters`, `test_candidate_list_keeps_its_existing_order` |
| Candidate thumbnail | The reviewer grid has no image per candidate; a thumbnail cached on disk would be swept as an orphan clip | `test_candidate_thumbnail_returns_a_jpeg`, `test_candidate_thumbnail_is_scoped_to_the_dataset`, `test_candidate_thumbnail_for_a_missing_candidate_is_404`, `test_candidate_thumbnail_failure_is_reported_not_500` |
| Membership revocation | A member cannot be removed from a dataset, and the removal must not take their annotations with it | `test_remove_member_revokes_access`, `test_remove_member_is_role_guarded`, `test_remove_member_keeps_the_annotations` |
| Retry idempotency | Duplicate candidates | `test_retryable_adapter_failure_requeues_then_fails`, unique `(job_id, rank)` |
| Path traversal | Arbitrary file read | `test_path_for_rejects_traversal` (6 cases) |
| Range requests | Video seeking | `test_range_request_returns_partial_content` |
| Export correctness | Deliverable quality | `test_export_zip_contains_verified_labels_and_clips`, smoke script archive checks |
| Auth | Footage exposure | `test_bearer_token_is_enforced_when_configured` |

## 5. Actual results (2026-11-05, Windows 11, Python 3.14.4)

| Check | Command | Result |
|---|---|---|
| Backend tests | `.\.venv\Scripts\python.exe -m pytest backend -q` | **PASS — 56 passed, 1 warning** (Starlette deprecation about `httpx` in TestClient) |
| Lint | `.\.venv\Scripts\python.exe -m ruff check backend\app backend\tests` | **PASS — all checks passed** |
| Formatting | `.\.venv\Scripts\python.exe -m ruff format --check backend\app backend\tests` | **PASS after formatting** |
| Migration apply | `alembic upgrade head` on a fresh SQLite file | **PASS — 7 tables match `Base.metadata`** |
| Real ffmpeg E2E | `.\.venv\Scripts\python.exe scripts\smoke_e2e.py` | **PASS — 26/26 checks**, evidence `docs/evidence/smoke-e2e-20261105-170733.json` |
| Frontend build | `npm run build` in `frontend/` | **PASS — 0 TS errors**, 285.93 kB JS / 18.34 kB CSS (gzip 86.49 / 4.44) |
| Frontend unit tests | `npm test` | **PASS — 21 tests** (formatting, hash routing) |
| Browser end-to-end | headless Chrome against the built app + real API/worker | **PASS (reported by the UI workstream; screenshots not retained)** — upload, job polling, 4 candidates, TP save, auto-advance, correction validation, note, reset, clip playback, filters, arrows, project create/delete, export ready, 375 px layout without page overflow |
| Live server probe | `uvicorn` on :8010 | **PASS** — `/health` ok, `/` 200 HTML, `/api/v1/projects` 200, `/api/docs` 200 |
| **Re-verification at Sprint 2 close (2026-11-15)** | pytest, `npm test`, smoke | **PASS** — 56 backend, 21 UI, 26/26 smoke; evidence `docs/evidence/smoke-e2e-20261115-180704.json` |
| **Re-verification (2026-11-26)** | `python -m pytest backend -q` and `python -m ruff check backend/app backend/tests` (`python` = `.venv/Scripts/python.exe`) | **PASS — 162 passed, 0 failed** and ruff clean, run by the team on Windows after the idempotency request-scope work |

> Results above are the Sprint 2 baseline (2026-11-05/15). Since then the backend suite grew to 80 tests (`test_videojev.py`, `test_lease.py`; 2026-11-16, not re-run for this document), then to 90 tests with the auth/dataset PR #48 (2026-11-19), to **103 tests** with `test_searches.py` (9 tests, 2026-11-21 — all green), to **114 tests** with the dataset-search listing + `Idempotency-Key` work (10 more tests in `test_searches.py`, 2026-11-24), and to **121 tests** with the job-lifecycle regression tests (7 more, 2026-11-25 — all green), and to **125 tests**
with the review-filter and concurrent-completion tests (4 more, 2026-11-25 — all green), to **134 tests** with the dataset-authorization matrix on the shared legacy routes (9 more in `test_dataset_authz.py`, 2026-11-25), to **137 tests** with the job/SearchVideo/Search consistency tests (section 7 of `test_searches.py`, 2026-11-25), to **146 tests** with the video-deletion tests (section 8, 2026-11-25), and to **162 collected tests** (154 functions at that point, because `test_storage.py::test_path_for_rejects_traversal` expands to 6 cases and `test_worker.py::test_only_failed_jobs_are_retryable` to 4) (the idempotency request-scope and search cancel/restart tests added 15 in section 9 of `test_searches.py`, plus a concurrent-cancellation case, 2026-11-26), and to **166 tests** with the concurrent-restart tests (4 more in section 9 of `test_searches.py`, 2026-11-27), and to **169 tests** with the reconciliation tests (3 more in section 7: a repair that re-checks its observation, a stale terminal parent, and a skipped observation that must not abort the page, 2026-11-27), and to **178 tests** with the durable storage-cleanup tests (`backend/tests/test_storage_gc.py`, 9 more, 2026-11-27), and to **179 tests** with the preflight-after-cancel regression test (1 more in section 9 of `test_searches.py`, 2026-11-27), and to **234 collected tests** with the dataset-scoped exports, candidate paging, candidate thumbnails and membership revocation work (2026-12-08: `test_searches.py` grew to 65 with four paging tests; `test_dataset_authz.py` to 18 with the thumbnail and revocation tests; `test_storage_gc.py` to 13; new `test_dataset_export.py` (5); plus `test_api_projects.py`, `test_api_videos.py`, `test_flow.py`, `test_worker.py`, `test_security.py` and `test_lease.py` grew during the same period. `test_searches.py::test_reconcile_settles_a_terminal_parent_after_interrupted_retry` is parametrised ×2: 225 functions − 3 parametrised + 6 + 4 + 2 = 234; one of those is skipped without `GEMINI_API_KEY`). Where the counts above say "103/114/121/125/134/137/146" they were function counts carried forward by arithmetic; use the number pytest prints when quoting the suite. The engine has its own suite (`video_grounding/tests`, 44 tests on macOS at the last count in `EVALUATION.md`).

> Warnings are reported, not hidden: `StarletteDeprecationWarning: Using httpx with starlette.testclient is
> deprecated` comes from FastAPI 0.162 / Starlette 1.10 and does not affect application behaviour.

### Phase 3A session checks (2026-11-25)

Run the standard frontend/backend commands in §2 on the baseline and candidate using separate
temporary databases and storage roots. The session and polling Vitest files cover anonymous and
stored-token bootstrap, invalid responses, timeouts, revocation, late responses and request
cancellation. See the [Implementation Log](IMPLEMENTATION_LOG.md#2026-11-25--phase-3a-frontend-session-hardening)
for comparison results.

In Chrome with auth enabled, open a protected URL, sign in, and reload. Verify the role-specific
route guard. Inject a lost connection, 403 and 500 separately on the anonymous dataset probe and
`/auth/me`. Verify the access error and retry. Revoke or expire a synthetic session while a
search is polling and verify that the protected UI and polling stop. Use two tabs to cover logout
during bootstrap. Sign in again on a review page and verify the same user's time and note edits are
restored. In an auth OFF database, repeat [Alpha Plan A](DEMO_RUNBOOK.md#2-plan-a--live-path-68-minutes)
and exercise the lost enqueue response and delayed job poll from PR #52.

### Phase 3C regression cases (2026-11-26)

| Scenario | Expected observation |
|---|---|
| Focused Start or End at expiry | After same-user login, Accept without refocusing uses both visible fields. The PUT, SQLite row, reloaded editor and ZIP manifest agree to the millisecond. |
| Invalid or empty bound, excessive precision, reversed/equal interval or end beyond duration | Accept/Reject reports an error, preserves input and sends zero annotation requests. |
| Pending final decision | Submitted fields stay locked. Selecting another candidate preserves its draft and selection when the previous response arrives. |
| Periodic verification returns 503 | Protected UI closes. Retry verifies the retained login; Sign out clears it immediately; Go to sign in starts fresh authentication. |
| Late verification or failed revocation | Local sign-out survives service recovery. The user sees an unconfirmed-revocation notice. A new login survives the old acknowledgement. |
| Same user, expiry or temporary loss | Restore the RAM-only draft for that user, dataset, search and candidate. |
| Explicit logout in another tab or change of account | Clear the previous user's in-memory edits, including after a same-user login following deliberate logout. |
| Document becomes visible or resumes | Reuse one verification request and one timer. Cleanup on logout or definitive expiry removes listeners and cancels the timer. |

Run `npm test` and `npm run build` in `frontend/`. With a local Playwright
installation, set `PLAYWRIGHT_MODULE` to its absolute package path and run
`node qa/session-recovery.mjs` from the same directory. Repeat with
`ENGINE=webkit` and the matching WebKit installation. This suite serves the
built UI on loopback and stubs the API. The Phase 3C package additionally
exercises real FastAPI, migrated SQLite, FFmpeg, a mock worker, the downloaded
archive and both browser engines. See its reproduction guide and raw logs.

## 5b. Not exercised

Retry and cancel buttons, `NO_REVIEWED_CANDIDATES`, clicking the ZIP download, UI project PATCH, and a
token-protected deployment were **not** exercised in a browser. Token mode is also functionally blocked for
video playback (`<video>` cannot send the bearer header — R-18).

## 6. Gaps and planned work

| Gap | Impact | Plan |
|---|---|---|
| No 10–30 min customer video run through the web flow | NFR-02 claims unproven | S2-17 by 2026-11-13 |
| Browser E2E is not committed as a repeatable test | Regressions can slip | Add Playwright in Sprint 4 (PB-42) |
| Retry/cancel/zip-download not browser-tested | Lower confidence in edge paths | Manual pass before 2026-11-15 gate |
| Real-model validation on product footage | The 52-second public-clip web smoke passed on the RTX 3070 laptop on 2026-11-23. Held-out long-video coverage (2026-12-04) was 0.903 for cooking and 0.895 for driving against a 0.85 target, with chance levels of 0.21 and 0.67 and complete-clip rates of 0.79 and 0.87; IoU ≥ 0.3 recall, a boundary diagnostic, was 0.863 and 0.475. See the [release notes](RELEASE_NOTES.md) and [evaluation report](../video_grounding/docs/EVALUATION.md) | Sprint 3 Alpha gate, measured evidence |
| No load/concurrency test | Single-worker assumption undocumented | Documented; revisit with Postgres |
| Postgres untested | Portability claim | Add CI job when deployment needs it |
| Token mode breaks media playback (R-18) | Cannot deploy protected | Signed media URLs (PB-41) before any protected deployment |

## 7. Entry/exit criteria

**Entry:** dependencies installed from the lockfile; database migrated; `data/` writable; ffmpeg resolvable.
**Exit (Sprint 2 gate):** all automated suites green; smoke script 26/26; UI flow manually verified on
desktop and 375 px; no open P0 defect; known limitations listed in the review slides.

## 8. Defect policy

- **P0** (data loss, wrong labels, security): stop and fix before any demo.
- **P1** (broken core flow, misleading UI): fix within the sprint.
- **P2** (cosmetic, edge case): backlog with an ID.
Every defect records: steps, expected, actual, browser/OS, evidence path. No defect is closed without a
reproduction or a test.

### 2026-11-28 — PR #56 integrated with #51

Local integration commit `3f2ada96a714e7f3b7abb64133c3051930944e50` joins
`ba0800c` and `dcf6afc`. The follow-up `deddff61517e985520caf1810c5fbb601b3d255d`
moves the revocation notice into AuthLayout. macOS 27.2 arm64, Python 3.12.16,
isolated SQLite and storage, deterministic mock detector.

| Check | Observed result |
|---|---|
| Backend pytest | 186 passed, 1 failed (existing #55 backslash case). Includes 61 search, 11 dataset authorization, 8 auth and 13 storage GC cases. |
| video_grounding pytest | 64 passed, CPU. Real VideoJev inference unverified. |
| scripts/smoke_e2e.py | 26/26 FFmpeg/API/worker checks. The script labels all environments windows-local, including this Mac. |
| Alembic upgrade head + check | Fresh database and upgrade from d03f1c4ffd30 both reached c4f7a1e9b2d5 with no drift. All original values in 10 linked rows preserved, SQLite foreign_key_check empty. |
| Ruff check / format --check app tests | Lint passed, 17 of 50 files would be reformatted. Backend tree identical to main. Including migrations gives 35 lint findings and 24 of 58 files to format. |
| npm test / npm run build | 100/100 Vitest, TypeScript and production Vite build passed after the fix. |
| Chrome 158 / WebKit 26.5 with auth required | Six recovery/review groups per browser and three Alpha replay groups per browser. Covered expiry and draft recovery, bounds and saved timestamps through SQLite and ZIP, outstanding writes, outage, account replacement, slow polling, lost enqueue response, reload and JSON export. Project/Action fixtures. |
| node frontend/qa/session-recovery.mjs | Four scenarios each on Chrome and WebKit after the fix, intercepted API. New reset-page assertion timed out on the old build and passed on the corrected build. |

The UI calls /projects and project actions for dataset and search screens. A
successful Alpha replay therefore does not demonstrate membership enforcement,
native search history/cancel/retry or playback of dataset-owned media. Recheck
these against the dataset routes after S3-08/S3-09. Direct video/clip sources
cannot attach the session bearer (R-18). Project ZIP and client JSON do not
verify dataset OpenLABEL export. Concurrent annotation writes still lack a
version precondition. GitHub returned zero commit statuses and PR workflow
runs for the published ba0800c head.

On Chrome and WebKit, the authenticated native API run created a dataset with two
videos. Replaying the create request returned the same search. Cancel returned
200 and retry after cancellation returned the documented 409. A fresh search
completed both videos and returned eight candidates per run. After login the UI
did not list the native dataset. In each browser the media element received 401
for both source and clip. A bearer-authenticated Range GET returned 206 for each.

On deddff6 both engines recovered a draft after 503 and discarded it after
cross-tab logout or account replacement. Two preloaded editors both received
200 for a save; SQLite retained the second note while the first tab showed
its own note. Firefox was unavailable. Selected [browser output](evidence/pr56-integration-browser.txt).

### 2026-12-12 — Web app session refresh and password reset (`feat/frontend-auth-refresh-reset`)

Branch on `ee3e9a2` (PR #95 merged): frontend only, no backend change. macOS 27.2 arm64, isolated SQLite and
storage, mock detector, auth required. Reset tokens are inserted in the QA database the way the server stores them
(SHA-256 hash), since nothing delivers them yet (#99).

| Check | Observed result |
|---|---|
| npm test / npm run build | 252/252 Vitest (rotation, cross-tab records, storage lease, upload lock, local-clock expiry), TypeScript and production Vite build passed. |
| `node frontend/qa/integration.cjs` (standard) | Chromium 151: 31/31. WebKit 26.5: 31/31 on two runs. One earlier WebKit run timed out in `annotatorAccess` (no refresh or reset involved); WebKit runs on the base before this work also failed intermittently, in `tabDrafts` and `checkTimestamp`. |
| `--session-refresh` (11 scenarios) | Refused request refreshed in place; heartbeat refresh; reload within the grace period; revoked session signs out; two tabs share one refresh, with and without Web Locks; unanswered refresh (503) keeps the session and **Try again** recovers, during use and on opening; active user refreshed before expiry; idle tab not refreshed; proactive refresh waits for an upload whose body is still in flight. |
| `--password-reset` (3 scenarios) | Request answer identical for a known and an unknown address, one reset row only for the known one; client checks block a short or mismatched password before any request; the link sets the password once, revokes every session and signs the same-account tab out; another account's tab stays signed in; an expired link is refused. |
| `node frontend/qa/session-recovery.mjs` | 4/4 on Chromium and WebKit. |
| Mutation checks (Chromium, build-guarded) | Each listed fault made at least one scenario fail: no refresh lock, no storage-event adoption, no proactive refresh, refresh while idle, refresh during an upload, sign-out on an unanswered refresh (in use and on opening), no session check after a reset, reset page hidden when signed in, non-neutral request answer, used link not recognised, no client password checks. The storage lease and the post-401 rotation check only fail the suite when both are removed: each covers the race the browser test can produce; the lease alone is covered by unit tests. |

**2026-12-15 update**, after merging `main` at `beaaeaa` (#97 review integrity, CI, export privacy) and the review
fixes: only no answer, 408, 429 and 5xx keep the session on a failed refresh; an upload within an hour of expiry
refreshes first; an upload waits for a refresh already under way; the local expiry is an explicit response field.

| Check | Observed result |
|---|---|
| npm test / npm run build | 275/275 Vitest on Node 26 and Node 22 (adds transient statuses, upload lead, upload after a refresh under way, upload lock held before a later refresh, upload cancelled before it starts), TypeScript and production Vite build passed. |
| `node frontend/qa/integration.cjs` (standard) | Chromium: 50/50. WebKit: 50/50. |
| `--session-refresh` (13 scenarios) | Chromium and WebKit 13/13. New: a refused refresh (404 in use, 403 on opening) signs out instead of offering **Try again**; an upload 30 min before expiry refreshes first and is sent with the new token, while one 2 h before expiry is not. |
| `--password-reset` | Chromium and WebKit 3/3. |
| `--review-integrity` / `--review-races` / `--review-queues` (from #97) | Chromium 17/17, 15/15, 2/2; WebKit `--review-integrity` 17/17. |
| `node frontend/qa/session-recovery.mjs` | 4/4 on Chromium and WebKit. |
| Mutation checks (Chromium, build-guarded) | The old rule (every non-401 error kept the session) fails the 404/403 scenario; removing the refresh before an upload fails the upload scenario. In unit tests, the old upload lock (taken without waiting for a refresh) fails the ordering test. |

**2026-12-16 update**, after the PR #105 review (Gioele, on `2bfba64`): an upload is cancelled when the
workspace that started it closes, even if a workspace reopens before it starts; a refresh answered after the
workspace closed keeps the new session (it used to revoke it, signing the user out on **Try again**); signed-in
users can open the reset request page; password length is counted in code points, like the API.

| Check | Observed result |
|---|---|
| npm test / npm run build | 282/282 Vitest on Node 26 and Node 22 (adds the password policy and an upload prepared while its workspace closed, then reopened), TypeScript and production Vite build passed. |
| `--session-refresh` (15 scenarios) | Chromium and WebKit 15/15. New, in two variants (refresh answered 503 after reopening, or 200 while the workspace is closed): an upload selected 30 min before expiry while the refresh is held, the workspace closed by an unanswered session check, then **Try again** → no upload request, no upload progress, unchanged video count; a fresh selection is sent with the new token. |
| `--password-reset` | Chromium and WebKit 3/3. New: on an expired link while signed in, **Ask for a new link** ends on `#/forgot-password` with the form visible and the session unchanged; four emoji are refused (under 8), 201 code points are refused, and 199 letters + 😀 is accepted and used as the new password. |
| `node frontend/qa/integration.cjs` (standard) | Chromium 52/52 (includes the same emoji checks on the invitation form). WebKit: 52/52 on 1 of 7 runs. The other 6 runs stopped early in races outside authentication (`reviewRaces` 5 times, `checkTimestamp` once), except the first, which stopped in "concurrent tabs share one refresh" with two refresh requests instead of one. That scenario passed 15/15 in `--session-refresh` on 4 runs out of 4, and `--review-races` passed 15/15 three times on its own. The same suite on the base `2bfba64`, alternating on the same machine, failed 2 runs out of 4, in the same places (`reviewRaces`, and a WebKit "access control checks" request error). |
| Mutation checks (build-guarded) | Each fault made a check fail: no workspace check before sending an upload (`--session-refresh`), revoking the new session when the workspace closed (the "while closed" variant), the old redirect of the request page (`--password-reset`), and length in UTF-16 units (3 of 5 password-policy unit tests). |

Not exercised: a lost answer to a successful refresh (the user is signed out; needs a server reuse window, #99),
two tabs refreshing in the same few milliseconds without Web Locks, and a client clock skew in a browser (unit
tests only).
