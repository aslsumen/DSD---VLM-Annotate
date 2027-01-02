"""Exercise the Bash launcher against isolated SQLite databases and loopback ports."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(os.name != "posix", reason="Bash launcher")


@pytest.fixture
def launch(tmp_path):
    (tmp_path / "backend").symlink_to(ROOT / "backend", target_is_directory=True)
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("vlm.sh", "check_port.py"):
        shutil.copy(ROOT / "scripts" / name, scripts)
    python = tmp_path / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    python.write_text(
        "#!/bin/sh\n"
        'if [ "$2" = app.worker ] && [ "$FAIL_WORKER" = 1 ]; then exit 1; fi\n'
        'if [ "$2" = alembic ] && [ -f "$VLM_DATA_DIR/pause" ]; then\n'
        '  touch "$VLM_DATA_DIR/migrating"\n'
        '  while [ -f "$VLM_DATA_DIR/pause" ]; do sleep 0.05; done\n'
        "fi\n"
        'exec "$TEST_PYTHON" "$@"\n'
    )
    python.chmod(0o755)
    (tmp_path / ".env").touch()
    env = dict(
        os.environ,
        TEST_PYTHON=sys.executable,
        VLM_ENV_FILE=str(tmp_path / ".env"),
        VLM_DATA_DIR=str(tmp_path),
        VLM_DATABASE_URL=f"sqlite:///{tmp_path}/test.db",
        VLM_AUTH_REQUIRED="true",
        VLM_AUTO_CREATE_SCHEMA="false",
    )

    def run(*args, fail_worker=False, stderr=subprocess.PIPE):
        return subprocess.run(
            ["bash", str(scripts / "vlm.sh"), *args],
            env={**env, "FAIL_WORKER": str(int(fail_worker))},
            stdout=subprocess.PIPE,
            stderr=stderr,
            text=True,
            timeout=50,
        )

    try:
        yield run
    finally:
        if list((tmp_path / "run").glob("*.pid")):
            run("stop")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return str(sock.getsockname()[1])


def test_busy_port_rejected_before_migration(tmp_path, launch):
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        result = launch("start", "--detach", "--port", str(server.getsockname()[1]))
    assert result.returncode == 1
    assert "already in use" in result.stderr
    assert not (tmp_path / "test.db").exists()


@pytest.mark.parametrize("options", [[], ["--detach"]])
def test_foreign_health_response_after_preflight_is_rejected(tmp_path, launch, options):
    requests = []

    class OtherAPI(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_response(200)
            self.send_header("X-VLM-Instance", "another-launch")
            self.end_headers()

    # Simulate the port becoming occupied after a successful check, without
    # depending on the exact timing of the migration or Uvicorn's failed bind.
    (tmp_path / "scripts/check_port.py").write_text("raise SystemExit(0)\n")
    with HTTPServer(("127.0.0.1", 0), OtherAPI) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = launch("start", "--port", str(server.server_port), *options)
        finally:
            server.shutdown()
            thread.join()
    assert "/api/v1/health" in requests
    assert result.returncode == 1
    assert "Running:" not in result.stdout
    assert not list((tmp_path / "run").glob("*.pid"))


def test_worker_failure_aborts_startup(tmp_path, launch):
    result = launch("start", "--detach", "--port", free_port(), fail_worker=True)
    assert result.returncode == 1
    assert "failed to start" in result.stderr
    assert "Running:" not in result.stdout
    assert not list((tmp_path / "run").glob("*.pid"))


def test_detached_start_and_stop(tmp_path, launch):
    port = free_port()
    result = launch("start", "--detach", "--port", port)
    assert result.returncode == 0, result.stderr
    assert f"Running: http://127.0.0.1:{port}" in result.stdout
    assert (tmp_path / "run/api.pid").exists()
    assert (tmp_path / "run/worker.pid").exists()
    assert launch("stop").returncode == 0
    assert not list((tmp_path / "run").glob("*.pid"))


def test_concurrent_start_refused_before_migration(tmp_path, launch):
    import fcntl

    run_dir = tmp_path / "run"
    run_dir.mkdir()
    with (run_dir / "start.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = launch("start", "--detach", "--port", free_port())
    assert result.returncode == 1
    assert "another start or stop is in progress" in result.stderr
    assert not (tmp_path / "test.db").exists()


def test_stop_during_migration_waits_for_both_children(tmp_path, launch):
    pause = tmp_path / "pause"
    pause.touch()

    def wait_for(predicate, task):
        deadline = time.monotonic() + 10
        while not predicate():
            assert not task.done() and time.monotonic() < deadline
            time.sleep(0.05)

    log = tmp_path / "stop.log"
    with ThreadPoolExecutor(max_workers=2) as pool, log.open("w") as stderr:
        start = pool.submit(launch, "start", "--detach", "--port", free_port())
        try:
            wait_for((tmp_path / "migrating").exists, start)
            stop = pool.submit(launch, "stop", stderr=stderr)
            wait_for(lambda: "Waiting for the current start or stop" in log.read_text(), stop)
        finally:
            pause.unlink()
        started = start.result()
        stopped = stop.result()
    assert started.returncode == 0, started.stderr
    assert stopped.returncode == 0, log.read_text()
    assert not list((tmp_path / "run").glob("*.pid"))


@pytest.mark.skipif(not shutil.which("bash"), reason="requires Bash")
def test_cleanup_keeps_surviving_pid_and_respects_restart(tmp_path):
    # Run only the shutdown functions. Simulate a process refusing both signals.
    source = (ROOT / "scripts/vlm.sh").read_text()
    functions = source[source.index("read_pid()"):source.index("api_ready()")]
    functions += source[source.index("cleanup()"):source.index("enter_lock()")]
    script = r"""
set -eu
API_PID=api.pid WORKER_PID=worker.pid
API_CHILD=123 WORKER_CHILD=456 TAIL_PID="" LOCK_HELD=0
echo 123 >api.pid
echo 456 >worker.pid
enter_lock() { [ "$1" = stop ] && LOCK_HELD=1; }
alive() { [ "$1" = 123 ]; }
kill() { return 1; }
sleep() { :; }
if cleanup; then exit 1; fi
[ "$LOCK_HELD" = 1 ]
[ "$(read_pid api.pid)" = 123 ]
[ ! -e worker.pid ]
echo 789 >api.pid
cleanup
[ "$(read_pid api.pid)" = 789 ]
"""
    subprocess.run([shutil.which("bash")], cwd=tmp_path, input=(functions + script).encode(), check=True)
