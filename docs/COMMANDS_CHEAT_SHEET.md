# VLM Annotate — Verified Command Cheat Sheet

**Status:** verified reference for the final DSD presentation and handover · **Written:** 2026-12-21
**Inspected against:** `main` verified code tree **`1bdb47d6bf975665ddfb8c0f6d7269207ed24f1e`** (release merge; docs HEAD at inspection `a978323`) and the working tree: launchers, CLIs, tests, QA scripts and GitHub workflows.
**Scope rule:** only commands and flags that exist in the files named below are listed. Unsupported or absent commands are called out explicitly rather than invented.

## 0. Read this first — conventions & truth notes

- Commands start from **`<repo-root>`** (the clone directory) unless the block says `cd backend` or `cd frontend`. WSL2 commands start from the **same repo root inside WSL** (typically under `/mnt/<drive>/...`; quote paths containing spaces).
- Replace `<...>` placeholders with your own values. **Never commit** `.env`, API keys, passwords, model weights, datasets, videos or databases. Do not paste real credentials into shell history or chat.
- **Fail-closed baseline:** `VLM_AUTH_REQUIRED=true`, `VLM_AUTO_CREATE_SCHEMA=false`, `VLM_EXPOSE_API_DOCS=false`, `VLM_RATE_LIMIT_ENABLED=true`, `VLM_API_TOKEN` empty, adapter `mock`. The launchers apply these unless the selected env file or process environment says otherwise; `-OpenLocal` / `--open-local` is the explicit development-only opt-out.
- **Launchers implement only `start`, `stop` and `admin`.** There is **no** `status`, `logs`, `restart`, `health`, `--foreground` or adapter-switch subcommand/flag. Use the PID/log/health recipes in §3, and set adapter variables before starting.
- **No `scripts/smoke_e2e.py` CLI flags exist.** Extra arguments (including `--help`) are silently ignored and the full smoke still runs.
- **`integration.cjs` has no `--help` handler.** Unknown arguments are ignored; some modes require another flag (`--scale` needs `--beta`; `--regressions` needs `--webdriver --management`). See §5.
- **API docs are hidden by default.** `/api/docs`, `/api/redoc`, `/api/openapi.json` return 404 under auth-required unless `VLM_EXPOSE_API_DOCS=true` (open-local mode shows them). Setup scripts still print an `/api/docs` hint; treat it as valid only with docs explicitly enabled.
- **No `scripts/audit_gemini_models.py` exists** at this commit (docs mention it). The 34-model Gemini audit is stored evidence (`eval_results/gemini_model_audit.json`); do not claim a repository command that is absent.
- **Platforms:** Windows PowerShell 5.1+ and bash on macOS/Linux are first-class. Python root `.venv` is Python 3.12–3.14 and contains **no torch**. The GPU engine uses a separate Linux/WSL2 venv `video_grounding/.venv` (Python 3.12.3 + torch 2.8.0+cu128 verified). Node requirement for Vite 7.3.8: `^20.19.0 || >=22.12.0` (22 LTS recommended).

### Verified baseline numbers (2026-12-19 final tree; do not confuse with older logs)

| Gate | Fresh result |
|---|---|
| Backend `pytest` (root `.venv`, offline profile) | **511 passed, 9 skipped** in 190.71 s; 4 live-Gemini + 5 Windows symlink skips; ruff clean; Alembic `a3d5c7e9b1f2` clean |
| Live Gemini opt-in (separate run) | **15 passed in 6.76 s** with `VLM_RUN_LIVE_GEMINI=1` (includes the 4 opt-in live tests) |
| Frontend | **27 files / 323 tests**; `tsc --noEmit` + **Vite 7.3.8** build |
| WSL2 engine | **97 passed in 46.10 s** (Python 3.12.3, torch 2.8.0+cu128, CUDA available, RTX 4060 Laptop 8 GB) |
| End-to-end smoke | **26/26** |
| Browser QA | `--beta`, `--review-integrity`, `--review-ux`, `session2-audit` all RC 0; preflight **14/14 checks, 25 screenshots** |
| CI / Dependabot | Verified main `1bdb47d` CI all success; Dependabot #36 (Vite) **fixed**; Vite **7.3.8** |

Evidence: [`ACCEPTANCE_TEST_REPORT_2026-12.md`](ACCEPTANCE_TEST_REPORT_2026-12.md) §7/§10.4 and `docs/evidence/audit-remediation-*`.

---

## 1. Repository & environment setup

### 1.1 Sync and inspect

```bash
git clone https://github.com/aslsumen/DSD---VLM-Annotate.git
cd DSD---VLM-Annotate
git switch main
git pull --ff-only origin main
git status
git log --oneline -5
```

### 1.2 Fast setup (installs deps, migrates DB, builds UI)

**Windows PowerShell** (from `<repo-root>`):
```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
# dependencies already installed:
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -SkipInstall
# backend only (skip npm ci/build):
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -SkipFrontend
```

**macOS / Linux** (from `<repo-root>`):
```bash
bash scripts/setup.sh
SKIP_INSTALL=1 bash scripts/setup.sh
SKIP_FRONTEND=1 bash scripts/setup.sh
```

What `setup.ps1` / `setup.sh` do: create root `.venv` if missing → install pinned `backend/requirements.lock.txt` with bounded pip flags (skippable) → run `alembic upgrade head` from `backend/` → run `npm ci` and `npm run build` in `frontend/` unless skipped. They never delete data and never touch `.env`. They do **not** install the GPU engine and do **not** copy `.env.example` to `.env`.

### 1.3 Manual root-venv setup (no torch)

**Windows:**
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.lock.txt
Copy-Item .env.example .env       # optional; edit locally, never commit
```

**macOS / Linux:**
```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.lock.txt
cp .env.example .env              # optional; edit locally, never commit
```

Root `.venv` runs the API, worker, Gemini calls, tests, KPI scoring and test tooling. **Never install torch or the `videojev` extra into it.**

### 1.4 Frontend install, dev, build and preview

```bash
cd frontend
npm ci
npm test                  # vitest run
npx tsc --noEmit          # same type-check that `npm run build` runs first
npm run build             # tsc --noEmit && vite build -> frontend/dist
npm run dev               # Vite dev server on http://127.0.0.1:5173, proxies /api -> 127.0.0.1:8000
npm run preview           # built UI preview on http://127.0.0.1:4173, proxies /api -> 127.0.0.1:8000
```

- The dev/preview servers default to localhost (no `--host` configured) and proxy `/api` to `127.0.0.1:8000`. **Do not expose the Vite dev server** (`--host`) or the app's `-OpenLocal` profile to a network. For demos, `npm run build` and let FastAPI serve `frontend/dist` on port 8000; restart the API after rebuilding because it mounts `dist/` at startup.
- Vite is pinned by the lockfile at **7.3.8** (`^7.3.8` in `package.json`); `npm audit` at upgrade reported 0 vulnerabilities.
- `npm run dev` does not need a rebuild for UI edits; production always needs `npm run build`.

### 1.5 WSL2 GPU engine setup — pinned recipe & warning

**Warning:** never run unconstrained `uv sync --extra videojev` (or a bare `uv sync`) in `video_grounding/`: it can re-resolve/replace the coupled CUDA torch/transformers/FlashAttention stack, trigger long downloads/builds, or break the verified 8 GB setup. Never install this stack into the Windows root `.venv`.

Use the pinned installation from [`video_grounding/docs/COMPATIBILITY.md`](../video_grounding/docs/COMPATIBILITY.md) inside WSL2 (verified family: Python 3.12 + torch 2.8.0 + torchvision 0.23.0 cu128 + transformers 5.14.1; current verification host: Python 3.12.3, torch 2.8.0+cu128, RTX 4060 Laptop 8 GB):

```bash
cd <repo-root>/video_grounding
uv venv -p 3.12 .venv
uv pip install -p .venv/bin/python torch==2.8.0 torchvision==0.23.0 --index-url https://download.pytorch.org/whl/cu128
uv pip install -p .venv/bin/python -e '.[videojev,gemini]'
# FlashAttention / causal-conv1d: install matching prebuilt wheels with --no-deps (see COMPATIBILITY.md)
```

- Model weights are **not downloaded automatically** and are gitignored: place VideoJev-4B at **`$HOME/models/VideoJev-4B`** (about 8.4 GB; revision `b614f1a6248ba1f169cd3bec9e4392758b566e5d`). Check disk space before copying.
- `models/videojev-8gb.yaml` is the local 8 GB engine config used by the product recipe. It points `model.local_path` at a developer-specific absolute path; set that field to **your own** `$HOME/models/VideoJev-4B` (or copy the config and edit it) before running. Never commit weights or personal paths.
- The Windows root `.venv` correctly reports `videojev` unavailable (`videojev-4b-unavailable`): `VideoJevAdapter.is_available()` needs `video_grounding` + `torch` importable **and** an existing config. The WSL engine venv on the verification host reported `available=True`, version `videojev-4b-0.1.0`.
- Engine tests use the existing `video_grounding/.venv`; no GPU download is performed by pytest.

---

## 2. Database backup, migrations & administrator bootstrap

### 2.1 Back up before migrating

Stop the API and worker first (§3), then copy. A database without `data/storage/` has no videos/clips, so prefer backing up the whole `data/` directory for a full restore.

**Windows PowerShell:**
```powershell
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
New-Item -ItemType Directory -Force data\backups | Out-Null
Copy-Item data\vlm_annotate.db "data\backups\vlm_annotate-$stamp.db"
Copy-Item data\storage "data\backups\storage-$stamp" -Recurse   # optional full-media backup
# or, with services stopped, copy the entire data directory to a sibling backup folder
```

**macOS / Linux / WSL:**
```bash
stamp=$(date +%Y%m%d-%H%M%S)
mkdir -p data/backups
cp -a data/vlm_annotate.db "data/backups/vlm_annotate-$stamp.db"
cp -a data/storage "data/backups/storage-$stamp"   # optional full-media backup
# or, with services stopped: cp -a data "../data-backup-$stamp"
```

Backups contain personal data/credentials; keep them local and gitignored (never commit `data/` or `data/backups/`).

### 2.2 Alembic migrations

Run from **`backend/`** (where `alembic.ini` lives). Alembic reads the active database URL from application settings (`VLM_DATA_DIR`, `VLM_DATABASE_URL` or `VLM_ENV_FILE`), not from the placeholder in `alembic.ini`. Default DB: `data/vlm_annotate.db`; single current head: **`f4c7a2e9d1b6`** (export `include_rejected`, after `a6d9c3e71b42`).

Before upgrading an existing SQLite database to `b7f3e1a9c5d2`, stop the API and workers, back up the
database and storage, and check free space for table copies and the transaction journal. The migration
reserves live IDs and IDs identifiable from pending cleanup keys. It cannot infer every ID deleted before
the upgrade. Close old browser tabs and reload the workspace after restarting the services.

**Windows:**
```powershell
cd backend
..\.venv\Scripts\python.exe -m alembic heads
..\.venv\Scripts\python.exe -m alembic current
..\.venv\Scripts\python.exe -m alembic check
..\.venv\Scripts\python.exe -m alembic upgrade head
# dev-only rollback (back up first; not for production data):
..\.venv\Scripts\python.exe -m alembic downgrade -1
cd ..
```

**macOS / Linux:**
```bash
cd backend
../.venv/bin/python -m alembic heads
../.venv/bin/python -m alembic current
../.venv/bin/python -m alembic check
../.venv/bin/python -m alembic upgrade head
../.venv/bin/python -m alembic downgrade -1   # dev-only rollback; back up first
cd ..
```

**WSL2 (engine venv, same DB):**
```bash
cd <repo-root>/backend
../video_grounding/.venv/bin/python -m alembic upgrade head
../video_grounding/.venv/bin/python -m alembic current
cd ..
```

- `alembic heads` should show one head (`f4c7a2e9d1b6`). `alembic check` should report no new upgrade operations. CI additionally runs `alembic upgrade head`, `alembic current --check-heads` and `alembic check` on a clean DB.
- `VLM_AUTO_CREATE_SCHEMA=false` is the default, `.env.example` baseline and launcher default; do not run the API before `upgrade head` on a real data dir. Never delete a real DB to recover from a migration-order mistake; stop services, restore the backup, fix, migrate.
- `VLM_DATABASE_URL` example: `sqlite:///C:/path/to/vlm_annotate.db` (Windows, forward slashes) or `sqlite:////abs/path/vlm_annotate.db` (Linux). Prefer changing `VLM_DATA_DIR` for routine separate test data. PostgreSQL is not verified and its driver is not pinned.

