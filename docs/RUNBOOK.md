# P0 Release-Candidate Validation Runbook

**Objective.** Prove that a *fresh clone* of the repository installs cleanly, migrates
the database to head, boots the API and the worker, and completes the full
dataset-scoped workflow (upload → search → review → export) end to end. Then a
second operator repeats it on a different machine and the results are diffed.

**Scope.** Mock adapter only. `VLM_AUTH_REQUIRED=false`, `VLM_API_TOKEN` unset,
`VLM_AUTO_CREATE_SCHEMA=true` (dev convenience — the migration is still run by the
launcher first). No GPU, no real inference, no `video_grounding`.

Everything below was verified against the code on disk on 2026-12-10 (migration
head `f3c8b1a6d4e2`, 11 migration files, dataset-scoped routes). The commands must
be run by a human operator — they cannot be run by the agent.

## Conventions

| Placeholder | Meaning                                                                                                        |
| ----------- | -------------------------------------------------------------------------------------------------------------- |
| `<REPO>`    | the upstream repository URL (or local path) to clone from                                                      |
| `<DST>`     | the clean clone destination directory, e.g. `~/clean-install-test` (Unix) or `C:\clean-install-test` (Windows) |
| `PY`        | the venv python — `.venv/bin/python` (Unix) or `..\.venv\Scripts\python.exe` (Windows)                         |
| `<EV>`      | the evidence folder — **you choose the name**. The commands use `evidence` in the clone root; set `EV` (bash) / `$Ev` (PowerShell) once and every step writes there. Rename or move the folder afterwards as you like — the files keep their names |

Every phase is shown for both **macOS / Linux (bash)** and **Windows (PowerShell)**.
The HTTP smoke in Phase 4 has **two separate variants** — they are not interchangeable:

| Platform | Where | Needs |
|---|---|---|
| macOS / Linux | §4.1–4.9 (bash, `curl` + `jq`) | `jq` (`brew install jq` / `apt-get install jq`) |
| Windows | §4.10 (PowerShell, `Invoke-RestMethod`) — steps W4.1–W4.9, one per bash step | nothing beyond PowerShell 5.1+ |

> **Windows: use `Invoke-RestMethod`, not `curl`.** In PowerShell `curl` is an alias
> for `Invoke-WebRequest`, which has no `-s`/`-X`/`-d` flags — it silently drops the
> URL and then prompts `Supply values for the following parameters: Uri:`.
> `Invoke-RestMethod` parses the JSON response into an object directly, so no `jq`
> and no hand-escaped JSON bodies are needed.

---

## Evidence to save — read this first

Every phase produces something you must save. Put all of it in **one folder whose name
you choose** — set `EV` (bash) or `$Ev` (PowerShell) once in Phase 0 and reuse it in every
later step. The commands below use `evidence`, created in the clone root; change that one
line to any name you like, or rename/move the folder after the run — nothing outside that
variable depends on it. **Each phase's command writes its file into that folder for you**
(`tee`, `Out-File` / `Set-Content`, `curl -o`, or a transcript) — you never copy-paste
output by hand. Save each file **at the end of the phase that produces it** — do not defer to the end of the run: the
shell variables and the scrollback are gone next session, and without these files the run
cannot be diffed with Operator 2.

Use a path for `EV` that works from where the phase runs: Phase 0 sets it in the clone root
and writes `sha.txt` there; Phase 1 and Phase 5 run from `backend/`, so they prefix the
folder with `../`. If you prefer, set `EV` to an absolute path instead and drop the `../`.

| File                     | Phase        | What it is                                                                      |
| ------------------------ | ------------ | ------------------------------------------------------------------------------- |
| `sha.txt`                | 0            | `git rev-parse HEAD` output — the exact commit tested                           |
| `alembic-current.txt`    | 1            | `alembic current` output — must show `f3c8b1a6d4e2 (head)`                      |
| `health.json`            | 3            | `/api/v1/health` body — `adapter` must be `"mock"`                              |
| `export.zip`             | 4.9 / W4.9   | the downloaded archive                                                          |
| `pytest.txt`, `ruff.txt` | 5 (optional) | test and lint output                                                            |

