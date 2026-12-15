# P0 Release-Candidate Validation Runbook

Prove a **fresh clone** installs, migrates to head, boots API + worker, and completes
upload → search → review → export. Mock adapter only — no GPU, no real inference.
Three operators (two Windows, one macOS) run the **same `RC_SHA`** on different machines, then diff
the evidence.
**Not covered:** real inference, the browser UI beyond `GET /`, the frontend suite.

## 1. Set the shell up — once per shell

```bash
[ -n "${ZSH_VERSION:-}" ] && setopt interactivecomments
REPO="https://github.com/aslsumen/DSD---VLM-Annotate.git"
RC_SHA="$(git ls-remote "$REPO" refs/heads/main | cut -f1)"  # ← current release-candidate SHA on origin/main
DST="$HOME/clean-install-test"   # ← YOUR clone path
EV_BRANCH="docs/p0-clean-install-validation"   # ← branch that receives the evidence (Phase 9)
PY="$DST/.venv/bin/python"; EV="$DST/evidence"; BASE="http://127.0.0.1:8000/api/v1"
set -o pipefail                  # not `set -e`: that kills an interactive shell on first failure
fail() { printf '\n*** FAIL: %s ***\n\n' "$*" >&2; return 1; }   # never `exit`: it closes the terminal
```

```powershell
$Repo  = "https://github.com/aslsumen/DSD---VLM-Annotate.git"
$RcSha = (((git ls-remote $Repo refs/heads/main) -split "\s+")[0])  # ← current release-candidate SHA
$Dst   = "$HOME\clean-install-test"  # ← YOUR clone path
$EvBranch = "docs/p0-clean-install-validation"   # ← branch that receives the evidence (Phase 9)
$Py = "$Dst\.venv\Scripts\python.exe"; $Ev = Join-Path $Dst "evidence"
$Base = "http://127.0.0.1:8000/api/v1"
# Decode a native child's stdout as UTF-8 (stock default is the OEM code page), and pin the child side.
# There is deliberately no `$OutputEncoding` line: it does NOT make a piped stdin clean (see the §1 note).
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$env:PYTHONIOENCODING = "utf-8"
function Out-Utf8 { param([string]$Path) [IO.File]::WriteAllText($Path, ((@($input) -join "`n") + "`n"), (New-Object Text.UTF8Encoding $false)) }
```

- `PY` is absolute because `scripts/setup.sh` creates the venv in the **clone root**, not `backend/`.
- **bash/zsh:** every check calls `fail`, which prints `*** FAIL: … ***` and leaves the shell open with
  its variables (`TOKEN`, `DS_ID`, …). **Stop at the first `FAIL`**, fix the cause, re-run that block.
  The blocks work as pasted into zsh, the macOS default shell, **because the first line of the block
  above turns on `interactivecomments`**: without it, interactive zsh treats every `#` as a command
  (`command not found: #`) and `DST=… # …` leaves `DST` empty. Keep that line first; it is a no-op in bash.
- **Never paste an angle-bracket placeholder**: `git checkout <RC_SHA>` is an input redirect on bash
  and fails with `The '<' operator is reserved for future use` on Windows.

## 2. Evidence — every command below writes its own file into `EV` (one exception, below)

Never retype an output file: a retyped file is indistinguishable from a fabricated one. No shell
transcripts (`Start-Transcript`, `script(1)`) — they record username, hostname and home directory.
`export.zip` stays out of git; `export-archive.txt` is what gets committed.

> **⚠️ `smoke-results.txt` is partly hand-written — on both platforms**
>
> It is the **only** evidence file that is not produced by a single command.
> **Windows:** §4.9's block writes the `4.1`–`4.9` lines for you; you **type** the
> `# P0 smoke …` header and lines `0`–`3`. **macOS:** nothing is written for you — you **type the
> whole file**, one line per step, from what the commands above actually printed.

## 3. Phase 0 — Clone and fingerprint

```bash
git clone "$REPO" "$DST"
cd "$DST"
DST="$(git rev-parse --show-toplevel)"; PY="$DST/.venv/bin/python"; EV="$DST/evidence"
[ -n "$RC_SHA" ] || fail "RC_SHA is empty — set it in §1"
git checkout "$RC_SHA"
HEAD_SHA="$(git rev-parse HEAD)"
if [ "$HEAD_SHA" = "$RC_SHA" ]; then mkdir -p "$EV"; printf '%s\n' "$HEAD_SHA" | tee "$EV/sha.txt"
else fail "HEAD is $HEAD_SHA, expected $RC_SHA"; fi
```