### 2.3 Create / bootstrap an Administrator

**Recommended, via the launchers (they migrate first):**

```powershell
# Windows: interactive prompts for email, full name, password twice
powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 admin
# optional non-interactive fields (only -PasswordStdin reads a password from pipeline input):
powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 admin -Email "admin@example.test" -Name "Ada Admin"
```

```bash
# macOS / Linux
scripts/vlm.sh admin
scripts/vlm.sh admin --email "admin@example.test" --name "Ada Admin" --password-stdin < <password-file>
```

**Direct backend CLI** (run from `backend/`; it does **not** apply migrations, so run §2.2 first):
```powershell
cd backend
..\.venv\Scripts\python.exe -m app.cli create-admin
..\.venv\Scripts\python.exe -m app.cli create-admin --email "admin@example.test" --name "Ada Admin"
# automation only: first stdin line is the password
..\.venv\Scripts\python.exe -m app.cli create-admin --email "admin@example.test" --name "Ada Admin" --password-stdin
cd ..
```
```bash
cd backend
../.venv/bin/python -m app.cli create-admin
../.venv/bin/python -m app.cli create-admin --email "admin@example.test" --name "Ada Admin"
../.venv/bin/python -m app.cli create-admin --email "admin@example.test" --name "Ada Admin" --password-stdin < <password-file>
cd ..
```

- Only options: `--email`, `--name`, `--password-stdin`. There is no inline `--password` or role option; the CLI always creates a global **Administrator**. Run it per data source (use `-EnvFile`/`--env-file` or `VLM_DATA_DIR`). It writes directly to the configured DB and does not need a bootstrap token. Duplicate email returns `EMAIL_ALREADY_EXISTS`. Use a password that meets the shared policy (minimum 8 characters by default); prompts are the safest form. On Windows PowerShell pipeline input is `... | .\scripts\vlm.ps1 admin ... -PasswordStdin`; bash uses `< <password-file>`.
- **HTTP bootstrap alternative:** set `VLM_BOOTSTRAP_TOKEN` in the server environment/env file, then `POST /api/v1/auth/bootstrap` with header `X-Bootstrap-Token: <token>` and JSON `{ "email": "...", "full_name": "...", "password": "..." }`. It works only while **no user exists**; with the token unset it returns 403 `BOOTSTRAP_DISABLED`. Not needed for launcher/CLI setup.
- WSL2 fresh data dir: run the direct CLI from `backend/` with the §3.5 exports and the engine venv, e.g. `../video_grounding/.venv/bin/python -m app.cli create-admin`. Otherwise sign-in against an account-less DB is impossible.

### 2.4 Email delivery checks

With `VLM_EMAIL_BACKEND` configured (INSTALLATION_MANUAL §5.3), from `backend/`:

```bash
../.venv/bin/python -m app.cli send-test-email --to you@example.com   # tests the sender and reports a safe diagnostic
../.venv/bin/python -m app.cli email-status                           # queued / sending / failed counts and latest errors
```

Windows: `..\.venv\Scripts\python.exe -m app.cli ...`. The worker sends queued emails; `email-status` never prints a body or a link. In the web app, Administrators see the same checks on the **Email** page (`#/email`).

---

## 3. Starting, checking & stopping the application

### 3.1 Launcher commands and options (exact)

| Subcommand | Windows `scripts\vlm.ps1` | macOS/Linux `scripts/vlm.sh` | Notes |
|---|---|---|---|
| start | `start [-EnvFile F] [-BindHost H] [-Port P] [-Detach] [-OpenLocal]` | `start [--env-file F] [--host H] [--port P] [--detach] [--open-local]` | Runs `alembic upgrade head`, then API + worker. Foreground default; Ctrl+C stops both. |
| stop | `stop [-EnvFile F]` | `stop [--env-file F]` | Uses PID files from the same data dir. Works whether foreground or detached. |
| admin | `admin [-EnvFile F] [-Email E] [-Name N] [-PasswordStdin]` | `admin [--env-file F] [--email E] [--name N] [--password-stdin]` | Migrates first, then `python -m app.cli create-admin`. |

- PowerShell switches take **no value**: `-Detach`, `-OpenLocal`, `-PasswordStdin`. Do not write `--detach` or `--open-local` in PowerShell. Bash options require the space form (`--env-file F`, not `--env-file=F`); use `bash scripts/vlm.sh`, not `sh`.
- Defaults: host `127.0.0.1`, port `8000`. `-BindHost` is the PowerShell name for `--host`. Only one worker may run per GPU machine (see caveat below). Logs: `<data dir>/logs/api.log`, `worker.log`; PIDs: `<data dir>/run/api.pid`, `worker.pid`; data dir defaults to repo `data/`.
- `-EnvFile` / `--env-file` selects a file **instead of** root `.env` (sets `VLM_ENV_FILE`; paths may be absolute). Put `VLM_DATA_DIR` in it to switch the whole data source (DB, uploads, clips, logs, PID files); pass the same env file to `stop`/`admin`. Process environment variables outrank the file.
- **No `status`/`logs`/`restart` subcommand exists**; use §3.3. `-OpenLocal` on `admin` only affects that invocation’s display/settings, not a running server.
- PowerShell accepts extraneous parameters silently (no parameter sets); e.g. it will not reject `stop -Port 9999` but the port is unused. Bash rejects `--host/--port/--detach/--open-local` outside `start`.

### 3.2 Start / stop examples

