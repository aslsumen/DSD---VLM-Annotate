# Acceptance Test Report - VLM Annotate (DSD) - 18 December 2026

**Verdict:** CONDITIONAL PASS for the tested RC scope: all fast/UI/security gates pass; migration verified on a copy and then on the real local DB; real sample evidence is real and traceable. Full 53-video held-out GPU rerun and long 20/30-minute runs are NOT done (Section 6); long_10min real API stress and smoke are PASS. **Session-3 release update:** Admin Benchmarks, review-consolidation export note, pre-video visual audit and the subtitled demo video are delivered and verified; `feat/post-beta-rc1` is merged into `main` (merge SHA and CI run links are in the final GitHub release report).
**Release:** `feat/post-beta-rc1` merged into `main` via no-ff release merge; original base `main` at `4d5f62c`; pre-release branch history is in Section 2 and the final Session-3 release record is Section 10.
**Build under test:** `63b5b20` + Session-3 commits `29eb007`, `36318a2`, `be5be78` and the final docs/evidence commit (HEAD).
**Test date:** 2026-12-18 (Europe/Madrid); Session-3 completion same evening.
**Scope:** zero-trust audit of the post-beta RC on the native dataset/search workspace, existing-DB migration, live Gemini model audit, real cached prompt refinement, real GPU VideoJev and live Gemini samples, long-video API stress, demo bundle, and full fast regression sweep.

> **Known limitations & unverified boundaries — read before sign-off (updated 2026-12-19).**
> - **No 53-video held-out GPU rerun was performed in December 18–19.** The 2026-12-04 53-video result is retained strictly as a dated **historical reference** (coverage 0.903 cooking / 0.895 driving vs 0.85; driving weak over chance; IoU≥0.3 recall 0.863/0.475). Do not present it as freshly rerun.
> - **No 20-minute or 30-minute GPU runs** were executed. Current real evidence is the 40 s real-model web smoke, three real matched clips (40/20/30 s), a real 600 s `long_10min` API+worker stress job and the stored prior 53-video reference.
> - **Independent audit remediation (2026-12-19)** closed the auth/default and legacy-route bypasses, redacted metadata paths, added rate limiting/security headers, fixed VideoJev availability honesty, upgraded **Vite to 7.3.8** (GHSA-p4f5-76q4-ffq7, `npm audit` 0 at upgrade) and re-ran the gates on the final tree. Details: §1.2, §10.4 and `docs/evidence/audit-remediation-*`.
> - **Not claimed:** product-footage accuracy, clean-machine installation independently repeated, mail transport, existing-user deactivation/role changes (`USR-7`), full Verifier workflow, managed AWS/TLS deployment, or multi-browser/device certification. The MVP remains self-hosted/local.
> - Acceptance matrix items marked **PARTIAL/BLOCKED** below remain partial/blocked; no unexecuted item is marked PASS.

This is a **zero-trust** report: every number below comes from a stored command output, pytest run, browser assertion or JSON evidence file. Measurements that were not made are marked **BLOCKED** or **PARTIAL** and are not replaced with estimates.

## 1. Executive summary

- All fast and UI gates pass on the final audit-remediation tree: backend **511 passed, 9 skipped** in 190.71 s (4 opt-in live-Gemini tests passed separately with `VLM_RUN_LIVE_GEMINI=1`: 15 passed in 6.76 s; 5 Windows symlink limits skipped; ruff clean), frontend **27 files / 323 tests** + TypeScript/Vite **7.3.8** production build, WSL2 engine **97 passed in 46.10 s**, `smoke_e2e.py` **26/26**, fresh four-suite Chromium QA + **14/14** visual preflight, isolated fail-closed security probe **PASS**; existing-DB migration copy **PASS**, and Playwright desktop 1440x900 plus mobile 390x844 suites: default, `--beta`, `--review-integrity`, `--review-races`, `--review-ux`, `--dataset-ui`, and the Session-2 audit **15/15**.
- **Zero open critical defects.** Every audit issue found in Session 2 was fixed and re-tested (Section 2).
- **Real GPU evidence is partial by design of the available hardware/time.** Real VideoJev improved ran end-to-end on `demo_short` (40 s): 1 candidate, Event Recall@IoU0.3/0.5 **1.0/1.0**, temporal mIoU **0.838**, CCR **1.0**, peak VRAM **7,556.78 MB**, 0 OOM downgrades, **386.04 s** total (250.0 s first-process model load). Baseline on the same clip: **1.0/1.0**, mIoU **0.857**, peak **7,557.33 MB**, **234.59 s**. Real baseline/improved comparisons on the 20 s cooking and 30 s driving clips, and the long 10-minute API+worker stress, are reported in Section 5; full 325 s / 500 s multi-prompt scans were not run because one 15-frame window already took **73.8 s** (Section 6).
- **Gemini selection is evidence-based, not assumed.** Live `Models.list()` returned 34 models; 2 were reliably callable. `gemini-3.5-flash-lite` won the live audit (Task A 5/5, Task B 3/3, R@IoU0.3 1.000 vs 0.667, mean IoU 0.671 vs 0.515, FP 0 vs 1) and stays primary; `gemini-3.1-flash-lite` is the audited fallback. Retired `gemini-2.5-flash-lite`/`2.5-flash` returned 404 for new users; newer flash variants returned 503/504 in the audit window; experimental helium/hydrogen were slow or failed.
- **Real refined prompts:** 40/40 live refinements saved for every unique matched-subset prompt; 2 fidelity additions were caught and corrected; the harness uses the real map, not the whitespace fallback. Live Gemini on demo improved from raw **Recall 0.0 / mIoU 0.121** to refined **Recall 1.0 / mIoU 0.811**; the effect varied on clips (cooking still missed at IoU 0.3; driving refined gained R@IoU0.5 but added a false candidate).
- **Demo bundle:** `eval_results/demo_bundle/` (ignored, ~MB scale) contains `live_short_demo/` and `precomputed_real_results/` with real detections, clips and app-exported ZIPs. See its README.

### 1.1 Session-3 additions (same release, before final push)

- **Admin Benchmarks tab + Admin-only API:** `GET /api/v1/admin/benchmarks` (Administrator only; Dataset Administrators/Annotators 403) and sidebar **Benchmarks** (`#/benchmarks`, admin-only). It reads the committed, PII/path-free `docs/benchmarks/latest_benchmarks_summary.json` (<50 KB) with all 13 real KPI runs, the 34-model Gemini audit, raw-vs-refined examples, the real `long_10min` stress and the plug-and-play adapter evaluation contract. Optional local `eval_results/benchmark_kpis/` rows appear only as a separately labelled, allow-listed read-only overlay; a fresh clone renders from the snapshot with no `eval_results/`.
- **Review consolidation note (adjudication deferred):** export consolidation in `backend/app/services/pipeline.py` carries an explicit future-strategy hook comment (`adjudication_strategy = "latest_reviewed_at"` is the only MVP strategy); read-only notes in Export and admin Dataset views explain that each candidate is exported once using its latest saved verdict and that multi-reviewer adjudication is not part of this release. No verifier role/UI/workflow exists; documented in `FINAL_MVP_SCOPE_AND_FUTURE_WORK.md`.
- **New planning/handover docs:** `ACCEPTANCE_TEST_PLAN_2026-12.md` (Monday Dec 21 plan, distinct from this executed report), `FINAL_MVP_SCOPE_AND_FUTURE_WORK.md` (for Judith: delivered MVP, entry points, explicitly deferred work), `BENCHMARK_ADAPTER_CONTRACT.md`.
- **Pre-video full code/visual audit:** `frontend/qa/session3_preflight.cjs` passed **14/14 checks** and captured **25 screenshots** across login/inactivity, Admin Users/reset/invite, Admin Benchmarks (desktop+mobile), Dataset/New Search, running+canceled search, Review desktop 1280×720, stale 412, independent Bruno, mobile 390×844 and Export; zero page/console/unexpected HTTP errors, zero horizontal overflow, zero broken images. Evidence: `docs/evidence/session3-preflight-visual-qa.json` and ignored `eval_results/preflight_visual_qa/`. Browser QA (`--beta`, `--review-integrity`, `--review-ux`, `session2-audit`) all RC 0: `docs/evidence/session3-browser-qa.txt`.
- **Pre-video visual defect fixed:** the Benchmarks stress card printed an unrounded float (`302.38173410013 s`); now formatted to one decimal (`302.4 s`). Preflight also primes the video frame before screenshots (QA capture only) so desktop review screenshots never show a black first-frame.
- **Subtitled demo video:** recorded only after these checks passed; artifacts live only in ignored `eval_results/demo_video/` and reusable scripts/docs are committed (`frontend/qa/record_demo_video.cjs`, `scripts/build_demo_video.py`, `docs/FINAL_DEMO_VIDEO_SCRIPT.md`).


