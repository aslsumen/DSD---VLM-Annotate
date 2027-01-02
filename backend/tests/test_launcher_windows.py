"""Exercise the PowerShell launcher against isolated SQLite databases and loopback ports."""

from __future__ import annotations

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "scripts" / "vlm.ps1"
pytestmark = [
    pytest.mark.skipif(os.name != "nt", reason="PowerShell launcher"),
    pytest.mark.skipif(
        not (ROOT / ".venv/Scripts/python.exe").exists(), reason="run scripts/setup.ps1 first"
    ),
]

# Loaded by every Python process of the launcher: simulates failures without editing the scripts.
HOOK = """
import os, sys, time
args = " ".join(sys.orig_argv)
if "sys.version_info[:2]" in args and os.environ.get("TEST_VENV_VERSION"):
    print(os.environ["TEST_VENV_VERSION"], flush=True)
    os._exit(0)
if "app.worker" in args and os.environ.get("FAIL_WORKER"):
    os._exit(1)
if "check_port.py" in args and os.environ.get("SKIP_PORT_CHECK"):
    os._exit(0)
pause = os.path.join(os.environ["TEST_DIR"], "pause")
if "alembic" in args and os.path.exists(pause):
    open(os.path.join(os.environ["TEST_DIR"], "migrating"), "w").close()
    while os.path.exists(pause):
        time.sleep(0.05)
"""


@pytest.fixture
def data_dir(tmp_path):
    return tmp_path / "donn\u00e9es [test] (1)"


@pytest.fixture
def launch(tmp_path, data_dir):
    (tmp_path / "sitecustomize.py").write_text(HOOK)
    (tmp_path / ".env").touch()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("VLM_", "PYTHON"))}
    env |= {
        "PYTHONPATH": str(tmp_path),
        "TEST_DIR": str(tmp_path),
        "VLM_ENV_FILE": str(tmp_path / ".env"),
        "VLM_DATA_DIR": str(data_dir),
    }

    def run(*args, command=None, stdin="", **extra):
        what = ["-Command", command] if command else ["-File", str(LAUNCHER), *args]
        return subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", *what],
            env={**env, **extra},
            cwd=ROOT,
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )

    try:
        yield run
    finally:
        if list((data_dir / "run").glob("*.pid*")):
            run("stop")


@pytest.fixture
def foreign_api():
    """Another server that answers the health check with its own identity."""
    requests = []

    class OtherAPI(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_response(200)
            self.send_header("X-VLM-Instance", "another-launch")
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), OtherAPI) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        yield str(server.server_port), requests
        server.shutdown()
        thread.join()


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return str(sock.getsockname()[1])


def pid_files(data_dir):
    return sorted(p.name for p in (data_dir / "run").glob("*.pid"))


def wait_for(predicate, task):
    deadline = time.monotonic() + 30
    while not predicate():
        assert not task.done() and time.monotonic() < deadline
        time.sleep(0.05)


@pytest.mark.parametrize("bind_host", ["127.0.0.1", "0.0.0.0"])
def test_busy_port_rejected_before_migration(data_dir, launch, foreign_api, bind_host):
    result = launch("start", "-Detach", "-Port", foreign_api[0], "-BindHost", bind_host)
    assert result.returncode == 1
    assert "already in use" in result.stderr
    assert not (data_dir / "vlm_annotate.db").exists()


@pytest.mark.parametrize("options", [[], ["-Detach"]])
def test_foreign_health_response_after_preflight_is_rejected(
    data_dir, launch, foreign_api, options
):
    port, requests = foreign_api
    result = launch("start", "-Port", port, *options, SKIP_PORT_CHECK="1")
    assert "/api/v1/health" in requests
    assert result.returncode == 1
    assert "failed to start" in result.stderr
    assert "Running:" not in result.stdout
    assert not pid_files(data_dir)


def test_worker_failure_aborts_startup(data_dir, launch):
    result = launch("start", "-Detach", "-Port", free_port(), FAIL_WORKER="1")
    assert result.returncode == 1
    assert "failed to start" in result.stderr
    assert "Running:" not in result.stdout
    assert not pid_files(data_dir)


