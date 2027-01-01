# VLM Annotate - start / stop / first admin (Windows PowerShell 5.1+).
#
#   powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 start [-EnvFile F] [-BindHost H] [-Port P] [-Detach] [-OpenLocal]
#   powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 stop  [-EnvFile F]
#   powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 admin [-EnvFile F] [-Email E] [-Name N] [-PasswordStdin]
#
# Same behaviour as scripts/vlm.sh. The data source (database + uploads + logs) is
# chosen by VLM_DATA_DIR, from the environment or from -EnvFile. Run scripts\setup.ps1
# once first. Only one worker may run per GPU machine.
# Sign-in is enforced by default. -OpenLocal (or VLM_AUTH_REQUIRED=false) is an
# explicit development-only opt-out; never expose open mode to a network.

[CmdletBinding()]
param(
    [Parameter(Position = 0)][string]$Command,
    [string]$EnvFile,
    [string]$BindHost = "127.0.0.1",
    [int]$Port = 8000,
    [switch]$Detach,
    [switch]$OpenLocal,
    [string]$Email,
    [string]$Name,
    [switch]$PasswordStdin
)

$ErrorActionPreference = "Stop"
if ($Command -notin @("start", "stop", "admin")) {
    Write-Host "Usage: vlm.ps1 start [-EnvFile F] [-BindHost H] [-Port P] [-Detach] [-OpenLocal]"
    Write-Host "       vlm.ps1 stop  [-EnvFile F]"
    Write-Host "       vlm.ps1 admin [-EnvFile F] [-Email E] [-Name N] [-PasswordStdin]"
    Write-Host "-EnvFile selects another env file instead of the repository .env;"
    Write-Host "VLM_DATA_DIR inside it moves the database, uploads and logs."
    Write-Host "-OpenLocal enables explicit development-only open mode (VLM_AUTH_REQUIRED=false)."
    exit $(if ($Command) { 1 } else { 0 })
}

$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "$py not found; run scripts\setup.ps1 first" }
if ($EnvFile) {
    if (-not (Test-Path $EnvFile -PathType Leaf)) { throw "env file not found: $EnvFile" }
    $env:VLM_ENV_FILE = (Resolve-Path $EnvFile).Path
}
$env:PYTHONUNBUFFERED = "1"
Set-Location (Join-Path $root "backend")

# Fail-closed profile defaults: enforce session auth and run against Alembic-managed
# schema unless the operator explicitly opted out in the environment or env file.
$effectiveEnvFile = if ($env:VLM_ENV_FILE) { $env:VLM_ENV_FILE } else { Join-Path $root ".env" }
$envFileText = if (Test-Path $effectiveEnvFile -PathType Leaf) { Get-Content -Raw -Path $effectiveEnvFile } else { "" }
function Test-EnvFileDefines([string]$key) {
    return [bool]($envFileText -match ("(?m)^\s*" + [regex]::Escape($key) + "\s*="))
}
if ($OpenLocal) {
    $env:VLM_AUTH_REQUIRED = "false"
}
if (-not (Test-Path Env:VLM_AUTH_REQUIRED) -and -not (Test-EnvFileDefines "VLM_AUTH_REQUIRED")) {
    $env:VLM_AUTH_REQUIRED = "true"
}
if (-not (Test-Path Env:VLM_AUTO_CREATE_SCHEMA) -and -not (Test-EnvFileDefines "VLM_AUTO_CREATE_SCHEMA")) {
    $env:VLM_AUTO_CREATE_SCHEMA = "false"
}
if (-not (Test-Path Env:VLM_API_TOKEN) -and -not (Test-EnvFileDefines "VLM_API_TOKEN")) {
    $env:VLM_API_TOKEN = ""
}