### 1.2 Independent audit remediation record (2026-12-19, branch `fix/audit-remediation`)

The independent repository audit of `main` @ `1896816` confirmed the core tests but found the following; all code/hygiene items below are fixed and verified on the remediation branch, and the documentation was truth-passed:

| Finding | Remediation | Verification |
|---|---|---|
| Effective default `VLM_AUTH_REQUIRED=false`; legacy `/projects*`/project-owned rows anonymous even when auth was on; `/adapters`, `/system/media`, `/api/docs`/openapi public | `Settings.auth_required` now defaults **true**; launchers default to auth-required + empty static token + Alembic schema authority and print the active mode; `-OpenLocal`/`--open-local` is the sole explicit open-development opt-out. Legacy `/projects*`, project `/videos|jobs|candidates|exports` require a signed-in manager (anonymous 401, annotator 403); shared dataset resources keep membership semantics; static `VLM_API_TOKEN` authenticates only as an API administrator, not a session. `/adapters` and `/system/media` require auth; `/api/docs|redoc|openapi.json` are 404 unless `VLM_EXPOSE_API_DOCS=true`; `/health` exposes only the DB dialect; media diagnostics omit executable paths | `tests/test_security_matrix.py`, `test_dataset_authz.py`, `test_security.py`, `test_auth*`; isolated auth probes recorded in `docs/evidence/audit-remediation-*` |
| Anonymous login/reset/refine abuse; undeliverable self-service reset requests minted orphan tokens | In-process sliding-window limiter (`VLM_RATE_LIMIT_ENABLED=true`, 10/min per client+route) on login, reset request/confirm and prompt refine → `429 RATE_LIMITED` with `Retry-After`; disabled explicitly in conftest/browser-QA harnesses. `POST /auth/password-reset/request` returns `501 EMAIL_DELIVERY_UNAVAILABLE` by default; administrator-generated single-use links from Users → Reset password remain the working flow; local dev logging still opt-in only | `tests/test_rate_limit.py`; updated `test_auth_refresh_reset.py`; Forgot-password copy; browser QA |
| `VideoJevAdapter.is_available()` advertised `available: true` / `videojev-4b-unknown` on Windows with no engine; hardcoded demo password; test temp-tree leak; corrupted evidence encodings | Adapter availability now requires `video_grounding` + `torch` importable and an existing config; unavailable state is `videojev-4b-unavailable`. Recording script derives an ephemeral per-run password (or `VLM_DEMO_PASSWORD`). conftest disposes DB + removes its temp tree at session finish/atexit. Evidence text normalised to clean UTF-8 | `tests/test_videojev.py`; `node --check`; pytest scratch check; UTF-8/NUL scan of `docs/evidence/*.txt` |
| Vite `7.3.7` critical Dependabot advisory #36 (GHSA-p4f5-76q4-ffq7) | Upgraded lockfile + `package.json` to **vite 7.3.8** (`^7.3.8`); `npm audit` reports 0 vulnerabilities; test/build rerun | `npm test` 27 files/323 tests; `npm run build`; lockfile inspection; GitHub alert checked after push in final report |
| Documentation contradictions (stale README/TEST_PLAN/requirements/reset manual/SSE wording/role assignment/A11/A22) and missing Week 06–08 / Sprint 3–5 / slide deliverables | Truth pass across README, TEST_PLAN, INSTALLATION_MANUAL, REQUIREMENTS, FINAL_MVP_SCOPE, this report, IMPLEMENTATION_LOG, RELEASE_NOTES and API_CONTRACTS; all missing Markdown weekly/sprint/register/backlog deliverables and slide-by-slide blueprints added under `docs/` and `presentations/source/` (no PPTX/Office binaries generated) | this report §1.2/§10.4; `docs/evidence/audit-remediation-*`; markdown inventory in final report |

**Fresh audit-remediation gates:** backend **511 passed, 9 skipped in 190.71 s** (full suite after adding security/rate-limit/adapter tests; 4 opt-in live-Gemini tests run separately: **15 passed in 6.76 s**), ruff clean; frontend 27 files / 323 tests + Vite 7.3.8 build; WSL2 engine **97 passed in 46.10 s**; smoke 26/26; four Playwright browser suites + 14-check preflight fresh; isolated fail-closed probe PASS; Alembic single head/check clean; live DB untouched at `a3d5c7e9b1f2`; secret/binary/UTF-8 scan clean. Exact timings/evidence are in §7, §10.4 and `docs/evidence/audit-remediation-*`.

## 2. Commit log and defect log

### 2.1 Commits on `feat/post-beta-rc1`

| Commit | Scope |
|---|---|
| `91b4e32` | Phase 0 evaluation data/manifest and ignore rules |
| `d6c2348` | Phase 1 adapter cleanup, mock labels, Improve prompt, exports |
| `70eb01f` | Phase 2 frame-accurate review, playback scope, mobile, clips |
| `095a851` | Phase 3 independent per-reviewer annotations, inactivity logout, reset links |
| `d69864f` | Phase 4 staged progress, progressive review, cancel/restart, export formats/polarity |
| `770cf2f` | Phase 5A algorithm presets, timing instrumentation, KPI harness, eval prep |
| `9a91f36` | Session-2 Step 0: canceled searches clearly shown as Canceled + additive `canceled_videos`; independent-annotation and mobile browser QA; Session-2 audit script |
| `63b5b20` | Session-2 Step 1/2: live Gemini audit result, audited fallback, native `smoke_videojev.py`, DB migration evidence |
| `HEAD (this documentation commit)` | Session-2 Step 4: acceptance report, Jan-8 slide notes, demo-bundle documentation |

Exact migration/push/merge commands are in Section 8. No push or merge to `main` was performed.

### 2.2 Defect log (found during zero-trust audit; all closed)

| ID | Finding | Severity | Fix | Verification |
|---|---|---|---|---|
| S2-01 | All-canceled search history mapped `status=failed` + "Job canceled" to generic "Did not complete" on the dataset page | Medium (user-facing misclassification) | Additive `canceled_videos` in `SearchOut` (legacy `status`/text unchanged); UI maps all-canceled to **Canceled**, shows explicit counts and **Retry canceled**; mixed failed/canceled uses **Retry failed & canceled** | Backend `test_canceled_search_display.py`; frontend `historySearchStatus` tests; Playwright `session2-audit` canceled history + search; default QA cancel/retry flow; commit `9a91f36` |
| S2-02 | Browser QA `--beta` and `reviewIntegrity` still asserted the old single-owner contract (expecting 412/403/read-only when another reviewer had decided) | High (QA false failures would mask regressions) | Rewrote assertions for independent per-reviewer rows: two reviewers both 200, no leak, own rows preserved; same-user 412 stale/recovery retained | `--beta`, `--review-integrity`, default `integration.cjs` all pass; commit `9a91f36` |
| S2-03 | QA browser launcher required Playwright revision 1234 while installed Chromium was 1259; default QA failed to start | Medium (QA environment) | Optional `PLAYWRIGHT_CHROMIUM_EXECUTABLE` env override in `qa/browser.cjs` (uses already-installed browser; no download) | All QA suites run with installed Chromium 160.0.8195.19; commit `9a91f36` |
| S2-04 | QA expected old retry button label and old partial-results setup after Phase 4 added canceled-row retry | Medium (QA drift) | Updated expectations to current labels and to cancel the second replacement before the worker so a real partial result is exercised | Default QA dataset lifecycle passes; commit `9a91f36` |
| S2-05 | `gemini-2.5-flash-lite` was listed by the API but returned 404 "no longer available to new users"; fallback alias `gemini-flash-lite-latest` was unverified | High (model availability) | Live audit; configure audited primary `gemini-3.5-flash-lite` and audited fallback `gemini-3.1-flash-lite`; remove unverified alias; document re-audit instruction | `eval_results/gemini_model_audit.json`; backend prompt/Gemini tests 20 passed, 4 skipped; commit `63b5b20` |
| S2-06 | Two live refinements violated strict fidelity: "taste the stir fry" became "A person tastes..." and "overtakes another vehicle" gained "on the road" | Medium (silent semantic drift) | Manual diff of all 40 pairs; production `refine_prompt` re-run once for those two; both now faithful; soft notes kept transparent | `eval_results/raw_to_refined.json` `fidelity_audit`; 40/40 success |
| S2-07 | `scripts/smoke_videojev.py` used the legacy project/action API and did not collect native search/export evidence | Medium (broken real-model smoke path) | Rewrote to native `/datasets` -> `/videos` -> `/searches` -> `/candidates` -> annotation -> `/exports`; `--adapter` so the same script can be dry-run with mock | Mock-adapter dry run: `SMOKE PASSED`, export ZIP verified; real WSL run in Section 5 |
| S2-08 | `docs/MODEL_EVALUATION.md` and handoff still implied old unverified defaults / no real refined map | Low (documentation drift) | Appended live audit, refined-map and real sample results; acceptance report and Jan-8 notes added | This report; docs commit |
| S2-09 | Full 325 s / 500 s multi-prompt VideoJev scans cannot finish in this session | Constraint, not a code defect | Stop the infeasible full run; measure and report real 40/20/30 s clips and 10 min single-prompt API stress; mark full-set and 20/30 min long runs PARTIAL/BLOCKED | Section 5/6 feasibility measurements; no fabricated KPIs |