@pytest.mark.parametrize("bind_host", ["127.0.0.1", "::1"])
def test_detached_start_and_stop(tmp_path, data_dir, launch, bind_host):
    port = free_port()
    result = launch("start", "-Detach", "-Port", port, "-BindHost", bind_host)
    if bind_host == "::1" and "cannot listen" in result.stderr:
        pytest.skip("IPv6 loopback unavailable")
    assert result.returncode == 0, result.stderr
    url_host = "[::1]" if bind_host == "::1" else bind_host
    assert f"Running: http://{url_host}:{port}" in result.stdout
    assert pid_files(data_dir) == ["api.pid", "worker.pid"]
    owners = list((data_dir / "run").glob("*.pid.owner"))
    assert len(owners) == 2
    for owner in owners:
        children = json.loads(owner.read_text())["children"]
        assert children and all(child["pid"] and int(child["created"]) > 0 for child in children)
    # Logs and pid files belong next to the database, even when the path has an accent.
    assert {"logs", "run", "tmp", "vlm_annotate.db"} <= {p.name for p in data_dir.iterdir()}
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("donn")] == [data_dir.name]

    again = launch("start", "-Detach", "-Port", free_port())
    assert again.returncode == 1
    assert "already running for this data dir" in again.stderr

    assert launch("stop").returncode == 0
    assert not pid_files(data_dir)
    assert not list((data_dir / "run").glob("*.pid.owner"))
    with pytest.raises(OSError):
        socket.create_connection((bind_host, int(port)), timeout=1).close()


def test_stop_ignores_a_reused_pid(data_dir, launch):
    other = subprocess.Popen(
        ["cmd", "/c", "ping -n 60 127.0.0.1"], stdout=subprocess.DEVNULL, stdin=subprocess.DEVNULL
    )
    try:
        (data_dir / "run").mkdir(parents=True)
        (data_dir / "run/api.pid").write_text(str(other.pid))
        assert launch("stop").returncode == 0
        assert other.poll() is None
        assert not pid_files(data_dir)
    finally:
        subprocess.run(["taskkill", "/PID", str(other.pid), "/T", "/F"], capture_output=True)


def test_stop_during_migration_waits_and_second_start_is_refused(tmp_path, data_dir, launch):
    pause = tmp_path / "pause"
    pause.touch()
    with ThreadPoolExecutor(max_workers=2) as pool:
        start = pool.submit(launch, "start", "-Detach", "-Port", free_port())
        try:
            wait_for((tmp_path / "migrating").exists, start)
            second = launch("start", "-Detach", "-Port", free_port())
            stop = pool.submit(launch, "stop")
            time.sleep(3)
            assert not stop.done()
        finally:
            pause.unlink()
        started, stopped = start.result(), stop.result()
    assert second.returncode == 1
    assert "another start or stop is in progress" in second.stderr
    assert started.returncode == 0, started.stderr
    assert stopped.returncode == 0, stopped.stderr
    assert "Waiting for the current start or stop" in stopped.stderr
    assert not pid_files(data_dir)


def test_commands_leave_the_powershell_session_unchanged(launch):
    """The second command used to fail (wrong directory) or stay in open mode."""
    result = launch(
        command="$before = (Get-Location).Path, $env:TEMP -join '|'; "
        "scripts\\vlm.ps1 stop -OpenLocal; "
        "scripts\\vlm.ps1 start -Port 0; "
        "\"auth=[$env:VLM_AUTH_REQUIRED]\"; "
        "\"same=$($before -eq ((Get-Location).Path, $env:TEMP -join '|'))\""
    )
    assert "Auth mode: REQUIRED" in result.stdout, result.stderr
    assert "auth=[]" in result.stdout
    assert "same=True" in result.stdout
    assert "same=True" in result.stdout