Then hand the **same runbook** to Operator 2 on a different machine (ideally the other
OS). Diff: migration head, `health.json` (`adapter`, `database` path, `version`), pytest
result (276 collected / 268 passed / 4 skipped / 4 known failures — identical set, see
Phase 5a), smoke status (green), and the export archive structure.

---

## Phase 0 — Clone and fingerprint

```bash
git clone <REPO> <DST>
cd <DST>
EV=your choice     # ← your choice: any folder name different from the existing one eg. release-validation/operator2. Created in the clone root; rename/move it later if you like
mkdir -p "$EV"
git rev-parse HEAD | tee "$EV/sha.txt"
```

**Windows:**

```powershell
git clone <REPO> <DST>
cd <DST>
$Ev = "your choice"     # ← your choice: any folder name different from the existing one eg. release-validation/operator2. Created in the clone root; rename/move it later if you like
New-Item -ItemType Directory -Force $Ev | Out-Null
git rev-parse HEAD | Tee-Object -FilePath "$Ev/sha.txt"
```

**Assert (before touching anything).** Run the four checks for your OS; each must print
the expected value. Stop and report if any fails.

| #   | Check                 | macOS / Linux                                                                             | Windows                                                                          | Expect                                         |
| --- | --------------------- | ----------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- | ---------------------------------------------- |
| 1   | `.env.example` exists | `test -f .env.example && echo ok`                                                         | `Test-Path .env.example`                                                         | `ok` / `True` — **release blocker if missing** |
| 2   | migration file count  | `ls backend/alembic/versions/*.py \| wc -l`                                               | `(Get-ChildItem backend\alembic\versions\*.py).Count`                            | `11`                                           |
| 3   | head migration file   | `test -f backend/alembic/versions/f3c8b1a6d4e2_review_owner_fk_and_version.py && echo ok` | `Test-Path backend\alembic\versions\f3c8b1a6d4e2_review_owner_fk_and_version.py` | `ok` / `True`                                  |
| 4   | launcher scripts      | `test -f scripts/setup.sh -a -f scripts/vlm.sh && echo ok`                                | `(Test-Path scripts\setup.ps1) -and (Test-Path scripts\vlm.ps1)`                 | `ok` / `True`                                  |

The count plus the head filename together prove the clone carries the whole chain
ending at `f3c8b1a6d4e2`; a short count or a missing head file means a stale or
partial checkout, and every later phase would then build on the wrong schema.

**Save the output:** the `git rev-parse HEAD` line above already wrote `sha.txt` into
your `EV` folder — keep it.

