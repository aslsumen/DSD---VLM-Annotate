"""Publish this child's identity under vlm.sh's startup lock, then exec the service."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path


def publish(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as output:
            output.write(text)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def main() -> None:
    _, path, python, launch, *args = sys.argv
    # Keep fd 9 until exec. If the launcher dies during publication, stop
    # cannot inspect the records until this child has exec'd or exited.
    os.set_inheritable(9, False)
    pid = str(os.getpid())
    started = subprocess.check_output(
        ["ps", "-ww", "-p", pid, "-o", "lstart="],
        env=dict(os.environ, LC_ALL="C", TZ="UTC0"),
        text=True,
    )
    stamp = " ".join(started.split())
    if len(stamp.split()) != 5:
        sys.exit("cannot determine process start time")
    publish(Path(path + ".owner"), f"{pid} {launch} {stamp}\n")
    publish(Path(path), f"{pid}\n")
    os.execv(python, [python, "-X", f"vlm_launch={launch}", "-m", *args])


if __name__ == "__main__":
    main()