@pytest.mark.parametrize("code_page", [850, 65001])
def test_admin_password_from_the_pipeline(data_dir, launch, code_page):
    from app.security import verify_password

    password = "p\u00e9nible-\u20ac-2027"
    result = launch(
        command=f"[Console]::InputEncoding = [Text.Encoding]::GetEncoding({code_page}); "
        "('p' + [char]0xE9 + 'nible-' + [char]0x20AC + '-2027') | "
        "scripts\\vlm.ps1 admin -Email a@example.com -Name Ada -PasswordStdin"
    )
    assert "Created administrator a@example.com" in result.stdout, result.stderr
    from_file = launch(
        "admin", "-Email", "b@example.com", "-Name", "Bob", "-PasswordStdin", stdin="password-2027\n"
    )
    assert from_file.returncode == 0, from_file.stderr
    with sqlite3.connect(data_dir / "vlm_annotate.db") as db:
        hashes = dict(db.execute("SELECT email, password_hash FROM users"))
    db.close()
    assert verify_password(password, hashes["a@example.com"])
    assert verify_password("password-2027", hashes["b@example.com"])


@pytest.mark.parametrize("case", ["hidden", "launch", "creation", "taskkill"])
def test_stop_preserves_unconfirmed_pid_and_handles_other_process(data_dir, launch, case):
    run = data_dir / "run"
    run.mkdir(parents=True)
    (run / "api.pid").write_text("12345")
    (run / "worker.pid").write_text("12346")
    marker = "a" * 32
    created = 638500000000000000
    owner = dict(pid=12345, launch=marker, created=str(created))
    (run / "api.pid.owner").write_text(json.dumps(owner))
    if case == "launch":
        marker = "b" * 32
    if case == "creation":
        created += 10000000
    line = f"'python -X vlm_launch={marker} -m uvicorn app.main:app'"
    if case == "hidden":
        line = "$null"
    result = launch(
        command=(
            "function Get-CimInstance($Filter) { if ($Filter -eq 'ProcessId=12345') { "
            f"[pscustomobject]@{{Name='cmd.exe'; ProcessId=12345; ParentProcessId=1; CommandLine={line}; "
            f"CreationDate=[datetime]::new({created}, [DateTimeKind]::Utc)}} }} }}; "
            "function Get-Process { [pscustomobject]@{} | Add-Member ScriptMethod WaitForExit "
            "{ $false } -PassThru }; "
            "function cmd { [Console]::Error.WriteLine('attempted taskkill'); $global:LASTEXITCODE=1 }; "
            r"scripts\vlm.ps1 stop"
        )
    )
    assert result.returncode != 0
    assert "Stopped (" not in result.stdout
    assert ("attempted taskkill" in result.stderr) == (case == "taskkill")
    assert ("Could not confirm termination" if case == "taskkill" else "Cannot verify PID") in result.stderr
    assert pid_files(data_dir) == ["api.pid"]
    (run / "api.pid").unlink()


def test_pid_write_failure_stops_new_process(launch):
    result = launch(
        command=(
            "function Set-Content($LiteralPath, $Value, $Encoding) { "
            "if ($LiteralPath -like '*.owner.*') { [IO.File]::WriteAllText($LiteralPath, $Value); return }; "
            "$global:child = Get-Process -Id $Value; throw 'PID write failed' }; "
            f"try {{ scripts\\vlm.ps1 start -Detach -Port {free_port()} }} "
            "catch { $_.Exception.Message }; "
            '"exited=$($global:child.HasExited)"'
        )
    )
    assert "PID write failed" in result.stdout, result.stderr
    assert "exited=True" in result.stdout


def test_foreground_cleanup_after_restart(tmp_path, data_dir, launch):
    # Hold the supervisor just after it releases the startup lock.
    command = (
        "function Write-Host { if ($args[0] -like 'Running:*') { "
        "[IO.File]::WriteAllText(($env:TEST_DIR + '\\ready'), ''); "
        "while (Test-Path ($env:TEST_DIR + '\\pause_supervisor')) { "
        "Start-Sleep -Milliseconds 100 } } }; "
        f"scripts\\vlm.ps1 start -Port {free_port()}"
    )
    pause = tmp_path / "pause_supervisor"
    pause.touch()
    with ThreadPoolExecutor(max_workers=1) as pool:
        supervisor = pool.submit(launch, command=command)
        try:
            wait_for((tmp_path / "ready").exists, supervisor)
            assert launch("stop").returncode == 0
            port = free_port()
            restarted = launch("start", "-Detach", "-Port", port)
            assert restarted.returncode == 0, restarted.stderr
            files = [data_dir / "run" / name for name in ("api.pid", "worker.pid")]
            new_pids = [path.read_text() for path in files]
        finally:
            pause.unlink()
        assert supervisor.result().returncode == 1
    assert [path.read_text() for path in files] == new_pids
    socket.create_connection(("127.0.0.1", int(port)), timeout=2).close()