Session-1 zero-trust fixes carried into this build and re-verified here: independent annotations with own-only projection/filters/counts (Section 4 A8); 2-hour sliding inactivity logout with readable notice (A9); admin-generated single-use reset links that revoke sessions (A9); mock adapter labels everywhere and Qwen stub removed (A1); frame/seconds review and final-bound clips (A5-A7); Optical PII-free exports (A7); staged progress, progressive candidates, cancel/restart (A10). Open critical defects: **0**.

## 3. Existing-DB migration evidence

During Sessions 1-2 the real personal DB `data/vlm_annotate.db` was deliberately left untouched (`f2a7b3c9d1e4`) while a copy was migrated first. **In Session-3 Phase D it was backed up to `data/backups/vlm_annotate.pre-rc1-20261218.db` and upgraded in place through `f2a7b3c9d1e4 -> a1c5e9b7d3f4 -> b9e4d2c6a7f1 -> a3d5c7e9b1f2` (head).** Post-upgrade live DB: revision `a3d5c7e9b1f2`, `integrity_check = ok`, FK violations 0, and row counts identical to the backup (users 3, datasets 3, dataset_memberships 2, videos 4, searches 5, search_videos 7, processing_jobs 8, candidates 36, annotations 8, dataset_exports 1, user_sessions 8, password_reset_tokens 0); `alembic heads` = single head `a3d5c7e9b1f2`, `alembic check` = "No new upgrade operations detected." The copy test evidence remains at `docs/evidence/db-migration-upgrade-20261218.txt`; the live upgrade verification is `docs/evidence/local-db-upgrade-20261218.txt`.

| Check | Before/after evidence |
|---|---|
| Integrity / foreign keys after upgrade | `pragma integrity_check = ok`; `pragma foreign_key_check = []` |
| Row counts preserved | users 3, datasets 3, memberships 2, videos 4, searches 5, search_videos 7, jobs 8, candidates 36, annotations 8, exports 1, sessions 8, reset tokens 0 |
| Column/table additions | `annotations.review_version` added; `annotation_clocks` seeded for all 8 annotations; `user_sessions.last_activity_at` backfilled; `processing_jobs.stages_json` added |
| Annotation ownership/verdicts | Existing annotation rows, `reviewer_user_id`, verdicts and text preserved; clocks match `candidate.review_version` (e.g. annotation 1 -> clock 1, annotation 2 -> clock 3) |

Full machine-readable copy-test evidence: `docs/evidence/db-migration-upgrade-20261218.txt`; live upgrade evidence: `docs/evidence/local-db-upgrade-20261218.txt`.

## 4. Acceptance matrix (Dec 25 sign-off scope)

Status legend: **PASS** = executed and asserted in this session; **PARTIAL** = some acceptance evidence exists but a stated part is not executed; **BLOCKED** = not executable with available hardware/time and recorded as such.

