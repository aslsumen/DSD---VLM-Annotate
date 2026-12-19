# Acceptance Test Report — Slide-by-Slide Blueprint (10 slides, 16:9)

**Purpose:** assemble **D-11 Acceptance Test Report** PPTX for the **2027-01-04 23:59** upload. Derived from
`docs/ACCEPTANCE_TEST_REPORT_2026-12.md` and `docs/KPI_AND_PIPELINE_SLIDES_JAN8.md`. No PPTX is generated here; no
result may be marked PASS unless it appears in executed evidence. Update counts/timings from the final evidence files.

## Slide 1 — Title & verdict
- **Title:** Acceptance Test Report — VLM Annotate (DSD 2026/27)
- **Verdict line:** **CONDITIONAL PASS for the tested RC scope** — fast/automated/UI/security gates green; 0 open critical defects in tested scope; full 53-video rerun and 20/30-min GPU runs NOT executed (honest PARTIAL/BLOCKED); report date / final `main` SHA / presenter.
- **Visual:** clean app screenshot; team/roles placeholders confirmed at delivery.
- **Notes:** Lead with what was tested and what was not; avoid “fully validated”.

## Slide 2 — What shipped (delivered MVP)
- **Title:** Delivered: secure workflow from upload to auditable dataset
- **Bullets:** Fail-closed sign-in + global roles + invitation/reset links + 2 h inactivity + lockout; datasets/videos/search fan-out with staged progress/cancel/restart/progressive review; frame-accurate review + independent per-reviewer annotations + 412 concurrency; Admin Benchmarks + adapter contract + Verifier placeholder; OpenLABEL 1.0.0/ActivityNet/THUMOS exports with negative polarity/privacy; real local VideoJev-4B + cloud Gemini adapters, mock default; Playwright/browser QA + video.
- **Visual:** four-step workflow graphic or `eval_results/preflight_visual_qa_audit/` screenshots (bench/Review/Export) with labels.
- **Notes:** Point to `FINAL_MVP_SCOPE_AND_FUTURE_WORK.md` for boundaries.

## Slide 3 — Automated gate summary (fresh final-tree runs)
- **Title:** Verification gates on the final release tree
- **Table (Gate | Result | Evidence):** Backend `pytest -q` **511 passed, 9 skipped** (4 live Gemini opt-in + 5 Windows symlink) + ruff clean; Frontend **27 files / 323 tests**, `npm run build` TypeScript + Vite **7.3.8**; WSL2 engine **97 passed** (torch 2.8.0+cu128, RTX 4060); `smoke_e2e.py` **26/26**; Playwright integration/`--beta`/`--review-integrity`/`--review-ux`/session2-audit + 14-check visual preflight; Alembic single head `a3d5c7e9b1f2`, `alembic check` clean. Populate exact timings from `docs/evidence/audit-remediation-*` at Jan 4.
- **Visual:** green checkmarks; do not use绿色发展 if any live-Gemini attempt failed/skipped — report separately.
- **Notes:** Explain skipped live Gemini tests are opt-in provider checks, not hidden failures; report actual opt-in outcome.

## Slide 4 — Security, privacy and migration verification
- **Title:** Security and data-safety evidence
- **Bullets/Table:** Full-route role matrix (anonymous 401 / annotator 403 where restricted / non-member 404 / manager allowed) across datasets, searches, candidates, jobs, exports, admin/users and legacy `/projects*`; fail-closed launchers; `/adapters` and `/system/media` auth-gated; API docs off under auth unless exposed; health dialect-only/no paths; security headers; sliding-window rate limits 429+Retry-After; default reset request 501 unless dev log opt-in; isolated audit probes (auth-required 401s, health no path, VideoJev unavailable on Windows); `npm audit` 0 at Vite 7.3.8 upgrade; secret/binary scan clean; live DB backup+upgrade `f2a7b3c9d1e4 → a3d5c7e9b1f2`, integrity ok, counts preserved (users 3 … annotations 8).
- **Visual:** before/after auth probe table; DB count comparison; Dependabot alert #36 closed/checked at push.
- **Notes:** State residual limits: no mail transport, no deactivation/role change, per-process limiter, local-only deployment; not a penetration test.

## Slide 5 — Real-model KPI results (VideoJev-4B vs Gemini)
- **Title:** Real model evidence — matched samples, not the full benchmark
- **Table (from snapshot, label source/date):** 40 s demo VideoJev baseline vs improved vs refined metrics; real 20 s cooking / 30 s driving clips; live Gemini 3.5-flash-lite raw vs refined; timings/VRAM where measured. Use exact values from `docs/benchmarks/latest_benchmarks_summary.json` / `KPI_AND_PIPELINE_SLIDES_JAN8.md`; do not round into new claims.
- **Callout:** 2026-12-04 53-video held-out historical reference: cooking coverage 0.903 (CI low 0.858; chance 0.208; review load 0.21), driving 0.895 (chance 0.673; review load 0.591; lane changes at chance); IoU≥0.3 recall 0.863/0.475; **not rerun**. 34 listed Gemini models → primary 3.5-flash-lite, fallback 3.1-flash-lite.
- **Visual:** bar chart of recall/mIoU on matched clips; archived banner “historical reference only” on 53-video numbers.
- **Notes:** Baseline matched/beat improved on the three real clips; decision on default remains open for Jan 8.

