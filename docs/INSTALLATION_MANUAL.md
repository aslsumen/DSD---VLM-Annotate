# Installation Manual

**Status:** living document (2027-01-17 static deliverable will freeze this)
**Verified environment:** Windows 11 · Python 3.14.11 · Node 24.24 · ffmpeg bundled via `imageio-ffmpeg`
**Verified on:** the full local workflow was exercised on Windows 11 throughout Sessions 1–3. On 2027-01-01 the
steps below were followed from a fresh clone on macOS 27 (Apple Silicon, Python 3.12 and 3.14, Node 26, no system
ffmpeg), including §6 and the browser workflow. That Mac already had Python, Node and git. On 2027-01-02 they were
followed from a fresh clone on a Windows 11 PC without a supported Python or Node (§2.1, §3, §4 and §6, also from a
folder with spaces and an accent). Python and Node were portable copies there, so the `winget` commands of §1 are not
verified. Re-run §6 on your host.
**GPU engine:** `video_grounding/` is optional, Linux/WSL2 only, and documented separately — it is **not**
needed to run the web app.

VLM Annotate has three parts: a FastAPI **API**, a background **worker**, and a React **web UI**. For the
course demo all three run on one machine.

## 1. Prerequisites

| Requirement | Version | Notes |
|---|---|---|
| Python | 3.12 – 3.14 (verified 3.14.11) | `python --version` (Windows) / `python3 --version` (macOS/Linux). On Windows, 3.15 does not work: a pinned package has no build for it |
| Node.js | **20.x ≥ 20.19, 22.x ≥ 22.12, or ≥ 24** (24 LTS recommended) | `node --version` — required by Vite 7 and Vitest 4 |
| npm | bundled with Node | `npm --version` |
| Disk | ≥ 5 GB free | videos, clips and exports |
| OS | Windows 10/11 verified end-to-end; macOS verified from a fresh clone; Linux expected | Linux not yet verified with these steps (CI runs the backend and frontend tests on Ubuntu) |
| NVIDIA GPU | optional | only for `video_grounding/` (Linux/WSL2); the app runs without it |

On Windows, install what is missing, then open a **new** PowerShell window:

```powershell
winget install -e --id Git.Git
winget install -e --id Python.Python.3.14
winget install -e --id OpenJS.NodeJS.LTS
```

ffmpeg does **not** need a system install: the `imageio-ffmpeg` wheel ships a binary. Set
`VLM_FFMPEG_BINARY` only if you want to use a different build.

## 2. Get the code

On Windows, run this first in every new PowerShell window. By default Windows blocks scripts, including `npm`. The
setting only applies to that window:

```powershell
Set-ExecutionPolicy -Scope Process Bypass -Force
```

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
The script uses the first `python` (Windows) or `python3` (macOS/Linux) on PATH. To use another one, set `PYTHON`
to its path, for example `$env:PYTHON = "C:\Python314\python.exe"`.
Both setup scripts validate and reuse the interpreter in an existing `.venv` before installing packages or running migrations. To switch versions, stop the application,
move `.venv` aside, then rerun setup with the desired `PYTHON`.
Pass `-SkipInstall` (Windows) or `SKIP_INSTALL=1` (macOS/Linux) to skip the install step when `.venv` already
matches `backend/requirements.lock.txt`. Then create the first administrator and start the app with
`scripts/vlm.sh admin` and `scripts/vlm.sh start` (`scripts\vlm.ps1` on Windows; section 3).

## 3. Backend and worker

The setup script of §2.1 already does this. To do it step by step:

```powershell
# Windows
# 1. virtual environment at the repository root
python -m venv .venv

# 2. pinned dependencies
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.lock.txt

# 3. configuration (copy the fail-closed baseline, then add only your own GEMINI_API_KEY if needed)
Copy-Item .env.example .env

# 4. database schema
cd backend
..\.venv\Scripts\python.exe -m alembic upgrade head
cd ..
```

```bash
# macOS / Linux
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.lock.txt
cp .env.example .env
cd backend
../.venv/bin/python -m alembic upgrade head
cd ..
```

