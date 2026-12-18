# Acceptance Test Plan — VLM Annotate (December 2026)

**Status:** planned / ready for execution · **Audience:** DSD team, Antonio, Gordan, Judith · **Meeting:** Monday 21 December 2026, 10:30–11:30 (upload by 25 December)  
**Distinct from:** `docs/ACCEPTANCE_TEST_REPORT_2026-12.md` — the executed acceptance report for the 4 January review, with real measured evidence and PASS/PARTIAL/BLOCKED statuses.

## 1. Purpose and scope

This plan defines how the team and the client will verify the final VLM Annotate MVP on `main` after `feat/post-beta-rc1` is merged. It covers:

- role-based access (Administrator, Dataset Administrator, Annotator), invitations and single-use password reset;
- dataset membership, video upload, asynchronous searches with staged/granular progress, cooperative cancel and restart;
- the VLM candidate pipeline exposed through the adapter interface (`mock` explicitly synthetic; local `VideoJev-4B`; cloud Gemini 3.5-flash-lite with audited 3.1-flash-lite fallback), default Auto-Refine Prompt, raw vs refined A/B;
- human clip review on desktop and mobile: server thumbnails, synced timeline and playback, frame stepping, bounds controls, notes, persistence;
- independent multi-reviewer annotations, stale-write protection, 2-hour inactivity logout, single-use reset link;
- exports: OpenLABEL 1.0.0 (primary), ActivityNet-style JSON, THUMOS-style CSV, negative polarity for rejected candidates, PII-free manifests and clips;
- the Admin **Benchmarks** tab and plug-and-play adapter evaluation contract;
- security, PII/secret hygiene, repository cleanliness and release reproducibility.

Out of scope for this acceptance: AWS cloud hosting, a live Verifier/conflict-resolution workflow, a 50-video overlap assignment scheduler, and a full 53-video/30-minute GPU benchmark rerun (see `docs/FINAL_MVP_SCOPE_AND_FUTURE_WORK.md`).

## 2. Roles, responsibilities and entry/exit criteria

| Role | Owner | Responsibility in this plan |
|---|---|---|
| Release manager / principal engineer | Antonio (lead) | approve scope, push/merge `main`, confirm CI and release notes |
| QA / zero-trust auditor | Session 3 auditor (DeepSeek Harness) | execute automated + browser QA, record evidence, report defects honestly |
| Product/requirements owner | Judith | confirm MVP vs future-work scope against requirements and design docs |
| Client/benchmark reviewer | Gordan | review real-model KPI evidence, tuning decision and benchmark contract |
| Model/algorithm owner | DSD team (rotating) | reproduce adapter benchmark, own model configuration and limits |

**Entry criteria:** `main` contains the approved release commit; CI/local fast checks are green; `.env.example` and README explain setup without secrets; local DB migration head `a3d5c7e9b1f2`; demo bundle and documentation links are reachable.

**Exit criteria (sign-off):** all must-pass cases below pass on the release build; any deviation is recorded with severity and owner; zero open critical/high defects; no secrets, weights, datasets, DBs or video binaries in git history; evidence archived in `docs/evidence/`; the client confirms the KPI/boundary interpretation and future-work list.

## 3. Test environments and data

| Environment | Python / runtime | Use |
|---|---|---|
| Windows root `.venv` | Python 3.14.4, no torch | backend API/worker, tests, scoring, browser QA/preflight |
| WSL2 Ubuntu `video_grounding/.venv` | Python 3.12.3, torch 2.8.0+cu128, RTX 4060 Laptop 8 GB | real VideoJev-4B local GPU engine |
| Browser | installed Chromium 160.0.8195.19 via `frontend/qa/browser.cjs` auto-detection | desktop 1280×720 / 1440×900, mobile 390×844 |
| Demo data | `eval_results/demo_bundle/` (ignored, local) + `eval_datasets/` | real 40 s cooking demo, 20 s cooking clip, 30 s driving clip, 10 min composite |
| Cloud models | live Gemini API key in non-committed `.env` | live API audit and prompt refinement |

