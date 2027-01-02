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
    [switch]$PasswordStdin,
    # Lets "password" | vlm.ps1 admin -PasswordStdin bind; the value is read from $input.
    [Parameter(ValueFromPipeline = $true)][string]$InputLine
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

# A plain message: an uncaught throw buries it in a PowerShell stack trace.
function Stop-Script([string]$message) {
    [Console]::Error.WriteLine("error: $message")
    exit 1
}

$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $py)) { Stop-Script "$py not found; run first: powershell -ExecutionPolicy Bypass -File scripts\setup.ps1" }
if ($EnvFile -and -not (Test-Path -LiteralPath $EnvFile -PathType Leaf)) { Stop-Script "env file not found: $EnvFile" }

function Test-EnvFileDefines([string]$key) {
    return [bool]($envFileText -match ("(?m)^\s*" + [regex]::Escape($key) + "\s*="))
}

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
    catch { Stop-Script "temp dir $tmpDir is not writable: $($_.Exception.Message)" }
    finally { Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue }
    $env:TEMP = $tmpDir
    $env:TMP = $tmpDir
}

function Invoke-Migrate {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"   # alembic logs to stderr
    $out = & $py -m alembic upgrade head 2>&1 | Out-String
    $code = $LASTEXITCODE
    $ErrorActionPreference = $prev
    if ($code -ne 0) { Write-Host $out; Stop-Script "database migration failed" }
}

# Each process runs as `cmd /c python ... >> log 2>&1` (one log per process); the pid
# file holds the cmd pid, and taskkill /T stops the whole tree.
function Read-Pid($file) {
    if (-not (Test-Path -LiteralPath $file)) { return 0 }
    $text = "$(Get-Content -LiteralPath $file -Raw)".Trim()
    if ($text -match "^[1-9]\d{0,8}$") { return [int]$text }
    throw "Invalid PID file: $file"
}

# Windows reuses pids and stop is forced: check that the pid still is our process. Its
# command line is hidden ($null) when it was started as another user or as administrator.
function Test-Alive([int]$id, [string]$module, $file) {
    if ($id -eq 0) { return $false }
    $p = Get-CimInstance Win32_Process -Filter "ProcessId=$id" -ErrorAction Stop
    if (-not $p -or $p.Name -ne "cmd.exe") { return $false }
    if ([string]::IsNullOrWhiteSpace($p.CommandLine)) {
        throw "Cannot verify PID $id. Retry as the user who started VLM Annotate."
    }
    if (-not $p.CommandLine.Contains($module)) { return $false }
    $ownerFile = "$file.owner"
    if (-not (Test-Path -LiteralPath $ownerFile -PathType Leaf)) {
        throw "Cannot verify PID $id. Missing launch record $ownerFile."
    }
    $owner = Get-Content -LiteralPath $ownerFile -Raw | ConvertFrom-Json
    if ($owner.pid -ne $id -or $owner.launch -notmatch '^[0-9a-f]{32}$' -or
        -not $p.CommandLine.Contains(" -X vlm_launch=$($owner.launch) -m ") -or
        -not $p.CreationDate -or $p.CreationDate.ToUniversalTime().Ticks.ToString() -ne $owner.created) {
        throw "Cannot verify PID $id. Launch identity or creation time changed."
    }
    return $true
}

function Stop-Tree([int]$id) {
    $process = Get-Process -Id $id -ErrorAction Stop
    cmd /c "taskkill /PID $id /T /F >nul 2>&1"
    $code = $LASTEXITCODE
    if (-not $process.WaitForExit(5000) -or $code -ne 0) {
        throw "Could not confirm termination of tree PID $id (taskkill exit $code)."
    }
}

function Stop-One($file, [string]$module, [int]$id) {
    if ($id -eq 0 -or (Read-Pid $file) -ne $id) { return }
    if (Test-Alive $id $module $file) { Stop-Tree $id }
    Remove-Item -LiteralPath $file -Force
    if (Test-Path -LiteralPath "$file.owner") { Remove-Item -LiteralPath "$file.owner" -Force }
}

function Stop-All([int]$apiId, [int]$workerId) {
    $failures = @()
    try { Stop-One $apiPid "app.main:app" $apiId }
    catch { $failures += $_.Exception.Message }
    try { Stop-One $workerPid "app.worker" $workerId }
    catch { $failures += $_.Exception.Message }
    if ($failures) { throw ($failures -join [Environment]::NewLine) }
}

function Start-Logged($pidFile, $log, $pyArgs, $launch) {
    $line = "/c `"`"$py`" -X vlm_launch=$launch $pyArgs >> `"$log`" 2>&1`""
    $p = Start-Process -FilePath cmd.exe -ArgumentList $line -WindowStyle Hidden -PassThru
    try {
        $child = Get-CimInstance Win32_Process -Filter "ProcessId=$($p.Id)" -ErrorAction Stop
        if (-not $child.CreationDate -or $p.HasExited) { throw "failed to start $pyArgs" }
        $owner = @{ pid = $p.Id; launch = $launch; created = $child.CreationDate.ToUniversalTime().Ticks.ToString() }
        Set-Content -LiteralPath $pidFile -Value $p.Id
        Set-Content -LiteralPath "$pidFile.owner" -Value ($owner | ConvertTo-Json -Compress)
    }
    catch {
        if (-not $p.HasExited) { Stop-Tree $p.Id }
        Remove-Item -LiteralPath $pidFile, "$pidFile.owner" -Force -ErrorAction SilentlyContinue
        throw
    }
    return $p
}