> **Run migrations first and treat Alembic as the schema authority.** `Settings.auto_create_schema` defaults
> **false**, `.env.example` and both launchers set `VLM_AUTO_CREATE_SCHEMA=false` and run `alembic upgrade head`
> before starting. Only isolated pytest fixtures and `scripts/smoke_e2e.py` explicitly opt in to automatic
> creation on their disposable databases. If an older profile ever starts with automatic creation on an empty DB,
> it creates tables without an Alembic version row; recovery is to stop the API/worker, delete the disposable
> development DB, run `alembic upgrade head`, and start again. Never delete a real data dir.
>
> **Fresh-clone/fail-closed baseline (2026-12-19).** `.env.example` sets `VLM_AUTH_REQUIRED=true`,
> `VLM_AUTO_CREATE_SCHEMA=false`, `VLM_EXPOSE_API_DOCS=false`, `VLM_RATE_LIMIT_ENABLED=true`, and an empty
> `VLM_API_TOKEN`. The launchers enforce `VLM_AUTH_REQUIRED=true` by default even if `.env` omits it. If `.env`
> explicitly sets `VLM_AUTH_REQUIRED=false` (or you pass `-OpenLocal` / `--open-local`), the launcher prints
> `Auth mode: OPEN LOCAL DEVELOPMENT` and serves the synthetic-administrator profile; never expose that profile.
>
> **Keep `VLM_API_TOKEN` unset for browser demos.** Browsers cannot send the bearer header to `<video>`, so
> playback returns 401 when the static token is enabled (known limitation R-18). Signed-in sessions use a
> media-only cookie after sign-in and play video normally. The static token, when deliberately enabled, is an
> API-only administrator credential and is not a user session (`/auth/me` still requires sign-in).

### 3.1 First administrator

A new database has no users. Create the first administrator from the command line (no token needed; it writes
to the database directly and may be repeated to add more administrators):

```powershell
# Windows
scripts\vlm.ps1 admin                # prompts for email, name and password (twice)
Get-Content password.txt -Encoding UTF8 | scripts\vlm.ps1 admin -Email a@b.c -Name "Ada" -PasswordStdin
```

```bash
# macOS / Linux
scripts/vlm.sh admin                 # prompts for email, name and password (twice)
scripts/vlm.sh admin --email a@b.c --name "Ada" --password-stdin < password.txt
```

`admin` applies pending migrations first. The HTTP route `POST /api/v1/auth/bootstrap` (needs
`VLM_BOOTSTRAP_TOKEN`) still works for remote setups.

### 3.2 Start and stop

```powershell
# Windows
scripts\vlm.ps1 start                         # API + worker, foreground; Ctrl+C stops both
scripts\vlm.ps1 start -Detach                 # background; prints URL, log paths and the stop command
scripts\vlm.ps1 start -BindHost 0.0.0.0 -Port 8001
scripts\vlm.ps1 stop
```

```bash
# macOS / Linux
scripts/vlm.sh start                          # API + worker, foreground; Ctrl+C stops both
scripts/vlm.sh start --detach                 # background; prints URL, log paths and the stop command
scripts/vlm.sh start --host 0.0.0.0 --port 8001
scripts/vlm.sh stop
```

On Windows, `--env-file` is `-EnvFile`. `start` applies migrations, prints the data dir and database in use, writes logs to
`<data dir>/logs/api.log` and `worker.log`, and keeps pid files in `<data dir>/run/`. If those pid files point
at live processes, `start` refuses (only one worker may run per GPU machine; a second one can run out of GPU
memory). Choose an available port from 1 to 65535. `start` waits up to 30 seconds after
migration for the new API instance to answer `/api/v1/health` and checks that the worker is still running.
In the foreground, if either process exits, the launcher stops the other and exits with an error.
After a detached start returns, the processes run independently. Use `stop` to shut them down.
`stop` waits for an ongoing startup to finish before checking the process IDs.
Each numeric PID file has a companion `.pid.owner` file with the launch identifier and process creation time.
The launcher checks both before stopping a running service. If verification fails, it reports an error and keeps
the record. Check the process and permissions before retrying. Do not copy the files between deployments.

**Upgrading an existing installation** — Stop running services with the previous launcher before updating.
A live process started by an older version has no matching ownership record. If you already updated, use
the original launcher for that deployment to shut it down after verifying its identity.

If a process survives, the launcher reports an error and keeps its PID file. On Windows, if the launcher cannot
verify a process, retry `stop` with the same account and elevation level used for `start`. Check the worker has
exited before restarting.

On macOS and Linux, each child publishes its ownership record and PID before it runs the service.
The startup lock covers publication even if the launcher exits. If startup is interrupted before the
health check completes, use `scripts/vlm.sh stop` with the same environment file and data directory.