## Slide 6 — Raw vs Auto-Refined prompt A/B
- **Title:** Prompt refinement: measurable, mixed, honestly reported
- **Bullets/Table:** 40/40 real refined prompts cached (`eval_results/raw_to_refined.json`), 2 fidelity additions corrected; Gemini demo raw Recall 0.0 / mIoU 0.121 → refined 1.0 / 0.811; cooking still missed at IoU 0.3; driving refined gained R@IoU0.5 but added a false candidate; VideoJev ΔIoU −0.017 on demo. Keep both wins and losses.
- **Visual:** side-by-side raw vs refined prompt + tiny metrics table.
- **Notes:** Auto-Refine is a user-confirmed preview, never silent overwrite; fallback to original explicit.

## Slide 7 — 10-minute stress and unexecuted boundaries
- **Title:** Long-video stress result and what remains PARTIAL/BLOCKED
- **Table:** `long_10min` real API+worker: 600 s video, job elapsed **334.9 s**, queue wait 56.9 s, 30 coarse + 7 refine windows, peak ~7,556.76 MB, 0 OOM/failures, 3 candidates, best IoU 0.467; cancel/retry behavior evidenced. **Not run:** 20/30-minute GPU runs; full 53-video rerun; product-footage accuracy; physical mobile/multi-browser matrix; clean-machine install repeat; provider billing.
- **Visual:** timeline/gantt of stages (queued 56.9 s → preparing 0.3 s → scanning 267.6 s → refining → done) + amber “not run” box.
- **Notes:** Acceptance = honest PARTIAL/BLOCKED, not fabricated pass; Jan 8 decides whether larger GPU window is required.

## Slide 8 — Demo bundle, video backup and reproducibility
- **Title:** What can be inspected and replayed
- **Bullets:** Ignored local artifacts: `eval_results/demo_bundle/` (real smoke result, real predictions/KPIs, real clips, 3-format ZIPs + `checksums.sha256`); `eval_results/demo_video/` (subtitled 1280×720 4:18.8 18.69 MB, clean 17.45 MB, WhatsApp 6.86 MB ≤15 MB, 60-cue SRT ≤2 lines/≤18.9 cps, 19 QA frames); scripts `record_demo_video.cjs`, `render_demo_cards.cjs`, `build_demo_video.py`; line: `node frontend/qa/record_demo_video.cjs && .venv\Scripts\python.exe scripts\build_demo_video.py`; DB backup path.
- **Visual:** video QA frame or WhatsApp QR-size callout; note videos ARE gitignored deliverables, not in Git; scripts/docs tracked.
- **Notes:** Video is a backup/demo aid; live-run capability required from every teammate.

## Slide 9 — Defects, limitations and dispositions
- **Title:** What we fixed and what we accept as residual
- **Bullets:** Session-2/3 fixes (canceled status, review race/contracts, benchmark float, legacy auth bypass, default open, metadata path leaks, rate limits, reset 501, VideoJev availability, Vite 7.3.7→7.3.8, test/evidence hygiene, doc contradictions). Residual accepted/deferred: no email transport/manual reset links; USR-7 role/deactivation; per-process limiter; no AWS/TLS production deployment; full 53-video/20–30-min/product-footage validation not run; historical reference only; verifier placeholder only.
- **Visual:** defect table (Found → Severity → Fix → Verification) with 0 open critical in tested scope.
- **Notes:** Do not call deferred items defects; distinguish acceptance scope vs production hardening.

## Slide 10 — Sign-off recommendation & next gates
- **Title:** Recommendation and next steps
- **Bullets/Table:** Recommendation: **CONDITIONAL PASS** for the tested MVP; sign-off requested from supervisor/customer with explicit boundary list. Next: Jan 4 report upload; Jan 8 Gordan check-in (baseline vs improved, GPU rerun/24 GB boundary, Jan-12 logistics); Jan 10 RC gate; Jan 11 final deck upload; Jan 12 live presentation with video backup/speaking split; Jan 17 final ≤20-page report + installation docs + product/source handover. Owners and upload confirmations must be recorded in `docs/course/DSD_DELIVERABLES_REGISTER.md`.
- **Visual:** deadline timeline Dec 21 → Jan 17; QR/short link to repo/evidence if allowed.
- **Notes:** End with explicit request for decision/owner confirmation; no approval is claimed until recorded.