**Windows PowerShell (fail-closed baseline):**
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass   # this shell only
# From repo root:
powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 start                 # foreground; Ctrl+C stops both
powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 start -Detach         # background; prints URL/logs/stop command
powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 start -Port 8001      # custom port (update Vite proxy for dev UI)
powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 start -EnvFile ".\other.env" -Detach
powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 stop
powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 stop -EnvFile ".\other.env"
```

**macOS / Linux:**
```bash
scripts/vlm.sh start                 # foreground; Ctrl+C stops both
scripts/vlm.sh start --detach        # background
scripts/vlm.sh start --host 127.0.0.1 --port 8000
scripts/vlm.sh start --env-file ./other.env --detach
scripts/vlm.sh stop
scripts/vlm.sh stop --env-file ./other.env
```

- Foreground streams logs and exits non-zero if either process dies (the other is stopped). `-Detach`/`--detach` waits up to ~30 s for `/api/v1/health`, prints `Running: ...`, log paths and the exact stop command, then returns. **`stop` is forced** on Windows (`taskkill /T /F`); bash sends TERM then KILL after 10 s, so a long GPU job may be cut at 10 s — prefer stopping when no job is running.
- Bind to `0.0.0.0` only on a trusted network and never with open mode. Never expose `-OpenLocal` / `--open-local` to a network: it removes sign-in (synthetic administrator), along with the API docs policy. Stop afterwards and restart without it for any demo with an audience.

**Explicit local open-dev opt-out:**
```powershell
powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 start -OpenLocal
```
```bash
scripts/vlm.sh start --open-local
```
Equivalent env-file/process setting: `VLM_AUTH_REQUIRED=false` (process env overrides file). In open mode API docs stay available and no sign-in is required. Never use for external demos or shared networks.

**Expose API docs while keeping auth on (local only):**
```powershell
$env:VLM_EXPOSE_API_DOCS = "true"
powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 start -Detach
Remove-Item Env:VLM_EXPOSE_API_DOCS   # in this shell after start; the running process keeps its env
```
```bash
VLM_EXPOSE_API_DOCS=true scripts/vlm.sh start --detach
```
Docs URLs: `http://127.0.0.1:8000/api/docs`, `/api/redoc`, `/api/openapi.json`. Without this variable (auth required) they are 404. Restart the API after changing env/config.

### 3.3 Check health, logs and process status (no `status` subcommand)

**Healthcheck — public, no auth:**
```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
```
```bash
curl -fsS http://127.0.0.1:8000/api/v1/health
```
Expected shape (values depend on profile): `{"status":"ok","app":"VLM Annotate","version":"0.1.0","environment":"development","database":"sqlite","adapter":"mock"}`. It exposes only DB dialect and adapter name — no filesystem path or credentials. `/api/v1/adapters` and `/api/v1/system/media` need an authenticated session under the default profile; `/api/v1/system/media` returns 401 without a session.

**Logs / PID status — Windows:**
```powershell
Get-Content data\run\api.pid, data\run\worker.pid -ErrorAction SilentlyContinue
Get-Process -Id (Get-Content data\run\api.pid) -ErrorAction SilentlyContinue | Select-Object Id,ProcessName
Get-Content data\logs\api.log -Tail 40 -Wait       # Ctrl+C to stop following
# second terminal:
Get-Content data\logs\worker.log -Tail 40 -Wait
```
**Logs / PID status — macOS/Linux / WSL launcher:**
```bash
cat data/run/api.pid data/run/worker.pid 2>/dev/null
ps -p "$(cat data/run/api.pid)" -o pid,command 2>/dev/null
tail -f data/logs/api.log data/logs/worker.log    # Ctrl+C to stop following
```
For another data source, read `<data dir>/logs/...` and `<data dir>/run/...` (or set the same `VLM_DATA_DIR`/env file). Foreground `start` already streams the logs; detached `start` prints their paths.

- Stop all launcher-managed processes with `scripts\vlm.ps1 stop` / `scripts/vlm.sh stop` (same env file for a non-default data dir). `stop` cannot see manually started processes or another data dir’s PIDs.
- **One GPU worker per machine:** launcher `start` refuses when PID files for the same data dir show a live API/worker, and prints only one worker may run per GPU machine. That is a per-data-dir PID check, **not** a machine-wide lock: never start a second WSL worker, manually or for another data dir, while a GPU worker is running. One worker process runs the GPU lane serially and gives dataset exports a separate CPU lane; do not double-run it.
- Windows `start` redirects `TEMP`/`TMP` to `<data dir>\tmp` and preflights it by writing 2 MB. Manual `uvicorn` or non-`start` paths do not get this protection: a missing/full/read-only `%TEMP%` can turn large uploads into HTTP 400. For manual Windows runs with uploads, create a writable temp dir and point `TEMP`/`TMP` at it.

**Troubleshooting quick checks:**
```powershell
Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
Get-Process python,node -ErrorAction SilentlyContinue | Select-Object Id,ProcessName
```
```bash
ss -ltnp 2>/dev/null | grep ':8000' || true       # if iproute2 is installed
```
- Job stuck `queued`: worker is not running → start it or check `worker.log`. `ModuleNotFoundError: No module named 'app'`: run backend commands from `backend/` with the right interpreter. `no such table`: migrate first. `database is locked`: stop duplicate API/worker processes. Port in use: choose `-Port`/`--port` **and** update Vite proxy for dev UI (production build uses same-origin `/api`). `401` on video: keep `VLM_API_TOKEN` empty for browser demos; use session sign-in (media cookie). Migration `table ... already exists`: stop services; restore/clean the disposable dev DB; run `alembic upgrade head`. Do not delete a real DB without a verified backup.

### 3.4 Switch adapters

There is **no** launcher adapter flag/subcommand; set environment variables (or env file) **before** starting, and restart both API and worker. API and worker must agree; native search creation resolves the adapter in the API process and rejects an unavailable one (`409 ADAPTER_UNAVAILABLE`). Recognised adapter names: `mock` (default, explicitly synthetic), `gemini`, `videojev`.

**Mock (default):**
```powershell
$env:VLM_VLM_ADAPTER = "mock"
powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 start -Detach
```
```bash
VLM_VLM_ADAPTER=mock scripts/vlm.sh start --detach
```
The UI labels mock proposals as explicit synthetic placeholders; never present them as model detection.

**Gemini (cloud; optional):**
- Put `GEMINI_API_KEY` (or `VLM_GEMINI_API_KEY`) in local `.env`/env file; never commit or echo it. `google-genai==3.7.0` is already pinned in `backend/requirements.lock.txt`. Default model `gemini-3.5-flash-lite`; audited fallback `gemini-3.1-flash-lite` via `VLM_GEMINI_FALLBACK_MODELS`. No local GPU or engine venv needed; API+worker run from the root `.venv`.
```powershell
$env:VLM_VLM_ADAPTER = "gemini"
powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 start -Detach
```
```bash
VLM_VLM_ADAPTER=gemini scripts/vlm.sh start --detach
```
Prompt refine also needs the key; without it `POST /api/v1/prompts/refine` returns `503 GEMINI_NOT_CONFIGURED`. Free-tier quotas apply. **Honest detail:** the fallback loop is implemented in prompt refinement; the Gemini **detection** adapter uses the configured primary model only (no automatic detection failover). Prompt refine is user-confirmed; detection and refinement are separate calls.

**Local VideoJev-4B (WSL2 GPU worker; both API and worker must be in the engine venv):** use §3.5. The Windows root `.venv` launchers cannot run it: they hardcode root `.venv` and do not have torch/video_grounding; the API would list `videojev` unavailable and reject that search. Set `VLM_VLM_ADAPTER=videojev` and absolute `VLM_VIDEOJEV_CONFIG` **inside WSL** before starting. Keep `VLM_API_TOKEN` empty for browser playback; signed-in sessions play media through the `vlm_media` cookie. If you set a nonempty static token, browser `<video>` requests fail (R-18) and `smoke_videojev.py`/API clients must send that same static token (session tokens are rejected by the static-token guard).

### 3.5 Manual API + worker launches

**A. Windows / macOS / Linux root `.venv` (mock or Gemini; no GPU):**
```powershell
cd backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000   # terminal 1
..\.venv\Scripts\python.exe -m app.worker --loop                                    # terminal 2
# optional one-shot modes:
..\.venv\Scripts\python.exe -m app.worker --once
..\.venv\Scripts\python.exe -m app.worker --drain
..\.venv\Scripts\python.exe -m app.worker --loop --log-level DEBUG
cd ..
```
Unix equivalents use `../.venv/bin/python`. Worker modes are mutually exclusive (`--loop | --once | --drain`); `--once` processes at most one job and exits; `--drain` processes queued jobs then exits; `--loop` runs the CPU export lane + serial GPU lane in one process. Clean stop: `Ctrl+C` in each terminal (`--loop` handles SIGINT/SIGTERM and lets the current job finish; API stops immediately). Manual processes have no PID files, so launcher `stop` cannot find them. Run backend commands from `backend/`.