Windows writes a pending `.pid.owner` file before launching each service. It replaces that file atomically
with the command process identity, then records the Python PIDs and their creation times before reporting
`Running`. If startup is interrupted, run `scripts\vlm.ps1 stop` even if the numeric PID file is missing.
Use the same account, elevation level and data directory. While the record is incomplete, a different
account or elevation level prevents verification. The launcher keeps the record so you can retry.
Temporary files ending in `.tmp` are ignored during recovery.

On all platforms, `stop` and foreground cleanup wait up to 120 seconds for the startup lock. For a long
migration, use `scripts/vlm.sh stop --lock-timeout 300` or `scripts\vlm.ps1 stop -LockTimeoutSeconds 300`
to wait up to five minutes. The same option on `start` sets the foreground cleanup timeout. A timeout
leaves the tracking files in place. Retry `stop` after the other operation finishes.

On Windows, `start` also creates `<data dir>\tmp` and points `TEMP` and `TMP` at it for both processes. This
matters for uploads: Starlette spools every multipart part over 1 MB to a temporary file, so a Windows temp
directory that is missing, read-only, full, or watched by antivirus turns each such upload into `400 HTTP_400`
before the handler ever runs. `start` writes a 2 MB probe file into that directory first and refuses to start if
the write fails. On macOS and Linux the system temp directory is used unchanged.

To run the two processes by hand instead (from `backend/`; `--once` processes at most one job and `--drain`
processes the queue then exits):

```powershell
# Windows
cd backend
..\.venv\Scripts\python.exe -m app.cli create-admin                                 # first administrator
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000   # terminal 1
..\.venv\Scripts\python.exe -m app.worker --loop                                    # terminal 2
```

```bash
# macOS / Linux
cd backend
../.venv/bin/python -m app.cli create-admin                                 # first administrator
../.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000   # terminal 1
../.venv/bin/python -m app.worker --loop                                    # terminal 2
```

Check it:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health      # macOS/Linux: curl http://127.0.0.1:8000/api/v1/health
```

## 4. Web UI

The commands are the same on Windows, macOS and Linux. If Windows refuses to load `npm.ps1`, see the start of §2.

**Development (hot reload, port 5173):**

```powershell
cd frontend
npm ci
npm run dev
# open the URL printed by Vite (usually http://localhost:5173). Vite proxies /api to :8000.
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

The API serves the SPA at `/` and the REST API at `/api/v1`. Interactive docs (`/api/docs`, `/api/redoc`,
`/api/openapi.json`) are **disabled (404)** in the fail-closed profile unless `VLM_EXPOSE_API_DOCS=true`; they
remain available in explicit open local mode. `/api/v1/adapters` and `/api/v1/system/media` require sign-in when
auth is required; `/api/v1/health` stays public and reveals only the database dialect (`sqlite`), never a path.

## 5. Configuration

Environment variables (prefix `VLM_`) or a `.env` file at the repository root. To use a different env file
(another data source), pass `--env-file F` to `scripts/vlm.sh` or set `VLM_ENV_FILE=F`; that file is then used
*instead of* the repository `.env`, and a missing file is an error.