| ID | Requirement | Expected evidence | Actual / evidence | Status |
|---|---|---|---|---|
| A1 | Mock adapter is unmistakable; Qwen stub not selectable; only mock/gemini/videojev adapters | Labels on NewSearch, Search, Review, Export; `/adapters` has no qwen | Playwright `session2-audit` desktop+mobile asserts mock disclaimer, no Qwen option in UI, `/adapters` = mock/gemini/videojev; default QA; `smoke_e2e` provenance | **PASS** |
| A2 | Gemini Improve prompt with optional custom instruction, apply/discard; errors keep prompt | UI sends prompt/instructions, shows suggestion, apply updates prompt | Playwright `session2-audit` intercepted `/prompts/refine` and verified request body + apply; backend prompt tests; live production `refine_prompt` used for 40/40 real prompts | **PASS** |
| A3 | Gemini model chosen from live discovery/microbench, not assumed | Model table + configurable primary/fallback | 34 models listed; 4 callable audited; 3.5-lite primary, 3.1-lite fallback; evidence `eval_results/gemini_model_audit.json`; config commit `63b5b20` | **PASS** |
| A4 | Real cached refined prompts for every unique prompt in matched subset | `raw_to_refined.json` genuine Gemini output; fallback never used | 40/40 successes; 2 fidelity additions corrected; `raw_to_refined.json` + `fidelity_audit`; harness config records file map | **PASS** |
| A5 | Frame-accurate review with Frames|Seconds, step, Set Start/End, desktop and mobile 390x844 | No overflow; touch targets usable; controls visible | Default/frame-review QA desktop; `session2-audit` mobile 390x844 measures 8 controls >=44 px, steps frame + Set Start, toggles Frames|Seconds, no overflow; 323 frontend tests | **PASS** |
| A6 | Playback scope: Play selected interval vs Play full context; full video/clip switching | Both modes available and functional | Playwright `session2-audit` both viewports; `frameReview`/`secondsReview`/`beta` playback QA; frontend playback tests | **PASS** |
| A7 | Exports: final-interval clips, OpenLABEL + manifest + labels CSV (+ ActivityNet/THUMOS), polarity, no account PII; free-text note exported in labels.csv/manifest | ZIP members and labels verified; rejected clips kept as negative | Backend export/PII tests; Playwright export selector + mock notice; real live app exports verified in `export_verification.json` (members, flags) | **PASS** |
| A8 | Independent per-reviewer annotations; no projection/leak; own filters/counts; stale 412; clear/recreate; export latest | Two reviewers both save; each sees only own; same-user stale 412 + recovery | Backend independent/clock tests; Playwright `--beta`, `--review-integrity`, `--review-races`, default QA, `session2-audit` Ana/Bea own verdicts only | **PASS** |
| A9 | 2 h sliding inactivity logout with readable notice; admin single-use reset links; old sessions revoked | 401 code + UI notice; reset once, short password rejected, old password/token rejected | Backend inactivity/reset tests; Playwright `session2-audit` simulated 401 notice and mobile reset UI end-to-end incl second-use invalid | **PASS** |
| A10 | Staged progress, canceled display/retry, progressive review, cooperative cancel/restart | Canceled shown as Canceled; retry works; partial candidates visible; cancel stops job | Backend cancel/retry/progressive tests; Playwright default lifecycle + `session2-audit` Canceled UI/progressive; real GPU cancel probe in Section 5.4 | **PASS** |
| A11 | Existing-DB migration preserves data and constraints | Copy old DB upgraded; counts/rows preserved; fresh upgrade passes | Copy test `docs/evidence/db-migration-upgrade-20261218.txt`; **live local `data/vlm_annotate.db` was backed up (`data/backups/vlm_annotate.pre-rc1-20261218.db`) and upgraded in place to `a3d5c7e9b1f2`** during Session-3 Phase D: integrity `ok`, FK 0, counts preserved (users 3, datasets 3, memberships 2, videos 4, searches 5, search_videos 7, jobs 8, candidates 36, annotations 8, exports 1, sessions 8, reset tokens 0). Evidence `docs/evidence/local-db-upgrade-20261218.txt`; audit re-verified unchanged/healthy at `a3d5c7e9b1f2` | **PASS** |
| A12 | Real `smoke_videojev.py` on demo_short through WSL API+worker | SMOKE PASSED; real candidate, review, export ZIP | `eval_results/demo_bundle/live_short_demo/smoke_result.json` | **PASS** |
| A13 | Real GPU VideoJev KPI sample on demo_short | Measured recall/IoU/CCR/VRAM/runtime | `kpi_videojev_demo_raw_improved_n1.json` etc; table Section 5.2 | **PASS** |
| A14 | Baseline vs improved on 3-4 representative cooking+driving videos; OOM/runtime/FP/review load | 3+ real videos; keep only demonstrated better tradeoff | Real GPU pairs: demo_short 40 s, real cooking 20 s clip, real driving 30 s clip (table 5.2); baseline matched or beat improved on all three (demo mIoU .857 vs .838; cooking .833 vs .433; driving tied .492); 0 OOM, peak 7.1-7.6 GB; larger full-length videos not run (Section 6); no improved trade-off demonstrated on this real sample | **PARTIAL** |
| A15 | Matched VideoJev winning config vs winning Gemini on same subset | Same videos/prompts; all KPIs + errors | Real 3-clip matched subset completed for VideoJev improved raw and live Gemini raw+refined; full-length videos / larger 6-8+4-6 subset not run | **PARTIAL** |
| A16 | Raw vs real refined prompts A/B (VideoJev + Gemini) with 3 concrete before/after examples | GT, prompts, predictions, IoU/recall delta | 4 real examples in `raw_vs_refined_examples.json` and Section 5.3; VideoJev refined on demo, Gemini raw/refined on 3 clips | **PASS** |
| A17 | Long-video real API+worker search on long_10min (mandatory); 20/30 min as time allows | Real candidates, timings, VRAM, job survival | Section 5.4; 20/30 min not run | **PASS** |
| A18 | Long-video job survives reload/disconnect; cooperative Cancel + Restart | Progress persists, fresh client sees it; cancel/retry verified | Section 5.4 reload samples + cancel probe; 20/30 min not tested | **PASS** |
| A19 | Demo bundle `live_short_demo/` + `precomputed_real_results/` with inputs, configs, clips, ZIPs | Complete ignored bundle + checksums | `eval_results/demo_bundle/` (README, inputs, predictions, kpi, clips, exports, checksums); export verification JSON | **PASS** |
| A20 | Full 53-video held-out GPU rerun | All cooking+driving held-out videos | Not run: measured 73.8 s per 15-frame window and multi-prompt hours/video; last reference 2026-12-04 retained | **BLOCKED** |
| A21 | Fast regression: backend, frontend, engine, smoke_e2e, browser QA | All green | Section 7 | **PASS** |
| A22 | Security/hygiene: no secrets/weights/datasets/MP4/DB/temp committed; ignored; cleanup | Clean worktree; no `.env`/keys/weights/media DB tracked; ignored runtime data; evidence UTF-8 | Secret/binary scan: 0 API keys, tokens, private keys or tracked media/DB/zip/weights; only `.env.example` among `.env*`; **0 runtime/model/media binaries tracked; one historical 2.07 MB course input document (`docs/inputs/2026-11-19/VLM_Annotate_Design_Description_v1.2.docx`) is intentionally retained**. Remediation added fail-closed auth, rate limits, legacy gating, security headers, Vite 7.3.8 and UTF-8 evidence; see §1.2/§10.4 | **PASS** |
| A23 | Acceptance report, Jan-8 slide notes, WhatsApp update | Documents ready for Antonio/Gordan | This report, `KPI_AND_PIPELINE_SLIDES_JAN8.md`, final response Section 2 | **PASS** |
| A24 | Admin Benchmarks API + tab (real KPIs, model audit, A/B examples, long stress, historical label, adapter contract), fresh-clone snapshot, admin-only | Admin 200; non-admin 403; snapshot <50 KB no secrets/paths; UI renders all sections without overflow/errors | `test_admin_benchmarks.py`; `frontend/src/lib/benchmarks.test.ts`; `frontend/qa/session2-audit.cjs`; visual preflight evidence | **PASS** |
| A25 | Verifier role architectural placeholder only (no full workflow) | Extension hook comment/docs + subtle read-only note in Export/admin Dataset UI; no verifier role exposed | `pipeline.py` hook; `frontend/src/lib/verifier.test.ts`; preflight Export screenshot; `FINAL_MVP_SCOPE_AND_FUTURE_WORK.md` | **PASS** |
| A26 | Missing supervisor deliverables + subtitled demo video | Acceptance Test Plan; Final MVP scope; Benchmarks/Verifier references consistent; 3 MP4 variants + SRT + scripts; report updated | `ACCEPTANCE_TEST_PLAN_2026-12.md`, `FINAL_MVP_SCOPE_AND_FUTURE_WORK.md`, `BENCHMARK_ADAPTER_CONTRACT.md`, `FINAL_DEMO_VIDEO_SCRIPT.md`, `eval_results/demo_video/` | **PASS** |
| A27 | Pre-video full diff/code audit + real visual screenshot QA across every critical screen | Console/network/overflow/image checks green; screenshots inspected | `frontend/qa/session3_preflight.cjs` 14 checks/25 screenshots; `docs/evidence/session3-preflight-visual-qa.json`; `docs/evidence/session3-browser-qa.txt`; bug: benchmark float formatting fixed | **PASS** |

## 5. Real-model evidence

### 5.1 Live Gemini model audit (2026-12-18)

See `docs/MODEL_EVALUATION.md` "Session 2" section and `eval_results/gemini_model_audit.json` for the complete 34-model listing and per-call JSON. Key result: only `gemini-3.1-flash-lite` and `gemini-3.5-flash-lite` completed the audit reliably; 3.5 won detection quality (3/3 clips, R@IoU0.3 1.000, mean IoU 0.6705, FP 0) and was kept primary, with 3.1 as audited fallback. Task A 5/5 refinements for both; 3.1 faster (median 0.94 s vs 5.29 s). The API key was read from `.env`; it is never printed or committed.

### 5.2 Real VideoJev and Gemini sample results