# Hold the same lock through startup and shutdown, as in vlm.sh: a stop during migration
# waits until the launcher has written its pid files or cleaned up.
function Enter-Lock([switch]$Wait) {
    New-Item -ItemType Directory -Force -Path $runDir | Out-Null
    $waiting = $false
    while ($true) {
        try { return [System.IO.File]::Open((Join-Path $runDir "start.lock"), "OpenOrCreate", "ReadWrite", "None") }
        catch [System.IO.IOException] {
            # Only sharing and lock violations are transient.
            if (($_.Exception.HResult -band 0xffff) -notin 32, 33) { throw }
            if (-not $Wait) { Stop-Script "another start or stop is in progress for this data dir" }
            if (-not $waiting) { [Console]::Error.WriteLine("Waiting for the current start or stop to finish...") }
            $waiting = $true
            Start-Sleep -Milliseconds 200
        }
    }
}

# A different server can claim the port during migration. Only accept this launch's
# response, connecting directly without proxy settings or redirects.
function Test-ApiReady([string]$instance) {
    $probeHost = switch ($urlHost) { "0.0.0.0" { "127.0.0.1" } "[::]" { "[::1]" } default { $urlHost } }
    try {
        $request = [System.Net.WebRequest]::Create("http://${probeHost}:$Port/api/v1/health")
        $request.Proxy = $null
        $request.AllowAutoRedirect = $false
        $request.Timeout = 3000
        $response = $request.GetResponse()
        try { return ([int]$response.StatusCode -eq 200 -and $response.Headers["X-VLM-Instance"] -eq $instance) }
        finally { $response.Close() }
    }
    catch { return $false }
}