| Variable | Default | Purpose |
|---|---|---|
| `VLM_DATA_DIR` | `./data` | The one data-source knob: database, `storage/videos`, `storage/clips`, `storage/exports`, `logs/` and `run/` live under it. Relative paths resolve against the repository root, not the working directory |
| `VLM_DATABASE_URL` | *(empty)* | Optional override. Empty = `sqlite:///<VLM_DATA_DIR>/vlm_annotate.db`; a relative SQLite path resolves against the repository root. SQLite is the verified runtime. A PostgreSQL URL is a documented extension point, but no PostgreSQL driver is pinned in `requirements.lock.txt` and it was not exercised in acceptance; install the matching driver before using one |
| `VLM_EMAIL_BACKEND` | `disabled` | How invitations and password-reset links reach people: `disabled` (links are shown once and shared by hand), `smtp` (your mail server), `console` (worker log, development) or a custom class. See §5.3 |
| `VLM_AUTH_DEV_LOG_RESET_TOKENS` | `false` | **Local development only.** When `true`, a self-service reset request (`POST /auth/password-reset/request`) also writes its token to the API console. Never enable on a real deployment; prefer `VLM_EMAIL_BACKEND=console`. With email disabled and this flag `false`, that endpoint returns **501 `EMAIL_DELIVERY_UNAVAILABLE`** and creates no token; administrators then generate a single-use link from **Users → Reset password** (`POST /auth/users/{id}/password-reset-link`), shown once in the UI (30 min, revokes sessions) |
| `VLM_ENV_FILE` | *(empty)* | Env file to load instead of the repository `.env` (what `--env-file` sets); read by the app, Alembic and the worker |
| `VLM_API_TOKEN` | *(empty)* | Optional API-only static administrator bearer. When set, `/api/v1` requests with this bearer pass the token guard and role checks as a synthetic administrator (not a user session); requests without it still follow the session rules below. **Known limitation:** browsers cannot send this header to `<video>`, so stream/clip requests 401 if only the static token is supplied — keep it empty for browser demos. Session sign-in plays media via the cookie |
| `VLM_AUTH_REQUIRED` | `true` (code, launchers and `.env.example`); open mode only by explicit opt-out | Fail-closed session auth. When true: dataset/search/review/export routes, `/adapters`, `/system/media`, and **legacy `/projects*` plus project-owned `/videos`, `/jobs`, `/candidates` and project exports** require a signed-in manager (anonymous → 401, annotator → 403, non-member → 404 for dataset rows). API docs are off unless `VLM_EXPOSE_API_DOCS=true`. Set false only for explicit local development (`-OpenLocal` / `--open-local`), which yields the synthetic administrator profile; never expose it |
| `VLM_EXPOSE_API_DOCS` | `false` | With auth required, serve `/api/docs`, `/api/redoc` and `/api/openapi.json` only when explicitly true. Open local mode keeps docs on |
| `VLM_RATE_LIMIT_ENABLED` | `true` | In-process sliding-window limiter on `POST /auth/login`, `POST /auth/password-reset/request`, `POST /auth/password-reset/confirm` and `POST /prompts/refine`; returns `429 RATE_LIMITED` + `Retry-After`. Per-process, not a distributed limiter. Automated multi-login suites set it false explicitly |
| `VLM_RATE_LIMIT_WINDOW_SECONDS` / `VLM_RATE_LIMIT_MAX_REQUESTS` | `60` / `10` | Window and per-client+route budget |
| `VLM_BOOTSTRAP_TOKEN` | *(empty)* | One-time secret for `POST /api/v1/auth/bootstrap`, the HTTP route for creating the first administrator. Disabled when empty; `scripts/vlm.sh admin` does not need it |
| `VLM_AUTH_SESSION_HOURS` | `12` | Absolute session lifetime |
| `VLM_AUTH_INVITATION_HOURS` | `48` | Invitation lifetime (single use) |
| `VLM_AUTH_MAX_FAILED_LOGINS` | `5` | Failures in the sliding window that trigger a lock (1–100) |
| `VLM_AUTH_FAILED_LOGIN_WINDOW_MINUTES` | `15` | Sliding window in minutes (1–10080, i.e. 7 days). Failures expire individually at this age. |
| `VLM_AUTH_LOCKOUT_MINUTES` | `15` | Lockout duration in minutes (1–10080, i.e. 7 days) |
| `VLM_MAX_UPLOAD_BYTES` | `2147483648` (2 GiB) | Upload cap |
| `VLM_MAX_VIDEO_DURATION_SECONDS` | `14400` (4 h) | Hard duration cap |
| `VLM_VLM_ADAPTER` | `mock` | Default adapter: explicit synthetic `mock`, cloud `gemini`, or local GPU `videojev` (see 5.1). The UI lists `videojev` as available only in an interpreter that can import both `video_grounding` and `torch` and has a valid config; the Windows root `.venv` reports it unavailable (`videojev-4b-unavailable`) |
| `VLM_VIDEOJEV_CONFIG` | *(empty)* | Path to a `video_grounding` YAML settings file; empty = engine defaults |
| `VLM_CLIP_PADDING_SECONDS` | `1.0` | Preview padding around a candidate |
| `VLM_CLIP_MAX_DURATION_SECONDS` | `90` | Maximum preview clip length |
| `VLM_MAX_CANDIDATES_PER_JOB` | `12` | Candidate cap |
| `VLM_WORKER_MAX_ATTEMPTS` | `3` | Retry budget |
| `VLM_WORKER_RETRY_BACKOFF_SECONDS` | `5` | Linear backoff base |
| `VLM_WORKER_HEARTBEAT_SECONDS` | `30` | Worker heartbeat interval; a running job is reclaimed after 3 missed beats. Only changes how fast a crashed job is retried |
| `VLM_CORS_ORIGINS` | localhost:5173/4173 | JSON list for the dev frontend |
| `VLM_FFMPEG_BINARY` | *(auto)* | Override the ffmpeg executable |
| `VLM_AUTO_CREATE_SCHEMA` | `false` (code, `.env.example`, launchers) | Schema authority is Alembic for any real/demo data directory. Automatic creation is only for isolated tests/smoke harnesses, which explicitly set it `true` |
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