```powershell
git clone $Repo $Dst
Set-Location $Dst
$Dst = (git rev-parse --show-toplevel).Trim()
$Py = Join-Path $Dst ".venv\Scripts\python.exe"; $Ev = Join-Path $Dst "evidence"
if (-not $RcSha) { throw "`$RcSha is empty — set it in §1" }
git checkout $RcSha
$HeadSha = (git rev-parse HEAD).Trim()
if ($HeadSha -ne $RcSha) { throw "HEAD is $HeadSha, expected $RcSha" }
New-Item -ItemType Directory -Force $Ev | Out-Null
$HeadSha | Out-Utf8 "$Ev\sha.txt"
```
**Expect** `sha.txt` = one 40-char line equal to `RC_SHA`; a detached `HEAD` is correct.
**Errors** `destination path already exists` → skip `git clone`/`cd`, run the rest from the clone root. SHA guard fires → `$RcSha` was empty; a bare `git checkout` exits `0` and leaves the default branch.

> **Historical evidence:** the committed `release-validation/*-51282653/` files record an earlier RC run. They are kept as historical evidence, not as the expected result of the current RC; compare `sha.txt` before diffing operators.

Pre-flight — all four must match. The migration count is not pinned: it grows with the RC. Nothing
here needs the venv: it does not exist until Phase 1, which is where the authoritative head check
(`alembic current`, must end in `(head)`) runs.

| bash                                                            | PowerShell                                                       | Expect             |
| --------------------------------------------------------------- | ---------------------------------------------------------------- | ------------------ |
| `test -f .env.example && echo ok`                               | `Test-Path .env.example`                                         | `ok` — **blocker** |
| `ls backend/alembic/versions/*.py \| wc -l`                     | `(Get-ChildItem backend\alembic\versions\*.py).Count`            | non-zero           |
| `test -f backend/alembic.ini && echo ok`                        | `Test-Path backend\alembic.ini`                                   | `ok`               |
| `test -f scripts/setup.sh -a -f scripts/vlm.sh && echo ok`      | `(Test-Path scripts\setup.ps1) -and (Test-Path scripts\vlm.ps1)` | `ok`               |

**Never start the API before setup** — with `VLM_AUTO_CREATE_SCHEMA=true` it creates tables *without*
`alembic_version` and `alembic upgrade head` then fails (see §10).

## 4. Phase 1 — Setup and migrate

> **macOS:** `setup.sh` takes the first `python3` on PATH and refuses anything below 3.12
> (`Python 3.12+ required`) — on a Mac that is often an older python.org or Xcode interpreter. Run
> `python3 -V`; if it is below 3.12, run setup as
> `PYTHON=/opt/homebrew/bin/python3.12 bash scripts/setup.sh` (Apple Silicon Homebrew;
> `/usr/local/bin/python3.12` on Intel). Note the `PYTHON=` you used in `smoke-results.txt`.

```bash
cd "$DST"
if bash scripts/setup.sh; then                          # SKIP_FRONTEND=1 to skip the UI build
  cd "$DST/backend"                                     # alembic.ini lives here, not in the clone root
  ../.venv/bin/python -m alembic current 2>&1 | tee "$EV/alembic-current.txt"
  grep -q "(head)" "$EV/alembic-current.txt" || fail "NOT AT HEAD"
else fail "setup.sh failed — read its last lines above (backend or frontend step)"; fi
```

```powershell
Set-Location $Dst
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1     # -SkipFrontend to skip the UI build
Set-Location "$Dst\backend"                                    # alembic.ini lives here, not in the clone root
..\.venv\Scripts\python.exe -m alembic current 2>&1 | ForEach-Object { "$_" } | Out-Utf8 "$Ev\alembic-current.txt"
if ($LASTEXITCODE -ne 0) { throw "alembic current failed" }
```

> **Why `cd backend` and `../.venv/...`.** Alembic looks for `alembic.ini` in the **current
> directory**, and the only one in this repo is `backend/alembic.ini` — so the command cannot run
> from the clone root (`No config file 'alembic.ini' found`). The venv, however, is created in the
> **clone root** (`scripts/setup.sh:30-34`), so from inside `backend/` the interpreter is one level
> up: `../.venv/bin/python` on Unix, `..\.venv\Scripts\python.exe` on Windows. This is exactly the
> form `README.md:94-95` and `scripts/setup.sh:56` already use. Running the absolute `$PY` from
> `backend/` also works — the `cd` is the part that matters, the path form is not.

**Expect** setup exits `0`; `alembic current` ends in `(head)` — this is the authoritative head check
for the run; `data/vlm_annotate.db` now exists. The head check runs **only** if setup succeeded: a
failed frontend build after successful migrations must not pass as a good install.
**Errors** `setup.sh failed` → read the last lines it printed; a frontend failure means `npm` or Node
(re-run, or `SKIP_FRONTEND=1` and note it in `smoke-results.txt`). `Python 3.12+ required` → set `PYTHON=`. `NOT AT HEAD` → wrong `RC_SHA` or a stale DB (delete `data/vlm_annotate.db`, re-run). `No module named alembic` → setup did not finish.

## 5. Phase 2 — Migration reversibility (`alembic.ini` is cwd-relative → run from `backend/`)

```bash
cd "$DST/backend"
"$PY" -m alembic downgrade -1 && "$PY" -m alembic current || fail "downgrade failed"   # expect f3c8b1a6d4e2
"$PY" -m alembic upgrade head  && "$PY" -m alembic current || fail "upgrade failed"     # expect f2a7b3c9d1e4
```

```powershell
Set-Location "$Dst\backend"
& $Py -m alembic downgrade -1; if ($LASTEXITCODE -ne 0) { throw "downgrade failed" }
& $Py -m alembic current;      if ($LASTEXITCODE -ne 0) { throw "alembic current failed" }   # expect f3c8b1a6d4e2
& $Py -m alembic upgrade head; if ($LASTEXITCODE -ne 0) { throw "upgrade failed" }
& $Py -m alembic current;      if ($LASTEXITCODE -ne 0) { throw "alembic current failed" }   # expect f2a7b3c9d1e4
```
**Expect** all four exit `0`; the current RC head is `f2a7b3c9d1e4`, and a one-step downgrade is `f3c8b1a6d4e2` — the head is downgradable.
**Errors** `Can't locate revision` → not on `RC_SHA`, redo Phase 0. `Target database is not up to date` → `upgrade head` first.

## 6. Phase 3 — Admin, start, health

Credentials: `op1@example.com` / `Operator One` / `ChangeMe!123`, non-interactive on both platforms —
an interactive prompt inside a pasted block would read the **next pasted lines** as its answers. bash
pipes `printf` into `--password-stdin` (byte-exact); PowerShell must not pipe at all (see §1), so it
hands the bytes to `subprocess.run(input=b'…')` instead.

```bash
cd "$DST"
printf '%s\n' 'ChangeMe!123' \
  | scripts/vlm.sh admin --email op1@example.com --name "Operator One" --password-stdin \
  || fail "admin not created — see Errors below"
scripts/vlm.sh start --detach
for i in $(seq 1 30); do
  H=$(curl -s --max-time 2 "$BASE/health")
  [ -n "$H" ] && echo "$H" | grep -q '"status":"ok"' && break; sleep 1
done
if echo "$H" | grep -q '"status":"ok"'; then
  echo "$H" | jq -c 'del(.database)' | tee "$EV/health.json"   # `database` holds your local path
else fail "API down after 30 s — read data/logs/api.log, check port 8000"; fi
```

```powershell
Set-Location "$Dst\backend"     # `python -m app.cli` needs `app` importable — same cwd the launcher uses
# NEVER pipe the password: `'ChangeMe!123' | & $Py …` hands the child a BOM as its first byte, and
# setting `$OutputEncoding` does not prevent it (observed twice, 2026-12-12: stdin
# `'\ufeffChangeMe!123\n'`).  `--password-stdin` strips only a trailing `\r\n`
# (`backend/app/cli.py:28`), so the BOM is hashed as the password's first character: `create-admin`
# prints success and every later login fails INVALID_CREDENTIALS.  Let Python write the bytes instead —
# `subprocess` bypasses PowerShell's encoder entirely.
& $Py -c "import subprocess,sys; sys.exit(subprocess.run([sys.executable,'-m','app.cli','create-admin','--email','op1@example.com','--name','Operator One','--password-stdin'], input=b'ChangeMe!123\n').returncode)"
if ($LASTEXITCODE -ne 0) { throw "admin not created — see Errors" }
# Read the row back against the literal — before the API is even up.
& $Py -c "import sys; from sqlalchemy import select; from app.db import SessionLocal; from app.models import User; from app.security import verify_password; db=SessionLocal(); u=db.scalar(select(User).where(User.email=='op1@example.com')); ok=bool(u) and verify_password('ChangeMe!123', u.password_hash); print('found:', bool(u), 'password_ok:', ok); sys.exit(0 if ok else 1)"
if ($LASTEXITCODE -ne 0) { throw "admin check failed — see Errors" }
Set-Location $Dst
powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 start -Detach
$deadline = (Get-Date).AddSeconds(30)
do {
  try { $Health = Invoke-RestMethod -TimeoutSec 2 "$Base/health" } catch { $Health = $null }
  if (-not $Health) { Start-Sleep -Seconds 1 }
} until ($Health -or (Get-Date) -gt $deadline)
if (-not $Health) { throw "API down after 30 s — read data\logs\api.log, check port 8000" }
$HealthJson = $Health | Select-Object * -ExcludeProperty database | ConvertTo-Json -Compress   # `database` holds your local path
$HealthJson | Out-Utf8 "$Ev\health.json"; $HealthJson
```
**Expect** `Created administrator op1@example.com`, `found: True password_ok: True`, `Running: http://127.0.0.1:8000`, then one compact line
`{"status":"ok","app":…,"version":…,"environment":"development","adapter":"mock"}` — `database` is
left out on purpose (it records the operator's local path), so `health.json` needs no hand redaction.
**Errors** `found: False` → `create-admin` wrote elsewhere (stray `VLM_DATA_DIR`/`VLM_ENV_FILE`); clear it, delete `data/vlm_annotate.db`, redo Phase 1. `found: True password_ok: False` → the row is unusable; delete `data/vlm_annotate.db`, redo Phase 1 and this phase. `409 EMAIL_ALREADY_EXISTS` → the row already exists (`backend/app/api/auth.py:82-83`); delete the DB, redo Phase 1. `no such table: users` → migrations did not run; back to Phase 1. timeout → port 8000 taken: read `data/logs/api.log`, then `stop` + `start --detach` and re-poll. `adapter` not `"mock"` → fix `.env`.
`Running:` + exit `0` does **not** prove the API is up — the launcher's probe is a plain HTTP request,
so a **foreign** process on port 8000 satisfies it while our uvicorn failed to bind. The poll is the
real check.

## 7. Phase 4 — End-to-end smoke

> **Windows: `Invoke-RestMethod`, not `curl`** — PowerShell's `curl` is `Invoke-WebRequest`, which has no `-s`/`-X`/`-d`. The upload step calls `curl.exe` explicitly.

### 4.1 Sign in

```bash
TOKEN=$(curl -fsS --max-time 10 -X POST "$BASE/auth/login" -H 'Content-Type: application/json' \
  -d '{"email":"op1@example.com","password":"ChangeMe!123"}' | jq -er .access_token) \
  && echo "token_len=${#TOKEN}" || fail "login refused — see Errors below"
```

```powershell
$Db = (Invoke-RestMethod -TimeoutSec 5 "$Base/health").database   # diagnostic only, never written to evidence
try { $Login = Invoke-RestMethod -Method Post -Uri "$Base/auth/login" -ContentType "application/json" `
  -Body (@{ email = "op1@example.com"; password = "ChangeMe!123" } | ConvertTo-Json) }
catch { throw "LOGIN FAILED. API database = $Db — Phase 3 wrote the admin to $Dst\data\vlm_annotate.db; if these differ the two processes disagree on VLM_DATA_DIR" }
$Token = $Login.access_token; $H = @{ Authorization = "Bearer $Token" }
"role=$($Login.user.role) type=$($Login.token_type)"
```
**Expect** `role=administrator type=bearer`, non-empty token.
**Errors** `401`/`INVALID_CREDENTIALS` → the throw above names the database the API is reading; if it is not `$Dst\data\vlm_annotate.db`, the API and the CLI disagree on `VLM_DATA_DIR` and the admin was written to the other file. 

### 4.2 Create dataset

```bash
DS_ID=$(curl -fsS --max-time 10 -X POST "$BASE/datasets" -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"name":"P0 validation dataset"}' | jq -er .id) \
  && echo "dataset_id=$DS_ID" || fail "dataset not created"
```

```powershell
$Ds = Invoke-RestMethod -Method Post -Uri "$Base/datasets" -Headers $H -ContentType "application/json" `
  -Body (@{ name = "P0 validation dataset" } | ConvertTo-Json)
"dataset_id=$($Ds.id)"
```
**Expect** HTTP **201**, integer id. **Errors** `401` → token empty, redo 4.1.

### 4.3 Upload a video (> 1 MB, real H.264 so ffmpeg runs)

```bash
FF=$("$PY" -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())")
"$FF" -nostdin -y -v error -f lavfi -i testsrc2=size=1280x720:rate=25 -t 12 -c:v libx264 -pix_fmt yuv420p "$DST/synthetic.mp4"
ls -l "$DST/synthetic.mp4"          # must be > 1 MB
UP=$(curl -sS --max-time 120 -X POST "$BASE/datasets/$DS_ID/videos" \
  -H "Authorization: Bearer $TOKEN" -F "file=@$DST/synthetic.mp4")
echo "$UP" | jq .
echo "$UP" | jq -e '.status == "ready"' >/dev/null || fail "upload not ready — read the response above"
```

```powershell
$FF = & $Py -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())"
$Mp4 = "$Dst/synthetic.mp4"
& $FF -nostdin -y -v error -f lavfi -i "testsrc2=size=1280x720:rate=25" -t 12 -c:v libx264 -pix_fmt yuv420p $Mp4
$body = curl.exe -s -X POST "$Base/datasets/$($Ds.id)/videos" -H "Authorization: Bearer $Token" -F "file=@$Mp4"
$Vid = $body | ConvertFrom-Json
"video_id=$($Vid.id) status=$($Vid.status) size=$($Vid.size_bytes)"
if (-not $Vid.id) { $body; throw "UPLOAD FAILED — fix this before continuing" }
```
**Expect** HTTP **201** with `.status == "ready"` **in the upload response itself** — the probe is synchronous, there is nothing to poll.
**Errors** `415 UNSUPPORTED_VIDEO_EXTENSION` / `UNRECOGNISED_CONTAINER` → not a real MP4. `422 VIDEO_DURATION_OUT_OF_RANGE` → must be 1 s–10 min. `400 There was an error parsing the body` → spool temp not writable, check `<data>/tmp` and antivirus. No JSON at all → `DST`/`$Dst` unset.

### 4.4 Launch a search (mock)

```bash
SR_ID=$(curl -fsS --max-time 10 -X POST "$BASE/datasets/$DS_ID/searches" -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"prompt":"A person stretches.","adapter_name":"mock"}' | jq -er .id) \
  && echo "search_id=$SR_ID" || fail "search not created"
```

```powershell
$Sr = Invoke-RestMethod -Method Post -Uri "$Base/datasets/$($Ds.id)/searches" -Headers $H `
  -ContentType "application/json" `
  -Body (@{ prompt = "A person stretches."; adapter_name = "mock" } | ConvertTo-Json)
"search_id=$($Sr.id) status=$($Sr.status)"
```
**Expect** HTTP **202**, integer id, `queued`. Statuses: `queued, running, done, partial, failed`.
**Errors** already `done` → no `ready` video, back to 4.3.

### 4.5 Wait for the worker — bounded, stops on terminal failure

```bash
deadline=$((SECONDS + 120)); S='{}'; ST=""
while [ "$SECONDS" -lt "$deadline" ]; do
  S=$(curl -fsS --max-time 5 "$BASE/searches/$SR_ID" -H "Authorization: Bearer $TOKEN") || S='{}'
  ST=$(echo "$S" | jq -r '.status // empty')
  case "$ST" in done|failed|partial) break ;; esac
  sleep 1
done
echo "$S" | jq '{status, total_videos, done_videos, failed_videos, candidates_total}'
[ "$ST" = done ] || fail "search ended as '${ST:-no answer}' after the wait — see Errors below"
```

```powershell
$deadline = (Get-Date).AddMinutes(2); $S = $null
do {
  try { $S = Invoke-RestMethod -TimeoutSec 5 -Uri "$Base/searches/$($Sr.id)" -Headers $H } catch { }
  Start-Sleep -Seconds 2
} until ($S.status -in @("done","partial","failed") -or (Get-Date) -gt $deadline)
"search status=$($S.status) done=$($S.done_videos) candidates=$($S.candidates_total)"
if ($S.status -ne "done") { throw "SEARCH ENDED AS '$($S.status)' — see Errors below" }
```
**Expect** `done`, `done_videos=1`, `failed_videos=0`, 3–6 candidates, each labelled `MOCK PROPOSAL — no video pixels were analysed`.
**Errors** still `queued`/`running` at the deadline → worker not processing, read `<data>/logs/worker.log`, keep one worker, `stop` + `start --detach`. `done=0` → no `ready` video, back to 4.3. `partial` → the video finished with failures, read the worker log.

### 4.6 List candidates

```bash
CAND=$(curl -fsS --max-time 10 "$BASE/searches/$SR_ID/candidates" -H "Authorization: Bearer $TOKEN")
C_ID=$(echo "$CAND" | jq -er '.[0].id') \
  && echo "candidates=$(echo "$CAND" | jq length) first_id=$C_ID" || fail "NO CANDIDATES"
```

```powershell
$Resp  = Invoke-RestMethod -Uri "$Base/searches/$($Sr.id)/candidates" -Headers $H
$Cands = @($Resp | ForEach-Object { $_ })     # flatten: PS 5.1 hands back a JSON array as ONE object
if ($Cands.Count -lt 1) { throw "NO CANDIDATES — the search produced nothing" }
$Cid = [int]$Cands[0].id
"candidates=$($Cands.Count) first_id=$Cid state=$($Cands[0].review_state)"
```
**Expect** non-empty array, `.review_state == "unreviewed"`. Filters: `review_state`, `verdict`, `limit` (1–1000, default 200), `offset`.
**Errors** `NO CANDIDATES` → back to 4.5. `401` → token expired, redo 4.1.

### 4.7 Review one candidate

```bash
curl -fsS --max-time 10 -X PUT "$BASE/candidates/$C_ID/annotation" -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"verdict":"true_positive","note":"P0 smoke","reviewer":"Operator One"}' \
  | jq -e '.review_state == "reviewed" and .review_version >= 1' >/dev/null \
  && echo "review ok" || fail "review not saved"
```

```powershell
$Rev = Invoke-RestMethod -Method Put -Uri "$Base/candidates/$Cid/annotation" -Headers $H `
  -ContentType "application/json" `
  -Body (@{ verdict = "true_positive"; note = "P0 smoke"; reviewer = "Operator One" } | ConvertTo-Json)
"review_state=$($Rev.review_state) verdict=$($Rev.annotation.verdict) version=$($Rev.review_version)"
```
**Expect** HTTP **200**, `review_state=reviewed`, `version >= 1`. Verdicts `true_positive` / `false_positive`; the optional `corrected_*_seconds` are set together, `>= 0`, `end > start`.
**Errors** `405` → `C_ID`/`$Cid` empty, redo 4.6. `422 int_parsing` with `"input":"6 7 8 9 10"` → redo 4.6.

### 4.8 Export the dataset — bounded, stops on `failed`

```bash
EXP_ID=$(curl -fsS --max-time 10 -X POST "$BASE/datasets/$DS_ID/exports" -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"include_unreviewed":false}' | jq -er .export.id) \
  || fail "export not created — see Errors below"
deadline=$((SECONDS + 180)); E='{}'; EST=""
while [ -n "$EXP_ID" ] && [ "$SECONDS" -lt "$deadline" ]; do
  E=$(curl -fsS --max-time 5 "$BASE/exports/$EXP_ID" -H "Authorization: Bearer $TOKEN") || E='{}'
  EST=$(echo "$E" | jq -r '.status // empty')
  case "$EST" in ready|failed) break ;; esac
  sleep 1
done
echo "$E" | jq '{status, has_file, item_count, size_bytes, error_message}'
[ "$EST" = ready ] || fail "export ended as '${EST:-no answer}' — read error_message above"
```

```powershell
$Exp = Invoke-RestMethod -Method Post -Uri "$Base/datasets/$($Ds.id)/exports" -Headers $H `
  -ContentType "application/json" -Body (@{ include_unreviewed = $false } | ConvertTo-Json)
$Eid = $Exp.export.id; $deadline = (Get-Date).AddMinutes(3); $E = $null
do {
  try { $E = Invoke-RestMethod -TimeoutSec 5 -Uri "$Base/exports/$Eid" -Headers $H } catch { }
  Start-Sleep -Seconds 2
} until ($E.status -in @("ready","failed") -or (Get-Date) -gt $deadline)
"export status=$($E.status) has_file=$($E.has_file) items=$($E.item_count)"
if ($E.status -ne "ready") { throw "EXPORT $($E.status): $($E.error_message)" }
```
**Expect** HTTP **202**, then `ready`, `has_file=true`, `item_count >= 1`.
**Errors** `409 EMPTY_DATASET` → nothing reviewed, redo 4.7. `status=failed` → read `error_message`.

### 4.9 Download, inspect, write the smoke log

**This file is hand-written on both platforms (§2 — read it before you start).** Windows: the block
below writes `4.1`–`4.9`, you type the header and `0`–`3`. macOS: you type the whole file.

```bash
rm -f "$EV/export.zip.part" "$EV/export-archive.txt"      # a retry must never list an older ZIP
if curl -fsS --max-time 60 -o "$EV/export.zip.part" "$BASE/exports/$EXP_ID/download" -H "Authorization: Bearer $TOKEN" \
   && unzip -tq "$EV/export.zip.part" >/dev/null; then
  mv -f "$EV/export.zip.part" "$EV/export.zip"; ls -l "$EV/export.zip"
  unzip -Z1 "$EV/export.zip" | tee "$EV/export-archive.txt"   # bare names, same format as PowerShell
else rm -f "$EV/export.zip.part"; fail "download refused or ZIP corrupt — see Errors below"; fi
```

```powershell
$Zip = "$Ev/export.zip"
Remove-Item "$Zip.part","$Ev\export-archive.txt" -Force -ErrorAction SilentlyContinue   # a retry must never list an older ZIP
Invoke-WebRequest -TimeoutSec 60 -Uri "$Base/exports/$Eid/download" -Headers $H -OutFile "$Zip.part"
Add-Type -AssemblyName System.IO.Compression.FileSystem
$arc   = [IO.Compression.ZipFile]::OpenRead("$Zip.part")     # validates the NEW download, not the old zip
$names = @($arc.Entries | ForEach-Object { $_.FullName })
$arc.Dispose()
Move-Item "$Zip.part" $Zip -Force
$names | Out-Utf8 "$Ev\export-archive.txt"
"manifest=$(($names -contains 'manifest.json')) labels=$(($names -contains 'labels.csv')) clips=$(@($names -match '^clips/').Count)"
@(
  "# P0 smoke | $(Get-Date -Format s) | HEAD $($HeadSha.Substring(0,7)) | Windows"
  "4.1 login   -> role=$($Login.user.role) type=$($Login.token_type)"
  "4.2 dataset -> id=$($Ds.id)"
  "4.3 upload  -> id=$($Vid.id) status=$($Vid.status) size=$($Vid.size_bytes)"
  "4.4 search  -> id=$($Sr.id) status=$($Sr.status)"
  "4.5 worker  -> status=$($S.status) done=$($S.done_videos) candidates=$($S.candidates_total)"
  "4.6 list    -> candidates=$($Cands.Count) first_id=$($Cid) state=$($Cands[0].review_state)"
  "4.7 review  -> state=$($Rev.review_state) verdict=$($Rev.annotation.verdict) version=$($Rev.review_version)"
  "4.8 export  -> status=$($E.status) items=$($E.item_count) size=$($E.size_bytes)"
  "4.9 zip     -> manifest=$(($names -contains 'manifest.json')) labels=$(($names -contains 'labels.csv')) clips=$(@($names -match '^clips/').Count)"
) | Out-Utf8 "$Ev\smoke-results.txt"
```
**Expect** `manifest=True`, `labels=True`, `clips>=1`; `export-archive.txt` lists `manifest.json`, `labels.csv`, `clips/…`.
**Errors** `Unable to find type [IO.Compression.ZipFile]` → the `Add-Type` line above was skipped, run it first. 0-byte or missing zip, or `download refused or ZIP corrupt` → the download was refused (check for `409`) or cut short, re-run 4.8. Both platforms delete the old `export-archive.txt` first and read the new `.part` file, so a failed retry leaves no stale listing and `export.zip` keeps its previous contents.

## 8. Phase 5 — Tests and lint

```bash
cd "$DST"
"$PY" -m pytest -q backend 2>&1 | tee "$EV/pytest.txt" || fail "pytest failed — keep pytest.txt as is"
"$PY" -m ruff check backend/app backend/tests 2>&1 | tee "$EV/ruff.txt" || fail "ruff is not clean — read ruff.txt"
```

```powershell
Set-Location "$Dst"
& $Py -m pytest -q backend 2>&1 | ForEach-Object { "$_" } | Out-Utf8 "$Ev\pytest.txt"
if ($LASTEXITCODE -ne 0) { throw "pytest failed — keep pytest.txt as is" }
& $Py -m ruff check --no-cache backend\app backend\tests 2>&1 | ForEach-Object { "$_" } | Out-Utf8 "$Ev\ruff.txt"
if ($LASTEXITCODE -ne 0) { throw "ruff is not clean — read $Ev\ruff.txt" }
```
**Expect** pytest exits `0` with **`0 failed`**; ruff prints `All checks passed!`.
**Errors** any failure → record it verbatim in `pytest.txt`; do not "accept" it and do not patch another owner's tests during validation. The 4 skips are expected — the live Gemini tests (`test_prompt_refinement.py:128`, `:142`) need `GEMINI_API_KEY`; skipping is fine, failing is not.

Pass criterion is `0 failed`, **not** a fixed pass count — the suite grows. What must match between
operators on the same `RC_SHA` is the count per outcome (whatever the suite reports, with 0 failed) and the set of
skipped tests — not the duration at the end of the summary line, which depends on the machine.

## 9. Finish — move the evidence into the repo

**First, stop the app and leave `RC_SHA`.** The clone is still on a detached `HEAD` at `RC_SHA`, which
is not where the evidence is committed and may predate the `.gitignore` rules below. Switch to
`EV_BRANCH` / `$EvBranch` (§1); the untracked `evidence/` folder comes along.

**Then file the evidence.** The clone root holds `synthetic.mp4` (§4.3), `evidence/export.zip` (§4.9)
and the SQLite database — none of them belong in the repository. The `.gitignore` must contain these
four lines:

```gitignore
/evidence/
/synthetic.mp4
release-validation/**/export.zip
release-validation/**/*.db
```

Step 1 — stop the app, switch to the evidence branch and bring it up to date:

```bash
cd "$DST"
scripts/vlm.sh stop
git switch "$EV_BRANCH" && git pull --ff-only || fail "cannot switch to or update $EV_BRANCH — read the git message"
```

```powershell
Set-Location $Dst
powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 stop
git switch $EvBranch; if ($LASTEXITCODE -eq 0) { git pull --ff-only }
if ($LASTEXITCODE -ne 0) { throw "cannot switch to or update $EvBranch — read the git message" }
```

Step 2 — check **and** file in one block. It re-checks the branch, the four `.gitignore` rules and the
seven evidence files, and moves nothing unless all of them pass; it then stages **only** those seven
files by name, so `export.zip` cannot be staged even if a rule were missing. Name the folder
`operatorN-<os>-<first 8 of RC_SHA>`:

```bash
RUN="release-validation/operator2-mac-${RC_SHA:0:8}"    # ← SET: your operator number and OS
cd "$DST"; BR="$(git branch --show-current)"; MISSING=""
for r in '/evidence/' '/synthetic.mp4' 'release-validation/**/export.zip' 'release-validation/**/*.db'; do
  grep -qxF "$r" .gitignore || MISSING="$MISSING .gitignore:$r"