**B. Verified WSL2 GPU recipe (API + worker, both with the engine venv):**
```bash
# Run from the repo root inside WSL2 Ubuntu (before `cd backend`), in EACH terminal:
cd <repo-root>
export PYTHONPATH="$PWD/backend"
export VLM_DATA_DIR="$PWD/data"
export VLM_AUTH_REQUIRED=true
export VLM_VLM_ADAPTER=videojev
export VLM_VIDEOJEV_CONFIG="$PWD/models/videojev-8gb.yaml"
# optionally: export GEMINI_API_KEY=...   # only if you want live prompt refine/API audit; do not echo
cd backend
../video_grounding/.venv/bin/python -m alembic upgrade head
# Terminal A — API:
../video_grounding/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# Terminal B — worker (the ONLY GPU worker):
../video_grounding/.venv/bin/python -m app.worker --loop
```
- `VLM_VIDEOJEV_CONFIG` must be **absolute** (expanded before `cd backend`); the 8 GB config used by the product recipe is `models/videojev-8gb.yaml` (set its `model.local_path` to your own `$HOME/models/VideoJev-4B`; see §1.5). The model revision and weights are local/gitignored.
- `PYTHONPATH="$PWD/backend"` is required so the engine venv can import `app.main`/`app.worker`; read-only preflight on 2026-12-21 confirmed those imports work there, `VideoJevAdapter` reports `available=True` (`videojev-4b-0.1.0`) with this config, and `uvicorn`/`fastapi`/`sqlalchemy` are present. A different engine venv may lack backend runtime packages: install the backend runtime deps into it (do **not** install torch into the Windows root venv) or use a venv that has both.
- Both API and worker must use the engine venv: the API checks adapter availability when creating a native search. The older “mock API stays on Windows” note does not work for starting a `videojev` search (the Windows API rejects it as unavailable). This is a stale-doc caveat; the recipe above is the verified path.
- **Clean stop:** `Ctrl+C` in Terminal B (waits for current job), then `Ctrl+C` in Terminal A. Confirm `curl -fsS http://127.0.0.1:8000/api/v1/health` fails and no worker remains (`ps ... | grep app.worker`); never run a second GPU worker or another launcher/worker against the same GPU while one is active. On a fresh WSL data dir, create an admin first (see §2.3) or reuse a data dir that already has accounts.
- Long jobs persist in SQLite; API and worker are separate OS processes. Steps/attempts are stored under `<data dir>/storage/engine/job-<id>/`; reusing part-finished job directories is `resume`, deleting one forces a rescan. Model feature cache lives under `<data dir>/storage/engine/features/video-<id>/`; size data volume for `feature_cache.max_gb`.
- The launchers (`-Detach`, PID files) do not manage this manual WSL recipe. Use the terminal Ctrl+C stop, or run the processes under your own process supervisor if needed.

---

## 4. Automated tests, linters & verification gates

| Gate | Windows (from repo root) | macOS / Linux |
|---|---|---|
| Backend lint | `cd backend; ..\.venv\Scripts\python.exe -m ruff check app tests` | `cd backend && ../.venv/bin/python -m ruff check app tests` |
| Backend full pytest | `cd backend; ..\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider` | `cd backend && ../.venv/bin/python -m pytest -q -p no:cacheprovider` |
| Security matrix only | `cd backend; ..\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests\test_security_matrix.py` | `cd backend && ../.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_security_matrix.py` |
| Rate limit only | `cd backend; ..\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests\test_rate_limit.py` | `cd backend && ../.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_rate_limit.py` |
| Alembic gate | `cd backend; ..\.venv\Scripts\python.exe -m alembic heads; ..\.venv\Scripts\python.exe -m alembic current; ..\.venv\Scripts\python.exe -m alembic check` | same with `../.venv/bin/python` |
| Frontend tests | `cd frontend; npm test` | same |
| TypeScript check | `cd frontend; npx tsc --noEmit` | same |
| Frontend production build | `cd frontend; npm run build` | same |
| WSL2 engine suite | (inside WSL) `video_grounding/.venv/bin/python -m pytest -q -p no:cacheprovider video_grounding/tests` | same (Linux/WSL2) |
| End-to-end smoke | `.\.venv\Scripts\python.exe scripts\smoke_e2e.py` | `.venv/bin/python scripts/smoke_e2e.py` |

- **Recorded baseline (2026-12-19):** backend **511 passed, 9 skipped in 190.71 s**; skips = 4 opt-in live-Gemini tests + 5 Windows symlink tests; ruff clean. Counts may match; always trust pytest’s summary line. Parametrised tests mean collected functions ≠ passed count.
- `-q -p no:cacheprovider` avoids `.pytest_cache`; tests still use temp dirs under `TEMP`/`TMP` and clean their own tree (`conftest.py` disposes the DB and removes `vlm-annotate-tests-*` at session finish/atexit). On a sandboxed Windows host point `TEMP`/`TMP`/`TMPDIR` to a writable workspace scratch directory and remove it afterwards.
- **Opt-in live Gemini tests (skipped by default; both env and key required):**
  ```powershell
  $env:VLM_RUN_LIVE_GEMINI = "1"   # process env only; setting it in .env does NOT enable live tests
  cd backend
  ..\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests\test_prompt_refinement.py
  ```
  ```bash
  VLM_RUN_LIVE_GEMINI=1 ../.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_prompt_refinement.py
  ```
  Requires a key visible as `GEMINI_API_KEY`/`VLM_GEMINI_API_KEY` (never echoed). Fresh 2026-12-19 run: **15 passed in 6.76 s** (includes the 4 opt-in live tests). Transient provider errors can skip or fail; report the actual result; live tests are not part of offline CI. Offline full suite remains deterministic.
- **Engine suite:** from repo root inside WSL2; recorded **97 passed in 46.10 s**. Never install torch into the root venv; never run `uv sync --extra videojev` unconstrained (§1.5).
- **Backend CI parity**: `.github/workflows/backend-ci.yml` runs on PRs and pushes to `main`/`ci/infrastructure` on Ubuntu: Python 3.12, `pip install -r requirements.lock.txt`, clean-DB `alembic upgrade head` + `alembic current --check-heads` + `alembic check`, `ruff check app tests`, `pytest -q` with temp env. CI does **not** run smoke, live Gemini, GPU engine or browser suites.
- **Frontend CI parity**: Node 22.x; `npm ci`, `npm test`, `npm run build`. Browser QA is local evidence, not CI. A separate GitHub-managed CodeQL / “Push on main” check runs on `main` (no CodeQL workflow file in `.github/workflows/`); it also passed on the verified tree.

### 4.1 End-to-end smoke — `scripts/smoke_e2e.py` (no flags)

```powershell
.\.venv\Scripts\python.exe scripts\smoke_e2e.py
```
```bash
.venv/bin/python scripts/smoke_e2e.py
```
- Synthesises a real 120 s H.264/AAC video, probes it with real ffmpeg, runs the in-process API + real worker + mock proposals, cuts clips, saves a review, builds an export ZIP and inspects it. **26/26 checks** on the final tree (~7 s). Exit 0 only if all pass.
- It hardcodes an **isolated open smoke profile** (`VLM_AUTH_REQUIRED=false`, `VLM_RATE_LIMIT_ENABLED=false`, `VLM_AUTO_CREATE_SCHEMA=true`, temp DB/data); it never touches `data/vlm_annotate.db`. It does **not** force `VLM_API_TOKEN` empty or `VLM_VLM_ADAPTER=mock`: run it with a clean environment (no static token / non-mock adapter) or its unauthenticated legacy calls/assumptions can fail. Do not put `VLM_VLM_ADAPTER=videojev` in `.env` for this test.
- It writes a tracked evidence JSON `docs/evidence/smoke-e2e-<YYYYmmdd-HHMMSS>.json` (including its workspace path) and does **not** delete its `vlm-annotate-smoke-*` temp workspace. Redirect `TEMP`/`TMP`/`TMPDIR` to a scratch folder, copy/rename evidence if desired, and remove scratch before committing. Do not commit new smoke evidence blindly.

### 4.2 Real GPU HTTP smoke — `scripts/smoke_videojev.py`

Prerequisite: API + worker running with `videojev` available on a GPU host (see §3.5), real local video files, and auth token. Use root `.venv`/system Python with `httpx` (or the WSL engine venv if `httpx` present).

```powershell
# Windows client calling a local API; use a session/static token per the running profile
.\.venv\Scripts\python.exe scripts\smoke_videojev.py --base-url http://127.0.0.1:8000 `
  --action "add salt rice wine soy sauce and corn starch to a bowl and mix" `
  --token "<bearer-token>" --json-out eval_results\smoke_videojev.json `
  eval_datasets\demo_short\video.mp4
```
```bash
# WSL/Linux
video_grounding/.venv/bin/python scripts/smoke_videojev.py --base-url http://127.0.0.1:8000 \
  --action "add salt rice wine soy sauce and corn starch to a bowl and mix" \
  --token "<bearer-token>" --json-out eval_results/smoke_videojev.json \
  eval_datasets/demo_short/video.mp4
```

| Flag | Default | Note |
|---|---|---|
| `--base-url` | `http://127.0.0.1:8000` | Root URL; script appends `/api/v1`. |
| `--action` | **required** | Natural-language prompt; managed dataset name/title uses `--name`. |
| `--timeout-min` | `180.0` | Search-poll deadline only; HTTP client timeout (180 s) and export polling (up to ~240 s) are fixed. |
| `--token` | shell `VLM_API_TOKEN` or empty | Bearer. If the server has a static token set, pass **that** token; otherwise pass a signed-in admin/dataset-admin session token. Never commit it. |
| `--adapter` | `videojev` | Adapter name sent to native search; `mock` only makes sense against a mock worker (then it is a mock smoke, not real GPU), or another adapter if available. Not validated as a choices list. |
| `--name` | `videojev smoke` | Dataset base name; timestamp appended. |
| `--json-out PATH` | none | Writes result JSON on success; parent dirs created. |
| `--skip-export` | off | Skips export/annotation checks. |
| positional `videos` | one or more, required | Uploaded as `video/mp4` into one dataset; one search covers all. |

- It does **not** start/migrate servers, log in, or load `.env`; it uses only the native dataset/search/annotation/export API. Exit 0 on all checks; prints `[PASS]`/`[FAIL]` and `SMOKE PASSED`/`FAILED`. Real smoke is slow (reference 40 s GPU run: 197.5 s job elapsed; 8 GB load 135–250 s); schedule a warm-up if demoing. It is **not** part of the automated fresh gate.