**Platform:** the engine runs on **Linux or WSL2** with an NVIDIA GPU and CUDA (verified on an RTX 4060 Laptop
8 GB under WSL2 with torch 2.8.0+cu128). It is not supported natively on Windows and must never be installed into
the Windows root `.venv`. The web app runs without it.

**Verified WSL2 launch recipe (mock API stays on Windows if you prefer):**

```bash
# WSL2 Ubuntu, from the repository root mounted at /mnt/c/...; engine venv already has torch + editable package
export PYTHONPATH="$PWD/backend"
export VLM_DATA_DIR="$PWD/data"
export VLM_VLM_ADAPTER=videojev
export VLM_VIDEOJEV_CONFIG="$PWD/models/videojev-8gb.yaml"
cd backend
../video_grounding/.venv/bin/python -m alembic upgrade head
# terminal A — API (add VLM_AUTH_REQUIRED=true; local data already has accounts)
../video_grounding/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# terminal B — worker (same exports/cwd)
../video_grounding/.venv/bin/python -m app.worker --loop
```

Only one worker may run per GPU machine and data dir. Local model weights (`models/VideoJev-4B`, ~8.5 GB) and
eval media are gitignored and are not downloaded automatically. `VideoJevAdapter.is_available()` now requires
`video_grounding` + `torch` importable in the running worker interpreter and an existing config file; on the
Windows root `.venv` `/api/v1/adapters` truthfully reports `available: false`, `version: videojev-4b-unavailable`
instead of advertising an engine the worker cannot run. If an already-enqueued `videojev` job reaches a worker
without the engine it still fails explicitly with `ADAPTER_UNAVAILABLE` (non-retryable model-config error).

Engine state per job is kept in `data/storage/engine/job-<id>/` and reused on retry; delete a job's directory to
force a rescan. The adapter always turns off Gemini verification and engine clip cutting, whatever the YAML says.
The feature cache lives under `data/storage/engine/features/video-<id>/`; size the data volume for `max_gb`.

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

To check a GPU host end to end with the real model (API and worker running, several minutes per video; pass
`--token <bearer>` if you authenticate with a token rather than signing in):

```bash
python scripts/smoke_videojev.py --base-url http://127.0.0.1:8000 --action "person opens a door" a.mp4 b.mp4
```

The verified 40 s real-GPU smoke and matched-clip KPI artifacts are in `docs/evidence/smoke-videojev-real-20261218.log`
and `eval_results/`; they are **not** rerun by the automated suite.

### 5.3 Email delivery (invitations and password resets)

VLM Annotate does not include a mail server. It connects to the one your organisation already uses
(Microsoft 365, Google Workspace, Amazon SES, SendGrid, Postfix...) over **SMTP**. Until you configure it,
everything works as before: invitation and reset links are shown once in the UI and shared by hand.

With email configured:

- **Invitations** are queued for delivery. The invite dialog confirms queuing and still shows the link once, as
  a fallback.
- **Forgot password?** on the sign-in page becomes a form: a person enters their address and receives a
  single-use link that expires 30 minutes after creation. The email shows the UTC expiry time, even if the
  relay was slow. The answer is the same whether or not the account exists, and is sent before
  the account is looked up, so its timing reveals nothing either. Administrators can still generate links
  from **Users → Reset password**.
- Enter one email address per recipient, for example `alex+team@example.org`. Delivery rejects address
  lists, display names and comments. An older account whose identifier cannot receive email can still
  sign in or use a reset link generated by an Administrator.
- Requests never wait for the mail server. The API queues each email in the database (`email_outbox`), in the
  same transaction as the invitation or token, and **the worker sends it**: keep the worker running.
  A failed attempt is retried with backoff (30 s, 1 min, 2 min... up to 1 h, 6 attempts). An email whose link
  expired, whose recipient the server refused for good, or that ran out of attempts is given up: its row stays
  for the operator, without the body and its link. Using or revoking a link cancels queued deliveries.
  Once the relay accepts the message, a failed SMTP `QUIT` only produces a warning. The worker does
  not resend the message because of that warning. If a worker stops after it has started to send, the
  relay may already have the message: the email is given up as "delivery outcome unknown" instead of
  being sent twice. Create a new invitation or reset link if it did not arrive. A connection lost while the
  relay is answering is retried, so it can still cause a duplicate.