| Run | R@IoU0.3 | R@IoU0.5 | Coverage | mIoU | CCR (2 s) | CCR strict | FP@0.3 / precision | Candidate sec / review load | Load / first clip / total s | peak VRAM / OOM | Errors |
|---|---:|---:|---:|---:|---:|---:|---|---:|---|---|---|
| demo_short 40 s / VideoJev baseline / raw | 1.00 | 1.00 | 1.00 | 0.857 | 1.00 | 1.00 | 0 / 1.00 | 35.0 s / 0.875 | 135.4 / 234.5 / 234.6 | 7557.3 MB / 0 | [] |
| demo_short 40 s / VideoJev improved / raw | 1.00 | 1.00 | 1.00 | 0.838 | 1.00 | 0.00 | 0 / 1.00 | 32.5 s / 0.812 | 250.0 / 385.9 / 386.0 | 7556.8 MB / 0 | [] |
| demo_short 40 s / VideoJev improved / refined | 1.00 | 1.00 | 1.00 | 0.821 | 1.00 | 0.00 | 0 / 1.00 | 31.0 s / 0.775 | 180.4 / 260.7 / 260.8 | 7471.4 MB / 0 | [] |
| demo_short 40 s / Gemini 3.5-lite / raw | 0.00 | 0.00 | 0.00 | 0.121 | - | - | 1 / 0.00 | 7.0 s / 0.175 | 0.0 / - / 16.8 | n/a / 0 | [] |
| demo_short 40 s / Gemini 3.5-lite / refined | 1.00 | 1.00 | 1.00 | 0.811 | 1.00 | 1.00 | 0 / 1.00 | 37.0 s / 0.925 | 0.0 / - / 5.7 | n/a / 0 | [] |
| cooking clip 20 s / VideoJev improved / raw | 1.00 | 0.00 | 0.00 | 0.433 | 0.00 | 0.00 | 0 / 1.00 | 6.5 s / 0.325 | 184.7 / 251.6 / 251.7 | 7471.8 MB / 0 | [] |
| cooking clip 20 s / VideoJev baseline / raw | 1.00 | 1.00 | 1.00 | 0.833 | 1.00 | 0.00 | 0 / 1.00 | 12.5 s / 0.625 | 195.9 / 266.6 / 266.8 | 7067.6 MB / 0 | [] |
| cooking clip 20 s / Gemini 3.5-lite / raw | 0.00 | 0.00 | 0.00 | 0.200 | - | - | 1 / 0.00 | 3.0 s / 0.150 | 0.0 / - / 6.4 | n/a / 0 | [] |
| cooking clip 20 s / Gemini 3.5-lite / refined | 0.00 | 0.00 | 0.00 | 0.267 | - | - | 1 / 0.00 | 4.0 s / 0.200 | 0.0 / - / 7.7 | n/a / 0 | [] |
| driving clip 30 s / VideoJev improved / raw | 1.00 | 0.00 | 1.00 | 0.492 | 1.00 | 1.00 | 0 / 1.00 | 30.0 s / 1.000 | 203.1 / 292.4 / 292.6 | 7556.8 MB / 0 | [] |
| driving clip 30 s / VideoJev baseline / raw | 1.00 | 0.00 | 1.00 | 0.492 | 1.00 | 1.00 | 0 / 1.00 | 30.0 s / 1.000 | 234.0 / 318.6 / 318.7 | 7323.0 MB / 0 | [] |
| driving clip 30 s / Gemini 3.5-lite / raw | 1.00 | 0.00 | 1.00 | 0.492 | 1.00 | 1.00 | 0 / 1.00 | 30.0 s / 1.000 | 0.0 / - / 5.6 | n/a / 0 | [] |
| driving clip 30 s / Gemini 3.5-lite / refined | 1.00 | 1.00 | 1.00 | 0.615 | 0.00 | 0.00 | 1 / 0.50 | 26.0 s / 0.867 | 0.0 / - / 5.0 | n/a / 0 | [] |

Reading notes: `cold_load_seconds` is measured per CLI process by the engine (`model_load_s`). The first VideoJev process ran with cold OS page cache (249.99 s); later processes had warm page cache (135.4-234.0 s), so cold-load comparisons between modes are **not** like-for-like. `time_to_first_clip_seconds` includes model load; Gemini has no local cold load or VRAM readout (`null`/0). **Baseline vs improved on the three real clips:** demo - baseline mIoU 0.857 vs improved 0.838 and strict CCR 1 vs 0 (recall 1.0 both); cooking - baseline R@0.5 1.0 / CCR 1.0 / mIoU 0.833 vs improved R@0.5 0 / CCR 0 / mIoU 0.433; driving - identical interval [0,30] and mIoU 0.4917 in both. Inference (total minus load) was demo 99.2 s baseline vs 136.0 s improved, cooking 67.7 s vs 65.4 s, driving 81.6 s vs 86.1 s. The real sample does **not** demonstrate improved's recall-first trade-off; baseline matched or beat improved on all three clips (dominating boundaries on demo/cooking). The prior Phase-5A Charades-STA ablation (822 queries) is the larger evidence for improved; do not flip the default from 3 clips, but do not claim improved as validated on these held-out clips - a full-video tuning decision is an open item for Gordan. Real refined prompt on VideoJev demo: mIoU 0.821 vs raw 0.838, recall 1.0 both. Live Gemini demo changed from raw miss (Recall 0.0, mIoU 0.121, FP 1) to refined hit (Recall 1.0, mIoU 0.811, FP 0).

### 5.3 Raw vs refined prompts - concrete before/after examples (real runs)

- **demo_short - gemini-3.5-flash-lite (live)** - GT [5.0, 35.0] s.
  - Raw: "add salt rice wine soy sauce and corn starch to a bowl and mix" -> prediction [31.0, 38.0] s, IoU **0.1212**, R@0.3/0.5 = 0/0.
  - Refined: "add salt, rice wine, soy sauce, and corn starch to a bowl and mix them together" -> prediction [1.0, 38.0] s, IoU **0.8108**, R@0.3/0.5 = 1/1 (delta IoU +0.6896).
  - Reading: Raw Gemini missed the event at IoU>=0.3 (predicted tail only); the real refined prompt moved the candidate onto the full event and removed the false positive.
- **demo_short - VideoJev-4B improved (real GPU)** - GT [5.0, 35.0] s.
  - Raw: "add salt rice wine soy sauce and corn starch to a bowl and mix" -> prediction [1.0, 33.5] s, IoU **0.8382**, R@0.3/0.5 = 1/1.
  - Refined: "add salt, rice wine, soy sauce, and corn starch to a bowl and mix them together" -> prediction [1.5, 32.5] s, IoU **0.8209**, R@0.3/0.5 = 1/1 (delta IoU -0.0173).
  - Reading: VideoJev already found the event with the raw prompt; refinement produced a small boundary shift and no recall/CCR gain on this clip.
- **driving_clip (2014-06-25-16-45-34_stereo_centre_02, 65-95 s) - gemini-3.5-flash-lite (live)** - GT [3.6666666667, 18.4166666667] s.
  - Raw: "the ego vehicle is stopped" -> prediction [0.0, 30.0] s, IoU **0.4917**, R@0.3/0.5 = 1/0.
  - Refined: "The ego vehicle is stopped." -> prediction [0.0, 15.0] s, IoU **0.6154**, R@0.3/0.5 = 1/1 (delta IoU +0.1237).
  - Reading: Refinement improved best IoU (0.492 -> 0.615) and R@IoU0.5, but returned a second interval that is a false positive at IoU>=0.3 and shortened the true interval enough to miss CCR 2 s tolerance; a real precision/boundary trade-off.
- **cooking_clip (7D4uMKxLDT0, 62-82 s) - gemini-3.5-flash-lite (live)** - GT [3.0, 18.0] s.
  - Raw: "mix egg whites and olive oil together" -> prediction [11.0, 14.0] s, IoU **0.2**, R@0.3/0.5 = 0/0.
  - Refined: "mixing egg whites and olive oil together" -> prediction [9.0, 13.0] s, IoU **0.2667**, R@0.3/0.5 = 0/0 (delta IoU +0.0667).
  - Reading: Both predictions were shorter than the 15 s GT event (IoU < 0.3); refined improved IoU slightly (0.200 -> 0.267) but did not recover R@IoU0.3.

### 5.4 Long-video real API + worker stress (`long_10min`)

- Search **6** (`mix egg whites and olive oil together`) on `long_10min` (600 s, 1 prompt, GT event [65, 80] s for `7D4uMKxLDT0:s0`): final status **done**, videos done **1/1**, API job elapsed **334.9 s**, queue wait **56.9 s** before job start; error `None`.
- Candidates returned: **3**; **no candidates were available while the single long job was still scanning** (the API returned 0 while running; all 3 candidates and clips appeared at job completion). Progressive review during an active multi-video batch was verified separately by backend/Playwright tests and the real API smoke, not by this single-video long search.
- Engine metrics (`long_10min_engine/metrics.json`): window counts **{'coarse.succeeded': 30, 'refine.succeeded': 7}**, inference total **302.4 s**, peak VRAM **7556.76 MB**, OOM downgrades **0**, failed attempts **0**, permanent failed windows **0**, coverage gaps **0**, events **3**.
- Job 9 stages: queued: 56.9 s; preparing: 0.3 s; scanning: 267.6 s (30/30 windows); refining: 64.3 s; finalizing: 0.2 s; clips: 2.3 s (3/3 windows). Adapter `videojev` / `videojev-4b-0.1.0`, status succeeded; task was **warm-model** (model loaded by the preceding real smoke job; engine `model_load_s` 0). First candidate/clip readiness = at job completion, **334.9 s** after job start.
  - candidate id 6 [71.5, 78.5] s, score 0.9984: IoU vs [65,80] = **0.4667**, R@0.3=True, R@0.5=False.
  - candidate id 8 [97.5, 100.5] s, score 0.6676: IoU vs [65,80] = **0.0**, R@0.3=False, R@0.5=False.
  - candidate id 7 [494.5, 507.5] s, score 0.9262: IoU vs [65,80] = **0.0**, R@0.3=False, R@0.5=False.
  - Long-search summary: best IoU **0.4667**, R@IoU0.3 **1.0**, R@IoU0.5 **0.0**, coverage **0.0**, CCR **0.0**, predicted **3** with **2** false positives at IoU>=0.3 (precision 0.3333); candidates at [97.5,100.5] and [494.5,507.5] are false positives for this query. Candidate seconds 23.0 s, review load 0.0383. Real engines are recall-first, so the narrow/extra candidates are reviewer work, not silent failures.