---

## 5. Browser QA & visual preflight (Playwright)

### 5.1 Prerequisites and safe isolation

- Build the UI first: `cd frontend; npm ci; npm run build` (QA scripts launch the API which serves `frontend/dist`; there is no Vite dev server in these flows).
- Each script starts its own disposable API/worker with **isolated SQLite DB, data dir and auth-required profile** (`VLM_AUTH_REQUIRED=true`, `VLM_AUTO_CREATE_SCHEMA=false`, `VLM_RATE_LIMIT_ENABLED=false`, mock adapter). They do **not** touch the live `data/vlm_annotate.db`. Do not run them against a live server; don't run several suites concurrently (preflight uses fixed ports 8011/8012; recording uses 8010/8013; integration/session2 use random ports).
- **Ignored inputs:** `session2-audit.cjs`, `session3_preflight.cjs` and `record_demo_video.cjs` require `eval_datasets/demo_short/video.mp4`; recording also requires the cached Session-2 rewrite `eval_results/demo_bundle/live_short_demo/input/refined_prompt_pair.json`. These are gitignored and absent from a fresh clone — restore local assets first. Integration generates its own synthetic videos.
- Chromium is auto-detected (Playwright cache → system Chrome/Chromium). Overrides: `PLAYWRIGHT_CHROMIUM_EXECUTABLE=<path>` (highest priority; not existence-checked), `ENGINE=chromium|chrome|msedge|firefox|webkit`, `CHROME_CHANNEL`, `PLAYWRIGHT_MODULE`, `VLM_PYTHON` (Python interpreter; default root `.venv`). No browser is downloaded by the scripts. Fresh verified runs used Chromium 160.0.8195.19 desktop + emulated 390×844; other browsers are not freshly certified.
- **Windows workspace TEMP:** in DSH/sandboxed Windows hosts, child processes may be denied `%TEMP%` writes. Preflight and recording use `<repo-root>/tmp` scratch automatically; build_demo_video sets its card-render child temp; for integration/session2 set `TEMP`/`TMP`/`TMPDIR` to a workspace scratch (e.g. `tmp\qa-final`) and create it:
  ```powershell
  New-Item -ItemType Directory -Force tmp\qa-final | Out-Null
  $env:TEMP = (Join-Path (Get-Location) 'tmp\qa-final'); $env:TMP = $env:TEMP; $env:TMPDIR = $env:TEMP
  ```
  ```bash
  mkdir -p tmp/qa-final && export TEMP="$PWD/tmp/qa-final" TMP="$PWD/tmp/qa-final" TMPDIR="$PWD/tmp/qa-final"
  ```
  Remove `tmp/` and any generated preview after runs. In a normal desktop Windows shell, `%TEMP%` is usually fine.
- `QA_TRACE=<existing-folder>` (integration.cjs only) saves a Playwright trace for failed contexts (`npx playwright show-trace <zip>`). `VLM_PYTHON` selects the Python binary used for backend/ffmpeg.

### 5.2 `frontend/qa/integration.cjs` — exact flags

Run from repo root (or `frontend/` with `node qa/integration.cjs`); build first. Source checks `process.argv.includes(...)`; precedence is **`--webdriver` → `--frame-review` → `--review-ux` → `--dataset-ui` → `--review-queues` → `--review-races` → `--review-integrity` → `--beta` → default**, and the first matching branch returns (no flag combination except where noted):

| Flag | What it runs (from source) | Notes |
|---|---|---|
| *(no flag)* | Default full integration: independent-review integrity, timestamp/export, frame review, unit toggle, seconds review, drafts, upload/session interruption, dataset lifecycle, boundary Accept/Reject at video end, annotator access, dataset UI | Longest suite; 23 PASS lines. Not part of the 2026-12-19 four-run fresh subset. |
| `--frame-review` | Frame-accurate review controls only (frame review, unit toggle, seconds review) | Targeted mode. |
| `--review-ux` | Auth dataset export ZIP + timestamp recovery; frame controls; review cache; tab drafts; pending upload; dataset lifecycle | Fresh 2026-12-19 run RC 0 (91.6 s; 9 PASS lines). |
| `--dataset-ui` | Dataset members (add/invite/remove), candidate thumbnails, large queues; delegates to `dataset-ui.cjs` | Targeted mode; 11 PASS lines. |
| `--review-queues` | Queue isolation checks | 2 PASS lines. |
| `--review-races` | Review concurrency/race checks: 12 race scenarios plus pending-write/logout/account-switch isolation, then queue isolation | Targeted mode; failures collected and rethrown. |
| `--review-integrity` | Focused independent-reviewer/race suite | Fresh 2026-12-19 run RC 0 (20.3 s; 3 PASS lines). |
| `--beta` | Beta review/UX bundle from `beta.cjs` (e.g. empty-filter no-write, immediate validation, 412/stale, independent reviewers, legacy bookmark) | Fresh 2026-12-19 run RC 0 (27.0 s). |
| `--beta --scale` | `--scale` is read in `beta.cjs` only with `--beta`: adds `scaleAndMedia` (uploads 20 synthetic videos, worker/restart/progressive scale checks; 5 PASS lines) | Needs several GB temp storage; a few minutes; optional (matrix uses it for Chromium). |
| `--webdriver` | W3C WebDriver path instead of Playwright; same disposable API/worker fixtures; requires `WEBDRIVER_URL` and `ENGINE` browser name; optional `FIREFOX_BINARY` | Experimental/advanced; not required for Jan 12. |
| `--webdriver --management` | Chooses a dataset-admin native account for the WebDriver flow | `--management` alone is ignored. |
| `--webdriver --management --regressions` | Adds lost-response replay/selective retry regression checks in `webdriver.cjs` | `--regressions` alone or without `--management` is silently ignored. |

- **No `--help` handler.** Unknown arguments (including `--help`) are ignored and can fall through to the full default suite. Do not combine mode flags expecting all to run: only the highest-precedence branch executes (e.g. `--review-integrity --beta` runs integrity only).
- Fresh 2026-12-19 timings: `--beta` 27.0 s; `--review-integrity` 20.3 s; `--review-ux` 91.6 s; `session2-audit` 43.0 s. Evidence: `docs/evidence/audit-remediation-browser-qa-20261219.txt` (clean UTF-8). Logs are stdout; capture clean UTF-8 if committing (PowerShell 5.1 `>` defaults to UTF-16 — use a UTF-8-safe wrapper and verify no NUL/BOM).
- Supporting files not standalone: `beta.cjs`, `dataset-ui.cjs`, `webdriver.cjs` are required by `integration.cjs`; run through it.

### 5.3 Other QA scripts / npm scripts

| Command | Flags & env | What / artifacts |
|---|---|---|
| `node frontend/qa/session2-audit.cjs` | **No CLI flags.** Env: browser overrides above, `VLM_PYTHON`, TEMP/TMP/TMPDIR for scratch. | Desktop 1440×900 + mobile 390×844 audit (mock/Qwen notices, Improve prompt stub, canceled badge, progressive review, independent annotations, touch targets, export formats, inactivity/reset UI). Fresh: **15/15**, RC 0 (43.0 s). Requires demo clip; no persistent output (summary is inside deleted scratch). |
| `node frontend/qa/session3_preflight.cjs` | **No CLI flags.** Env: browser overrides, `VLM_PYTHON`. Scratch is fixed `<repo-root>/tmp/vlm-preflight-qa*`; ports **8011** (normal) and **8012** (short inactivity); screenshots → `eval_results/preflight_visual_qa/`; JSON → `docs/evidence/session3-preflight-visual-qa.json`. | Visual preflight: **14/14 checks, 25 screenshots** fresh (44.6 s); fails on page/console errors, unexpected HTTP ≥400, overflow, broken images. Requires built `dist` (does not build). To archive a fresh run: copy JSON to `docs/evidence/audit-remediation-preflight-20261219.json` and move screenshots to `eval_results/preflight_visual_qa_audit/` (as done in the 2026-12-19 run). |
| `node frontend/qa/session-recovery.mjs` | **No CLI flags.** Requires `npm run build`; env browser overrides / `PLAYWRIGHT_MODULE`; starts Vite preview itself and mocks auth API. | Auth/retry/sign-out recovery flow; no live backend required. Run from repo root. |
| `node frontend/qa/matrix.cjs [targets…]` | Positional targets: `chromium`, `firefox`, `webkit`, `chrome`, `msedge`; default **all five**. Each target runs `integration.cjs`, `session-recovery.mjs`, `integration.cjs --beta` (Chromium adds `--scale`, adding scale/media checks). Requires installed browsers for each engine; may be slow/flaky when browser deps are missing. | Cross-browser smoke; not part of the fresh 2026-12-19 Chromium gate. Example: `node frontend/qa/matrix.cjs chromium`. |
| `npm run test:browser` (in `frontend/`) | `npm run build && node qa/integration.cjs && node qa/session-recovery.mjs` | Build + default integration + session recovery. |
| `npm run test:beta` (in `frontend/`) | `npm run build && node qa/matrix.cjs` | Build + all five matrix targets by default (needs browsers). |
| `python frontend/qa/verify-openlabel.py ...` | Positional: `<zip> <candidate-id> <expected-start-s> <expected-end-s> [expected-first-frame expected-last-frame]` | Helper used by integration export QA; validates `openlabel.json`/manifest/clip digest/CSV with JSON schemas; root `.venv` has `jsonschema`. |