> **Do not start the API before running setup.** The setup script warns that an
> API started on an empty DB (via `VLM_AUTO_CREATE_SCHEMA=true`) creates tables
> *without* Alembic's `alembic_version` row, which makes the later `alembic
> upgrade head` fail. Fresh clone → run setup first → *then* start the API.

---

## Phase 1 — Setup (install + migrate)

**macOS / Linux:**

```bash
cd <DST>
bash scripts/setup.sh            # or: SKIP_FRONTEND=1 bash scripts/setup.sh
cd <DST>/backend
.venv/bin/python -m alembic current | tee "../$EV/alembic-current.txt"
```

**Windows:**

```powershell
cd <DST>
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1    # or add -SkipFrontend
cd <DST>\backend
$out = & ..\.venv\Scripts\python.exe -m alembic current 2>&1 | ForEach-Object { "$_" }
$out | Out-File -Encoding utf8 "..\$Ev\alembic-current.txt"
```

> `| ForEach-Object { "$_" }` is not decoration. In Windows PowerShell 5.1 every line
> a native command writes to *stderr* becomes an `ErrorRecord`, and `Out-File` then
> writes it as the multi-line block
> `... : INFO [alembic.runtime.migration] ... At line:1 char:8 + CategoryInfo ...`.
> Alembic logs its INFO lines to stderr, so without this the file is unreadable and the
> red `NativeCommandError` fills your console. `"$_"` flattens each record back to its
> plain text line. (PowerShell 7 does not need it.)

Expected setup exit code `0`. Use `SKIP_FRONTEND=1` / `-SkipFrontend` if the UI
build is irrelevant to this pass — the API health and dataset smoke do not need it.

**Assert the DB is at head** (both platforms): `alembic current` prints
`f3c8b1a6d4e2 (head)`, and the DB file now exists at `<DST>/data/vlm_annotate.db`.

**Save the output:** the `tee` / `Out-File` above already wrote it to
`alembic-current.txt` in your `EV` folder — just confirm the file exists.

---

## Phase 2 — Prove migration reversibility

```bash
cd <DST>/backend
PY -m alembic downgrade -1
PY -m alembic current     # expect the revision just before head
PY -m alembic upgrade head
PY -m alembic current     # expect f3c8b1a6d4e2 (head)
```

(`PY` = `.venv/bin/python` on Unix, `..\.venv\Scripts\python.exe` on Windows — run
from `backend/`.) All four commands exit `0`, proving the head migration is downgradable.

---

## Phase 3 — Create admin, start API + worker

`admin` applies migrations first, then prompts for email, name and password. Answer with:

```text
Email:    op1@example.com
Name:     Operator One
Password: ChangeMe!123
```

(`Password:` is asked twice — the second time it must match.)

**macOS / Linux:**

```bash
cd <DST>
scripts/vlm.sh admin
scripts/vlm.sh start --detach
```

**Windows:**

```powershell
cd <DST>
powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 admin
powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 start -Detach
```

`admin` prints `Created administrator op1@example.com`. `start --detach`/`-Detach`
prints `Running: http://127.0.0.1:8000` plus the log paths, and exits `0`.

**Assert health (public, no token needed):**

macOS / Linux:

```bash
curl -s http://127.0.0.1:8000/api/v1/health | tee "$EV/health.json"
```

Windows:

```powershell
$Health = Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
$Health | ConvertTo-Json | Set-Content "$Ev\health.json" -Encoding utf8   # UTF-8 so it diffs
$Health | ConvertTo-Json                                                  # same body on screen
```

`Invoke-RestMethod` already returns a parsed object; `ConvertTo-Json` just prints it in
the same shape as the `curl` output below. Both must satisfy the same assertions.

Expected JSON (field names exact — `HealthOut`):

```json
{
  "status": "ok",
  "app": "...",
  "version": "...",
  "environment": "development",
  "database": "sqlite:///...vlm_annotate.db",
  "adapter": "mock"
}
```

`adapter` must be `"mock"`.

**Save the output:** the `tee` / `Set-Content` above already wrote the body to
`health.json` in your `EV` folder — just eyeball the file (it must start with `{`).

---

## Phase 4 — Dataset-scoped end-to-end smoke