No browser, package or dataset downloads are required to execute the fast plan: use existing local environments and the committed snapshot. Real GPU/live-API reruns are optional and require local credentials/weights; they are **not** part of the repeatable fast pass except where listed as real-evidence review.

## 4. Requirement-to-test traceability

| Req ID | Requirement (MVP) | Test IDs | Must pass | KPI / pass target |
|---|---|---|---|---|
| AUTH-1 | Sign in required when `VLM_AUTH_REQUIRED=true`; public health only | T-AUTH-01, T-AUTH-02 | yes | 401 unauthenticated; 200 valid; no data leak |
| AUTH-2 | 3 global roles; admin-only user/reset/benchmark actions | T-AUTH-03, T-RBAC-01 | yes | 403 for annotator/dataset_admin as applicable |
| AUTH-3 | Single-use invitation links for Anna/Bruno; dataset membership | T-AUTH-04, T-DATA-01 | yes | link reusable? no; member sees only assigned datasets |
| AUTH-4 | Single-use password reset link; revokes old sessions | T-AUTH-05 | yes | reset 200 once; replay rejected; old token 401 |
| AUTH-6 | 2-hour sliding inactivity logout with readable notice | T-AUTH-06 | yes | inactive session 401; banner names timeout |
| DAT-1/2 | Dataset + video upload; ready validation; delete protections | T-DATA-01, T-DATA-02 | yes | ready status; blocked delete when referenced |
| SRCH-1 | Async search `202`, queued/running/done/partial/failed/canceled | T-SRCH-01 | yes | no blocking request; statuses accurate |
| SRCH-2 | Mock explicit disclaimer; Qwen stub removed; adapter selector | T-SRCH-02 | yes | mock label visible; no Qwen option |
| SRCH-3 | Default plus custom Auto-Refine Prompt preview + Apply/Discard | T-PROMPT-01 | yes | user text preserved; no silent overwrite |
| SRCH-4 | Granular per-video/batch progress; cooperative Cancel → Canceled → Restart | T-SRCH-03 | yes | cancel 200 → failed/canceled ≥1; retry 202 → done; no stuck queue |
| SRCH-5 | Progressive review while a batch runs; reload-safe polling | T-SRCH-04 | yes | candidates visible without full batch completion |
| REV-1 | Server thumbnails; synced zoomable timeline; Play interval vs full context | T-REV-01 | yes | playback bounded; no out-of-scope content |
| REV-2 | Frame stepping `-1f`/`+1f`; Set Start/End; frame-accurate final bounds | T-REV-02 | yes | step by 1/fps; exact frame edges; clamp at ends |
| REV-3 | Verdicts TP/FP, notes, save, reload persistence | T-REV-03 | yes | 200; reload matches; notes persisted |
| REV-4 | Independent annotations per (candidate, reviewer); no cross-reviewer leak | T-MULTI-01 | yes | Ana/Bruno separate; Bruno starts `unreviewed`; Anna self-correct `Clear` works |
| REV-5 | Stale save protection (`412 Precondition Failed`) | T-MULTI-02 | yes | Tab B 412, draft preserved, no overwrite |
| REV-6 | Mobile 390×844 usable, no horizontal overflow, ≥44 px touch targets | T-MOBILE-01 | yes | no clipped controls; all actions reachable |
| EXP-1 | Export formats: OpenLABEL 1.0.0 primary, ActivityNet JSON, THUMOS CSV | T-EXP-01 | yes | ZIP ready; verifier/schema checks pass |
| EXP-2 | Rejected candidates exported as negatives with clips; polarity correct | T-EXP-02 | yes | `negative` label + clip; accepted `positive`; unreviewed as chosen |
| EXP-3 | PII-free exports; no account identities; honest note handling | T-EXP-03 | yes | no emails/@/account fields; generic note documented |
| EXP-4 | Latest-decision consolidation; count only; Verifier extension note | T-EXP-04 | yes | one consolidated item per candidate; note visible read-only |
| ADM-1 | Admin-only `GET /api/v1/admin/benchmarks`; fresh-clone snapshot; safe local overlay | T-BENCH-01 | yes | admin 200; non-admin 403; no secret/path leak |
| ADM-2 | Admin Benchmarks tab: real KPIs, baseline/improved tradeoff, raw/refined A/B, 10-min stress, historical label, adapter contract | T-BENCH-02 | yes | renders all sections; no console/network error; mobile readable |
| ADM-3 | Plug-and-play adapter evaluation contract documented + discoverable | T-BENCH-03 | yes | protocol/CLI/schema/steps shown; historical boundary honest |
| ALG-1 | Real VideoJev-4B and Gemini 3.5-flash-lite matched sample; audited fallback | T-ALG-01 | review only | real evidence present; no mock in KPIs; fallback audited |
| ALG-2 | Real 10-min API+worker stress & cooperative cancel/restart | T-ALG-02 | review only | completion; 0 OOM; observed timings; explicit limitations |
| SEC-1 | No secrets/weights/datasets/DBs/videos tracked; clean tree | T-SEC-01 | yes | scan 0 leaks; tree clean; `.gitignore` covers artifacts |
| DOC-1 | Release documentation: acceptance plan/report, slides, final MVP scope, video script | T-DOC-01 | yes | docs exist, linked, consistent, English |