- When upgrading from `c6e2a8f4b1d3`, `d81f4b52a7ce` or `e92bc34a1f08`, stop the API and workers and run `alembic upgrade head` in
  `backend/` before restarting them. Migration `d81f4b52a7ce` preserves identifiable links. Check
  `email-status` for custom messages whose original link could not be identified and issue fresh links.
  Migration `e92bc34a1f08` permanently replaces previous provider errors in the database with a generic
  diagnostic because they may contain credentials or links. Existing logs and backups are unchanged.
  Migration `f3b86d0c7e15` records when a send starts. It marks existing `sending` rows as failed and
  removes their links because the relay may already have accepted them. Check for missing messages
  before issuing fresh links. If a migration is interrupted, run `alembic upgrade head` again.
- To generate SQL for the email migrations and the later ones from the preceding release, run
  `alembic upgrade b7f3e1a9c5d2:head --sql`. If your database is already at `c6e2a8f4b1d3`, first run
  `alembic upgrade d81f4b52a7ce` against the database so Alembic can read and identify existing links.
  You can then generate the remaining SQL with `alembic upgrade d81f4b52a7ce:head --sql`.

**1. Set the variables** in `.env` (or the file given to `--env-file`). The API and the worker must read the
same values: the API writes the emails, the worker sends them.

| Variable | Default | Purpose |
|---|---|---|
| `VLM_EMAIL_BACKEND` | `disabled` | `smtp` to send through your server; `console` to write each email to the worker log (development); `package.module:ClassName` for a custom sender (see below) |
| `VLM_PUBLIC_URL` | *(empty)* | **Required.** The address people open in their browser, e.g. `https://annotate.example.com`, `https://[2001:db8::1]:8443` or `https://tools.example.com/vlm` behind a path prefix. Links in emails start with it. It is never taken from the request, which a client controls. An invalid host (including a malformed `xn--` name), port (1–65535) or path, credentials, a `?query` or a `#fragment` stop startup |
| `VLM_MAIL_FROM` | *(empty)* | **Required** for `smtp`. Sender, e.g. `VLM Annotate <noreply@example.com>`. Use an address your server may send from (SPF/DKIM) |
| `VLM_SMTP_HOST` | *(empty)* | **Required** for `smtp`. Use a hostname or IP address only (e.g. `smtp.example.com` or `::1`). The worker logs this value and the Email page displays it. Set the port and credentials separately. |
| `VLM_SMTP_SECURITY` | `starttls` | `starttls` (port 587), `ssl` (implicit TLS, port 465) or `none` (only for a relay on a trusted network, port 25). Certificates are verified |
| `VLM_SMTP_PORT` | by security | Override the port (1–65535) |
| `VLM_SMTP_USERNAME` / `VLM_SMTP_PASSWORD` | *(empty)* | Set both for an authenticated relay or leave both empty for a relay without login. The password is used exactly as provided. Keep credentials in `.env`, never in git. |
| `VLM_SMTP_TIMEOUT_SECONDS` | `15` | Positive, finite connection and command timeout in seconds |
| `VLM_EMAIL_TEMPLATE_DIR` | *(empty)* | Folder of templates that replace the built-in ones (see below) |
| `VLM_EMAIL_MAX_ATTEMPTS` | `6` | Attempts before an email is given up (1–24). An attempt interrupted by a worker crash counts, even if sending had not started. Lowering the value also gives up waiting emails that already used the new limit |

**Reverse proxies and path prefixes.** `VLM_PUBLIC_URL` controls links in outgoing messages. With
`https://tools.example.com/vlm`, the browser opens `/vlm/#/invite/…` or `/vlm/#/reset-password/…`.
The proxy receives `/vlm/` because the fragment stays in the browser. Serve the app's index there
or strip `/vlm` when forwarding that request to the app. At the root of the same origin, route
`/assets/*` to the built frontend assets and forward `/api/v1/*` to the backend without changing
the path.

Routing only `/vlm/*` will leave the page unable to load its scripts or call the API. If another
application owns these root paths, use a dedicated hostname for VLM Annotate. Verify that an
invitation opens the form and that the browser can load `/api/v1/health` on that hostname.

Typical values (check your provider's documentation; most require an app password or dedicated SMTP
credentials rather than a personal password):