- **Job survival / reload:** a second independent HTTP client (`fresh`) polled the search while the first client orchestrated; no job state is held in the client. During scanning the fresh client read `running`, 0/1 done, and all 30/30 coarse + 7/7 refine windows completed on the worker; after completion the same fresh client read `done` with 3 candidates and ready clips. API and worker are separate OS processes (logs `live_api/logs/{api,worker}.log`); the worker was not restarted. This verifies reload/reconnect independence at the HTTP/worker level; a real browser refresh against the live dataset was covered by the same native endpoints in the Playwright audit with mock.
- **Cooperative cancel + restart probe** on the real GPU worker (cooking clip search, started while the model was warm): cancel request HTTP **200** at 2.74 s; state after cancel `{"status": "failed", "canceled_videos": 1, "done_videos": 0, "failed_videos": 1, "error_message": "Job canceled", "at_s": 2.77}` (status failed, canceled_videos 1, error 'Job canceled', 2.8 s elapsed); retry request HTTP **202** with body `{"status": "queued", "queued_videos": 1, "failed_videos": 0, "canceled_videos": 0}`; the retried job completed **done** and returned candidate [10,16.5] s (same real detection as the harness improved run).

### 5.5 Admin Benchmarks tab, evaluation contract and review consolidation

- **Admin Benchmarks:** committed snapshot [docs/benchmarks/latest_benchmarks_summary.json](benchmarks/latest_benchmarks_summary.json) is generated by `scripts/build_benchmarks_snapshot.py` from the real Session-2 evidence; `GET /api/v1/admin/benchmarks` is Administrator-only (tested 200 admin / 403 dataset_admin+annotator / 401 anonymous) and overlays optional local `eval_results/benchmark_kpis/kpi_*.json` rows with a strict field allowlist. UI tests: `backend/tests/test_admin_benchmarks.py` (5), `frontend/src/lib/benchmarks.test.ts` (4), router tests; browser visual-qa screenshots in the Session-3 preflight record.
- **Evaluation contract:** adapter protocol (`VLMAdapter`), `scripts/benchmark_kpis.py` CLI flags/outputs, deterministic KPI JSON schema (`kpi_benchmark_v1`), extension steps and the honest boundary (new model still needs an adapter + runner branch; `--model` currently `videojev|gemini`) are displayed in Admin → Benchmarks and documented in `docs/BENCHMARK_ADAPTER_CONTRACT.md`.
- **Review consolidation note:** each reviewer's row remains independent per `(candidate_id, reviewer_user_id)`; MVP export keeps `latest_annotations_by_candidate` (`reviewed_at` then annotation id). The pipeline hook comment names the future adjudication seam without shipping a role or UI. Read-only note title/text comes from `frontend/src/lib/verifier.ts` ("How review decisions are exported"); shown in Export for managers and in Dataset view for Administrators only.
- **Tuning boundary (unchanged):** baseline matched/beat improved on all three real clips; prior Phase-5A Charades-STA evidence favours improved recall. Default not flipped; decision flagged for Gordan / full-video benchmark.
- **Docs:** `ACCEPTANCE_TEST_PLAN_2026-12.md` is the pre-execution plan (not results); `FINAL_MVP_SCOPE_AND_FUTURE_WORK.md` separates delivered MVP, architectural entry points and explicitly deferred AWS/Verifier/scheduler/full-GPU-benchmark work.

## 6. Feasibility, hardware and what was not run

- Host GPU: NVIDIA GeForce RTX 4060 Laptop GPU, 8,188 MiB, driver 621.01; WSL Ubuntu engine venv Python 3.12.3 + torch 2.8.0+cu128; weights `<HOME>/models/VideoJev-4B` (8.4 GB, native WSL; not committed). Windows root `.venv` (Python 3.14.4, no torch) is used for the app, Gemini API, tests and KPI scoring.
- One measured 15-frame coarse window (30 s at 1 fps) took **73.8 s** inference; the 40 s demo totalled **386 s** end-to-end including 250 s load. A full 325 s held-out video has about 20 coarse windows and 11 prompts (220 query-window calls before refinement), and driving has 7 global prompts at about 395-500 s. Running the full 53-video set or even the 5 full matched videos under this engine would take far beyond the session wall-clock (hours per multi-prompt video). The instrumented run was stopped intentionally and the real feasible matched subset was executed instead: `demo_short` (40 s), a real 20 s cooking clip (`7D4uMKxLDT0` 62-82 s) and a real 30 s driving clip (`2014-06-25-16-45-34_stereo_centre_02` 65-95 s), plus `long_10min` for the API/worker stress. All clips are cut from held-out source videos; GT offsets are recorded. Full-video R@IoU, coverage, CCR and review-load per held-out video are **not** measured in Session 2; the last full-set numbers are the 2026-12-04 reference (coverage 0.903 cooking / 0.895 driving; recall 0.863 / 0.475; CCR 0.79 / 0.87), not re-generated here.
- Long 20-minute and 30-minute API stress were not run (time); `long_10min` is the mandatory one. `smoke_videojev.py` was rewritten and dry-tested with mock; its real WSL result is recorded in Section 5/`eval_results/demo_bundle/live_short_demo/smoke_result.json`.
- `docs/REQUIREMENTS.md` was re-baselined to v1.4 on 2026-12-19 (NFR-11..14 etc. updated to tested status; USR-7/email transport marked deferred/partial); this report remains the current executed acceptance snapshot.

## 7. Verification gates — fresh final-tree runs (2026-12-19)

All rows below were executed fresh on the audit-remediation tree (clean UTF-8 evidence in `docs/evidence/audit-remediation-*`; machine-readable summary `audit-remediation-verification-20261219.json`). Prior Session-2/3 logs remain stored as dated historical artifacts only.