# Ask the app which data source and security profile are live (also creates the data dir).
$info = @(& $py -c "from app.config import get_settings; from sqlalchemy.engine import make_url; s = get_settings(); print(s.data_dir); print(make_url(s.database_url).render_as_string(hide_password=True)); print(s.auth_required); print(bool(s.api_token)); print(s.vlm_adapter)")
if ($LASTEXITCODE -ne 0) { throw "cannot load settings (check VLM_ENV_FILE / VLM_DATA_DIR)" }
$dataDir = $info[0]
$authRequired = ($info[2] -eq "True")
$apiTokenSet = ($info[3] -eq "True")
$adapterName = $info[4]
$runDir = Join-Path $dataDir "run"
$logDir = Join-Path $dataDir "logs"
$apiPid = Join-Path $runDir "api.pid"
$workerPid = Join-Path $runDir "worker.pid"
$stopCmd = "scripts\vlm.ps1 stop" + $(if ($EnvFile) { " -EnvFile `"$($env:VLM_ENV_FILE)`"" } else { "" })
$tmpDir = Join-Path $dataDir "tmp"

# Starlette spools every upload part over 1 MB to the system temp directory
# (spool_max_size in starlette/formparsers.py).  If %TEMP% is missing, read-only,
# full, or watched by antivirus, that write raises OSError, FastAPI turns it into
# HTTP 400 "There was an error parsing the body", and the upload never reaches the
# handler.  Keep the spool files inside the data dir instead of trusting the machine.
function Use-DataTempDir {
    New-Item -ItemType Directory -Force -Path $tmpDir | Out-Null
    # Fail here, loudly, instead of at upload time with a bare 400.
    $probe = Join-Path $tmpDir ("probe-" + [guid]::NewGuid().ToString("N") + ".tmp")
    try {
        # Real bytes, not SetLength: a sparse file would pass on a full disk.
        $fs = [System.IO.File]::Create($probe)
        try {
            $chunk = New-Object byte[] (1MB)
            $fs.Write($chunk, 0, $chunk.Length)
            $fs.Write($chunk, 0, $chunk.Length)   # 2 MB > Starlette's 1 MB spool limit
            $fs.Flush()
        }
        finally { $fs.Dispose() }
    }
    catch { throw "temp dir $tmpDir is not writable: $($_.Exception.Message)" }
    finally { Remove-Item $probe -Force -ErrorAction SilentlyContinue }
    $env:TEMP = $tmpDir
    $env:TMP = $tmpDir
}

function Invoke-Migrate {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"   # alembic logs to stderr
    $out = & $py -m alembic upgrade head 2>&1 | Out-String
    $code = $LASTEXITCODE
    $ErrorActionPreference = $prev
    if ($code -ne 0) { Write-Host $out; throw "database migration failed" }
}

# Each process runs as `cmd /c python ... >> log 2>&1` (one log per process); the pid
# file holds the cmd pid, and taskkill /T stops the whole tree.
function Test-Alive($file) {
    if (-not (Test-Path $file)) { return $false }
    $id = (Get-Content $file -Raw).Trim()
    if (-not $id) { return $false }
    $p = Get-Process -Id ([int]$id) -ErrorAction SilentlyContinue
    return [bool]($p -and $p.ProcessName -eq "cmd")
}

function Stop-One($file) {
    if (Test-Alive $file) {
        $id = (Get-Content $file -Raw).Trim()
        cmd /c "taskkill /PID $id /T /F >nul 2>&1"
    }
    Remove-Item $file -Force -ErrorAction SilentlyContinue
}

function Stop-All { Stop-One $apiPid; Stop-One $workerPid }

function Start-Logged($pidFile, $log, $pyArgs) {
    $line = "/c `"`"$py`" $pyArgs >> `"$log`" 2>&1`""
    $p = Start-Process -FilePath cmd.exe -ArgumentList $line -WindowStyle Hidden -PassThru
    Set-Content -Path $pidFile -Value $p.Id
}

$script:offsets = @{}
function Show-NewLog($file) {
    if (-not (Test-Path $file)) { return }
    $fs = [System.IO.File]::Open($file, "Open", "Read", "ReadWrite")
    try {
        if (-not $script:offsets.ContainsKey($file)) { $script:offsets[$file] = $fs.Length }
        [void]$fs.Seek($script:offsets[$file], "Begin")
        $text = (New-Object System.IO.StreamReader($fs)).ReadToEnd()
        $script:offsets[$file] = $fs.Position
        if ($text) { Write-Host -NoNewline $text }
    }
    finally { $fs.Dispose() }
}

switch ($Command) {
    "admin" {
        Write-Host "Data dir: $dataDir"
        Write-Host "Database: $($info[1])"
        if ($authRequired) { Write-Host "Auth mode: REQUIRED (session sign-in)" } else { Write-Host "Auth mode: OPEN LOCAL DEVELOPMENT (no sign-in; never expose)" }
        Invoke-Migrate
        $cli = @("-m", "app.cli", "create-admin")
        if ($Email) { $cli += @("--email", $Email) }
        if ($Name) { $cli += @("--name", $Name) }
        if ($PasswordStdin) { $cli += "--password-stdin"; $input | & $py @cli } else { & $py @cli }
        exit $LASTEXITCODE
    }
    "stop" {
        Stop-All
        Write-Host "Stopped (data dir: $dataDir)"
    }
    "start" {
        Write-Host "Data dir: $dataDir"
        Write-Host "Database: $($info[1])"
        if ($authRequired) {
            Write-Host "Auth mode: REQUIRED (session sign-in; interactive API docs off unless VLM_EXPOSE_API_DOCS=true)"
        } else {
            Write-Host "Auth mode: OPEN LOCAL DEVELOPMENT (no sign-in; explicit opt-out; never expose to a network)"
        }
        if ($apiTokenSet) { Write-Host "Warning: VLM_API_TOKEN is set; browsers cannot stream media under the static token (R-18)." }
        Write-Host "Adapter: $adapterName"
        if ((Test-Alive $apiPid) -or (Test-Alive $workerPid)) {
            throw "already running for this data dir (pid files in $runDir); only one worker may run per GPU machine. Stop it first: $stopCmd"
        }
        & $py (Join-Path $root "scripts\check_port.py") $BindHost $Port
        if ($LASTEXITCODE -ne 0) { exit 1 }
        Invoke-Migrate
        New-Item -ItemType Directory -Force -Path $runDir, $logDir | Out-Null
        Use-DataTempDir   # inherited by both child processes
        $apiLog = Join-Path $logDir "api.log"
        $workerLog = Join-Path $logDir "worker.log"
        Start-Logged $apiPid $apiLog "-m uvicorn app.main:app --host $BindHost --port $Port"
        Start-Logged $workerPid $workerLog "-m app.worker --loop"
        $url = "http://${BindHost}:$Port"

        if ($Detach) {
            $probeHost = if ($BindHost -eq "0.0.0.0") { "127.0.0.1" } else { $BindHost }
            for ($i = 0; ; $i++) {
                try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 "http://${probeHost}:$Port/api/v1/health" | Out-Null; break } catch { }
                if ($i -ge 30 -or -not (Test-Alive $apiPid) -or -not (Test-Alive $workerPid)) {
                    Stop-All
                    Write-Host "error: failed to start; last API log lines:"
                    Get-Content $apiLog -Tail 15
                    exit 1
                }
                Start-Sleep -Seconds 1
            }
            Write-Host "Running: $url"
            Write-Host "Logs:    $apiLog, $workerLog"
            Write-Host "Stop:    $stopCmd"
            exit 0
        }

        Write-Host "Running: $url  (Ctrl+C to stop; logs in $logDir)"
        Show-NewLog $apiLog; Show-NewLog $workerLog   # start streaming from the current end
        try {
            while ((Test-Alive $apiPid) -and (Test-Alive $workerPid)) {
                Start-Sleep -Seconds 1
                Show-NewLog $apiLog; Show-NewLog $workerLog
            }
            Show-NewLog $apiLog; Show-NewLog $workerLog
            Write-Host "error: the API or the worker exited; stopping the other (see logs in $logDir)"
            $failed = $true
        }
        finally { Stop-All }
        if ($failed) { exit 1 }
    }
}