## 5. Test cases (preconditions → steps → pass criteria)

> Fast automated cases run on every release with commands in Section 7. Browser cases use an isolated temp DB/storage and the installed Chromium; no user's personal DB is mutated.

| ID | Preconditions | Steps | Pass criteria / evidence |
|---|---|---|---|
| T-AUTH-01 | Auth enabled, isolated DB | Request datasets with no token; sign in as admin | 401 `UNAUTHENTICATED`; valid login returns access token; `/auth/me` 200 |
| T-AUTH-02 | Auth enabled | Hit `/api/v1/health` anonymously; hit protected route with malformed token | health 200; protected 401; no data disclosed |
| T-AUTH-03 | Auth enabled; admin + annotator + dataset_admin | Admin invites both roles; each calls `/admin/benchmarks` and admin-only user list | admin 200; both other roles 403; frontend route shows "Administrators only" |
| T-AUTH-04 | Admin signed in | Create invite for Anna, open link, set password; reuse same link | first acceptance 201; replay rejected (single-use); Anna sees assigned dataset only |
| T-AUTH-05 | Admin + Anna user with active session | Generate reset link; open UI route; set new password; reuse link; call old session | reset success once; replay invalid; old session 401; new login works |
| T-AUTH-06 | Short inactivity timeout configured in isolated instance | Sign in as Anna, wait past timeout then act; observe UI banner | next API call 401; banner reads "signed out after … inactivity"; no silent data change |
| T-DATA-01 | Admin, dataset exists | Upload real video; open dataset; add member Anna | video reaches `ready`; member list contains Anna; dataset visible to Anna |
| T-DATA-02 | Video referenced by a search/job | Try delete referenced video/dataset | 409 with clear message; records remain intact |
| T-SRCH-01 | Dataset has ready video, mock adapter | Create search; poll search/jobs | 202/201 create; queued→running→done; terminal counts consistent |
| T-SRCH-02 | Dataset ready | Open New Search; inspect adapter choices and mock copy | `mock` option labelled synthetic/random; no Qwen; VideoJev/Gemini described accurately |
| T-PROMPT-01 | New Search page | Type prompt; click Improve Prompt with an e.g. "taste the stir fry"; apply, edit custom instruction, discard | preview returned; fidelity checked (no added subject/place); Apply updates field; Discard leaves field unchanged |
| T-SRCH-03 | Ready video(s), mock | Start multi-video search; cancel while running; inspect history; retry | Cancel HTTP 200; canceled_videos ≥1; status "Canceled" not generic incomplete; Retry → 202 → done |
| T-SRCH-04 | Multi-video batch | While one job is still running, open review/search as candidates arrive; refresh a fresh client | Candidates appear as jobs finish without waiting for the whole batch; refresh reconstructs state |
| T-REV-01 | Search with candidates, review page | Play interval vs full context; scrub timeline; play/pause; click candidate | Playback bounded to selected interval when chosen; timeline synced; no out-of-bounds playback |
| T-REV-02 | Candidate with known fps | Press `-1f`/`+1f`; click Set Start/Set End at frames; save | Position changes by 1/fps; bounds land on exact frame edges; clamping at 0/duration; persisted |
| T-REV-03 | Candidate unreviewed | Choose TP with note, save; reload page | Save 200; chip updates; after reload same verdict/note/bounds |
| T-MULTI-01 | Two annotators in dataset | Anna reviews and saves; Bruno opens same candidate; Anna reopens | Bruno sees `unreviewed`, no Anna verdict/bounds/notes; Bruno saves independently; Anna clears own verdict then re-saves |
| T-MULTI-02 | Same reviewer two tabs | Save from Tab A; attempt different save from stale Tab B; reload Tab B | Tab B receives 412 `PRECONDITION_FAILED`; draft remains; no overwrite; reload shows latest |
| T-MOBILE-01 | 390×844 viewport | Open review, search, export, benchmarks; inspect overflow/touch | No horizontal scroll; controls ≥44 px; all key actions usable; no clipped text |
| T-EXP-01 | Reviewed search, mock | Create OpenLABEL, ActivityNet, THUMOS exports; download all | Ready ZIPs; OpenLABEL parses; manifest/labels/video counts match; all formats contain final intervals and clips |
| T-EXP-02 | One accepted TP + one rejected FP | Export with and without unreviewed; inspect labels | TP exported `positive`; FP exported `negative` with clip; unreviewed handled per checkbox |
| T-EXP-03 | Export archive | Scan ZIP/JSON/CSV/README for PII/secrets | No emails/@, reviewer account names/ids, keys; generic note presence documented; no account PII |
| T-EXP-04 | Same candidate independently reviewed by two | Export; inspect item count/annotation_count and UI note | One consolidated item per candidate; latest decision by `reviewed_at`; `annotation_count` only; read-only Verifier placeholder note visible in Export/admin Dataset view |
| T-BENCH-01 | Auth enabled, isolated or committed snapshot | Admin `GET /admin/benchmarks`; dataset_admin/annotator requests; inspect snapshot | Admin 200 with 13 real runs, model audit, contract, historical label; others 403; snapshot <50 KB, no personal paths/secrets; local overlay optional/allow-listed |
| T-BENCH-02 | Built frontend, admin login | Open Admin → Benchmarks; inspect full page desktop and mobile; refresh; check console/network | All cards/tables/charts render from snapshot; benchmark tab missing for non-admin; no console error/4xx/5xx; no overflow |
| T-BENCH-03 | Admin Benchmarks tab + `docs/BENCHMARK_ADAPTER_CONTRACT.md` | Verify adapter protocol, CLI flags/commands, schema sections, extension steps, historical boundary | All shown/readable; no implication that a new model is auto-integrated without adapter work |
| T-ALG-01 | Local weights/API key available (optional real rerun) or committed evidence | Review audit + matched real KPIs; spot-check raw/refined pairs | Real runs traceable; model selection primary/fallback justified; baseline/improved honest boundary |
| T-ALG-02 | WSL GPU + local weights + real API (optional rerun) | Run smoke/long stress/cancel→retry; inspect metrics and limitations | 40 s smoke passes; 10 min job completes with 0 OOM; cancel/restart works; 20/30-min limitation explicit |
| T-SEC-01 | Clean release candidate | Scan tree/diff/history for secrets/binaries/personal paths; inspect `.gitignore`/`git status` | 0 secrets/keys; no >2 MB binaries tracked; only labeled local evidence docs have any local path; tree clean |
| T-DOC-01 | Release docs built | Verify acceptance plan/report, slides, final scope, video script, runbook links | Files present, consistent numbers/statuses, English, linked from README/final response |

