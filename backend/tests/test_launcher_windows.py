"""Exercise the PowerShell launcher against isolated SQLite databases and loopback ports."""

from __future__ import annotations

import os
import socket
import sqlite3
import subprocess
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
    return tmp_path / "donn\u00e9es (1)"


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
        if list((data_dir / "run").glob("*.pid")):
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
    # Logs and pid files belong next to the database, even when the path has an accent.
    assert {"logs", "run", "tmp", "vlm_annotate.db"} <= {p.name for p in data_dir.iterdir()}
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("donn")] == [data_dir.name]

    again = launch("start", "-Detach", "-Port", free_port())
    assert again.returncode == 1
    assert "already running for this data dir" in again.stderr

    assert launch("stop").returncode == 0
    assert not pid_files(data_dir)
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