$script:offsets = @{}
function Show-NewLog($file) {
    if (-not (Test-Path -LiteralPath $file)) { return }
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

# Run from a PowerShell window, this script shares its directory and environment. Restore
# both, or the next `scripts\vlm.ps1` is not found and -OpenLocal stays on for later starts.
$savedEnv = @{}
foreach ($key in "VLM_ENV_FILE", "VLM_AUTH_REQUIRED", "VLM_AUTO_CREATE_SCHEMA", "VLM_API_TOKEN", "PYTHONUNBUFFERED", "PYTHONIOENCODING", "TEMP", "TMP") {
    $savedEnv[$key] = [Environment]::GetEnvironmentVariable($key)
}
$savedEncoding = $global:OutputEncoding
$lock = $null
Push-Location
try {
    if ($EnvFile) { $env:VLM_ENV_FILE = (Resolve-Path -LiteralPath $EnvFile).Path }
    $env:PYTHONUNBUFFERED = "1"
    Set-Location -LiteralPath (Join-Path $root "backend")

    # Fail-closed profile defaults: enforce session auth and run against Alembic-managed
    # schema unless the operator explicitly opted out in the environment or env file.
    $effectiveEnvFile = if ($env:VLM_ENV_FILE) { $env:VLM_ENV_FILE } else { Join-Path $root ".env" }
    $envFileText = if (Test-Path -LiteralPath $effectiveEnvFile -PathType Leaf) { Get-Content -Raw -LiteralPath $effectiveEnvFile } else { "" }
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
    # JSON keeps the output ASCII: Python and PowerShell 5.1 use different code pages for
    # pipes, which turned C:\Users\Zo<e acute> into another directory.
    $json = & $py -c "import json; from app.config import get_settings; from sqlalchemy.engine import make_url; s = get_settings(); print(json.dumps({'data_dir': str(s.data_dir), 'database': make_url(s.database_url).render_as_string(hide_password=True), 'auth': s.auth_required, 'token': bool(s.api_token), 'adapter': s.vlm_adapter}))"
    if ($LASTEXITCODE -ne 0) { Stop-Script "cannot load settings (check VLM_ENV_FILE / VLM_DATA_DIR)" }
    $info = $json | ConvertFrom-Json
    $dataDir = $info.data_dir
    $runDir = Join-Path $dataDir "run"
    $logDir = Join-Path $dataDir "logs"
    $tmpDir = Join-Path $dataDir "tmp"
    $apiPid = Join-Path $runDir "api.pid"
    $workerPid = Join-Path $runDir "worker.pid"
    $stopCmd = "powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 stop" + $(if ($EnvFile) { " -EnvFile `"$($env:VLM_ENV_FILE)`"" } else { "" })

    switch ($Command) {
        "admin" {
            Write-Host "Data dir: $dataDir"
            Write-Host "Database: $($info.database)"
            if ($info.auth) { Write-Host "Auth mode: REQUIRED (session sign-in)" } else { Write-Host "Auth mode: OPEN LOCAL DEVELOPMENT (no sign-in; never expose)" }
            Invoke-Migrate
            $cli = @("-m", "app.cli", "create-admin")
            if ($Email) { $cli += @("--email", $Email) }
            if ($Name) { $cli += @("--name", $Name) }
            if ($PasswordStdin) {
                # PowerShell 5.1 pipes ASCII by default and would replace accents with "?".
                # It only reads the global variable when piping to a program.
                $global:OutputEncoding = New-Object System.Text.UTF8Encoding $false
                $env:PYTHONIOENCODING = "utf-8"
                $cli += "--password-stdin"
                $input | & $py @cli
            }
            else { & $py @cli }
            exit $LASTEXITCODE
        }
        "stop" {
            $lock = Enter-Lock -Wait
            Stop-All (Read-Pid $apiPid) (Read-Pid $workerPid)
            Write-Host "Stopped (data dir: $dataDir)"
        }
        "start" {
            $lock = Enter-Lock
            Write-Host "Data dir: $dataDir"
            Write-Host "Database: $($info.database)"
            if ($info.auth) {
                Write-Host "Auth mode: REQUIRED (session sign-in; interactive API docs off unless VLM_EXPOSE_API_DOCS=true)"
            } else {
                Write-Host "Auth mode: OPEN LOCAL DEVELOPMENT (no sign-in; explicit opt-out; never expose to a network)"
            }
            if ($info.token) { Write-Host "Warning: VLM_API_TOKEN is set; browsers cannot stream media under the static token (R-18)." }
            Write-Host "Adapter: $($info.adapter)"
            if ((Test-Alive (Read-Pid $apiPid) "app.main:app" $apiPid) -or (Test-Alive (Read-Pid $workerPid) "app.worker" $workerPid)) {
                Stop-Script "already running for this data dir (pid files in $runDir); only one worker may run per GPU machine. Stop it first: $stopCmd"
            }
            & $py (Join-Path $root "scripts\check_port.py") $BindHost $Port
            if ($LASTEXITCODE -ne 0) { exit 1 }
            Invoke-Migrate
            New-Item -ItemType Directory -Force -Path $logDir | Out-Null
            Use-DataTempDir   # inherited by both child processes
            $apiLog = Join-Path $logDir "api.log"
            $workerLog = Join-Path $logDir "worker.log"
            $urlHost = if ($BindHost.Contains(":")) { "[$BindHost]" } else { $BindHost }
            $url = "http://${urlHost}:$Port"
            $instance = [guid]::NewGuid().ToString("N")
            $api = $worker = $null
            $keepRunning = $false
            try {
                $api = Start-Logged $apiPid $apiLog "-m uvicorn app.main:app --host $BindHost --port $Port --header X-VLM-Instance:$instance" $instance
                $worker = Start-Logged $workerPid $workerLog "-m app.worker --loop" $instance

                $deadline = (Get-Date).AddSeconds(30)
                while ($true) {
                    $ready = Test-ApiReady $instance
                    if ($api.HasExited -or $worker.HasExited -or (Get-Date) -ge $deadline) {
                        [Console]::Error.WriteLine("error: failed to start; last API and worker log lines:")
                        foreach ($log in $apiLog, $workerLog) {
                            Get-Content -LiteralPath $log -Tail 15 -ErrorAction SilentlyContinue | ForEach-Object { [Console]::Error.WriteLine($_) }
                        }
                        exit 1
                    }
                    if ($ready) { break }
                    Start-Sleep -Milliseconds 500
                }
                $lock.Dispose()
                $lock = $null

                if ($Detach) {
                    $keepRunning = $true
                    Write-Host "Running: $url"
                    Write-Host "Logs:    $apiLog, $workerLog"
                    Write-Host "Stop:    $stopCmd"
                    exit 0
                }

                Write-Host "Running: $url  (Ctrl+C to stop; logs in $logDir)"
                Show-NewLog $apiLog; Show-NewLog $workerLog   # start streaming from the current end
                while (-not $api.HasExited -and -not $worker.HasExited) {
                    Start-Sleep -Seconds 1
                    Show-NewLog $apiLog; Show-NewLog $workerLog
                }
                [Console]::Error.WriteLine("error: the API or the worker exited; stopping the other (see logs in $logDir)")
                exit 1
            }
            finally {
                if (-not $keepRunning) {
                    if (-not $lock) { $lock = Enter-Lock -Wait }
                    Stop-All $(if ($api) { $api.Id } else { 0 }) $(if ($worker) { $worker.Id } else { 0 })
                }
            }
        }
    }
}
finally {
    if ($lock) { $lock.Dispose() }
    foreach ($key in $savedEnv.Keys) { [Environment]::SetEnvironmentVariable($key, $savedEnv[$key]) }
    $global:OutputEncoding = $savedEncoding
    Pop-Location
}
