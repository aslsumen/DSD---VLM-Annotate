# Installation Manual

**Status:** living document (2027-01-17 static deliverable will freeze this)
**Verified environment:** Windows 11 · Python 3.14.4 · Node 24.22 · ffmpeg bundled via `imageio-ffmpeg`
**Verified on:** 2026-11-16 with a clean `git clone` followed by the steps below (80 backend tests, 21 UI tests,
26/26 smoke checks, API and worker running). Both suites have grown since — as of 2026-12-08 the backend reports
**234 collected** (233 run, one skipped without `GEMINI_API_KEY`; see the test command below) and the frontend has
9 vitest spec files (`npm test` in `frontend/`). macOS/Linux use the same steps with `.venv/bin/python` instead of
`.venv\Scripts\python.exe`.
**GPU engine:** `video_grounding/` is optional, Linux/WSL2 only, and documented separately — it is **not**
needed to run the web app.

VLM Annotate has three parts: a FastAPI **API**, a background **worker**, and a React **web UI**. For the
course demo all three run on one machine.

## 1. Prerequisites

| Requirement | Version | Notes |
|---|---|---|
| Python | 3.12 – 3.14 (verified 3.14.4) | `python --version` (Windows) / `python3 --version` (macOS/Linux) |
| Node.js | **≥ 20.19** (22 LTS recommended; verified 24.22) | `node --version` — Vite 7 fails on older Node |
| npm | bundled with Node | `npm --version` |
| Disk | ≥ 5 GB free | videos, clips and exports |
| OS | Windows 10/11 verified end-to-end; macOS/Linux expected (same commands, `.venv/bin/python`) | macOS/Linux not yet verified on a clean machine |
| NVIDIA GPU | optional | only for `video_grounding/` (Linux/WSL2); the app runs without it |

ffmpeg does **not** need a system install: the `imageio-ffmpeg` wheel ships a binary. Set
`VLM_FFMPEG_BINARY` only if you want to use a different build.

## 2. Get the code

```powershell
git clone https://github.com/aslsumen/DSD---VLM-Annotate.git
cd DSD---VLM-Annotate
```

Use `main`. The old `backend` branch was merged through PR #42; do not develop on it.

### 2.1 Fast path (recommended)

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

```bash
# macOS / Linux
bash scripts/setup.sh
```

The script checks Python/Node versions, creates `.venv`, installs the backend lockfile, applies migrations and
builds the UI. The pip calls are bounded (`--no-cache-dir --disable-pip-version-check --no-input --timeout 20
--retries 2`), so a stale cache lock or an unreachable package index fails in about a minute instead of hanging
with no output; a failed `pip --upgrade pip` is a warning, not an error, and the lockfile install must succeed.
Pass `-SkipInstall` (Windows) or `SKIP_INSTALL=1` (macOS/Linux) to skip the install step when `.venv` already
matches `backend/requirements.lock.txt`. Then create the first administrator and start the app with
`scripts/vlm.sh admin` and `scripts/vlm.sh start` (`scripts\vlm.ps1` on Windows; section 3).

## 3. Backend and worker

Windows commands below; on macOS/Linux replace `.\.venv\Scripts\python.exe` with `.venv/bin/python` and use
forward slashes (the setup scripts handle this automatically).

```powershell
# 1. virtual environment at the repository root
python -m venv .venv

# 2. pinned dependencies
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.lock.txt

# 3. configuration (optional; defaults work locally)
Copy-Item .env.example .env

# 4. database schema
cd backend
..\.venv\Scripts\python.exe -m alembic upgrade head
cd ..
```

