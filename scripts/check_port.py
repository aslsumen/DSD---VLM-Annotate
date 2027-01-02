"""Reject busy or unusable addresses before migration. This does not reserve the port."""

from __future__ import annotations

import errno
import os
import socket
import sys


def claim(family: int, kind: int, proto: int, address: tuple, *options: tuple[int, int]) -> None:
    with socket.socket(family, kind, proto) as sock:
        if family == socket.AF_INET6:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        for level, option in options:
            sock.setsockopt(level, option, 1)
        sock.bind(address)


def port_in_use(host: str, port: int) -> bool:
    bound = False
    last_error = None
    for family, kind, proto, _, address in socket.getaddrinfo(
        host, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE
    ):
        try:
            if os.name == "nt":
                # Windows lets 127.0.0.1 and 0.0.0.0 share a port.  The exclusive option
                # reveals a server on one address when we want all of them; the second
                # bind reveals a server on all addresses when we want only one.
                exclusive = (socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE)
                claim(family, kind, proto, address, exclusive)
                wildcard = "::" if family == socket.AF_INET6 else "0.0.0.0"
                claim(family, kind, proto, (wildcard, port))
            else:
                # Same option as the server: a port in TIME_WAIT is free.
                claim(family, kind, proto, address, (socket.SOL_SOCKET, socket.SO_REUSEADDR))
            bound = True
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                return True
            last_error = exc
    # A hostname may resolve to both IPv4 and IPv6 on a single-stack machine.
    if not bound:
        raise last_error or OSError("no usable address")
    return False


def main(host: str, port: str) -> int:
    try:
        number = int(port)
        if not 1 <= number <= 65535:  # Port 0 would select an unknown ephemeral port.
            raise ValueError("the port must be between 1 and 65535")
        busy = port_in_use(host, number)
    except (OSError, ValueError) as exc:
        print(f"error: cannot listen on {host}:{port}: {exc}", file=sys.stderr)
        return 1
    if busy:
        print(
            f"error: {host}:{port} is already in use, maybe by another VLM Annotate. "
            "Stop that program or start on another port (--port 8001, or -Port 8001 on Windows).",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