| Provider | `VLM_SMTP_HOST` | `VLM_SMTP_SECURITY` |
|---|---|---|
| Microsoft 365 (SMTP AUTH enabled for the mailbox) | `smtp.office365.com` | `starttls` |
| Google Workspace / Gmail (app password) | `smtp.gmail.com` | `starttls` |
| Amazon SES (SMTP credentials) | `email-smtp.<region>.amazonaws.com` | `starttls` |
| SendGrid (user `apikey`, password = API key) | `smtp.sendgrid.net` | `starttls` |
| Internal relay (Postfix, Exchange connector) without login | your relay | `none` or `starttls` |

```dotenv
VLM_EMAIL_BACKEND=smtp
VLM_PUBLIC_URL=https://annotate.example.com
VLM_MAIL_FROM=VLM Annotate <noreply@example.com>
VLM_SMTP_HOST=smtp.example.com
VLM_SMTP_USERNAME=noreply@example.com
VLM_SMTP_PASSWORD=change-me
```

A missing or inconsistent value stops the API and the worker at startup with a message naming it, instead of
failing at the first invitation.

**2. Restart** the API and the worker (`scripts/vlm.sh stop` then `start`). `GET /api/v1/health` then reports
`"email_delivery": true`.

**3. Send a test email** from `backend/`:

```bash
../.venv/bin/python -m app.cli send-test-email --to you@example.com      # Windows: ..\.venv\Scripts\python.exe
```

The test runs immediately, bypassing the queue. A successful test checks the sender in the process
that ran it. To verify the worker too, send an invitation to a test account and check its arrival.
Failures report a predefined diagnostic and an SMTP
error code when available. With the development `console` backend, the CLI prints the test locally, the
web test writes to the API log, and queued messages go to the worker log. No email leaves the application.

Run `python -m app.cli email-status` to see queue counts and recent failures. Administrators can also open
**Email** (`#/email`) to view read-only settings, inspect the queue and send a test. Check the worker if a
message is overdue by at least five minutes or has been marked as sending for more than ten minutes.
Just before sending, the worker checks again that it still holds the email and that the link still works, and
records that sending has started. From then on, no other worker sends that email. If the worker stops before
this point, another one takes the email over after ten minutes. If it stops later, the email is given up with an
unknown outcome. A send still running after an hour is given up in the same way, and the worker moves on to
the next email. When you stop the worker, it finishes the email it is sending and leaves the others queued
for the next start. Only the worker recovers abandoned deliveries. Confirming **Clear all** permanently deletes all given-up
messages and their diagnostics, including those outside the latest 20 issues. To retry a given-up email,
create a new invitation or reset link. Change settings in the environment and restart the API and worker.

**Templates.** Each email has three files in `backend/app/mail_templates/`: `<kind>.subject.txt`, `<kind>.txt`
(plain text) and `<kind>.html`, for the kinds `invitation`, `password_reset` and `test`. To change the wording,
the language or the branding, copy the files you want to change into a folder, edit them, and point
`VLM_EMAIL_TEMPLATE_DIR` at it; files you do not copy keep the built-in version. Placeholders use `$name`:
`$app_name`, `$public_url` and `$recipient` are available everywhere. Both `invitation` and `password_reset`
provide `$link` and the absolute UTC expiry `$expires`. Invitations also provide `$role` and `$inviter`.
Existing password-reset templates can still use `$lifetime` for the total validity period from creation.
Use `$expires` to show when a delayed link will expire.

**Before upgrading custom templates**, include `$link` in **both** the plain text and HTML bodies of
each invitation and password reset. The API checks both versions at startup and rejects a missing link,
a link in a subject or an unknown placeholder. Test emails need no link. HTML values are escaped.

**Custom sender.** If your organisation sends mail through an HTTP API instead of SMTP, set
`VLM_EMAIL_BACKEND=your_package.module:YourSender`. The class is built with the app settings. Implement
**synchronous** `def send(self, message)` accepting a standard `email.message.EmailMessage`. Wait for
the provider to accept the message before returning and raise an exception on failure. The API and
worker reject `async def send` and a `send` that uses `yield` at startup. If a wrapper returns a coroutine or
a generator at runtime, the test reports a failure and queued deliveries follow the normal retry policy.
The worker checks the result inside each completed `Future` (`concurrent.futures` or `asyncio`) before it
counts the email as delivered.

The worker gives up an email with an unknown outcome, without a retry, when it may already have been sent:
`send` returns an unfinished `Future` or `Task`, is cancelled (`CancelledError`) or tries to exit the
process. The worker then continues with the next email. Create a new invitation or reset link if the
message did not arrive.

Set a timeout on every network call. The worker stops waiting for `send` after an hour but cannot stop it:
its thread stays in memory until the worker restarts. Each time, the worker log reports
`email transport still running` with the number of threads left behind. If that number grows, fix the
timeout and restart the worker.