> **Run the migration before starting the API for the first time.** The API defaults to
> `VLM_AUTO_CREATE_SCHEMA=true`; if it starts on an empty database it creates the tables *without* Alembic's
> version row, and any later `alembic upgrade head` fails with `table ... already exists`. Recovery: stop the
> API/worker, delete the development database (`<data dir>/vlm_annotate.db`, no real data), rerun the migration, and
> start the API again.
>
> **Keep `VLM_API_TOKEN` unset for demos**: browsers cannot send the bearer header to `<video>`, so playback
> returns 401 when the token is enabled (known limitation R-18).
>
> **Serve the web app over HTTPS, or open it as `localhost` / `127.0.0.1`.** Other machines reaching it over plain
> `http://<lan-address>` still work, but the browser then has no Web Locks: tabs coordinate the session refresh
> through browser storage instead, which is best effort, so two tabs refreshing in the same few milliseconds can
> both be signed out.

### 3.1 First administrator

A new database has no users. Create the first administrator from the command line (no token needed; it writes
to the database directly and may be repeated to add more administrators):

```bash
scripts/vlm.sh admin                 # prompts for email, name and password (twice)
scripts/vlm.sh admin --email a@b.c --name "Ada" --password-stdin < password.txt
```

`admin` applies pending migrations first. The HTTP route `POST /api/v1/auth/bootstrap` (needs
`VLM_BOOTSTRAP_TOKEN`) still works for remote setups.

### 3.2 Start and stop

```bash
scripts/vlm.sh start                          # API + worker, foreground; Ctrl+C stops both
scripts/vlm.sh start --detach                 # background; prints URL, log paths and the stop command
scripts/vlm.sh start --host 0.0.0.0 --port 8001
scripts/vlm.sh stop
```

On Windows use `scripts\vlm.ps1` with `-Detach`, `-BindHost`, `-Port`, `-EnvFile`, `-Email`, `-Name`,
`-PasswordStdin`. `start` applies migrations, prints the data dir and database in use, writes logs to
`<data dir>/logs/api.log` and `worker.log`, and keeps pid files in `<data dir>/run/`. If those pid files point
at live processes, `start` refuses (only one worker may run per GPU machine; a second one can run out of GPU
memory). If either process exits, the other is stopped and the script exits non-zero.

On Windows, `start` also creates `<data dir>\tmp` and points `TEMP` and `TMP` at it for both processes. This
matters for uploads: Starlette spools every multipart part over 1 MB to a temporary file, so a Windows temp
directory that is missing, read-only, full, or watched by antivirus turns each such upload into `400 HTTP_400`
before the handler ever runs. `start` writes a 2 MB probe file into that directory first and refuses to start if
the write fails. On macOS and Linux the system temp directory is used unchanged.

To run the two processes by hand instead (from `backend/`; `--once` processes at most one job and `--drain`
processes the queue then exits):

```powershell
cd backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000   # terminal 1
..\.venv\Scripts\python.exe -m app.worker --loop                                    # terminal 2
..\.venv\Scripts\python.exe -m app.cli create-admin                                 # first administrator
```