### 5.4 Fresh browser QA snapshot

- Five commands re-run on 2026-12-19: `integration --beta`, `--review-integrity`, `--review-ux`, `session2-audit`, `session3_preflight`; all RC 0; preflight **14/14**, **25 PNGs** in `eval_results/preflight_visual_qa_audit/`; zero errors/overflow/broken images. Full clean log: `docs/evidence/audit-remediation-browser-qa-20261219.txt`; JSON: `audit-remediation-preflight-20261219.json`.
- Not part of that fresh subset: default full `integration.cjs`, `--review-races`, `--dataset-ui`, `--frame-review`, `--review-queues`, `--beta --scale`, `--webdriver`, Firefox/WebKit/Edge matrix, physical phones. They exist and are documented above; run them before relying on them for a new change.

---
## 6. ML evaluation, dataset prep & benchmarks

### 6.1 Prepare evaluation material — `scripts/prepare_eval_datasets.py` (no flags)

```powershell
.\.venv\Scripts\python.exe scripts\prepare_eval_datasets.py
```
```bash
.venv/bin/python scripts/prepare_eval_datasets.py
```
- **No CLI arguments/options** (no argparse; reads no `sys.argv`). Run from repo root with root `.venv` (needs `imageio-ffmpeg`, already pinned).
- Inputs must already exist locally and are gitignored: `eval_datasets/cooking/videos/*.mp4`, `eval_datasets/driving/videos/*.mp4`, plus the committed selection manifests `video_grounding/benchmarks/heldout_youcook2.json` and `heldout_road.json`. It does **not** download the source datasets; public-research licences/terms apply (YouCook2/ROAD).
- Outputs (gitignored): `eval_datasets/datasets_manifest.json`, `eval_datasets/demo_short/{video.mp4,prompts.json,gt.json}`, `eval_datasets/long_videos/long_{10,20,30}min/` (854×480, 30 fps H.264 no audio; exact 600/1200/1800 s composites built from held-out YouCook2; current manifest: 18/33/50 events and 28/50/67 prompts). Temp normalised clips under `.audit-tmp/eval_prep` (ignored, reused). No network and no model inference.
- Current dataset counts in the manifest: Cooking **33 videos, 3.65 h, 300 events / 399 prompts**; Driving **20 videos, 2.75 h, 238 events / 7 global prompts**; Long composites **3 videos, 3,600 s, 101 events**; `demo_short` **1 video, 40 s, 1 event / 1 prompt**. All three long composites are rebuilt on each invocation.

### 6.2 `scripts/benchmark_kpis.py` — exact flags (also wrapper `video_grounding/scripts/benchmark_kpis.py`)

Run from repo root. Implementation is stdlib-only and can score existing predictions without torch/GPU, using either root `.venv` Python or the WSL engine venv. `--run` executes real inference first.

| Flag | Choices / default | Meaning |
|---|---|---|
| `--model` | `videojev` (default) or `gemini` | Model/adapter to score/run. |
| `--dataset` | `cooking` (default), `driving`, `long`, `demo` | Unit selection: 33 YouCook2 cooking; 20 ROAD driving; 10/20/30-min composites; 40 s `demo_short`. |
| `--prompt-mode` | `raw` (default) or `refined` | Use raw prompts or refined map. |
| `--algorithm-mode` | `improved` (default) or `baseline` | VideoJev preset; for Gemini it is a label only (no such tuning). |
| `--max-videos` | `None` (all) | Positive int; score/run first N units; exits 2 if `<1`. |
| `--run` | off | Execute real inference before scoring (slow; hours for large sets). |
| `--force` | off | Re-run units even when predictions exist. |
| `--data-dir` | `eval_datasets` | Prepared media root. |
| `--gt-dir` | `video_grounding/benchmarks` | Ground-truth selection directory. |
| `--predictions-root` (alias `--predictions-dir`) | `eval_results/predictions` | Per-unit prediction dirs: `<root>/<model>/<dataset>/<prompt_mode>/<algorithm_mode>/<unit_id>/`. |
| `--out-dir` | `eval_results/benchmark_kpis` | Output summaries. |
| `--refined-prompts` | none | JSON map raw prompt → refined prompt; e.g. `eval_results/raw_to_refined.json`. Without it, `--prompt-mode refined` records `local_normalise_fallback` (whitespace only) — never use that for reported refined results. |
| `--engine-bin` | auto: `video_grounding/.venv/bin/video-grounding` then PATH | VideoJev engine CLI for `--run`. |
| `--engine-config` | `models/videojev-8gb.yaml` | Engine YAML for `--run` videojev. Config `model.local_path` must point at your weights. |
| `--tag` | none | Optional filename suffix. |

Output files under `--out-dir`: `kpi_<model>_<dataset>_<prompt>_<algorithm>[_nN][_<tag>].json`, `.csv`, `_per_video.csv`. JSON includes `metric_definitions`, aggregate metrics, runtime, per-unit rows and `errors`; **exit 0 when `n_units > 0` even if `errors` is non-empty** — inspect `errors` and `scan_complete` before citing a run; exit 1 if no units score; exit 2 invalid `--max-videos`.

**Score existing predictions (no model calls):**
```powershell
.\.venv\Scripts\python.exe scripts\benchmark_kpis.py --model videojev --dataset long --prompt-mode raw --algorithm-mode improved
```
```bash
.venv/bin/python scripts/benchmark_kpis.py --model gemini --dataset demo --prompt-mode refined --refined-prompts eval_results/raw_to_refined.json
```