| Gate | Final result (2026-12-19) | Evidence |
|---|---|---|
| Backend ruff (`app`, `tests`) | **PASS — All checks passed!** | `audit-remediation-final-zero-regression.txt` |
| Backend pytest full (root `.venv` Python 3.14.4, torch absent) | **PASS — 511 passed, 9 skipped in 190.71 s** (4 opt-in live-Gemini tests **run and passed separately: 15 passed in 6.76 s**; 5 Windows symlink host limits skipped) | `audit-remediation-final-zero-regression.txt` |
| Alembic | **PASS — single head `a3d5c7e9b1f2`; current `a3d5c7e9b1f2`; no new upgrade operations** | `audit-remediation-final-zero-regression.txt` |
| Frontend `npm test` | **PASS — 27 files / 323 tests in 2.33 s** | `audit-remediation-final-zero-regression.txt` |
| Frontend `npm run build` | **PASS — tsc --noEmit + Vite 7.3.8 build in 1.08 s** | `audit-remediation-final-zero-regression.txt`; `frontend/package-lock.json` |
| WSL2 GPU engine pytest | **PASS — 97 passed in 46.10 s** (Python 3.12.3, torch 2.8.0+cu128, CUDA available, RTX 4060 Laptop) | `audit-remediation-engine-wsl-pytest-20261219.txt` |
| `scripts/smoke_e2e.py` (real ffmpeg, isolated open profile) | **PASS — 26/26 checks** | `audit-remediation-smoke-e2e-20261219.json` |
| Browser QA — Chromium 160.0.8195.19 | **PASS — `--beta` RC 0 (27.0 s); `--review-integrity` RC 0 (20.3 s); `--review-ux` RC 0 (91.6 s); `session2-audit` RC 0 (43.0 s, 15/15)** | `audit-remediation-browser-qa-20261219.txt` |
| Visual preflight | **PASS — 14/14 checks, 25 screenshots, zero errors/overflow/broken images**, run in 44.6 s | `audit-remediation-preflight-20261219.json`; ignored screenshots `eval_results/preflight_visual_qa_audit/` |
| Isolated fail-closed probe | **PASS** — default auth required; `/projects` GET/POST, `/datasets`, `/admin/benchmarks`, `/system/media`, `/adapters`, `/auth/me` → 401; `/api/docs`, `/api/redoc`, `/api/openapi.json` → 404; health 200 with `database: "sqlite"` and no path; `videojev` unavailable/`videojev-4b-unavailable`; `auto_create_schema: false` | `audit-remediation-final-zero-regression.txt`; `audit-remediation-verification-20261219.json` |
| Live Gemini opt-in | `VLM_RUN_LIVE_GEMINI=1` on `tests/test_prompt_refinement.py` → **15 passed in 6.76 s** (including the 4 opt-in live tests; no skip/failure) | `audit-remediation-final-zero-regression.txt` |
| Local DB | **integrity `ok`, FK violations 0, revision `a3d5c7e9b1f2`**, counts preserved (users 3, datasets 3, videos 4, searches 5, jobs 8, candidates 36, annotations 8) — not modified by tests/remediation | DB read-only check in `audit-remediation-final-zero-regression.txt` |
| Real GPU / held-out evidence (not rerun this date) | Stored 40 s GPU smoke, matched clips, `long_10min`; 2026-12-04 53-video accepted as **historical reference only** | `smoke-videojev-real-20261218.log`, `eval_results/`, `MODEL_EVALUATION.md`, §5.2 |

## 8. Operator commands, migration and sign-off checklist

Run from the repository root (Windows PowerShell shown; WSL/bash equivalents are in the README/INSTALLATION_MANUAL):

```powershell
# 1. Existing local DB (backup first; default path data/vlm_annotate.db)
cd backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m alembic current
cd ..

# 2. Fast regression gate
cd backend; ..\.venv\Scripts\python.exe -m pytest -q; ..\.venv\Scripts\python.exe -m ruff check app tests; cd ..
cd frontend; npm test; npm run build; cd ..
.\.venv\Scripts\python.exe scripts\smoke_e2e.py
node frontend\qa\integration.cjs --beta
node frontend\qa\session2-audit.cjs

# 3. GPU engine (WSL)
cd "<repo-root-in-WSL>"
video_grounding/.venv/bin/python -m pytest -q video_grounding/tests
# real API/worker recipe: see docs/INSTALLATION_MANUAL.md and eval_results/demo_bundle/README.md
# full-size rerun (hours; use the held-out selection and checkpoints):
video_grounding/.venv/bin/python scripts/benchmark_kpis.py --model videojev --dataset cooking --prompt-mode raw --algorithm-mode improved --run
video_grounding/.venv/bin/python scripts/benchmark_kpis.py --model videojev --dataset driving --prompt-mode raw --algorithm-mode improved --run

# 4. Push / merge — executed in Session-3 Phase D (exact SHAs / CI links in final release report)
git status
git push -u origin feat/post-beta-rc1
git switch main; git pull --ff-only; git merge --no-ff feat/post-beta-rc1; git push origin main
```

Before Dec 25 sign-off: local DB migration is complete; confirm with the reviewer whether the 20/30-minute long runs and full held-out GPU benchmark are required. Jan 8 check-in with Gordan: use the bullets in [KPI_AND_PIPELINE_SLIDES_JAN8.md](KPI_AND_PIPELINE_SLIDES_JAN8.md).

## 10. Release record and final audit-remediation verification (18–19 December 2026)

### 10.1 Final zero-regression gates (final audit-remediation tree, 2026-12-19)

- **Backend (Windows root `.venv`, Python 3.14.4, torch absent):** ruff `All checks passed!`; full `pytest -q -p no:cacheprovider` **511 passed, 9 skipped in 190.71 s** (the 4 opt-in live-Gemini tests are counted in the 9 skips of the normal offline suite and were executed separately with `VLM_RUN_LIVE_GEMINI=1`: **15 passed in 6.76 s**; the other 5 skips are Windows symlink host limits). Evidence `docs/evidence/audit-remediation-final-zero-regression.txt`.
- **Frontend:** `npm test` **27 files / 323 tests passed in 2.33 s**; `npm run build` (`tsc --noEmit && vite build`) passed (**Vite 7.3.8**, 1.08 s), after the lockfile/package upgrade from 7.3.7. Fresh four-suite browser QA and 14/14 preflight were run on this final tree.
- **Engine (WSL Ubuntu `video_grounding/.venv`, Python 3.12.3, torch 2.8.0+cu128, CUDA available, RTX 4060 Laptop 8 GB):** `pytest -q -p no:cacheprovider video_grounding/tests` **97 passed in 46.10 s**. Evidence `docs/evidence/audit-remediation-engine-wsl-pytest-20261219.txt`.
- **`scripts/smoke_e2e.py`:** **26/26 passed** (real ffmpeg, isolated throwaway DB/open profile); latest evidence `docs/evidence/smoke-e2e-20261219-180758.json` / copy `audit-remediation-smoke-e2e-20261219.json`.
- **Browser QA (installed Chromium 160.0.8195.19 auto-detected, isolated servers/DB, clean UTF-8 log):** `integration.cjs --beta` RC 0 (27.0 s); `--review-integrity` RC 0 (20.3 s); `--review-ux` RC 0 (91.6 s); `session2-audit.cjs` RC 0 (43.0 s, **15/15**). Evidence `docs/evidence/audit-remediation-browser-qa-20261219.txt`.
- **Visual preflight:** `frontend/qa/session3_preflight.cjs` **14/14 checks, 25 screenshots**, zero page/console/unexpected HTTP errors, zero horizontal overflow, zero broken images, zero failed assertions, in 44.6 s. Evidence `docs/evidence/audit-remediation-preflight-20261219.json`; ignored screenshots `eval_results/preflight_visual_qa_audit/`.
- **Alembic / local DB:** single head `a3d5c7e9b1f2`; `alembic current` `a3d5c7e9b1f2`; `alembic check`: no new upgrade operations; live DB integrity `ok`, FK violations 0, counts preserved (users 3, datasets 3, memberships 2, videos 4, searches 5, search_videos 7, jobs 8, candidates 36, annotations 8, exports 1, sessions 8, reset tokens 0); remediation tests never targeted the real DB.
- **Superseded historical runs:** earlier Session-2/3 gate outputs are retained only in their dated evidence files/git history; the unified final-tree figures above supersede them.

### 10.2 Subtitled demo video (reusable scripts committed; binaries ignored)

- **Outputs** in gitignored `eval_results/demo_video/`:
  - `vlm_annotate_full_demo_subtitled.mp4` — 1280×720, H.264 High, yuv420p, 30 fps, **258.80 s (4:18.8)**, **18.69 MB**;
  - `vlm_annotate_full_demo_clean.mp4` — same geometry/duration, no burned captions, **17.45 MB**;
  - `vlm_annotate_full_demo_whatsapp.mp4` — same geometry/duration, burned captions, **6.86 MB (≤15 MB)**;
  - `vlm_annotate_full_demo.srt` — **60 cues**, max **2 lines/cue**, max **18.9 chars/s**; millisecond sync to recorded timeline events; bottom translucent caption band for legibility.
