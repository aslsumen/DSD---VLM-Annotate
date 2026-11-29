# VLM Annotate — Repository Overview (AGENTS.md)

This file is the **current-state snapshot** of the repo and the shared source of truth for agents (`CLAUDE.md` just points here). Baseline: `origin/main` @ `958e119` (PR #58 search progress/upload-wait fix and #59 one-command start + single `VLM_DATA_DIR` knob + `create-admin` are both merged).

## What this project is

DSD course project (2026/27), client Visage Technologies: produce annotation data for long videos (10–30 min, single-view RGB). Flow: the annotator picks a Dataset → writes a natural-language prompt → uploads videos → starts a Search (one prompt queues one async VLM job per video) → the system returns timestamped candidate segments → a human marks each one `true_positive` / `false_positive` → export a ZIP (`manifest.json`, `labels.csv`, `openlabel.json` [OpenLABEL 1.0.0], clips, README).
Principle: **AI only proposes, humans decide**. Reviewers may nudge boundaries slightly; the metric is "reviewer edit effort", not exact boundaries.

Core invariants (read the matching ADR in `docs/decisions/` before changing them):
- Time is always seconds relative to the source video, half-open interval `[start,end)`; the model's raw proposal, the preview clip and the human correction are stored separately (ADR-0002).
- "Unreviewed" = no `annotations` row (structural absence); there is no `is_negative` column (ADR-0003).
- The job queue lives in the DB (ADR-0001); storage goes through the `StorageBackend` interface, currently local disk only (ADR-0005).
- Roles are global (`administrator` / `dataset_admin` / `annotator`), not per-dataset.

## Architecture and data flow

```
Browser (frontend/, React SPA, hash routing)
   │  /api/v1  (REST, Bearer session token)
   ▼
API process  backend/app/main.py  (FastAPI + SQLAlchemy, SQLite WAL)
   │  writes processing_jobs / searches / search_videos / candidates / annotations
   ▼
SQLite  data/vlm_annotate.db  ◄──poll/lease──  Worker process  python -m app.worker --loop
                                               │  claim_next_job → VLMAdapter.propose → cut preview clips (ffmpeg) → write candidates
                                               ▼
                         adapters: mock (default, deterministic) | videojev (real model) | qwen2.5-vl (registered stub only, unavailable)
                                               │ videojev only
                                               ▼
                                video_grounding/ engine (library, GPU, Linux/WSL2)
```

- **The API and the worker are two processes** that cooperate through the DB (no Redis/Celery). With no worker running, jobs stay `queued`.
- Upload → `videos`; starting a search → one `processing_jobs` row (kind `candidate_proposal`) plus one `search_videos` row per ready video; the worker syncs `SearchVideo.status` and recomputes `Search.status` (queued/running/done/partial/failed).
- Export is also a job (kind `dataset_export`); artifacts land in `data/storage/`.
- Video streaming `GET /videos/{id}/stream` supports Range; if the API finds `frontend/dist` it serves the UI at `/` (**mounted at startup**, so restart the API after rebuilding the UI).

### Current state / known limitations (important)

- **Two models coexist**: the backend has both the old `projects/action_definitions/processing_jobs` and the new `datasets/searches/search_videos` (both tested). **The frontend has not switched over**: the UI's "Dataset" = backend `Project`; only `/auth/*` and the anonymous-access check `GET /datasets` use the new API; search status is aggregated in the browser from each video's latest job; JSON export is generated in the browser; review writes go through the old `PUT /candidates/{id}/annotation`. Migration mapping: `docs/project_to_dataset_mapping.md`.
- REV-3 (decisions are immutable) / REV-5 (one reviewer per video) are enforced only in the frontend; the backend does not block them.
- Authorization on the old `/projects/*`, `/videos/*`, `/jobs/*`, `/candidates/*` routes is done by `backend/app/access.py`, which adds a check for "rows that belong to a dataset"; historical rows not belonging to any dataset stay unauthenticated.
- With `VLM_API_TOKEN` (static token, ADR-0006) enabled, `<video>` tags cannot send Authorization → video playback gets 401 (risk R-18).
- Real model `videojev`: integrated, **not validated on 10–30 min product footage** (passed on a 52 s clip on an RTX 3070 laptop); held-out recall about 0.86 (cooking) / 0.47 (driving), see `video_grounding/docs/EVALUATION.md`. CI and the default config use only `mock`.
- `docs/ARCHITECTURE.md` §3 describes both the "target state" (Postgres/Redis/Celery/MinIO/Compose/email) and the current state; **the target state is not implemented**. There is no Dockerfile / Compose / Makefile; `.github/` has only issue templates, no CI workflow.
- Postgres is untested; multi-worker across hosts needs clock sync (leases depend on time).
- Test counts in `README.md` are outdated (use the actual `--collect-only`).
- Progress bar: the engine accounts for about 95% of wall-clock time, so the backend maps engine progress to `0.05 + 0.80*f` (row writes 0.88, clip cutting up to 0.99); the engine's `_report` is monotonic and never goes backwards; phase weights (scan/refine/verify) only affect the display, not the results.

## Directory map

| Directory | Responsibility | See |
|---|---|---|
| `backend/` | FastAPI API + worker + Alembic migrations + pytest (Python ≥3.12) | `backend/AGENTS.md` |
| `backend/app/adapters/` | VLM adapter protocol, registry, mock/videojev/qwen | `backend/app/adapters/AGENTS.md` |
| `frontend/` | React 19 + TS + Vite 7 single-page app | `frontend/AGENTS.md` |
| `video_grounding/` | Zero-shot event-grounding engine (VideoJev-4B), standalone Python package + CLI + eval scripts | `video_grounding/AGENTS.md` |
| `docs/` | Course deliverables + design/API/deployment docs + ADRs | `docs/AGENTS.md` |
| `scripts/` | `setup.sh`/`setup.ps1` one-shot dependency install, `vlm.sh`/`vlm.ps1` (admin/start/stop), `smoke_e2e.py`, `smoke_videojev.py` (GPU box), `md_to_docx.py`, `render_burndown.py` (the last two are docs tooling only) | none (small and self-explanatory) |
| `presentations/` | Course slides (`content/` → `build_decks.py` generates pptx + markdown); unrelated to product code | none |
| `DSD_COURSE_CALENDAR_AND_DELIVERABLE_REGISTER.md` | Course calendar / deliverable register (repo root) | — |

## Common commands

Sources: `README.md`, `scripts/setup.sh`, `scripts/vlm.sh`, `backend/pyproject.toml`, `frontend/package.json`, `docs/INSTALLATION_MANUAL.md`.

```bash
# Install (repo root; creates .venv, installs backend/requirements.lock.txt, alembic upgrade head, builds the frontend)
scripts/setup.sh                      # Windows: powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
                                      # env vars: SKIP_INSTALL / SKIP_FRONTEND / PYTHON

# Run (one command; on Windows use scripts\vlm.ps1, params -Detach/-EnvFile/-BindHost/-Port/-Email/-Name/-PasswordStdin)
scripts/vlm.sh admin                  # alembic upgrade head first, then interactively create an admin (--email/--name/--password-stdin for non-interactive)
scripts/vlm.sh start                  # migrate + API + worker, foreground, Ctrl+C stops both; --detach for background, --host/--port (default 127.0.0.1:8000)
scripts/vlm.sh stop                   # all accept --env-file F to pick a different data source
# UI: http://127.0.0.1:8000   API docs: /api/docs
# start logs go to <data dir>/logs/{api,worker}.log, pid files in <data dir>/run/; if either process exits the other is stopped and the exit code is non-zero

# Manual run (two terminals, both under backend/; must run alembic upgrade head before the first API start)
cd backend && ../.venv/bin/python -m alembic upgrade head
cd backend && ../.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
cd backend && ../.venv/bin/python -m app.worker --loop        # also --once / --drain
cd backend && ../.venv/bin/python -m app.cli create-admin     # writes the admin straight to the DB, no bootstrap token needed

# Frontend dev (5173, proxies /api → 127.0.0.1:8000)
cd frontend && npm ci && npm run dev

# Checks
./.venv/bin/python -m pytest backend -q
./.venv/bin/python -m ruff check backend/app backend/tests
./.venv/bin/python scripts/smoke_e2e.py                        # end-to-end smoke with real ffmpeg, exit code 0 = all passed
cd frontend && npm run build && npm test                       # build = tsc --noEmit + vite build
cd frontend && npm run test:browser                            # Playwright integration (needs build, heavy)
cd video_grounding && uv sync --group dev && uv run pytest     # engine unit tests (no GPU needed)
```

Read-only verification record (taken when this snapshot was written, in a temporary venv): `pytest backend --collect-only` → 200; `video_grounding` → 48 (needs `PYTHONPATH=src`); `python -m app.cli --help` and `scripts/vlm.sh --help` work; `alembic heads` → `c4f7a1e9b2d5`; `ruff check backend/app backend/tests` on main has 1 I001 (`backend/tests/test_api_videos.py`). On macOS `test_path_for_rejects_traversal[..\\escape.mp4]` fails (a Windows-path case; same on main). Frontend commands were not actually run (node_modules not installed).

Real model (GPU box, Linux/WSL2): `pip install -e ./video_grounding[videojev]`, add `VLM_VLM_ADAPTER=videojev VLM_VIDEOJEV_CONFIG=video_grounding/configs/<cfg>.yaml` to the worker environment, smoke test `python scripts/smoke_videojev.py --base-url http://127.0.0.1:8000 --action "..." a.mp4` (see `docs/INSTALLATION_MANUAL.md` §5.1).

## Configuration

Environment variables use the `VLM_` prefix and are read from the repo-root `.env` (sample `.env.example`; real definitions in `Settings` in `backend/app/config.py`). Common ones: `VLM_DATA_DIR`, `VLM_ENV_FILE`, `VLM_DATABASE_URL`, `VLM_VLM_ADAPTER` (default `mock`), `VLM_VIDEOJEV_CONFIG`, `VLM_AUTH_REQUIRED`, `VLM_BOOTSTRAP_TOKEN`, `VLM_API_TOKEN`, `VLM_FFMPEG_BINARY`.
**`VLM_DATA_DIR` is the single data-source knob**: the DB (`<data dir>/vlm_annotate.db`), uploads, clips, exports and logs all live under it (default: repo `data/`; relative paths resolve against the repo root, not cwd); `VLM_DATABASE_URL` is only an explicit override (relative SQLite paths likewise resolve against the repo root). `VLM_ENV_FILE` (= the scripts' `--env-file`) **replaces** the repo `.env` entirely, and a missing file is an error; to switch data source, switch env file. The first admin is created with `scripts/vlm.sh admin` (= `python -m app.cli create-admin`); remote setups can still use `POST /api/v1/auth/bootstrap` + `VLM_BOOTSTRAP_TOKEN`.

**Where README and code disagree** (code wins): ① `start`'s "only one worker allowed" relies solely on the `<data dir>/run/*.pid` check, which holds for the **same data source**; pointing `--env-file` at another data directory lets you start another worker, and on a GPU box a human must still ensure there is only one. ② The README troubleshooting table and "migration order" note still hardcode `data/vlm_annotate.db` / `python -m app.worker --loop`, i.e. the default data source / manual mode. ③ The README directory tree's `scripts/` line omits `vlm.sh`/`vlm.ps1`/`md_to_docx.py`; the test count (179) is outdated. ④ `vlm.ps1` has not been executed or verified; treat `vlm.sh` as authoritative.

## Development conventions

- Branches `feat/<area>-<short>`, `fix/<area>-<short>`; `main` must always run; commit subjects in the imperative, bodies explain why (`docs/TEAM_WORKING_AGREEMENTS.md` §4).
- Behavior changes need tests; run `pytest` + `ruff check` before pushing; for the frontend run `npm run build && npm test`.
- Contract sync: changing `backend/app/schemas.py` requires updating `docs/API_CONTRACTS.md` in the same commit, and the frontend mirror `frontend/src/types.ts` too.
- Never edit an already-applied Alembic migration; only add new revisions.
- Record technical decisions as ADRs (`docs/decisions/`).
- Never commit secrets, client footage, `.env*`, `data/`, `node_modules`, `frontend/dist`, `__pycache__` (all covered by `.gitignore`).
- Before opening a PR, self-review `git diff origin/main...HEAD`: debug code, `.pyc`/`.DS_Store`, compatibility, test coverage.
- Global convention: the same flow (coarse scan → refine → verify) applies to all video types; no per-domain branching.

## Documentation map

Preferred sources of truth: this file + each subdirectory's `AGENTS.md`. For depth see: `docs/ARCHITECTURE.md` (current + target state), `docs/API_CONTRACTS.md`, `docs/DATABASE_SCHEMA.md`, `docs/DATASET_FORMAT.md` (export), `docs/INSTALLATION_MANUAL.md`, `docs/decisions/ADR-*.md`, `video_grounding/docs/`. `docs/IMPLEMENTATION_LOG.md` is a change log (includes history, not current state).