## 6. KPI acceptance targets and reporting rules

| KPI | Target / reporting rule |
|---|---|
| Event Recall@IoU0.3 | Primary recall KPI; one-to-one match per query; report with IoU0.5, coverage and CCR alongside |
| Complete Clip Rate (2 s) | Target ≥0.80 for clear single-event clips; strict variant reported separately (boundary ±2 s both ends) |
| Temporal mIoU / coverage | Report exact matched-sample values; never infer from mocks |
| False positives / review load | Report FP@0.3 and candidate seconds per video hour; recall-first tradeoff is visible |
| Runtime / VRAM | Report cold vs warm load, first-clip, total, RTF, peak VRAM, OOM downgrades and failed windows; no like-for-like comparison across local/cloud without caveats |
| Real-model evidence | Real GPU or live API only in KPI tables; historical runs clearly labelled with date and "not regenerated"; no full-set number without a full-set run |
| Acceptance | Must-pass cases green; zero open critical/high defects; PARTIAL/BLOCKED rows explicitly signed off as scope limits |

## 7. Repeatable execution commands

```powershell
# Build + fast automated gates (repo root, Windows PowerShell)
cd backend; ..\.venv\Scripts\python.exe -m ruff check app tests; ..\.venv\Scripts\python.exe -m pytest -q; cd ..
cd frontend; npm test; npm run build; cd ..
.\.venv\Scripts\python.exe scripts\smoke_e2e.py
node frontend\qa\integration.cjs --beta
node frontend\qa\session2-audit.cjs
```