def test_setup_checks_existing_venv(launch):
    result = launch(
        command=r"scripts\setup.ps1 -SkipInstall -SkipFrontend",
        PYTHON="missing-python.exe",
    )
    assert result.returncode == 0, result.stderr
    assert "Setup complete" in result.stdout


@pytest.mark.parametrize("version", ["3.11", "3.15"])
def test_setup_rejects_unsupported_existing_venv(launch, version):
    result = launch(
        command=r"scripts\setup.ps1 -SkipInstall -SkipFrontend",
        TEST_VENV_VERSION=version,
        PYTHON="missing-python.exe",
    )
    assert result.returncode != 0
    assert "Existing .venv is incompatible" in result.stderr
    assert "Applying database migrations" not in result.stdout


@pytest.mark.parametrize("role", ["api", "worker"])
def test_stop_after_wrapper_exits(data_dir, launch, role):
    port = free_port()
    result = launch("start", "-Detach", "-Port", port)
    assert result.returncode == 0, result.stderr
    pid_file = data_dir / "run" / f"{role}.pid"
    wrapper = int(pid_file.read_text())
    tag = json.loads((data_dir / "run" / f"{role}.pid.owner").read_text())["launch"]
    entry = "app.worker" if role == "worker" else "uvicorn app.main:app"
    # Hold handles to the real interpreters. Terminate only cmd.exe.
    result = launch(
        command=(
            "$ErrorActionPreference='Stop'; "
            "$children = @(Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
            f"Where-Object {{ $_.CommandLine -like '* -X vlm_launch={tag} -m {entry} *' }} | "
            "ForEach-Object { Get-Process -Id $_.ProcessId }); "
            "if (!$children.Count) { throw 'no Python child' }; "
            "foreach ($child in $children) { [void]$child.Handle }; "
            "try { "
            f"$wrapper = Get-Process -Id {wrapper}; $wrapper.Kill(); $wrapper.WaitForExit(); "
            "foreach ($child in $children) { if ($child.HasExited) { throw 'child exited early' } }; "
            r"scripts\vlm.ps1 stop; "
            "foreach ($child in $children) { if (!$child.WaitForExit(3000)) { throw 'orphan' } } "
            "} finally { foreach ($child in $children) { if (!$child.HasExited) { $child.Kill() } } }"
        )
    )
    assert result.returncode == 0, result.stderr
    assert "Stopped (" in result.stdout
    assert not pid_files(data_dir)
    assert not list((data_dir / "run").glob("*.pid.owner"))


@pytest.mark.parametrize("line", [
    r"cmd /c type C:\temp\app.worker.log",
    r'cmd /c ""C:\other\python.exe" -m app.worker --loop >> "C:\other\worker.log" 2>&1"',
])
def test_stop_ignores_unrelated_worker_command(data_dir, launch, line):
    run = data_dir / "run"
    run.mkdir(parents=True)
    (run / "worker.pid").write_text("12345")
    result = launch(
        command=(
            "function Get-CimInstance($Filter) { if ($Filter -eq 'ProcessId=12345') { "
            f"[pscustomobject]@{{Name='cmd.exe';ProcessId=12345;CommandLine='{line}'}} }} }}; "
            "function cmd { throw 'unexpected taskkill' }; "
            r"scripts\vlm.ps1 stop"
        )
    )
    assert result.returncode != 0
    assert "Missing launch record" in result.stderr
    assert "unexpected taskkill" not in result.stderr
    (run / "worker.pid").unlink()