> **Windows: skip §4.1–4.9 entirely and run [§4.10](#410-windows--powershell-steps-one-per-macos-step) instead.**
> The steps below are bash (`TOKEN=$(…)`, `until [ … ]`, `jq`) and will not run in
> PowerShell. §4.10 performs the same nine requests as nine **separate** PowerShell
> steps, one per bash step, each with its own assertion — so a failure stops at the
> step that failed instead of cascading through the rest of the run.
Every request except `/health` carries `Authorization: Bearer $TOKEN`. Record the
actual responses.


### 4.1 Sign in

```bash
TOKEN=$(curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"op1@example.com","password":"ChangeMe!123"}' \
  | jq -r .access_token)
```

Expect: `$TOKEN` non-empty; `jq -r .user.role` = `"administrator"`; `.token_type` = `"bearer"`.

### 4.2 Create dataset

```bash
DS_ID=$(curl -s -X POST http://127.0.0.1:8000/api/v1/datasets \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"P0 validation dataset"}' | jq -r .id)
```

Expect HTTP **201**, `$DS_ID` an integer. (`DatasetCreate`: `name` required 1–200,
`description` optional.)

### 4.3 Upload a video (must be > 1 MB, real H.264 to exercise ffmpeg)

Synthesise one with the bundled `imageio-ffmpeg` binary if no fixture exists:

```bash
FF=$(<DST>/venv-python -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())")
"$FF" -y -v error -f lavfi -i testsrc2=size=1280x720:rate=25 -t 12 -c:v libx264 -pix_fmt yuv420p <DST>/synthetic.mp4
```

(`<DST>/venv-python` = `.venv/bin/python` on Unix, `.venv\Scripts\python.exe` on
Windows.) Upload:

```bash
curl -s -X POST "http://127.0.0.1:8000/api/v1/datasets/$DS_ID/videos" \
  -H "Authorization: Bearer $TOKEN" -F "file=@<DST>/synthetic.mp4" | jq .
```

Expect HTTP **201**, `.status -eq "uploaded"` (then transitions to `"ready"` after
probing). `VideoOut` fields: `id, project_id, dataset_id, original_filename,
content_type, size_bytes, checksum_sha256, duration_seconds, width, height, fps,
status, error_message, created_at`.

> A bare HTTP 400 `"There was an error parsing the body"` here is the spool-temp
> failure — the launcher already redirects the temp dir into `<data>/tmp`; if it
> recurs, check `<data>/tmp` is writable and not watched by antivirus.

### 4.4 Launch a search (mock)

```bash
SR_ID=$(curl -s -X POST "http://127.0.0.1:8000/api/v1/datasets/$DS_ID/searches" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"prompt":"A person stretches.","adapter_name":"mock"}' | jq -r .id)
```

Expect HTTP **202**, `$SR_ID` an integer, initial `.status = "queued"`.
`SearchDetailOut` = `SearchOut` + `videos: list[SearchVideoOut]`.
Search statuses: `queued, running, done, partial, failed`.

### 4.5 Wait for the worker to settle the search

The worker runs `app.worker --loop` (started by the launcher). Poll:

```bash
until [ "$(curl -s "http://127.0.0.1:8000/api/v1/searches/$SR_ID" -H "Authorization: Bearer $TOKEN" | jq -r .status)" = "done" ]; do
  sleep 1
done
```

Expect `.done_videos -eq 1`, `.candidates_total -ge 1`. The **mock** adapter is
deterministic (seed `vlm-annotate-mock-v1`) and produces 3–6 candidates for a 12 s
video, each labelled `MOCK PROPOSAL — no video pixels were analysed`.

> If the search never leaves `queued/running`, the worker is not processing: read
> `<data>/logs/worker.log`, confirm only one worker is running, restart with
> `stop` then `start --detach`.

### 4.6 List candidates

```bash
curl -s "http://127.0.0.1:8000/api/v1/searches/$SR_ID/candidates" \
  -H "Authorization: Bearer $TOKEN" | jq .
```

Expect a non-empty array of `CandidateOut` (`id, job_id, search_id, video_id,
action_id, start_seconds, end_seconds, preview_start_seconds, preview_end_seconds,
rank, score, model_notes, clip_status, clip_error, review_state, review_version,
annotation`). `.review_state -eq "unreviewed"`. Query params available:
`review_state`, `verdict`, `limit` (1–1000, default 200), `offset`.

### 4.7 Review (annotate) one candidate

```bash
C_ID=$(curl -s "http://127.0.0.1:8000/api/v1/searches/$SR_ID/candidates" \
  -H "Authorization: Bearer $TOKEN" | jq -r '.[0].id')
curl -s -X PUT "http://127.0.0.1:8000/api/v1/candidates/$C_ID/annotation" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"verdict":"true_positive","corrected_start_seconds":null,"corrected_end_seconds":null,"note":"P0 smoke","reviewer":"Operator One"}' \
  | jq -e '.review_state == "reviewed" and .annotation.verdict == "true_positive" and .review_version >= 1' >/dev/null
```

Expect HTTP **200**, `.review_state -eq "reviewed"`, `.annotation.verdict -eq
"true_positive"`, `.review_version -ge 1`. Verdicts: `true_positive` |
`false_positive`. `corrected_start_seconds`/`corrected_end_seconds` must be set
*together* (both or neither), `ge 0`, `end > start`.

### 4.8 Export the dataset

```bash
EXP_ID=$(curl -s -X POST "http://127.0.0.1:8000/api/v1/datasets/$DS_ID/exports" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"include_unreviewed":false}' | jq -r .export.id)
```

Expect HTTP **202**, `$EXP_ID` an integer. (`ExportCreated` = `{export: ExportOut,
job: JobOut}`.) Poll until ready:

```bash
until [ "$(curl -s "http://127.0.0.1:8000/api/v1/exports/$EXP_ID" -H "Authorization: Bearer $TOKEN" | jq -r .status)" = "ready" ]; do
  sleep 1
done
```

Expect `.status -eq "ready"`, `.has_file -eq true`, `.item_count -ge 1`.

### 4.9 Download and inspect the archive

```bash
curl -s -o "$EV/export.zip" "http://127.0.0.1:8000/api/v1/exports/$EXP_ID/download" \
  -H "Authorization: Bearer $TOKEN"
unzip -l "$EV/export.zip"     # macOS / Linux
```

(Windows: `tar -tf "$Ev\export.zip"`, or PowerShell's `[System.IO.Compression.ZipFile]::OpenRead(...)`.)

Assert the archive contains `manifest.json`, `labels.csv`, and at least one entry
under `clips/`. The download filename is
`vlm-annotate-dataset-<dataset_id>-<timestamp>.zip`.

**Save the output:** the `curl -o` above wrote `export.zip` straight into your `EV` folder
— keep it there (`ls -l "$EV/export.zip"`; a 0-byte file means the download was refused,
check for a `409`).

---

### 4.10 Windows — PowerShell steps, one per macOS step

Run these **one at a time** in one PowerShell session so the variables persist. Each
step shows the command, the expected output, and the errors to expect. Stop at the
first step that does not match.

Set these first, in **every** new shell:

```powershell
$Base = "http://127.0.0.1:8000/api/v1"
$Dst  = "C:\Users\op\clean-install-test" # ←change to YOUR clone path, no angle brackets
$Ev   = "$Dst/your choice"         # ← the SAME folder name you chose in Phase 0 eg. release-validation/operator2
```

If `$Ev` is still set from Phase 0, skip that line — it is the same folder. Everything
W4.9 writes goes there. 

#### W4.1 — Sign in

```powershell
$Login = Invoke-RestMethod -Method Post -Uri "$Base/auth/login" -ContentType "application/json" `
           -Body (@{ email = "op1@example.com"; password = "ChangeMe!123" } | ConvertTo-Json)
$Token = $Login.access_token
$H = @{ Authorization = "Bearer $Token" }
"role=$($Login.user.role) type=$($Login.token_type)"
```

**Expect:** `role=administrator type=bearer`

**Errors:** `401` → no such admin or wrong password; redo Phase 3.

#### W4.2 — Create dataset

```powershell
$Ds = Invoke-RestMethod -Method Post -Uri "$Base/datasets" -Headers $H -ContentType "application/json" `
        -Body (@{ name = "P0 validation dataset" } | ConvertTo-Json)
"dataset_id=$($Ds.id)"
```

**Expect:** `dataset_id=1` (HTTP 201)

**Errors:** `401` → `$Token` empty, redo W4.1.

#### W4.3a — Synthesise the fixture (skip if you have a real > 1 MB H.264 file)

```powershell
$FF  = & "$Dst/.venv/Scripts/python.exe" -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())"
$Mp4 = "$Dst/synthetic.mp4"
& $FF -y -v error -f lavfi -i "testsrc2=size=1280x720:rate=25" -t 12 -c:v libx264 -pix_fmt yuv420p $Mp4
Get-Item -LiteralPath $Mp4 | Select-Object FullName, Length
```

**Expect:** a `Length` above `1048576` and no ffmpeg output.

**Errors:** empty `$FF` → venv broken; run
`"$Dst/.venv/Scripts/python.exe" -c "import imageio_ffmpeg"` and check.

#### W4.3b — Upload it

```powershell
$body = curl.exe -s -X POST "$Base/datasets/$($Ds.id)/videos" `
          -H "Authorization: Bearer $Token" -F "file=@$Mp4"
$Vid = $body | ConvertFrom-Json
"video_id=$($Vid.id) status=$($Vid.status) size=$($Vid.size_bytes) dur=$($Vid.duration_seconds)"
if (-not $Vid.id) { $body; throw "UPLOAD FAILED - fix this before continuing" }
```

**Expect:** `video_id=1 status=ready size=… dur=12.0`

**Errors** (the `throw` prints the raw `$body`):

| `code` | Fix |
|---|---|
| `404 NOT_FOUND` | wrong `$Ds.id` |
| `415 UNSUPPORTED_VIDEO_EXTENSION` / `UNRECOGNISED_CONTAINER` / `CONTAINER_MISMATCH` | not a real MP4 |
| `422 VIDEO_DURATION_OUT_OF_RANGE` | must be 1 s – 10 min |
| `413 UPLOAD_TOO_LARGE` | over 2 GiB |
| `400 STORAGE_ERROR` | `<data>/tmp` not writable |
| no JSON at all | `$Mp4` does not exist — `$Dst` not set |

Optional cross-check:

```powershell
$vids = Invoke-RestMethod -Uri "$Base/datasets/$($Ds.id)/videos" -Headers $H
"count=$($vids.Count)"
$vids | ConvertTo-Json -Depth 4
```

**Expect:** `count=1` and `"status": "ready"`.

#### W4.4 — Launch a search

```powershell
$Sr = Invoke-RestMethod -Method Post -Uri "$Base/datasets/$($Ds.id)/searches" -Headers $H `
        -ContentType "application/json" `
        -Body (@{ prompt = "A person stretches."; adapter_name = "mock" } | ConvertTo-Json)
"search_id=$($Sr.id) status=$($Sr.status)"
```

**Expect:** `search_id=2 status=queued` (HTTP 202)

**Errors:** `status=done` already → no `ready` video; go back to W4.3b.

#### W4.5 — Wait for the worker

```powershell
$deadline = (Get-Date).AddMinutes(2)
do {
  Start-Sleep -Seconds 2
  $S = Invoke-RestMethod -Uri "$Base/searches/$($Sr.id)" -Headers $H
  "… $($S.status) done=$($S.done_videos) failed=$($S.failed_videos) cand=$($S.candidates_total)"
} until ($S.status -in @("done","partial","failed") -or (Get-Date) -gt $deadline)
"search status=$($S.status) done=$($S.done_videos) candidates=$($S.candidates_total)"
```

**Expect:** `search status=done done=1 candidates=5` (3–6 candidates)

**Errors:** still `queued` at the deadline → worker not running, read
`<data>/logs/worker.log`. `done=0` → no `ready` video, back to W4.3b.

#### W4.6 — List candidates

```powershell
$resp  = Invoke-RestMethod -Uri "$Base/searches/$($Sr.id)/candidates" -Headers $H
$Cands = @($resp)
if ($Cands.Count -lt 1) { throw "NO CANDIDATES — the search produced nothing" }
$Cands | Select-Object -First 3 | Select-Object id, review_state, start_seconds, end_seconds
$Cid = $Cands[0].id
if ($Cid -isnot [int] -and $Cid -isnot [long]) {
  throw "BAD CANDIDATE ID [$Cid] — expected one integer, got a list. Re-run this step."
}
"candidates=$($Cands.Count) first_id=$Cid state=$($Cands[0].review_state)"
```

**Expect:** `candidates=5 first_id=6 state=unreviewed`

**Errors:** `NO CANDIDATES` → the search produced nothing, back to W4.5.
`BAD CANDIDATE ID [6 7 8 9 10]` → re-run this step (do not go on to W4.7).

#### W4.7 — Review one candidate

```powershell
$Rev = Invoke-RestMethod -Method Put -Uri "$Base/candidates/$Cid/annotation" -Headers $H `
         -ContentType "application/json" `
         -Body (@{
             verdict                 = "true_positive"
             corrected_start_seconds = $null
             corrected_end_seconds   = $null
             note                    = "P0 smoke"
             reviewer                = "Operator One"
           } | ConvertTo-Json)
"review_state=$($Rev.review_state) verdict=$($Rev.annotation.verdict) version=$($Rev.review_version)"
```

**Expect:** `review_state=reviewed verdict=true_positive version=1`

**Errors:** `422 int_parsing` with `"input":"6 7 8 9 10"` → re-run W4.6.
`405` → `$Cid` empty, re-run W4.6.

#### W4.8 — Export the dataset

```powershell
$Exp = Invoke-RestMethod -Method Post -Uri "$Base/datasets/$($Ds.id)/exports" -Headers $H `
         -ContentType "application/json" `
         -Body (@{ include_unreviewed = $false } | ConvertTo-Json)
$Eid = $Exp.export.id
"export_id=$Eid status=$($Exp.export.status)"
```

**Expect:** `export_id=1 status=queued` (HTTP 202)

**Errors:** `409 EMPTY_DATASET` → nothing reviewed, redo W4.7.

Then poll:

```powershell
$deadline = (Get-Date).AddMinutes(3)
do {
  Start-Sleep -Seconds 2
  $E = Invoke-RestMethod -Uri "$Base/exports/$Eid" -Headers $H
} until ($E.status -in @("ready","failed") -or (Get-Date) -gt $deadline)
"export status=$($E.status) has_file=$($E.has_file) items=$($E.item_count)"
```

**Expect:** `export status=ready has_file=True items>=1`

**Errors:** `status=failed` → read `error_message` on the same object.

#### W4.9 — Download and inspect the archive

```powershell
$Zip = "$Ev/export.zip"
Invoke-WebRequest -Uri "$Base/exports/$Eid/download" -Headers $H -OutFile $Zip
tar -tf $Zip
```

Or without `tar`:

```powershell
Add-Type -AssemblyName System.IO.Compression.FileSystem
$names = [IO.Compression.ZipFile]::OpenRead($Zip).Entries | ForEach-Object { $_.FullName }
$names
"manifest=$(($names -contains 'manifest.json')) labels=$(($names -contains 'labels.csv')) clips=$(@($names -match '^clips/').Count)"
```

**Expect:** `manifest=True labels=True clips=1` (at least `clips/` and `labels.csv`)

**Errors:** `409 EXPORT_NOT_READY` → W4.8 was not finished; re-poll it.

**Save the output:** `$Zip` already points at `$Ev/export.zip` — keep it. 


---

## Phase 5 — Optional secondary evidence

These are independent, slower checks; run if time permits. You are in `backend/`, hence
`../` — these write straight into your `EV` folder:

```bash
cd <DST>/backend
PY -m pytest -q 2>&1 | tee "../$EV/pytest.txt"    # expect 276 collected; exit 1 is expected — see Phase 5a
PY -m ruff check app tests 2>&1 | tee "../$EV/ruff.txt"    # expect clean
```

```powershell
cd <DST>\backend
..\.venv\Scripts\python.exe -m pytest -q 2>&1 | ForEach-Object { "$_" } | Out-File -Encoding utf8 "..\$Ev\pytest.txt"
..\.venv\Scripts\python.exe -m ruff check --no-cache app tests 2>&1 | ForEach-Object { "$_" } | Out-File -Encoding utf8 "..\$Ev\ruff.txt"
```

(`Out-File -Encoding utf8`, not `Tee-Object`: PowerShell 5.1 writes UTF-16, which makes
the file awkward to diff against Operator 2's. `ForEach-Object { "$_" }` is there for the
same reason as in Phase 1: pytest and ruff write progress/log lines to stderr, and PS 5.1
would otherwise write them into the file as `... : At line:1 char:1 + CategoryInfo` blocks.
To also see the output, `| Tee-Object -Variable o | Out-Null` then
`$o | Out-File -Encoding utf8 <path>`.)

The 4 skips need `GEMINI_API_KEY`. `scripts/smoke_e2e.py` is the *legacy*
project-scoped smoke (26/26, real ffmpeg) — treat it as secondary, not primary.

**Save the output:** the `tee` / `Out-File` above wrote `pytest.txt` / `ruff.txt` into
your `EV` folder — optional, but if you ran them, the files are already there.


---

## Known edge cases and how to classify them

| Symptom | Cause | Action |
|---|---|---|
| `alembic upgrade head` fails after API was started first | tables exist w/o `alembic_version` | stop API/worker, delete `data/vlm_annotate.db` (dev), rerun setup |
| Upload → HTTP 400 `"error parsing the body"` | spool temp not writable | check `<data>/tmp`; antivirus exclusion |
| Search stuck `queued/running` | worker not processing / double worker | read `logs/worker.log`, stop + single `start --detach` |
| Export `409 EXPORT_NOT_READY` | polled before ready | re-poll `GET /exports/{id}` |
| Export fails "no reviewed candidates yet" | exported with `include_unreviewed=false` before reviewing | review ≥1 candidate or set `include_unreviewed:true` |
| `Table already exists` at startup | `VLM_AUTO_CREATE_SCHEMA=true` + pre-existing non-Alembic DB | **report as a bug** — this is the schema-interference edge case |
| `.env.example` missing | packaging gap | **release blocker** — report |
| Windows: `video_id= status=` (empty both) | `$Mp4` did not exist — the bare `<DST>` placeholder was pasted literally, so `curl.exe -F "file=@…"` aborted client-side | set `$Dst`, re-run W4.3a/W4.3b; the `throw` guard in W4.3b now stops the run there |
| Windows: search `done` with `done=0 candidates=0` | no `ready` video in the dataset (only `ready` rows are picked up) | the upload failed earlier — go back to W4.3b, do not continue |
| Windows: `/candidates//annotation` → `HTTP_405` | `$Cands[0].id` was empty because the candidate list was empty | caused by the empty search; fix W4.3b, not the review step |
| Windows: `422 VALIDATION_ERROR` `int_parsing` on `/candidates/…` with `"input":"6 7 8 9 10"` | PS 5.1 `Invoke-RestMethod` did not unroll the JSON array, so `$Cands[0].id` member-enumerated to every id | re-run W4.6 with the `$resp` → `@($resp)` → `$Cid` form; W4.7 then uses `$Cid` |
| Windows: `409 EMPTY_DATASET` on export | no candidate was reviewed | caused by the empty candidate list; fix W4.3b first |

## Open follow-up (not a blocker)

- `VLM_AUTO_CREATE_SCHEMA=true` as the shipped default can silently bypass Alembic;
  consider either skipping `create_all` when the DB has tables but no
  `alembic_version` row, or defaulting it to `false` (do one, not both).
