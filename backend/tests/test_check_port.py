"""The launchers must refuse a busy port instead of reporting another server as their own."""

from __future__ import annotations

import errno
import os
import runpy
import socket
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_port.py"


def run(port: object, host: str = "127.0.0.1") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), host, str(port)], capture_output=True, text=True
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
    for port in ("-1", "0", "99999", "abc"):
        result = run(port)
        assert result.returncode == 1
        assert result.stderr.startswith("error: cannot listen on")
        assert "Traceback" not in result.stderr


def test_unbindable_address_requires_a_working_fallback(monkeypatch):
    check = runpy.run_path(str(SCRIPT))["port_in_use"]
    addresses = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("192.0.2.1", 0))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: addresses)
    bind = socket.socket.bind

    def fake_bind(sock, address):
        if address[0] == "192.0.2.1":
            raise OSError(errno.EADDRNOTAVAIL, "address unavailable")
        bind(sock, address)

    monkeypatch.setattr(socket.socket, "bind", fake_bind)
    with pytest.raises(OSError, match="address unavailable"):
        check("example.test", 8000)
    addresses.append((socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", 0)))
    assert not check("example.test", 8000)


def test_ipv6_loopback_when_available():
    try:
        server = socket.create_server(("::1", 0), family=socket.AF_INET6)
    except OSError:
        pytest.skip("IPv6 loopback unavailable")
    with server:
        port = server.getsockname()[1]
        busy = run(port, "::1")
        assert busy.returncode == 1
        assert "already in use" in busy.stderr
    assert run(port, "::1").returncode == 0


@pytest.mark.skipif(os.name != "nt", reason="Windows lets these two addresses share a port")
@pytest.mark.parametrize(("used", "wanted"), [("127.0.0.1", "0.0.0.0"), ("0.0.0.0", "127.0.0.1")])
def test_windows_shared_port_is_refused(used, wanted):
    with socket.socket() as server:
        server.bind((used, 0))
        server.listen()
        busy = run(server.getsockname()[1], wanted)
    assert busy.returncode == 1
    assert "already in use" in busy.stderr
