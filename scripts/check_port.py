"""Exit 1 when HOST:PORT is already taken.  Used by vlm.sh and vlm.ps1 before they start the API.

Without this check, `start --detach` could report success while its own API had
failed to bind: the health probe was answered by the instance already on the port.
"""

from __future__ import annotations

import errno
import os
import socket
import sys


def port_in_use(host: str, port: int) -> bool:
    for family, kind, proto, _, address in socket.getaddrinfo(
        host, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE
    ):
        try:
            with socket.socket(family, kind, proto) as sock:
                if os.name == "posix":
                    # Same option as the server: a port in TIME_WAIT is free.  On Windows
                    # it would let two servers share the port and hide the conflict.
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                if family == socket.AF_INET6:
                    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                sock.bind(address)
        except OSError as exc:
            # Any other error (bad address, no IPv6...) is left for the server to report.
            if exc.errno == errno.EADDRINUSE:
                return True
    return False


def main(host: str, port: str) -> int:
    try:
        number = int(port)
        if not 0 <= number <= 65535:  # Linux would silently wrap it to another port
            raise ValueError("the port must be between 0 and 65535")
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
