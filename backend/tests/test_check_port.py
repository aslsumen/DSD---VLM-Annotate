"""The launchers must refuse a busy port instead of reporting another server as their own."""

from __future__ import annotations

import socket
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_port.py"


def run(port: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "127.0.0.1", str(port)], capture_output=True, text=True
    )


def test_busy_port_is_refused_then_accepted_once_free():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        busy = run(port)
        assert busy.returncode == 1
        assert f"127.0.0.1:{port} is already in use" in busy.stderr
    assert run(port).returncode == 0


def test_invalid_port_is_reported_without_a_traceback():
    for port in ("99999", "abc"):
        result = run(port)
        assert result.returncode == 1
        assert result.stderr.startswith("error: cannot listen on")
        assert "Traceback" not in result.stderr