def test_stop_times_out_without_removing_lock(data_dir, launch):
    run = data_dir / "run"
    run.mkdir(parents=True)
    result = launch(
        command=(
            r"$lock = [IO.File]::Open(($env:VLM_DATA_DIR + '\run\start.lock'), "
            "'OpenOrCreate', 'ReadWrite', 'None'); "
            r"try { scripts\vlm.ps1 stop -LockTimeoutSeconds 1 } finally { $lock.Dispose() }"
        )
    )
    assert result.returncode != 0
    assert "Timed out after 1 seconds" in result.stderr
    assert (run / "start.lock").exists()


def test_start_refuses_orphan_worker_without_wrapper(data_dir, launch):
    run = data_dir / "run"
    run.mkdir(parents=True)
    tag = "b" * 32
    owner = dict(pid=12345, launch=tag, created="638500000000000000")
    (run / "worker.pid.owner").write_text(json.dumps(owner))
    result = launch(
        command=(
            "function Get-CimInstance($Filter) { if ($Filter -like 'Name=*') { "
            f"[pscustomobject]@{{CreationDate=[datetime]::UtcNow; CommandLine='python -X vlm_launch={tag} -m app.worker --loop'}} }} }}; "
            r"scripts\vlm.ps1 start -Detach -Port 0"
        )
    )
    assert result.returncode == 1
    assert "already running for this data dir" in result.stderr


@pytest.mark.parametrize("role", ["api", "worker"])
def test_wrapper_dies_before_registration(data_dir, launch, role):
    entry = "app.worker" if role == "worker" else "uvicorn app.main:app"
    result = launch(
        command=(
            "$ErrorActionPreference='Stop'; $global:children=@(); "
            "function Start-Process($FilePath,$ArgumentList,$WindowStyle,[switch]$PassThru) { "
            r"$proc=Microsoft.PowerShell.Management\Start-Process -FilePath $FilePath "
            "-ArgumentList $ArgumentList -WindowStyle Hidden -PassThru; "
            f"if ($ArgumentList -like '* -m {entry} *') {{ "
            "$tag=([regex]::Match($ArgumentList,'vlm_launch=[a-f0-9]{32}')).Value; "
            "Start-Sleep -Milliseconds 800; "
            "$global:children=@(Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
            f"Where-Object {{ $_.CommandLine -like \"* $tag -m {entry} *\" }} | "
            "ForEach-Object { Get-Process -Id $_.ProcessId }); "
            "foreach ($c in $global:children) { [void]$c.Handle }; "
            "$proc.Kill(); $proc.WaitForExit() }; return $proc }; "
            f"try {{ scripts\\vlm.ps1 start -Detach -Port {free_port()} }} "
            "catch { $_.Exception.Message } finally { "
            "if (!$global:children.Count) { throw 'no child to test' }; "
            "foreach ($c in $global:children) { if (!$c.WaitForExit(3000)) { "
            "Write-Output 'orphan'; $c.Kill() } } }"
        )
    )
    assert result.returncode == 0, result.stderr
    assert "failed to start" in result.stdout
    assert "orphan" not in result.stdout
    assert not list((data_dir / "run").glob("*.pid*"))
    restarted = launch("start", "-Detach", "-Port", free_port())
    assert restarted.returncode == 0, restarted.stderr