**Real GPU generation + scoring (from WSL2 repo root):**
```bash
video_grounding/.venv/bin/python scripts/benchmark_kpis.py \
  --model videojev --dataset demo --prompt-mode raw --algorithm-mode baseline \
  --max-videos 1 --engine-config "$PWD/models/videojev-8gb.yaml" --run --force
```
- Requires prepared `eval_datasets/...` media, existing `--engine-config` with `model.local_path` set to your `$HOME/models/VideoJev-4B`, and the WSL engine venv (`video_grounding/.venv/bin/video-grounding` auto-found; else pass `--engine-bin`). `--run` invokes `video-grounding scan ... --algorithm-mode <mode>` (or `resume` if `job.sqlite` exists and no `events.json`); `--force` removes unit `job.sqlite`/`events.json`/`manifest.json`/`metrics.json` and re-runs. Real VideoJev is slow (hundreds of seconds per short unit; full 53-video/20–30-min runs were **not** done). Use `--force` only when you intend to recompute.
- **Real Gemini refined example (Windows root `.venv`; key in `.env`; costs/quota apply):**
  ```powershell
  .\.venv\Scripts\python.exe scripts\benchmark_kpis.py --model gemini --dataset demo --prompt-mode refined `
    --refined-prompts eval_results\raw_to_refined.json --algorithm-mode improved --max-videos 1 --run --force
  ```
  Requires `GEMINI_API_KEY`, `google-genai`, and prepared video; calls the backend Gemini adapter for each prompt over the whole video and writes engine-compatible events/manifest. `--algorithm-mode` is recorded as a label for Gemini. Without the refined map it does not fail; it records `local_normalise_fallback`, which is not real LLM refinement — always pass the real map for reported A/B.
- The wrapper `video_grounding/scripts/benchmark_kpis.py` only forwards to the same implementation (useful from the engine directory); flags are identical.
- **Scorer caveat (no code change made):** `METRIC_DEFINITIONS` says one-to-one recall matching is per query, but the `benchmark_kpis.py` one-to-one matcher does not filter by `query_id`; coverage does filter by query. All 13 reported real KPI runs and `long_10min` are single-prompt units, so the reported numbers are unaffected; for multi-prompt units use `video_grounding/scripts/heldout_bench.py` (per-query) or report the limitation. Do not silently generalize this harness to multi-prompt comparisons.

### 6.3 Engine CLI — `video_grounding/.venv/bin/video-grounding`

Run in WSL2 from repo root (paths relative to current directory; use absolute config paths). The console entry point is defined in `video_grounding/pyproject.toml` (`video-grounding = video_grounding.cli:main`); there is no `video_grounding/__main__.py`, so do **not** use `python -m video_grounding`. `--help` works.

```bash
video_grounding/.venv/bin/video-grounding --help
```

| Subcommand | Exact syntax / flags | Notes |
|---|---|---|
| `probe` | `video-grounding probe --video <file> [--config <yaml>] [--algorithm-mode baseline|improved] [--prompt "<text>"]` | Loads the backend and grounds the first up to 10 s; prints JSON (video info, sampled probabilities, alignment, raw response). Default prompt `"a person moving"`; default mode `improved`. Model-load heavy; not just ffprobe. |
| `scan` | `video-grounding scan --video <file> --out <dir> [--config <yaml>] [--algorithm-mode baseline|improved] (--prompt "<text>" | --prompt-file <json>)` | One of `--prompt`/`--prompt-file` required (mutually exclusive). Prompt-file JSON: `[{"query_id":"...","text":"..."}]`. Writes `events.json`, `clips/`, manifest/metrics/cache to `<dir>`. Default mode `improved`. |
| `resume` | `video-grounding resume --job <job-dir>` | Continues an interrupted job; verifies source fingerprint, model revision, config hash. |
| `export` | `video-grounding export --job <job-dir> [--threshold <float>] [--low <float>]` | Re-fuses/re-exports from stored predictions without model calls; optional hysteresis thresholds. |
| `eval` | `video-grounding eval --pred <events.json> --gt <gt.json>` | Ground truth `{"events":[{"query_id":"...","start_sec":...,"end_sec":...}]}`; prints temporal-IoU metrics JSON. |
| `--help` | `video-grounding --help` or `<subcommand> --help` | Standard argparse help. |

- `--algorithm-mode baseline`: coarse 0.5 fps/16 frames, refine 1 fps/32, `min_event_score` 0.9; `improved`: coarse 1 fps/32, refine 2 fps/64, `min_event_score` 0.5; both use 30 s windows / 20 s stride, 0.5 s fusion grid, 3-cell smoothing, edge weighting floor 0.05. Use a **new `--out`** when comparing modes (config hash changes). `probe`/`scan` default to `improved`.
- Configs in the repo: `video_grounding/configs/default.yaml` (reference/24 GB, verify on), `video_grounding/configs/rtx3070.yaml` (8 GB dev, verify on), `video_grounding/configs/replay.yaml`, and product `models/videojev-8gb.yaml` (verify off, local path set). Do not rely on old `configs/local.yaml` examples — that file is not committed; copy `rtx3070.yaml` or use `models/videojev-8gb.yaml` with your `model.local_path`.
- Changing everything except `verify` after starting a job is rejected on resume; use a new job directory for sampling/config experiments. Verify stage is off in the product adapter (it forces `verify.enabled=False` and engine `cut_clips=False`); the standalone `configs/default.yaml` and `rtx3070.yaml` have `verify.enabled: true`.

**Advanced/legacy engine research scripts** (not required for the Jan 12 demo; read their docstrings; datasets/network/models needed; run with engine venv from repo root or `video_grounding/`):

| Script | Verified usage / flags |
|---|---|
| `video_grounding/scripts/benchmark_kpis.py` (wrapper) | Same flags as §6.2; from repo root `video_grounding/.venv/bin/python video_grounding/scripts/benchmark_kpis.py ...`. |
| `video_grounding/scripts/heldout_bench.py` | `heldout_bench.py select <DIR> <YC_JSON> <ROAD_DIR>`; `heldout_bench.py prep <SEL_DIR> <OUT>`; `heldout_bench.py score <OUT> [RUN] [--selection <SEL_DIR>] [--only <IDS_FILE>]`. Builds/scores YouCook2 + ROAD long-video held-out set (the 53-video benchmark; per-query scoring and union review load). |
| `video_grounding/scripts/composite_bench.py` | `composite_bench.py prep <NAME> <DIR>` (`NAME`: `youcook2_a`, `youcook2_b`, `bddx`; downloads via curl/ffmpeg; BDD-X needs remotezip); then run `video-grounding scan ...`; `composite_bench.py score <DIR> [RUN]`. Earlier small composites, historical. |
| `video_grounding/scripts/charades_sta.py` | `charades_sta.py run <DATA_DIR> <N> <CONFIG> [RUNS]`; `charades_sta.py score <DATA_DIR> [RUNS]`. Reference only: Charades-STA may overlap training; not held-out. |
| `video_grounding/scripts/inspect_model.py` | `inspect_model.py --model-path <path> [--load] [--device-map auto] [--attn flash_attention_2]`; prints config summary / parameter counts. |
| `video_grounding/scripts/smoke_demo.py` | L1 GPU smoke: `smoke_demo.py --model-path <path> [--video <file>] [--query "<text>"] [--fps 1.0] [--max-frames 8] [--context 8192] [--device-map auto] [--max-memory-gpu 6GiB] [--max-memory-cpu <size>] [--attn flash_attention_2] [--repeat <n>]`. Defaults to a VideoJev-Demo clip from HF if `--video` omitted (network). |

### 6.4 Commit the Admin Benchmarks snapshot — `scripts/build_benchmarks_snapshot.py` (no flags)

```powershell
.\.venv\Scripts\python.exe scripts\build_benchmarks_snapshot.py
```
```bash
.venv/bin/python scripts/build_benchmarks_snapshot.py
```
- No CLI args. Reads **ignored local Session-2 evidence** (`eval_results/demo_bundle/precomputed_real_results/kpi/kpi_index.json`, `eval_results/gemini_model_audit.json`, `raw_vs_refined_examples.json`, `long_10min_stress.json`) and writes the committed, PII/path-free **`docs/benchmarks/latest_benchmarks_summary.json`** (~34 KB, <50 KB). On a fresh clone without `eval_results/`, the Admin **Benchmarks** tab still works from the committed snapshot; do not run this builder unless you have the source evidence and intend to update that snapshot. Labels, read paths and `generated_at` are fixed in the script (13 runs); adding a new run/model requires editing the script.
- It does not download or run models. Generated snapshot includes `kpi_runs`, 34-model audit summary, tuning note (open), raw/refined examples, long stress, **historical 2026-12-04 reference clearly labelled not regenerated**, adapter contract and verifier placeholder note.

### 6.5 Optional controlled Gemini evaluation — `scripts/evaluate_gemini_grounding.py`

Run from repo root with root `.venv` (needs backend deps; uses temp files, no repo video). Flags:
`--skip-live` (build the synthetic 54 s video only, do not call Gemini); `--output <path>` (default `docs/evidence/gemini-controlled-eval-2026-12-08.md`); `--max-candidates <int>` (default 12); `--window-seconds <float>` (default 12.0); `--model <name>` (default `VLM_GEMINI_MODEL`); `--retries <int>` (default 2). Without a key and without `--skip-live`, exits 2 with a message. Historical research script; **not** part of the Jan 12 demo or fresh gate; writes a Markdown evidence file when run live. Do not run it during docs-only tasks.

### 6.6 Metrics reference (definitions repeated in KPI JSON; discussion in the presentation blueprint)

- **Temporal IoU** — intersection / union of two intervals.
- **One-to-one greedy matching** — all `(prediction, GT)` pairs sorted by descending IoU (ties: prediction order, then GT order); accepted only when IoU > 0; each prediction and GT used at most once. For reported single-prompt runs, this is equivalent to per-query matching.
- **Event Recall@IoU0.3 / 0.5** — one-to-one matches at IoU ≥ threshold / all GT events; overlap>0 is any positive overlap.
- **Coverage** (main held-out recall KPI, target ≥0.85) — GT events for which one candidate of the same query contains **≥50% of the GT duration**; **not one-to-one**; numerator can cover multiple? Each GT counted once; missed events remain in denominator. Historical 53-video numbers come from `heldout_bench.py` (per-query scoring, union review load).
- **Chance coverage / lift** — expected coverage under a uniform circular shift of each prompt's candidate set; exact integration (not sampling); reported alongside coverage.
- **Temporal mIoU** — sum of IoU over one-to-one matches (IoU>0) / total GT events; matched-pair mean is a separate diagnostic.
- **CCR (Complete Clip Rate, 2 s tolerance)** — among IoU≥0.3 matches, share whose clip covers GT with at most 2.0 s missing at either end (`clip_start <= GT_start + 2` and `clip_end >= GT_end - 2`); target ≥0.85. `CCR_85pct` and `CCR_strict` are containment diagnostics.
- **Precision@IoU0.3 / FP** — matched predictions / all predictions; FP = predictions unmatched at IoU≥0.3. (Phase-5A harness review load sums each event's clipped duration / (duration × prompts), not merged; the held-out `heldout_bench` review load merges per-prompt candidate unions / (duration × prompts). Name which you quote.)
- **Review load** — candidate seconds / (video seconds × prompts evaluated); also candidate minutes per video-hour and per prompt-hour.
- **Runtime** — cold load, time-to-first-clip (includes load), total processing (load+scan+refine+verify+export), speed ratio = video sec / total, RTF = total / video; report cold vs warm separately; VRAM peak, OOM downgrades, failed/permanent windows, errors.
- **Covered metrics evidence:** 2026-12-04 full 53-video held-out is **historical reference only** — cooking coverage **90.3% [85.8, 94.4]**, driving **89.5% [85.8, 93.1]**; chance **20.8% / 67.3%**; review load **21.0% / 59.1%**; review IoU≥0.3 recall **86.3% / 47.5%**; CCR **79.2% / 86.7%**. Session-2/3 real matched sample: 40 s demo + 20 s cooking + 30 s driving clips and `long_10min` (600 s, 334.9 s job elapsed, 56.9 s queue wait, 30 coarse + 7 refine windows, peak 7,556.76 MB, 0 OOM/failures, 3 candidates). **20/30-minute GPU runs and a full 53-video rerun were not executed.** Historical ablations (Charades-STA, 174–822 queries) favour `improved` recall but CF 84.6→76.9%; real matched clips favour baseline — tuning decision open.

---

## 7. Demo-video recording & rebuild pipeline

### 7.1 One-line full regeneration

From repo root, Windows PowerShell (documented canonical line):
```powershell
node frontend/qa/record_demo_video.cjs && .venv\Scripts\python.exe scripts\build_demo_video.py
```
In Windows PowerShell 5.1 `&&` is not available; use:
```powershell
node frontend/qa/record_demo_video.cjs
if ($LASTEXITCODE -eq 0) { .\.venv\Scripts\python.exe scripts\build_demo_video.py }
```
macOS / Linux / WSL (root `.venv` with imageio-ffmpeg; system ffmpeg fallback):
```bash
node frontend/qa/record_demo_video.cjs && .venv/bin/python scripts/build_demo_video.py
```

### 7.2 Prerequisites & steps

1. **Build the frontend first:** `cd frontend; npm ci; npm run build` (recording serves the built app).
2. **Local ignored assets required:** real demo clip `eval_datasets/demo_short/video.mp4` (created by `scripts/prepare_eval_datasets.py` or copied from local eval inputs) **and** cached real Auto-Refine pair `eval_results/demo_bundle/live_short_demo/input/refined_prompt_pair.json` (from Session-2 evidence). These are gitignored and **not** in a fresh clone; without them `record_demo_video.cjs` fails. Plan/fetch local assets before promising a rebuild.
3. **Playwright Chromium** installed/detected (browser overrides in §5.1). Recording uses `<repo-root>/tmp/demo-video-recording*` scratch and ports **8010 / 8013**; run when those are free; clean `tmp/` afterwards. It seeds disposable accounts/datasets and uses the **explicit mock adapter** (never touches live data). It does not call Gemini live: the Auto-Refine preview serves the cached real Session-2 rewrite; the 40 s demo is uploaded/played with mock detections.
4. **`record_demo_video.cjs` flags:** **none**. Env: `VLM_DEMO_PASSWORD` optional — if unset the script generates an ephemeral per-run password; `VLM_PYTHON` optional; browser env as §5.1. It writes `eval_results/demo_video/raw/<segment>/f_####.jpg` (10 contexts, ~664 JPEGs at 180 ms sampling) and `eval_results/demo_video/timeline.json`; output is ignored.
5. **`scripts/build_demo_video.py` flags:** **none** (reads `timeline.json`; refuses with `timeline.json missing — run node frontend/qa/record_demo_video.cjs first`). It renders title/algorithm/adapter/timings/export/closing cards with installed Chromium via `render_demo_cards.cjs`; encodes 18 film items (8 cards + 10 recorded segments) at 30 fps, builds 60 subtitle cues, probes outputs, extracts 16 QA frames and writes `manifest.json`. It uses the root `.venv` bundled ffmpeg (`imageio_ffmpeg`) and relative POSIX paths for libass; a system ffmpeg fallback exists. It leaves `tmp/demo-pw-temp`; clean it. It only cleans `qa_frames/*.png`, not old cards/build/MP4s (they are overwritten by the build).
6. **`render_demo_cards.cjs`** can be run alone: `node frontend/qa/render_demo_cards.cjs [output_dir]` (positional optional; default `eval_results/demo_video/cards`). It takes **no `--help`** (an option is treated as a directory); outputs 9 PNGs at 1280×720.
7. **Outputs (all ignored, no binaries committed):** `eval_results/demo_video/`:
   - `vlm_annotate_full_demo_subtitled.mp4` — 1280×720, H.264, 30 fps, **258.80 s (4:18.8)**, ~18.69 MiB, burned-in English subtitles
   - `vlm_annotate_full_demo_clean.mp4` — ~17.45 MiB, no burned-in captions
   - `vlm_annotate_full_demo_whatsapp.mp4` — ~6.86 MiB (≤15 MB), burned captions
   - `vlm_annotate_full_demo.srt` — 60 cues, max 2 lines/cue, max 18.9 chars/s
   - `manifest.json`, `timeline.json` (enriched after build), `qa_frames/` (16 build-generated frames; manual `verify_*` frames are removed by a rebuild), `ffprobe_final.txt`, `ffprobe_independent.txt` (manual, not generated by the build)
   - `build/` intermediate segments; all gitignored. Desktop capture 1280×720; mobile 390×844 frames framed inside 1280×720.