- **Content:** 7 scenes from the storyboard; **99.3 s = 38.4%** dedicated AI/algorithm/adapter/Auto-Refine/real-timings/Benchmarks evidence; explicit mock disclaimer; real cached Session-2 Gemini rewrite labeled as cached; real GPU/live-API measurements and export ZIP facts from Session-2 evidence; honest not-executed boundary. 10 separate Playwright contexts/frames sets; mobile captured at 390×844 and framed inside 1280×720.
- **QA:** 16 scene frames + 3 format checks in ignored `eval_results/demo_video/qa_frames/`, inspected (subtitles readable, context banners, click rings, loaded video frame, sensible 72-frame/2.40 s annotation bounds, rejected Bruno state saved, clean variant has no captions, WhatsApp frame readable). Independent WSL `ffprobe` and SHA-256 in `docs/evidence/session3-demo-video-ffprobe.txt`; manifest in `docs/evidence/session3-demo-video-manifest.json`.
- **Scripts:** `frontend/qa/record_demo_video.cjs`, `frontend/qa/render_demo_cards.cjs`, `scripts/build_demo_video.py`; script/storyboard `docs/FINAL_DEMO_VIDEO_SCRIPT.md`. One-line regeneration: `node frontend/qa/record_demo_video.cjs && .venv\Scripts\python.exe scripts\build_demo_video.py`.
- **Defect caught and fixed during video audit:** initial recording collapsed Set Start and Set End onto one frame (1-frame annotation) → recording now seeks to 4.67 s / 7.10 s and yields frames 142–213 (2.40 s); initial subtitle style rendered oversized bold text → replaced by compact caption band at FontSize 14, max 2 lines; initial timing card repeated 334.9 s for cancel/retry → corrected to measured **10.8 s**. Final build verified.

### 10.3 Security, secret & hygiene scan

- Scanned the current tree, `git diff`/history `main..HEAD`, all commits and blobs: **0** Google API keys (`AIza…`), **0** GitHub tokens (`gho_…`), **0** `GEMINI_API_KEY=` assignments, **0** private keys, **0** OpenAI-style keys; **0** tracked large files >1.5 MB in history; **0** tracked `.mp4/.webm/.srt/.db/.sqlite/.zip/.png/.jpg/.safetensors/.pt/.pth/.bin/.gguf/.ckpt`; only `.env.example` among `.env*`; `.env` ignored/not committed; weights, datasets, benchmark outputs, `data/`, `eval_results/`, `frontend/dist/`, `qa_frames/`, video binaries all ignored (`.gitignore` updated with `*.mp4`, `*.webm`, `*.srt`, `qa_frames/`).
- Personal path strings remain only in operator documentation/evidence logs (never application source or default config); the new benchmark snapshot has no paths/secrets, and `scripts/build_demo_video.py` contains no personal path. No mock or secret credential was printed or committed.
- Cleanup: `.audit-tmp/`, recording scratch dirs under `tmp/`, `/tmp/videojev-*`, and `%TEMP%/vlm-preflight-qa*` removed; only ignored evidence under `eval_results/` (demo bundle, demo video, preflight screenshots) remains locally. Working tree clean after the final docs/evidence commit.


### 10.4 Audit-remediation Phase-5 final record (2026-12-19)

| Check | Final outcome | Evidence |
|---|---|---|
| Default isolated probe | `auth_required=true`, empty static token, rate limit on (10/60 s), API docs off, `auto_create_schema=false`, adapter `mock`; `GET/POST /api/v1/projects`, `/datasets`, `/admin/benchmarks`, `/system/media`, `/adapters`, `/auth/me` **401**; `/api/docs`, `/api/redoc`, `/api/openapi.json` **404**; `/api/v1/health` **200** `{"database":"sqlite"}` no path; `VideoJevAdapter` available false / `videojev-4b-unavailable` | `audit-remediation-final-zero-regression.txt`; `audit-remediation-verification-20261219.json` |
| Live Gemini opt-in | `VLM_RUN_LIVE_GEMINI=1` run: **15 passed in 6.76 s** (4 provider-dependent tests executed, not skipped) | `audit-remediation-final-zero-regression.txt` |
| Browser QA | fresh screenshots/checks; `eval_results/preflight_visual_qa_audit/` has 25 PNGs; old `preflight_visual_qa/` moved; prior corrupted `session3-browser-qa.txt` recovered to clean UTF-8 and new log is clean UTF-8 | `audit-remediation-browser-qa-20261219.txt`, `audit-remediation-preflight-20261219.json` |
| Cleanup | `tmp/` deleted; zero leftover `backend/vlm-annotate-tests-*`; no DSD QA/uvicorn/worker listeners on 8000/8010–8013; `backend/pytest-of-tonig` removed; `data/vlm_annotate.db` remains `a3d5c7e9b1f2` integrity `ok` | cleanup audit log in final report; DB check in evidence |
| Vite / Dependabot | `vite` 7.3.7 → **7.3.8** (`^7.3.8`, lockfile updated); `npm audit` at upgrade: **0 vulnerabilities**; GitHub alert #36 status checked after push and reported in final GitHub release report | `frontend/package.json`, `frontend/package-lock.json`, final report |
| Secret / binary / encoding scan | **0 secret matches in final working tree and 0 in lines added by `main..HEAD`** (`AIza…`, `gh…_`, private keys, `sk-…`, `GEMINI_API_KEY=` assignments; 0 hardcoded passwords in final tree). The original hardcoded demo password literal from `main` (`be5be78`) is removed by `e464e00` and absent from the final tree; it still exists in immutable `main` history and in intermediate branch commit `778d5f3` (which copied that file before removal). It was a low-entropy demo-only literal, never an API/provider credential; do not reuse it. 0 new `.pptx/.docx/.pdf/.mp4/.webm/.srt` from remediation; 0 tracked model/dataset/media/DB binaries; all 25 `docs/evidence/*.txt` clean UTF-8 (no UTF-16/BOM/NUL) | scan output in final report; `audit-remediation-verification-20261219.json` |
| Git / CI / Dependabot | Branch `fix/audit-remediation` pushed (`af6e6e4`); merged `--no-ff` into `main` as **`1bdb47d6bf975665ddfb8c0f6d7269207ed24f1e`** and pushed 2026-12-19 17:12 UTC. On that verified tree: **Frontend CI [run 50515724356](https://github.com/aslsumen/DSD---VLM-Annotate/actions/runs/50515724356) success**; **Backend CI [run 50515724354](https://github.com/aslsumen/DSD---VLM-Annotate/actions/runs/50515724354) success**; **Push on main / CodeQL [run 50515723930](https://github.com/aslsumen/DSD---VLM-Annotate/actions/runs/50515723930) success** (Analyze actions, python, javascript-typescript all success). **GitHub Dependabot alert #36** ([GHSA-p4f5-76q4-ffq7](https://github.com/aslsumen/DSD---VLM-Annotate/security/dependabot/36), vite) state **`fixed`**, `fixed_at` **2026-12-19T17:12:47Z**; not dismissed. A documentation-only release-record commit follows on `main`; the verified code tree is `1bdb47d`. | GitHub Actions / Dependabot API read after merge; URLs above; CI job timings ~14 s frontend, ~2 min 3 s backend, ~54 s CodeQL |


## 9. Evidence index (ignored local artifacts)

| Artifact | Path |
|---|---|
| Live Gemini audit | `eval_results/gemini_model_audit.json`, `eval_results/gemini_microbench_raw.json` |
| Real refined prompt map + audit | `eval_results/raw_to_refined.json` |
| KPI JSON/CSV (real runs) | `eval_results/benchmark_kpis/`, `eval_results/matched_subset/kpi/` |
| Real predictions/manifest/metrics | `eval_results/predictions/`, `eval_results/matched_subset/predictions/` |
| Demo bundle | `eval_results/demo_bundle/` |
| Migration evidence copy | `docs/evidence/db-migration-upgrade-20261218.txt` |
| Browser QA evidence | `docs/evidence/session2-browser-qa-20261218.txt`, `docs/evidence/smoke-e2e-20261218-200833.json` |
| Matched subset GT/manifest | `eval_results/matched_subset/` |
| Session-3 visual preflight | `docs/evidence/session3-preflight-visual-qa.json`, `eval_results/preflight_visual_qa/` |
| Session-3 demo video | `eval_results/demo_video/` (3 MP4 + SRT + `qa_frames/`), `docs/evidence/session3-demo-video-*.txt/json` |
| Session-3 final gates / DB | `docs/evidence/session3-final-zero-regression.txt`, `docs/evidence/local-db-upgrade-20261218.txt`, `docs/evidence/engine-wsl-pytest-20261218.txt` |


Reference: [Final MVP Scope and Future Work](FINAL_MVP_SCOPE_AND_FUTURE_WORK.md).


Reference: [Benchmark Adapter Evaluation Contract](BENCHMARK_ADAPTER_CONTRACT.md).
