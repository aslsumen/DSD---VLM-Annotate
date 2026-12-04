# backend/ — API, worker, migrations, tests

FastAPI (`/api/v1`) + SQLAlchemy 2 + Alembic, Python ≥3.12. **Two entry processes**: the API (`app.main:app`) and the worker (`python -m app.worker`), cooperating through `processing_jobs` in SQLite. Run every command from the `backend/` directory (otherwise `No module named 'app'`).

## Key files

| File | Role |
|---|---|
| `app/main.py` | `create_app(settings, storage, probe, extractor)`; mounts the `/api/v1` routers; serves `frontend/dist` at `/` if present (mounted at startup); when `VLM_API_TOKEN` is set, middleware requires a Bearer token (except `/health`) |
| `app/config.py` | `Settings` (prefix `VLM_`, reads the repo-root `.env`, fully replaced by `VLM_ENV_FILE`, missing file → `FileNotFoundError`); the single place defining every threshold/path/switch; `database_url` defaults to empty → derived as `sqlite:///<data_dir>/vlm_annotate.db`, and `data_dir`/SQLite relative paths resolve against the repo root (`_resolve_paths`) |
| `app/cli.py` | Ops command `python -m app.cli create-admin [--email --name --password-stdin]`: creates an admin directly in the DB, reusing `api/auth.py:create_user` (same validation as the HTTP bootstrap); migrations must be applied first (`scripts/vlm.sh admin` does that) |
| `app/models.py` | All tables + enums; the `UTCDateTime` type decorator; old models (`Project/ActionDefinition`) and new models (`Dataset/DatasetMembership/Search/SearchVideo`) coexist |
| `app/schemas.py` | Pydantic request/response contracts (**changing it requires changing `docs/API_CONTRACTS.md` and `frontend/src/types.ts` in the same commit**) |
| `app/deps.py` | `get_current_principal` (session token → `Principal`; with `auth_required` off and no token it yields a "synthetic administrator"); `require_roles` (admin always passes); `require_token` (legacy static token) |
| `app/access.py` | Per-resource authorization for the old shared routes (videos/jobs/candidates): check membership first (non-member → 404, to avoid leaking existence), then role (403); historical rows not belonging to a dataset stay unauthenticated |
| `app/security.py` | Password hashing, session-token generation and hashing |
| `app/errors.py` | `ApiError(status, code, message, details)` → uniform error envelope |
| `app/validation.py` | Interval validation/clamping/preview window (time contract, ADR-0002) |
| `app/db.py` | Engine/session factory (SQLite WAL) |
| `app/worker.py` | `JobWorker.run_once()`: `reap_stale_jobs` → `reconcile_search_state` → `purge_storage` (non-fatal) → `claim_next_job`; heartbeat thread; CLI `--loop|--once|--drain` |
| `app/services/pipeline.py` | Job core: enqueue, `claim_next_job` (atomic conditional UPDATE), `_fence` (`attempts` as the fencing token), `reap_stale_jobs`, `execute_job`, `_run_candidate_job`, `_run_export_job` (ZIP + `_openlabel_document`), Search status recompute/convergence, retry/cancel |
| `app/services/storage.py` / `storage_gc.py` | `StorageBackend` protocol + `LocalStorage` (generated keys, path-traversal protection); persistent `pending_deletions` queue + orphan sweep |
| `app/services/media.py` | `FFmpegMediaProbe` / `FFmpegClipExtractor` (`imageio-ffmpeg` or `VLM_FFMPEG_BINARY`) |
| `app/api/*.py` | Routes: `auth`, `datasets`, `searches` (new model), `projects`, `videos`, `jobs`, `candidates`, `exports` (old model), `health`, `files` (Range responses) |
| `app/adapters/` | Model adapters, see `app/adapters/AGENTS.md` |
| `alembic/versions/` | 7 migrations, head `c4f7a1e9b2d5`, first `0001_initial_schema` |
| `tests/` | pytest, 200 cases (verified via `--collect-only`); `conftest.py` provides a temp SQLite + temp storage + fake probe/extractor |

## External interfaces

- HTTP: `/api/v1/*`, Swagger at `/api/docs`. Error body `{code, message, details}`.
- Search API (new): `POST /datasets/{id}/searches` (202, supports `Idempotency-Key`; duplicate submissions are deduplicated by `request_scope_json`), `GET /datasets/{id}/searches`, `GET /searches/{id}`, `.../cancel`, `.../retry`, `GET /searches/{id}/candidates`.
- Old API (still used by the frontend): `/projects`, `/actions`, `POST /projects/{id}/actions/{aid}/jobs` (batch), `/videos`, `/jobs`, `/candidates/{id}/annotation`, `/projects/{id}/exports`.
- Auth: `/auth/login|logout|me|invitations|accept-invitation|bootstrap|users`; roles are global, session-token hashes are stored in the DB.
- Export format: `docs/DATASET_FORMAT.md`; schemas in `docs/export/`.

## Relationship to other directories

- `frontend/` consumes `/api/v1`; `types.ts` is a hand-written mirror of `schemas.py`.
- `video_grounding/` is **lazy-loaded** only via `app/adapters/videojev.py` (the API process does not need torch).
- `scripts/smoke_e2e.py` drives the API + a real worker + real ffmpeg in-process; `scripts/setup.*` install dependencies and run migrations.

## Conventions and pitfalls

- **Run `alembic upgrade head` before the first API start**: `auto_create_schema=True` runs `create_all`, and migrating afterwards fails with "table ... already exists". Never edit an applied migration; only add new revisions.
- Job state machine queued → running → succeeded/failed/canceled; every path that writes a terminal state must `_fence` first (compare `(id, status='running', attempts)`), otherwise it resurrects a canceled/reaped job (`fail_job_now` once had this bug). Cancel latency = one engine window; `JobInterrupted` is raised from the progress callback and adapters must re-raise it unchanged.
- Candidate-job retries must be idempotent: `_run_candidate_job` first deletes that job's old `Candidate` rows; it fences before cutting clips so a deleted video does not leave orphan clips on disk.
- `exhaustive` adapters (videojev) keep all events sorted by score, and zero events is legal; non-exhaustive adapters sort by start time and truncate to `max_candidates_per_job`, and zero proposals count as failure.
- Progress: the engine is about 95% of wall-clock, mapped to `0.05 + 0.80*f`; writing candidate rows 0.85→0.88, clip cutting `0.88→0.99` (`_run_candidate_job`). The engine-side `_report` is monotonic, see `video_grounding/AGENTS.md`.
- Deleting a video/Project must also clean storage: go through `record_deletions` + `flush_pending_deletions`, never call `storage.delete` directly.
- Extra processes on SQLite hit `database is locked`; run only one worker (especially on a GPU box).
- Tests have 1 known failure on macOS (a Windows-path case); `ruff check` on main has 1 I001 (`tests/test_api_videos.py`).
- Commands: `../.venv/bin/python -m pytest -q`, `../.venv/bin/python -m ruff check app tests`, `../.venv/bin/python -m alembic upgrade head`.
- `tests/test_cli_and_paths.py` covers path derivation, `VLM_ENV_FILE` and `create-admin`; after changing env vars in a test call `reset_settings_cache()` (`get_settings` is `lru_cache`d; that file's `clean_env` fixture is an example).