done
for f in sha.txt alembic-current.txt health.json smoke-results.txt export-archive.txt pytest.txt ruff.txt; do
  [ -s "$EV/$f" ] || MISSING="$MISSING evidence/$f"
done
if [ "$BR" != "$EV_BRANCH" ]; then fail "on '$BR', not $EV_BRANCH — run step 1"
elif [ -n "$MISSING" ]; then fail "missing:$MISSING"
elif [ -e "$RUN" ]; then fail "$RUN already exists — pick another name"
else
  mv "$EV" "$RUN"
  for f in sha.txt alembic-current.txt health.json smoke-results.txt export-archive.txt pytest.txt ruff.txt; do
    git add -- "$RUN/$f"
  done
  git status --short                                    # seven 'A' lines; export.zip must NOT appear
fi
```

```powershell
$Run = "release-validation\operator3-win-$($RcSha.Substring(0,8))"   # ← SET: your operator number and OS
Set-Location $Dst; $Branch = "$(git branch --show-current)".Trim()
$Files = 'sha.txt','alembic-current.txt','health.json','smoke-results.txt','export-archive.txt','pytest.txt','ruff.txt'
$Missing = @(foreach ($r in '/evidence/','/synthetic.mp4','release-validation/**/export.zip','release-validation/**/*.db') {
  if (-not (Select-String -Path .gitignore -SimpleMatch -Pattern $r -Quiet)) { ".gitignore:$r" } })