@pytest.mark.parametrize("phase", ["pending", "registered", "children"])
def test_stop_after_launcher_is_interrupted(data_dir, launch, phase):
    # Exit the PowerShell host without running finally, just before a file is published.
    interrupt = {
        "pending": "$name -like 'worker.pid.owner.*' -and $Value -notlike '*pending*'",
        "registered": "$name -like 'worker.pid.*' -and $Value -is [int]",
        "children": "$name -like 'worker.pid.owner.*' -and $Value -like '*children*'",
    }[phase]
    result = launch(
        command=(
            "function Set-Content($LiteralPath,$Value,$Encoding) { "
            "$name=[IO.Path]::GetFileName($LiteralPath); "
            f"if ({interrupt}) {{ [IO.File]::WriteAllText($LiteralPath,'partial'); "
            "[Environment]::Exit(77) }; "
            "[IO.File]::WriteAllText($LiteralPath, [string]$Value) }; "
            f"scripts\\vlm.ps1 start -Detach -Port {free_port()}"
        )
    )
    assert result.returncode == 77, result.stderr
    run = data_dir / "run"
    owner = json.loads((run / "worker.pid.owner").read_text())
    assert bool(owner.get("pending")) == (phase == "pending")
    assert (run / "worker.pid").exists() == (phase == "children")
    stopped = launch("stop")
    assert stopped.returncode == 0, stopped.stderr
    assert not pid_files(data_dir)
    assert not list(run.glob("*.owner"))
    check = launch(
        command=(
            "Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='cmd.exe'\" | "
            f"Where-Object {{ $_.CommandLine -like '*vlm_launch={owner['launch']} *' }} | "
            "Select-Object -ExpandProperty ProcessId"
        )
    )
    assert check.returncode == 0 and not check.stdout.strip(), check.stderr


def test_stop_preserves_hidden_python_identity(data_dir, launch):
    run = data_dir / "run"
    run.mkdir(parents=True)
    created = "638500000000000000"
    record = dict(pid=12345, launch="a" * 32, created=created, children=[dict(pid=12346, created=created)])
    owner = run / "worker.pid.owner"
    owner.write_text(json.dumps(record))
    try:
        result = launch(
            command=(
                "function Get-CimInstance($Filter) { if ($Filter -like 'Name=*') { "
                "[pscustomobject]@{ProcessId=12346; ParentProcessId=12347; CommandLine=$null; "
                f"CreationDate=[datetime]::new({created}, [DateTimeKind]::Utc)}} }} }}; "
                "function cmd { throw 'unexpected taskkill' }; "
                r"scripts\vlm.ps1 stop"
            )
        )
        assert result.returncode != 0
        assert "Cannot verify PID 12346" in result.stderr
        assert "unexpected taskkill" not in result.stderr
        assert json.loads(owner.read_text()) == record
    finally:
        owner.unlink(missing_ok=True)


def test_initial_owner_write_failure_prevents_process_creation(data_dir, launch):
    result = launch(
        command=(
            "function Set-Content { throw 'owner write failed' }; "
            "function Start-Process { throw 'unexpected start' }; "
            f"scripts\\vlm.ps1 start -Detach -Port {free_port()}"
        )
    )
    assert result.returncode != 0
    assert "owner write failed" in result.stderr
    assert "unexpected start" not in result.stderr
    assert not list((data_dir / "run").glob("*.pid*"))


@pytest.mark.parametrize("pid", [0, 12345])
def test_incomplete_launch_preserved_for_original_account(data_dir, launch, pid):
    run = data_dir / "run"
    run.mkdir(parents=True)
    owner = run / "worker.pid.owner"
    record = dict(pid=pid, pending=not pid, launch="a" * 32, created="638500000000000000")
    record["context"] = "S-1-0-0:False"
    owner.write_text(json.dumps(record))
    try:
        for args in [("stop",), ("start", "-Detach", "-Port", "0")]:
            result = launch(*args)
            assert result.returncode != 0
            assert "Cannot verify incomplete launch" in result.stderr
            assert json.loads(owner.read_text()) == record
    finally:
        owner.unlink(missing_ok=True)


def test_setup_in_repository_with_brackets(tmp_path, launch):
    root = tmp_path / "Projet [test] (1)"
    (root / "scripts").mkdir(parents=True)
    (root / "backend").mkdir()
    setup = root / "scripts/setup.ps1"
    shutil.copy(ROOT / "scripts/setup.ps1", setup)
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", root / ".venv"], check=True)
    (root / "backend/alembic.py").write_text("print('migration invoked')")
    result = launch(command="& $env:SETUP_SCRIPT -SkipInstall -SkipFrontend", SETUP_SCRIPT=str(setup))
    assert result.returncode == 0, result.stderr
    assert "migration invoked" in result.stdout
    assert "Setup complete" in result.stdout