Check it:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
```

## 4. Web UI

**Development (hot reload, port 5173):**

```powershell
cd frontend
npm ci
npm run dev
# open http://127.0.0.1:5173  (Vite proxies /api to :8000)
```

**Production build served by the API:**

```powershell
cd frontend
npm ci
npm run build          # emits frontend/dist
cd ..
# restart uvicorn: it mounts frontend/dist at /
# open http://127.0.0.1:8000
```

The API serves the SPA at `/` and the REST API at `/api/v1`; interactive docs are at `/api/docs`.

## 5. Configuration

Environment variables (prefix `VLM_`) or a `.env` file at the repository root. To use a different env file
(another data source), pass `--env-file F` to `scripts/vlm.sh` or set `VLM_ENV_FILE=F`; that file is then used
*instead of* the repository `.env`, and a missing file is an error.

| Variable | Default | Purpose |
|---|---|---|
| `VLM_DATA_DIR` | `./data` | The one data-source knob: database, `storage/videos`, `storage/clips`, `storage/exports`, `logs/` and `run/` live under it. Relative paths resolve against the repository root, not the working directory |
| `VLM_DATABASE_URL` | *(empty)* | Optional override. Empty = `sqlite:///<VLM_DATA_DIR>/vlm_annotate.db`; a relative SQLite path resolves against the repository root; PostgreSQL supported |
| `VLM_AUTH_DEV_LOG_RESET_TOKENS` | `false` | **Local development only.** Logs password-reset tokens to the API console so the reset flow can be completed without a mail service. Never set on a real deployment. The web app has the request page (`#/forgot-password`) and the page that redeems a link (`#/reset-password/<token>`), but nothing delivers the link yet (no mail service, no admin-issued link; tracked in #99), so self-service reset is **dev-only**: open `<app address>/#/reset-password/<token from this log>` |
| `VLM_ENV_FILE` | *(empty)* | Env file to load instead of the repository `.env` (what `--env-file` sets); read by the app, Alembic and the worker |
| `VLM_API_TOKEN` | *(empty)* | When set, all `/api/v1` routes require `Authorization: Bearer <token>`. **Known limitation:** browsers cannot send this header for `<video>` playback, so stream/clip requests will 401 — do not enable it for demos that need video until PB-41 (signed media URLs) lands |
| `VLM_AUTH_REQUIRED` | `false` | Session auth for the `/api/v1/auth`, `/api/v1/datasets` and `/api/v1/searches` routes, **and** for any dataset-owned row reached through the legacy video/job/candidate routes (anonymous → 401). Project-owned rows (`dataset_id is None`) stay open either way. Set `true` to reject anonymous calls |
| `VLM_BOOTSTRAP_TOKEN` | *(empty)* | One-time secret for `POST /api/v1/auth/bootstrap`, the HTTP route for creating the first administrator. Disabled when empty; `scripts/vlm.sh admin` does not need it |
| `VLM_AUTH_SESSION_HOURS` | `12` | Absolute session lifetime |
| `VLM_AUTH_INVITATION_HOURS` | `48` | Invitation lifetime (single use) |
| `VLM_AUTH_MAX_FAILED_LOGINS` | `5` | Failures before the account is locked |
| `VLM_AUTH_LOCKOUT_MINUTES` | `15` | Lockout duration |
| `VLM_MAX_UPLOAD_BYTES` | `2147483648` (2 GiB) | Upload cap |
| `VLM_MAX_VIDEO_DURATION_SECONDS` | `14400` (4 h) | Hard duration cap |
| `VLM_VLM_ADAPTER` | `mock` | Default adapter: `mock` or `videojev` (see 5.1) |
| `VLM_VIDEOJEV_CONFIG` | *(empty)* | Path to a `video_grounding` YAML settings file; empty = engine defaults |
| `VLM_CLIP_PADDING_SECONDS` | `1.0` | Preview padding around a candidate |
| `VLM_CLIP_MAX_DURATION_SECONDS` | `90` | Maximum preview clip length |
| `VLM_MAX_CANDIDATES_PER_JOB` | `12` | Candidate cap |
| `VLM_WORKER_MAX_ATTEMPTS` | `3` | Retry budget |
| `VLM_WORKER_RETRY_BACKOFF_SECONDS` | `5` | Linear backoff base |
| `VLM_WORKER_HEARTBEAT_SECONDS` | `30` | Worker heartbeat interval; a running job is reclaimed after 3 missed beats. Only changes how fast a crashed job is retried |
| `VLM_CORS_ORIGINS` | localhost:5173/4173 | JSON list for the dev frontend |
| `VLM_FFMPEG_BINARY` | *(auto)* | Override the ffmpeg executable |
| `VLM_AUTO_CREATE_SCHEMA` | `true` | Dev convenience; use Alembic in production |
| `GEMINI_API_KEY` | *(empty)* | Optional. Enables prompt refinement (`POST /api/v1/prompts/refine`) and the `gemini` grounding adapter. Never commit it |
| `VLM_GEMINI_MODEL` | `gemini-3.5-flash-lite` | Gemini Flash model used for the adapter and prompt refinement |
| `VLM_GEMINI_REFINE_TIMEOUT_SECONDS` | `120` | Timeout for one refinement request (free tier can be slow) |
| `VLM_GEMINI_TIMEOUT_SECONDS` | `120` | Timeout for one Gemini grounding request |
| `VLM_GEMINI_FRAME_FPS` | `1.0` | Frames sampled per second for grounding (small JPEGs) |
| `VLM_GEMINI_MAX_FRAME_SIDE` | `512` | Longest frame side in pixels (≈258 image tokens) |
| `VLM_GEMINI_FRAMES_PER_REQUEST` | `600` | Frames batched in one `generateContent` call (payload-bound) |
| `VLM_GEMINI_MAX_FRAMES` | `3600` | Hard cap on sampled frames per video |
| `VLM_GEMINI_MAX_REQUEST_BYTES` | `12582912` | Inline frame payload cap per request (12 MB) |

> Never commit `.env`. It is git-ignored.

### 5.1 Real inference with the `videojev` adapter (worker only)

**Platform:** the engine runs on **Linux or WSL2** with an NVIDIA GPU and CUDA. It is not supported natively on
Windows: run it inside WSL2. The web app does not need it.

The API process needs nothing extra. The **worker** venv must have the engine (Python 3.12, CUDA torch installed
first, see `video_grounding/docs/COMPATIBILITY.md`):

```bash
pip install -e ./video_grounding[videojev]
VLM_VLM_ADAPTER=videojev VLM_VIDEOJEV_CONFIG=video_grounding/configs/<file>.yaml python -m app.worker --loop
```

The API process only checks that `VLM_VIDEOJEV_CONFIG` (if set) exists, so it can enqueue `videojev` jobs
without the engine. A worker without the engine fails such a job at once with `ADAPTER_UNAVAILABLE`.
Engine state per job is kept in
`data/storage/engine/job-<id>/` and reused on retry; delete a job's directory to force a rescan. The adapter
always turns off Gemini verification and engine clip cutting, whatever the YAML says.

The adapter also caches each video's visual features under `data/storage/engine/features/video-<id>/`, so later
searches on the same video run faster. Size the data volume for the cap (`feature_cache.max_gb`, default 50 GB;
least recently used entries are evicted; a 5 min video searched once took about 2 GB). To disable or shrink it, set
`feature_cache: {dir: null}` or a smaller `max_gb` in the YAML named by `VLM_VIDEOJEV_CONFIG`. Details:
[ARCHITECTURE.md](ARCHITECTURE.md#visual-feature-cache).

### 5.2 Prompt refinement and the `gemini` adapter

Install the optional SDK and set a key:

```bash
pip install "google-genai>=3.2,<4.0"
# Put GEMINI_API_KEY in .env (git-ignored) or the process environment.
```

`POST /api/v1/prompts/refine` turns a vague prompt into a visual, atomic query and returns
`refined_prompt`, `improvements` and `suggestions`. Without a key it answers
`503 GEMINI_NOT_CONFIGURED`; quota, timeout and malformed-model-output errors have their own codes.
The same key enables the `gemini` model adapter, which samples small JPEG frames (512 px max side,
1 fps) and batches them into one `generateContent` request when they fit (600 frames and 12 MB
inline payload per request, about 155k input tokens). That keeps a short video at one request and
a few thousand tokens instead of uploading the whole file. The model defaults to a Flash model; see
[customer/CUSTOMER_DECISIONS.md](customer/CUSTOMER_DECISIONS.md#5-gemini-free-tier-operating-strategy)
for the free-tier quotas and token strategy.
It is listed as unavailable when the key is absent, so the
mock adapter remains the safe default for demos and CI.

To check a GPU host end to end with the real model (API and worker running, several minutes per video):

```bash
python scripts/smoke_videojev.py --base-url http://127.0.0.1:8000 --action "person opens a door" a.mp4 b.mp4
```

## 6. Verify the installation

```powershell
# automated checks
.\.venv\Scripts\python.exe -m pytest backend -q            # expect 233 passed, 1 skipped
.\.venv\Scripts\python.exe scripts\smoke_e2e.py            # expect 26/26 checks

# ffmpeg diagnostics
Invoke-RestMethod http://127.0.0.1:8000/api/v1/system/media
```

Then, in the browser: create a project, add an action, upload a short mp4, start processing, wait for
candidates, label one, export, download the ZIP.

## 7. Database operations

```powershell
cd backend
..\.venv\Scripts\python.exe -m alembic current
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m alembic downgrade -1
```

**Backup:** stop the worker and the API, then copy the whole `data/` directory (database + media). A database
without `data/storage/` has no videos or clips. Restore by copying it back before starting the services.

**Reset (destroys all data):** stop services and delete `data/`.

## 8. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `422 MEDIA_PROBE_FAILED` on upload | File is not decodable / truncated | Re-export the video; check `GET /api/v1/system/media` |
| `415 UNRECOGNISED_CONTAINER` | Wrong extension or non-video bytes | Use mp4/mov/m4v/webm/mkv; do not rename a file's extension |
| `413 UPLOAD_TOO_LARGE` | Above `VLM_MAX_UPLOAD_BYTES` | Raise the limit or compress the video |
| `400 HTTP_400` "There was an error parsing the body" on upload | Starlette spools parts over 1 MB to the temp directory; that write failed (temp dir missing, read-only, full, or held by antivirus) | **Windows:** `scripts\vlm.ps1 start` points `TEMP`/`TMP` at `<data dir>\tmp` and verifies it is writable. **macOS/Linux:** point `TMPDIR` at a writable directory before starting, or start through `scripts/vlm.sh` with a healthy `/tmp` |
| Job stays `queued` | Worker not running | `scripts/vlm.sh start` (or `python -m app.worker --loop` from `backend/`) |
| Job `running` but nothing happens | Worker died mid-job | Restart the worker: after 3 missed heartbeats (`VLM_WORKER_HEARTBEAT_SECONDS`) the job is requeued with `WORKER_LOST`; or cancel it in the UI |
| Job `failed` with `FFMPEG_NOT_FOUND` | No ffmpeg binary | `pip install imageio-ffmpeg` or set `VLM_FFMPEG_BINARY` |
| `401 UNAUTHENTICATED` in UI | `VLM_API_TOKEN` set but no token entered | Paste the token in the UI / send the header |
| `CORS` error in dev | Frontend port not allowed | Add it to `VLM_CORS_ORIGINS` |
| Port 8000 busy | Another process | `--port 8001` and update the Vite proxy |
| Clips missing, candidates present | ffmpeg failure on that file | Check job `error_code=CLIP_EXTRACTION_PARTIAL`; source video still reviewable |
| `ModuleNotFoundError: app` | Wrong working directory | Run commands from `backend/` |
| `table projects already exists` during migration | API started before migrations | Stop API/worker, delete `<data dir>/vlm_annotate.db` (dev), rerun `alembic upgrade head` |
| `npm ci` or Vite fails with an engine/version error | Node older than 20.19 | Install Node 22 LTS and delete `frontend/node_modules` |
| Engine install fails on Windows | GPU engine is Linux/WSL2 only | Use WSL2; the app works without the engine |
| `python` not found (macOS/Linux) | Only `python3` is installed | Use `python3` or set `PYTHON=python3` for the setup script |
| `.venv/bin/python` not found (Windows) | Unix path used on Windows | Use `.venv\Scripts\python.exe` |

## 9. Optional: PostgreSQL

```powershell
.\.venv\Scripts\python.exe -m pip install "psycopg[binary]"
$env:VLM_DATABASE_URL = "postgresql+psycopg://user:pass@localhost:5432/vlm_annotate"
cd backend; ..\.venv\Scripts\python.exe -m alembic upgrade head
```

This path is **not yet verified** in this project (`R-09`).

## 10. Uninstall

Stop the processes, delete the virtual environment, `frontend/node_modules`, `frontend/dist` and the `data/`
directory. Nothing is installed system-wide.
