# VLM Annotate - one-command setup for Windows (PowerShell).
#
# Usage (from the repository root):
#   powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -SkipFrontend
#   powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -SkipInstall   (deps already installed)
#
# Set $env:PYTHON to select the interpreter when creating a new .venv.
#
# The script installs the backend dependencies into .venv, applies Alembic
# migrations, and (unless -SkipFrontend) installs and builds the React UI.
# It never deletes data and never touches .env.

[CmdletBinding()]
param(
    [switch]$SkipFrontend,
    [switch]$SkipInstall
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

Write-Host "VLM Annotate setup - $root"

# A plain message: an uncaught throw buries it in a PowerShell stack trace.
function Stop-Setup([string]$message) {
    [Console]::Error.WriteLine("error: $message")
    exit 1
}

# Check every prerequisite before the slow steps.
$venvPython = Join-Path $root ".venv\Scripts\python.exe"
$reuseVenv = Test-Path -LiteralPath $venvPython -PathType Leaf
$python = if ($reuseVenv) { $venvPython } elseif ($env:PYTHON) { $env:PYTHON } else { "python" }
$pythonHelp = "Install Python 3.14 (winget install -e --id Python.Python.3.14) and retry in a new PowerShell window. " +
    "If it is installed but another python comes first on PATH, set `$env:PYTHON to the full path of its python.exe."
if ($reuseVenv) {
    $pythonHelp = "Existing .venv is incompatible. Move it aside and rerun setup with Python 3.12-3.14."
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf) -and -not (Get-Command $python -ErrorAction SilentlyContinue)) {
    Stop-Setup "Python not found ($python). $pythonHelp"
}
$pythonVersion = & $python -c "import sys; print('%d.%d' % sys.version_info[:2])"
if ($LASTEXITCODE -ne 0 -or -not $pythonVersion) {
    # Without Python, Windows resolves `python` to a shortcut to the Microsoft Store.
    Stop-Setup "'$python' does not run Python. $pythonHelp"
}
if ([version]$pythonVersion -lt [version]"3.12" -or [version]$pythonVersion -ge [version]"3.15") {
    # 3.15: PyYAML in the lockfile has no Windows wheel and needs a C compiler.
    Stop-Setup "Python 3.12, 3.13 or 3.14 required (found $pythonVersion). $pythonHelp"
}
Write-Host "Python $pythonVersion OK"

if (-not $SkipFrontend) {
    if (-not (Get-Command node -ErrorAction SilentlyContinue) -or -not (Get-Command npm -ErrorAction SilentlyContinue)) {
        Stop-Setup "Node.js and npm are required. Install Node.js LTS (winget install -e --id OpenJS.NodeJS.LTS) and retry in a new PowerShell window, or pass -SkipFrontend."
    }
    & node (Join-Path $root "scripts\check_node_version.cjs")
    if ($LASTEXITCODE -ne 0) { exit 1 }
}

if (-not $reuseVenv) {
    Write-Host "Creating .venv ..."
    & $python -m venv .venv
    if ($LASTEXITCODE -ne 0) { Stop-Setup "$python -m venv failed" }
}

if (-not $SkipInstall) {
    Write-Host "Installing backend dependencies ..."
    # Every pip call is bounded on purpose. Without these flags pip can block forever without printing
    # anything: a stale cache lock left by a killed install (README "pip install stalls silently"), a
    # black-holed index that it retries silently, or the update check it makes on exit.
    #   --no-cache-dir              never touches the shared cache, so a stale lock cannot block us
    #   --disable-pip-version-check skips the index call pip makes on exit
    #   --no-input                  never waits for a Y/n prompt
    #   --timeout 20 --retries 2    fails after about a minute per request instead of hanging
    # Not fatal: with the lockfile already satisfied, setup must still work offline.
    & $venvPython -m pip install --upgrade pip --disable-pip-version-check --no-input --timeout 20 --retries 2 --no-cache-dir
    if ($LASTEXITCODE -ne 0) {
        Write-Host "pip self-upgrade failed (exit $LASTEXITCODE) - continuing with the installed pip" -ForegroundColor Yellow
    }
    & $venvPython -m pip install -r (Join-Path $root "backend\requirements.lock.txt") --disable-pip-version-check --no-input --timeout 20 --retries 2 --no-cache-dir
    if ($LASTEXITCODE -ne 0) {
        Stop-Setup "pip install failed (exit $LASTEXITCODE). If it printed nothing, see README Troubleshooting: 'pip install stalls silently'"
    }
}

Write-Host "Applying database migrations ..."
Push-Location -LiteralPath (Join-Path $root "backend")
& $venvPython -m alembic upgrade head
$alembicExit = $LASTEXITCODE
Pop-Location
if ($alembicExit -ne 0) {
    Write-Host ""
    Write-Host "Migration failed." -ForegroundColor Yellow
    Write-Host "Most common cause: the API was started before running migrations, so" -ForegroundColor Yellow
    Write-Host "data\vlm_annotate.db exists without Alembic's version row." -ForegroundColor Yellow
    Write-Host "Stop the API/worker, delete data\vlm_annotate.db (development only) and rerun this script." -ForegroundColor Yellow
    exit 1
}

if (-not $SkipFrontend) {
    Write-Host "Installing and building the frontend ..."
    Push-Location -LiteralPath (Join-Path $root "frontend")
    npm ci
    if ($LASTEXITCODE -ne 0) { Pop-Location; Stop-Setup "npm ci failed" }
    npm run build
    if ($LASTEXITCODE -ne 0) { Pop-Location; Stop-Setup "npm run build failed" }
    Pop-Location
}

Write-Host ""
Write-Host "Setup complete. Next:" -ForegroundColor Green
# Full commands: by default Windows refuses to run `scripts\vlm.ps1` directly.
Write-Host "  1) create the first administrator (once per data dir):"
Write-Host "     powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 admin"
Write-Host "  2) start the API and the worker (-Detach to background, 'stop' to stop):"
Write-Host "     powershell -ExecutionPolicy Bypass -File scripts\vlm.ps1 start"
Write-Host "Then open http://127.0.0.1:8000"
Write-Host "The real GPU engine is optional: see video_grounding/README.md."