```bash
# WSL2 engine tests
cd "/mnt/c/Users/tonig/Desktop/GMIN/CUARTO DE CARRERA/ERASMUS/DSD"
video_grounding/.venv/bin/python -m pytest -q video_grounding/tests
```

Browser QA uses `frontend/qa/browser.cjs` (auto-detects installed Chromium/Chrome; `PLAYWRIGHT_CHROMIUM_EXECUTABLE` override or `ENGINE=chrome` supported). No packages or browsers are downloaded by this plan.

## 8. Defect management and sign-off

Severity: **Blocker** (data loss, leak, unusable flow) → stop; **Critical** (security/access violation, wrong export) → must fix before sign-off; **Major** (functional failure with workaround) → fix or client-approved waiver; **Minor** (cosmetic/copy). Every defect gets an ID, reproduction, owner, fix commit and re-test evidence. Sign-off is recorded at the Jan 4 review and Jan 8 Gordan check-in; the executed results belong in `docs/ACCEPTANCE_TEST_REPORT_2026-12.md`, never in this plan.

## 9. Planned verification schedule

| Date | Activity | Owner / audience |
|---|---|---|
| Mon Dec 21, 10:30–11:30 | Review this plan and team walkthrough | DSD team |
| Dec 21–24 | Execute fast/browser QA on merged `main`; log deviations | QA + team |
| Dec 25 | Upload plan/supporting docs | Antonio |
| Jan 4 | Acceptance review using executed report | Antonio / auditors |
| Jan 8 | KPI + pipeline check-in with Gordan; review baseline/improved decision & benchmark contract | Antonio, Gordan |
| Jan 12 | Final presentation live + subtitled demo video | Whole team, split speaking parts |


Reference: [Final MVP Scope and Future Work](FINAL_MVP_SCOPE_AND_FUTURE_WORK.md).


Reference: [Benchmark Adapter Evaluation Contract](BENCHMARK_ADAPTER_CONTRACT.md).