8. **Targets:** ~4–5 min total; recorded production 4:18.8 with ~38.4% dedicated AI/algorithm/benchmark runtime. The recording is a **zero-risk backup/demo aid**, not a substitute for a working live app; rehearse the live path and split speaking.

---

## 8. Other utilities, discrepancies & unsupported expectations

| Command | Purpose / caution |
|---|---|
| `.\.venv\Scripts\python.exe scripts\render_burndown.py` (or `.venv/bin/python ...`) | Regenerates `docs/burndown/sprint-02.svg` from hardcoded Sprint-2 data (writes tracked SVG). Historical only; does not update Sprint 5 burndown. Do not run unless intentionally regenerating that SVG. |
| `.\.venv\Scripts\python.exe scripts\md_to_docx.py <input.md> <output.docx> [title]` | Legacy Markdown→DOCX converter requiring `python-docx`. **Produces a binary `.docx`; not used in the Markdown-only remediation and not required for the presentation.** Do not run during this task/commit. |
| `gh run list --limit 4` / `gh run view <id>` | GitHub CLI release verification (not a repo script): inspect CI after push. |
| **Absent / do not cite as runnable** | `scripts/audit_gemini_models.py` (mentioned in docs, no file); `docs/BENCHMARKING.md` and root `docs/EVALUATION.md` (do not exist; use `video_grounding/docs/EVALUATION.md`); launcher `status`/`logs`/`restart` subcommands; launcher adapter switch flags; `scripts/smoke_e2e.py --adapter`/`--help`; `integration.cjs --help`; `python -m video_grounding` / `python -m video_grounding.cli` entry point (use `video-grounding` console script); Docker/compose or AWS deployment commands (none exist). |

### Known documentation discrepancies corrected here (so the team is not misled)

- **Password hashing:** the implemented standard-library primitive in `backend/app/security.py` is **PBKDF2-HMAC-SHA256 with 260,000 iterations and a per-user salt**; opaque 256-bit session tokens are stored as SHA-256 hashes. It is **not Argon2id/bcrypt**, despite older wording in a few architecture/requirements/schema lines (corrected in this docs-only commit). Slide 3 and this cheat sheet state the implemented scheme.
- **“API accepts videojev jobs without the engine”** (README line ~137) is stale for native searches: `POST /datasets/{id}/searches` resolves adapter availability in the API process and returns `409 ADAPTER_UNAVAILABLE` if `videojev` is not importable there. Run API + worker in the WSL engine venv recipe (§3.5; corrected in README).
- **“Mock API on Windows with WSL GPU worker”** (Installation §5.1 parenthetical) does not work for starting a `videojev` search for the same reason; use both in WSL. The old `rtx3070` config uses `verify.enabled: true`, while the product adapter forces engine verify off; prefer `models/videojev-8gb.yaml`.
- **Unauthenticated `Invoke-RestMethod /api/v1/system/media`** in the Demo Runbook’s preflight returns 401 under the fail-closed profile; use authenticated `/api/v1/system/media` (Installation §6) and public `/api/v1/health` only.
- **Docs/OpenAPI 404** under default fail-closed profile unless `VLM_EXPOSE_API_DOCS=true`; setup banners still mention `/api/docs`; README now notes this.
- **Demo video build does not use a WSL ffmpeg child** in the current script (root `.venv` imageio-ffmpeg is preferred; fallback system ffmpeg); the older FINAL_DEMO_VIDEO_SCRIPT wording is stale. The film has **18 assembled items** (8 cards + 10 recorded segments), not 16; 258.80 s total; build generates 16 QA frames.
- `models/videojev-8gb.yaml` currently contains a developer-specific absolute `model.local_path`; set it to your own weights path before running; never copy personal paths into committed Markdown.
- `session3_preflight.cjs` header says `%TEMP%/vlm-preflight-qa`; the code actually uses `<repo-root>/tmp/vlm-preflight-qa*` and does not build the frontend. Its output dir is `eval_results/preflight_visual_qa/`; the retained audit copy is `eval_results/preflight_visual_qa_audit/`.
- `docs/FINAL_MVP_SCOPE_AND_FUTURE_WORK.md` still says the release is after `feat/post-beta-rc1`; final verified code tree is `1bdb47d` on `main` after audit remediation. Outcomes and numbers in this cheat sheet follow `ACCEPTANCE_TEST_REPORT_2026-12.md` / final evidence.

---

*Source of truth for results and scope boundaries:* [`ACCEPTANCE_TEST_REPORT_2026-12.md`](ACCEPTANCE_TEST_REPORT_2026-12.md), [`KPI_AND_PIPELINE_SLIDES_JAN8.md`](KPI_AND_PIPELINE_SLIDES_JAN8.md), [`FINAL_MVP_SCOPE_AND_FUTURE_WORK.md`](FINAL_MVP_SCOPE_AND_FUTURE_WORK.md), [`FINAL_DEMO_VIDEO_SCRIPT.md`](FINAL_DEMO_VIDEO_SCRIPT.md), [`TEST_PLAN.md`](TEST_PLAN.md), [`INSTALLATION_MANUAL.md`](INSTALLATION_MANUAL.md), [`ACCEPTANCE_TEST_PLAN_2026-12.md`](ACCEPTANCE_TEST_PLAN_2026-12.md), [`MODEL_EVALUATION.md`](MODEL_EVALUATION.md), [`BENCHMARK_ADAPTER_CONTRACT.md`](BENCHMARK_ADAPTER_CONTRACT.md), [`video_grounding/docs/COMPATIBILITY.md`](../video_grounding/docs/COMPATIBILITY.md), [`video_grounding/docs/USAGE.md`](../video_grounding/docs/USAGE.md), [`video_grounding/docs/EVALUATION.md`](../video_grounding/docs/EVALUATION.md).
