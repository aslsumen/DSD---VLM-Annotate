# VLM Annotate

**Human-verified temporal action datasets from long videos.**

A reviewer picks a **dataset**, describes an action in natural language, uploads a 10–30 minute single-view RGB
video, and starts a **search** — one prompt run over every video of that dataset, fanned out to one asynchronous
VLM job per video. The system proposes timestamped candidate clips; a human marks each one **true positive** or
**false positive** — or leaves it **unreviewed**. The export is a ZIP with labels, playable clips and auditable
provenance.

The dataset/search vocabulary is the v1.2 design; the older project/action slice still exists underneath and is
what the current UI drives — see [project_to_dataset_mapping.md](docs/project_to_dataset_mapping.md).

> **AI proposes. Humans decide.** The product never invents a label, and an unreviewed candidate can never
> silently become a negative.

**Course:** Distributed Software Development (DSD) 2026/2027 · **Customer:** Gordan Kreković / Visage
Technologies · **Status:** **Post-Beta RC on `main` — audit remediation 2026-12-19.** Sign-in is enforced by
default; the explicit mock adapter remains the safe default, with the real local VideoJev-4B and cloud Gemini
adapters available. See [Status](#status).

---

## Prerequisites

| Requirement | Version | Notes |
|---|---|---|
| Python | **3.12 – 3.14** | `python --version` (Windows) / `python3 --version` (macOS/Linux) |
| Node.js | **20.x ≥ 20.19, 22.x ≥ 22.12, or ≥ 24** (24 LTS recommended) | `node --version` — required by Vite 7 and Vitest 4 |
| npm | bundled with Node | `npm --version` |
| git | any recent version | to clone the repository |
| NVIDIA GPU (optional) | CUDA-capable | **only** for the real `video_grounding` engine; the web app runs without it |

The web app (API + worker + UI) needs **no GPU**: the default adapter is `mock`. The real engine
(`video_grounding/`) is optional and currently documented for **Linux/WSL2**; see
[Run the GPU engine](#run-the-gpu-engine-optional).

## 1. Clone

```bash
git clone https://github.com/aslsumen/DSD---VLM-Annotate.git
cd DSD---VLM-Annotate
```

Work on `main`. The old `backend` branch was merged through PR #42; do not use it for new work.

## 2. Run the web app (no GPU)

**Fast path (Windows PowerShell or macOS/Linux):** a setup script installs everything, migrates the database and
builds the UI. The launchers below then start in the **fail-closed** profile: session sign-in required, API docs
hidden unless explicitly enabled, Alembic as schema authority, and an empty static API token.

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

```bash
# macOS / Linux
bash scripts/setup.sh
```

The pip steps are bounded (`--no-cache-dir --disable-pip-version-check --no-input --timeout 20 --retries 2`), so a
stale cache lock or an unreachable index fails in about a minute instead of hanging silently. If `.venv` already
matches `backend/requirements.lock.txt`, add `-SkipInstall` (Windows) or `SKIP_INSTALL=1` (macOS/Linux) to skip
straight to migrations and the UI build.

Then create the first administrator (once per data dir) and start the API and the worker together:

```bash
# macOS / Linux
scripts/vlm.sh admin                    # prompts for email, name, password; applies migrations first
scripts/vlm.sh start                    # API + worker in the foreground, Ctrl+C stops both
scripts/vlm.sh start --detach           # leave them running in the background
scripts/vlm.sh stop
```

```powershell
# Windows
Set-ExecutionPolicy -Scope Process Bypass -Force    # once per PowerShell window: allows vlm.ps1 and npm
scripts\vlm.ps1 admin
scripts\vlm.ps1 start                               # add -Detach to leave them running in the background
scripts\vlm.ps1 stop
```

`start` applies migrations, prints the data dir and database it is using, and writes logs to
`<data dir>/logs/` (`api.log`, `worker.log`). Options: `--host`, `--port` (default `127.0.0.1:8000`),
`--env-file` (`-BindHost`, `-Port`, `-EnvFile` on Windows). Only one worker may run per GPU machine, so a second `start` for the same data dir is refused.

**Data source.** `VLM_DATA_DIR` is the single knob: the database (`<data dir>/vlm_annotate.db`), uploads, clips,
exports and logs all live under it (default: `data/` in the repository; a relative path is resolved against the
repository root). To use another data source, put `VLM_DATA_DIR=...` in a separate env file and pass
`--env-file that.env` to `admin`, `start` and `stop` (this file replaces the repository `.env`; same as setting
`VLM_ENV_FILE`), or export `VLM_DATA_DIR`. `VLM_DATABASE_URL` is an optional override (for example PostgreSQL).

Open <http://127.0.0.1:8000> (UI). Interactive API docs at `/api/docs` are **404 under the default fail-closed profile**
unless `VLM_EXPOSE_API_DOCS=true` (or you use the explicit `-OpenLocal` profile). The setup script already built
`frontend/dist`; if you change the UI, rebuild it and restart the API (it mounts `dist/` at startup).

**Manual path** (if you prefer to see every step):

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.lock.txt
cd backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m app.cli create-admin                  # first administrator
cd ..\frontend
npm ci
npm run build                                                        # before the API: it mounts dist/ at startup
cd ..\backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000      # terminal 1
..\.venv\Scripts\python.exe -m app.worker --loop                    # terminal 2, also from backend/
```

On macOS/Linux, create the environment with `python3 -m venv .venv`, then use `.venv/bin/python` and forward slashes.

> **Migration order and schema authority.** The release/demo baseline in `.env.example` sets
> `VLM_AUTO_CREATE_SCHEMA=false`; `scripts/vlm.ps1`/`vlm.sh` default it to `false` and run `alembic upgrade head`
> before launching. Starting an older profile with automatic table creation on an empty DB would create tables
> without an Alembic version row; if that happens, stop the API, remove the disposable dev DB, run
> `alembic upgrade head`, and restart. Never rely on `create_all` for a real data directory.

> **Authentication is fail-closed by default (2026-12-19).** The launchers and `.env.example` set
> `VLM_AUTH_REQUIRED=true` and keep `VLM_API_TOKEN` empty. Create the first administrator with
> `scripts/vlm.ps1 admin` / `scripts/vlm.sh admin` (or keep an existing account). For an explicit local-only
> open server use `scripts/vlm.ps1 start -OpenLocal` / `scripts/vlm.sh start --open-local`, or set
> `VLM_AUTH_REQUIRED=false`; that is the synthetic-administrator development profile and must never be exposed to
> a network. When auth is required, `/api/docs`, `/api/redoc` and `/api/openapi.json` return 404 unless
> `VLM_EXPOSE_API_DOCS=true`; `/api/v1/adapters` and `/api/v1/system/media` require a signed-in session.

> **Keep `VLM_API_TOKEN` unset for browser demos.** Browsers cannot send the bearer header to `<video>`, so
> enabling the static token makes source-video and clip playback return 401 (known limitation R-18) even though
> dataset sign-in uses a media-only cookie. Signed-in sessions play video normally.

## 3. Run the GPU engine (optional)

`video_grounding/` is the real zero-shot detector (VideoJev-4B). It is **not** needed to run or demo the web
app, which defaults to the labelled `mock` adapter. The engine requires **Linux or WSL2**, an NVIDIA GPU with
CUDA, `uv`, and several GB of model weights; it is **not** supported by the Windows instructions above (do not
use `.venv/bin/...` paths on Windows).

Start here:

- [video_grounding/README.md](video_grounding/README.md) — pipeline, quick start
- [video_grounding/docs/COMPATIBILITY.md](video_grounding/docs/COMPATIBILITY.md) — verified CUDA/torch/driver matrix
- [video_grounding/docs/USAGE.md](video_grounding/docs/USAGE.md) — configuration, CLI, troubleshooting

For the real adapter, run **both API and worker** inside the WSL2 engine venv with `VLM_VLM_ADAPTER=videojev` and an
absolute `VLM_VIDEOJEV_CONFIG=.../videojev-8gb.yaml` (see [INSTALLATION_MANUAL §5.1](docs/INSTALLATION_MANUAL.md#51-real-inference-with-the-videojev-adapter-worker-only)
and [COMMANDS_CHEAT_SHEET §3.5](docs/COMMANDS_CHEAT_SHEET.md#35-manual-api--worker-launches)). Native search creation
checks adapter availability in the **API** process and rejects an unavailable adapter with `409 ADAPTER_UNAVAILABLE`;
the Windows root `.venv` truthfully reports `videojev` unavailable, so the old "mock API on Windows" note does not
apply to a real `videojev` search.

## Verify the build

```powershell
# Windows (from the repository root; the backend pytest config lives in backend/)
cd backend
..\.venv\Scripts\python.exe -m pytest -q                       # expect 0 failed (see installation manual §6 for skips)
..\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider   # leaves no test scratch behind
..\.venv\Scripts\python.exe -m ruff check app tests
..\.venv\Scripts\python.exe -m alembic heads; ..\.venv\Scripts\python.exe -m alembic check
cd ..
.\.venv\Scripts\python.exe scripts\smoke_e2e.py                # real ffmpeg, isolated open profile, 26/26
cd frontend; npm test; npm run build                           # all tests pass + tsc/Vite build
```

```bash
# macOS / Linux equivalents
cd backend && ../.venv/bin/python -m pytest -q && ../.venv/bin/python -m ruff check app tests && cd ..
.venv/bin/python scripts/smoke_e2e.py
cd frontend && npm test && npm run build
```

Additional gates: live-Gemini tests are opt-in (`VLM_RUN_LIVE_GEMINI=1`, key needed), the WSL2 GPU engine suite is
`video_grounding/.venv/bin/python -m pytest -q video_grounding/tests` (**97 passed** on 2026-12-19), and the browser
suites are described in [docs/TEST_PLAN.md](docs/TEST_PLAN.md). The deliverable evidence and exact Phase-5 results
are in [docs/ACCEPTANCE_TEST_REPORT_2026-12.md](docs/ACCEPTANCE_TEST_REPORT_2026-12.md).

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `ModuleNotFoundError: No module named 'app'` | Run from `backend/` (where `app/` lives) or use the venv interpreter explicitly |
| `no such table: projects` | Run `alembic upgrade head` before starting the API |
| `table projects already exists` during migration | The API created the schema first. Stop it, delete `data/vlm_annotate.db` (dev only), rerun `alembic upgrade head` |
| `401 UNAUTHENTICATED` / video will not play | `VLM_API_TOKEN` is set. Unset it for the demo, or use the API only (R-18) |
| `npm ci` / Vite error about Node | Use Node 24 LTS and rerun `npm ci` in `frontend/` |
| `pip install` stalls silently | Stale pip cache (often after a killed install): kill leftover `python.exe` processes. The setup scripts pass `--no-cache-dir --disable-pip-version-check --no-input --timeout 20 --retries 2` so a stale lock or a dead index fails in about a minute instead of hanging. To skip the install step entirely (`.venv` already matches `backend/requirements.lock.txt`), run `scripts\setup.ps1 -SkipInstall` or `SKIP_INSTALL=1 bash scripts/setup.sh` |
| `ffmpeg not found` | `pip install imageio-ffmpeg` (already in the lockfile) or set `VLM_FFMPEG_BINARY` |
| Job stays `queued` | The worker is not running: start `python -m app.worker --loop` from `backend/` |
| Port 8000 in use | Use `--port 8001` and update `frontend/vite.config.ts` proxy |
| Windows cannot install the engine | Expected: use WSL2/Linux + CUDA + `uv`; the web app does not need the engine |
| `database is locked` | Close extra API/worker processes or other DB tools |

Still stuck: include your **OS**, `python --version`, `node --version`, the exact command and the full error
traceback when you ask for help.

## What works today

| Capability | State |
|---|---|
| Projects, action definitions, natural-language prompts | Working, tested |
| Video upload with limits, signature validation, ffmpeg probe | Working, tested |
| Range streaming for source video and clips | Working, tested |
| Asynchronous jobs: queue, worker, progress, retries, cancel, idempotency | Working, tested |
| Candidate intervals with proposal/preview separation | Working, tested |
| True/false-positive review, corrections, explicit unreviewed | Working (API + UI), tested |
| Dataset export: manifest, labels.csv, clips, provenance | Working, tested |
| Responsive web UI | Working — Vitest unit tests, TypeScript/Vite build, Playwright browser QA (desktop + mobile 390×844) and 14-check visual preflight evidenced in `docs/evidence/` |
| **Real VLM inference (optional GPU worker)** | Integrated and evidenced — `videojev` adapter (VideoJev-4B, WSL2 + RTX 4060 8 GB, torch 2.8.0+cu128) passed a real 40 s web smoke on 2026-12-18 (197.5 s, 1 candidate, export ready); three real matched clips + `long_10min` stress were measured. `mock` remains the explicit default. |
| 10–30 minute real footage validation | `long_10min` (600 s) real API+worker stress passed (`334.9 s`, 0 OOM/failures). Full 20-minute and 30-minute GPU runs were **not executed**; the 2026-12-04 53-video held-out result is retained as a clearly labelled historical reference, not rerun. |

## Repository map

```text
backend/
  app/                 FastAPI app, models, services, adapters, worker
    api/               REST routers (auth, datasets, searches, projects, videos, jobs, candidates, exports)
    services/          storage, media (ffmpeg), pipeline (queue/export)
adapters/          VLMAdapter boundary: mock (test), gemini (optional), videojev (real)
  alembic/             database migrations (initial schema verified)
  tests/               pytest suite in 50+ files (incl. full-route role matrix,
                       job-lifecycle sync on cancel / reaper / retry / video delete, review-filter combinations,
                       concurrent search completion and restart, dataset authorization on the shared legacy routes,
                       job/SearchVideo/Search consistency and the reconcile sweep, video deletion atomicity and
                       durable storage cleanup, idempotency request scope and search-level cancel / restart,
                       dataset-scoped exports, candidate paging and thumbnails, membership revocation)
frontend/              React + TypeScript + Vite UI
video_grounding/       zero-shot grounding engine (VideoJev-4B), see video_grounding/README.md
presentations/         versioned decks (PPTX + editable Markdown source)
  content/             deck content as Python data
  deckbuild.py         renders content -> Markdown + PPTX
docs/
  course/              calendar, deliverables register, guidelines checklist
  decisions/           ADRs 0001–0007
  weekly-reports/      week-by-week factual reports
  sprint-reviews/      review + retrospective sources
  evidence/            real smoke-test JSON evidence
  *.md                 requirements, design, architecture, API, schema,
                       model evaluation, test plan, manuals, risks, backlogs
scripts/               setup.ps1, setup.sh, smoke_e2e.py, smoke_videojev.py (GPU host), render_burndown.py
```

## Design in one minute

- **API enqueues, worker executes.** `POST /videos/{id}/jobs` writes a row and returns `202`; a separate
  process claims it with an atomic conditional update. Inference never blocks a request.
- **Time is explicit.** All intervals are seconds relative to the source video, half-open `[start, end)`;
  proposal, preview and human correction are stored separately.
- **Unreviewed is structural.** No `is_negative` column exists; a label is an annotation row created by a
  person.
- **The model is replaceable.** One `VLMAdapter` interface; the mock is the CI default, `videojev` is the
  first real adapter ([ADR-0007](docs/decisions/ADR-0007-videojev-zero-shot-grounding-adapter.md)).
- **Provenance travels with the data.** Adapter name/version, mock flag, clamping flag and source checksum are
  in every export.

Read more: [Architecture](docs/ARCHITECTURE.md) · [Design Description](docs/DESIGN_DESCRIPTION.md) ·
[API contracts](docs/API_CONTRACTS.md) · [Database schema](docs/DATABASE_SCHEMA.md) ·
[Model evaluation](docs/MODEL_EVALUATION.md) · [Dataset format](docs/DATASET_FORMAT.md) ·
[Acceptance plan](docs/ACCEPTANCE_TEST_PLAN_2026-12.md) · [Final MVP scope & future work](docs/FINAL_MVP_SCOPE_AND_FUTURE_WORK.md) · [Benchmark adapter contract](docs/BENCHMARK_ADAPTER_CONTRACT.md) · [Demo video script](docs/FINAL_DEMO_VIDEO_SCRIPT.md).

## Status

**Post-Beta release candidate on `main` (audit remediation, 2026-12-19; branch `fix/audit-remediation` merged).**
The repository contains the complete self-hosted MVP workflow: enforced session authentication and global roles;
datasets, memberships and invitations; asynchronous fan-out searches with staged progress, cooperative cancel,
Canceled history and retry/restart; frame-accurate human review with independent annotations and 412 conflict
protection; multi-format dataset exports; read-only Admin Benchmarks; and an optional real VideoJev-4B GPU worker
plus a Gemini adapter for prompt refinement and cloud detection. The explicit **mock** adapter remains the default
for safe demos and CI.

**Verified release (2026-12-19):** `main` verified code tree is merge commit
[`1bdb47d6bf975665ddfb8c0f6d7269207ed24f1e`](https://github.com/aslsumen/DSD---VLM-Annotate/commit/1bdb47d6bf975665ddfb8c0f6d7269207ed24f1e)
(`fix/audit-remediation` were commits `778d5f3`, `e464e00`, `7c0d5e3`, `5b8b961`, `af6e6e4`). GitHub Actions on that
tree: [Frontend CI](https://github.com/aslsumen/DSD---VLM-Annotate/actions/runs/50515724356) success,
[Backend CI](https://github.com/aslsumen/DSD---VLM-Annotate/actions/runs/50515724354) success,
[Push on main / CodeQL](https://github.com/aslsumen/DSD---VLM-Annotate/actions/runs/50515723930) success;
[Dependabot alert #36](https://github.com/aslsumen/DSD---VLM-Annotate/security/dependabot/36) is **fixed** (vite 7.3.8).
A documentation-only release-record commit follows; see the final release report for its SHA.

**Fresh gates on the final tree (2026-12-19):** backend **511 passed, 9 skipped in 190.71 s** (4 opt-in live-Gemini
tests **executed separately and passed: 15 passed in 6.76 s**; 5 Windows symlink host limits skipped), ruff clean;
frontend **27 files / 323 tests** + TypeScript/Vite build; WSL2 GPU engine **97 passed in 46.10 s**; `smoke_e2e.py`
**26/26**; fresh Playwright **integration `--beta` / `--review-integrity` / `--review-ux` / `session2-audit` (15/15)**
and **visual preflight 14/14 with 25 screenshots**, clean UTF-8 logs and no errors; isolated fail-closed security probe
**PASS**. Evidence: [ACCEPTANCE_TEST_REPORT_2026-12.md](docs/ACCEPTANCE_TEST_REPORT_2026-12.md) §7/§10.4,
`docs/evidence/audit-remediation-*`, machine summary `docs/evidence/audit-remediation-verification-20261219.json`.
Vite is pinned at **7.3.8** (patched for GHSA-p4f5-76q4-ffq7); `npm audit` at upgrade reported 0 vulnerabilities.

**Security baseline (2026-12-19):** `Settings.auth_required` defaults **true** and `Settings.auto_create_schema` defaults **false**; launchers enforce sign-in and Alembic authority, `.env.example` sets `VLM_AUTO_CREATE_SCHEMA=false`; legacy `/projects*` and project-owned `/videos`, `/jobs`, `/candidates` and
exports are manager-only under session auth (anonymous → 401, annotator → 403). Public health exposes only the DB
dialect, media diagnostics never expose local binary paths, API docs are off unless `VLM_EXPOSE_API_DOCS=true`,
security headers are set and the credential/paid routes are rate-limited. Invitations and password-reset links are emailed
through the deploying organisation's own SMTP server once `VLM_EMAIL_BACKEND` is set (off by default, see
[INSTALLATION_MANUAL §5.3](docs/INSTALLATION_MANUAL.md)). Until then `POST /auth/password-reset/request` returns 501
`EMAIL_DELIVERY_UNAVAILABLE`, and administrators generate single-use links from **Users → Reset password** (shown
once, 30 min, revokes sessions).

**Honest evidence boundary:** the 2026-12-04 53-video held-out GPU result is a stored prior reference, not rerun in
December 18–19; coverage 0.903 cooking / 0.895 driving against 0.85, with driving weak over chance and IoU≥0.3
recall 0.863 / 0.475. Real 20/30-minute runs were not executed. The real matched sample (40 s demo, 20 s cooking,
30 s driving), `long_10min` API+worker stress and 40 s real GPU web smoke are the current real evidence. Baseline
vs improved remains an open tuning decision. See [MODEL_EVALUATION.md](docs/MODEL_EVALUATION.md) and
[FINAL_MVP_SCOPE_AND_FUTURE_WORK.md](docs/FINAL_MVP_SCOPE_AND_FUTURE_WORK.md).

**Known limitations / deferred:** no bundled mail server (email needs the customer's SMTP server), no
AWS/managed hosting or 50-video assignment scheduler, no
full Verifier conflict-resolution workflow (architectural placeholder only), and no self-hosted multi-worker
distributed rate limiter (the included limiter is per process). Course/Scrum Markdown deliverables and
slide-by-slide blueprints are prepared in `docs/` and `presentations/source/`; PPTX generation and course-page
upload are manual team actions. See [docs/course/DSD_DELIVERABLES_REGISTER.md](docs/course/DSD_DELIVERABLES_REGISTER.md).

## Documentation index

| Need | Document |
|---|---|
| Install / configure / troubleshoot | [INSTALLATION_MANUAL.md](docs/INSTALLATION_MANUAL.md) |
| Use the product | [USER_MANUAL.md](docs/USER_MANUAL.md) |
| Requirements (27 FR, 14 NFR) | [REQUIREMENTS.md](docs/REQUIREMENTS.md) |
| Tests and actual results | [TEST_PLAN.md](docs/TEST_PLAN.md) |
| Risks | [RISK_REGISTER.md](docs/RISK_REGISTER.md) |
| Backlog / sprint plan / burndown | [PRODUCT_BACKLOG.md](docs/PRODUCT_BACKLOG.md), [SPRINT_BACKLOG.md](docs/SPRINT_BACKLOG.md), [SPRINT_BURNDOWN.md](docs/SPRINT_BURNDOWN.md) |
| **Customer decisions (latest emails)** | [CUSTOMER_DECISIONS.md](docs/customer/CUSTOMER_DECISIONS.md) |
| **Client meeting brief (13 Nov 2026)** | [CLIENT_MEETING_BRIEF_2026-11-13.md](docs/CLIENT_MEETING_BRIEF_2026-11-13.md) · [DOCX](docs/CLIENT_MEETING_BRIEF_2026-11-13.docx) · [PDF](docs/CLIENT_MEETING_BRIEF_2026-11-13.pdf) |
| **As-built prototype baseline (2026-11-05)** | [IMPLEMENTED_BASELINE_2026-11-05.md](docs/as-built/IMPLEMENTED_BASELINE_2026-11-05.md) |
| Weekly reports | [week-01](docs/weekly-reports/week-01.md), [week-02](docs/weekly-reports/week-02.md), [week-03](docs/weekly-reports/week-03.md), [week-04](docs/weekly-reports/week-04.md), [week-05](docs/weekly-reports/week-05.md) |
| Decisions | [docs/decisions/](docs/decisions/) |
| **Review decision contract (Beta, #68)** | [REVIEW_API_CONTRACT.md](docs/REVIEW_API_CONTRACT.md) |
| Decks and upload checklist | [presentations/README.md](presentations/README.md) |
| **Every verified command (setup, DB, start/stop, GPU, tests, QA, benchmarks, demo video)** | [COMMANDS_CHEAT_SHEET.md](docs/COMMANDS_CHEAT_SHEET.md) |
| **Final presentation blueprint (12 January, Markdown only; speaker notes, commands, Q&A)** | [08-final-presentation-slides.md](presentations/source/08-final-presentation-slides.md) |

## Data and privacy

Never commit footage, credentials or `.env`. Uploads live under `data/storage/` (git-ignored) behind generated
keys; deleting a project or video removes its media. Model weights are not committed.

## Licence

Course project; source is for the DSD team and supervisors. Model licences differ per checkpoint — see
[MODEL_EVALUATION.md](docs/MODEL_EVALUATION.md) §3 before distributing any weights.