$Missing += @($Files | Where-Object { -not (Test-Path (Join-Path $Ev $_)) } | ForEach-Object { "evidence/$_" })
if ($Branch -ne $EvBranch) { throw "on '$Branch', not $EvBranch — run step 1" } elseif ($Missing) { throw "missing: $($Missing -join ' ')" } elseif (Test-Path $Run) { throw "$Run already exists — pick another name" } else {
  Move-Item $Ev $Run
  foreach ($f in $Files) { git add -- (Join-Path $Run $f) }
  git status --short                                    # seven 'A' lines; export.zip must NOT appear
}
```
**Expect** exactly seven `A` lines (`sha.txt`, `alembic-current.txt`, `health.json`, `smoke-results.txt`,
`export-archive.txt`, `pytest.txt`, `ruff.txt`); `export.zip`, `synthetic.mp4` and any `.db` absent
from `git status` (`git status --short --ignored` shows them as `!!`). Commit on `EV_BRANCH` and push it.
**Errors** `missing: evidence/smoke-results.txt` → §4.9 was not finished (Windows' block writes it; on macOS you type it, §2). `missing: .gitignore:…`
→ add the rule, commit it, re-run step 2. `on '…', not …` → step 1 failed. `git switch` refused → a
tracked file was modified during the run: `git status`, then `git stash` it (never commit it with the
evidence). `mv` into an existing folder would **nest** it (`operator1/evidence/`) — that is what the
folder guard prevents.

One folder = one run; a later date gets a dated folder, and an existing folder is never topped up
from a different clone or commit.

## 10. Edge cases

| Symptom | Cause | Fix |
| --- | --- | --- |
| `Running:` printed but `/health` empty | foreign process holds port 8000 | read `data/logs/api.log`, `lsof -i :8000` / `netstat -ano \| findstr :8000`, `stop` + `start --detach` |
| `alembic current` is not the head | wrong `RC_SHA` or stale DB | `git rev-parse HEAD` must equal `RC_SHA`; else delete `data/vlm_annotate.db`, re-run Phase 1 |
| `upgrade head` fails after the API started | tables exist without `alembic_version` | stop API + worker, delete the DB, re-run Phase 1 |
| Search stuck `queued`/`running` | worker not processing, or two workers | read `data/logs/worker.log`, keep one worker, `stop` + `start --detach` |
| `done=0`, then `405`, then `409 EMPTY_DATASET` | no `ready` video, so the candidate list stayed empty | fix 4.3 and re-run from there — do not patch 4.6–4.8 |
| `Table already exists` at startup | `VLM_AUTO_CREATE_SCHEMA=true` on a non-Alembic DB | **report as a bug** |

## 11. Open follow-up

- `VLM_AUTO_CREATE_SCHEMA=true` as the shipped default can silently bypass Alembic; consider skipping
  `create_all` when the DB has tables but no `alembic_version` row.
- The launcher's `--detach` probe accepts *any* HTTP answer on port 8000, so a foreign process makes it
  report `Running:` with our API dead. It should confirm the pid it started is alive *and* that the
  health body is ours. Until then the Phase 3 poll is the real check.