## 6. Verify the installation

```powershell
# Windows: automated checks (from repository root; backend config lives in backend/)
cd backend
..\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider          # expect 0 failed
..\.venv\Scripts\python.exe -m ruff check app tests
..\.venv\Scripts\python.exe -m alembic heads; ..\.venv\Scripts\python.exe -m alembic current; ..\.venv\Scripts\python.exe -m alembic check
cd ..
.\.venv\Scripts\python.exe scripts\smoke_e2e.py                     # expect 26/26 checks (isolated open profile)
cd frontend; npm test; npm run build                                  # expect all tests to pass + build
```

```bash
# macOS / Linux
cd backend
../.venv/bin/python -m pytest -q -p no:cacheprovider
../.venv/bin/python -m ruff check app tests
../.venv/bin/python -m alembic heads && ../.venv/bin/python -m alembic current && ../.venv/bin/python -m alembic check
cd ..
.venv/bin/python scripts/smoke_e2e.py
cd frontend && npm test && npm run build
```

Live Gemini tests require a key and `VLM_RUN_LIVE_GEMINI=1`. Pytest skips the Bash launcher tests on Windows, the
PowerShell launcher tests on macOS and Linux, and the IPv6 check on hosts without IPv6 loopback. Symlink tests may
also be skipped on Windows.

WSL2 GPU engine checks are in §5.1. The media diagnostics endpoint requires sign-in in the fail-closed profile:

```powershell
# after signing in (or from the browser/API client with Authorization: Bearer <session token>)
Invoke-RestMethod http://127.0.0.1:8000/api/v1/system/media -Headers @{ Authorization = "Bearer <session>" }
# -> available/version/capabilities only; no local executable path is returned
```

Then, in the browser: sign in, open a dataset, upload a short mp4, start a search, wait for candidates, review one,
export and download the ZIP. For a synthetic workflow without real AI, select/enable the clearly labelled mock
adapter; verify the banner before recording or demonstrating.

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
| `start` says the port is already in use | Another program, or another VLM Annotate, uses it | Stop it, or use `--port 8001` (`-Port 8001` on Windows). For `npm run dev`, also update the proxy in `frontend/vite.config.ts` |
| Clips missing, candidates present | ffmpeg failure on that file | Check job `error_code=CLIP_EXTRACTION_PARTIAL`; source video still reviewable |
| `ModuleNotFoundError: app` | Wrong working directory | Run commands from `backend/` |
| API or worker stops at startup with `VLM_EMAIL_BACKEND=... also needs: ...` | Incomplete email settings | Set the variables the message names (§5.3) |
| The invitation is queued but nothing arrives | Worker not running, or the mail server refuses the emails | Start the worker; run `python -m app.cli email-status` for the error, then `send-test-email` to check the settings |
| `send-test-email` fails with `SMTPAuthenticationError` | Wrong credentials, or the account may not use SMTP AUTH | Use the provider's app password or SMTP credentials |
| `send-test-email` fails with a certificate or `SSL` error | Wrong security for the port | `starttls` on 587, `ssl` on 465 |
| `table projects already exists` during migration | API started before migrations | Stop API/worker, delete `<data dir>/vlm_annotate.db` (dev), rerun `alembic upgrade head` |
| `npm ci` or Vite fails with an engine/version error | Incompatible Node version | Install Node 24 LTS and rerun `npm ci` in `frontend/` |
| Engine install fails on Windows | GPU engine is Linux/WSL2 only | Use WSL2; the app works without the engine |
| `python` not found (macOS/Linux) | Only `python3` is installed | Use `python3` or set `PYTHON=python3` for the setup script |
| `vlm.ps1` or `npm.ps1` cannot be loaded, running scripts is disabled (Windows) | Default execution policy | `Set-ExecutionPolicy -Scope Process Bypass -Force`, in each new PowerShell window |
| `setup.ps1` says `'python' does not run Python` (Windows) | Python is missing; `python` is a shortcut to the Microsoft Store | Install Python 3.14 (§1) and open a new PowerShell window |
| `setup.ps1` finds the wrong Python version (Windows) | Another Python comes first on PATH | `$env:PYTHON = "<path to python.exe>"` and rerun. `py -0p` lists the installed versions |
| `start` says `cannot listen on ...` with `WinError 10013` (Windows) | Windows reserved that port, often for Docker or Hyper-V | Use another port. `netsh interface ipv4 show excludedportrange protocol=tcp` lists the reserved ones |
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
