"""Generate small videos whose frames can be told apart, with the bundled ffmpeg.

Frame ``i`` of a ``frame_source`` video carries ``i`` as 16 black/white 10 px blocks in
one row, so a decoded frame (even after lossy re-encoding) reads back as its source
frame number.  Used by the frame-accuracy tests; needs no font or ffprobe.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from app.services.media import resolve_ffmpeg_binary

WIDTH, HEIGHT, BITS, BLOCK = 160, 16, 16, 10
_GEQ = "lum='gte(mod(floor(N/pow(2,floor(X/10))),2),1)*219+16'"


def _run(args: list[str]) -> None:
    result = subprocess.run(
        [resolve_ffmpeg_binary(), "-hide_banner", "-loglevel", "error", "-y", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def frame_source(path: Path, rate: str, frames: int, extra: list[str] | None = None) -> Path:
    """Lossless H.264 (with B-frames, so decode order differs from display order)."""
    _run(
        [
            "-f", "lavfi",
            "-i", f"color=c=black:size={WIDTH}x{HEIGHT}:rate={rate},format=gray,geq={_GEQ}",
            "-frames:v", str(frames),
            "-c:v", "libx264", "-qp", "0", "-bf", "2", "-pix_fmt", "yuv420p",
            *(extra or []),
            str(path),
        ]
    )  # fmt: skip
    return path


def decode_frame_numbers(path: Path) -> list[int]:
    """Source frame number of every frame of ``path``, in display order."""
    result = subprocess.run(
        [
            resolve_ffmpeg_binary(), "-hide_banner", "-loglevel", "error", "-i", str(path),
            "-map", "0:v:0", "-vf", f"scale={WIDTH}:{HEIGHT}:flags=neighbor",
            "-pix_fmt", "gray", "-f", "rawvideo", "-",
        ],
        capture_output=True,
        check=True,
    )  # fmt: skip
    raw, size = result.stdout, WIDTH * HEIGHT
    numbers = []
    for frame in range(len(raw) // size):
        row = raw[frame * size + (HEIGHT // 2) * WIDTH :][:WIDTH]
        numbers.append(
            sum((1 if row[bit * BLOCK + BLOCK // 2] > 128 else 0) << bit for bit in range(BITS))
        )
    return numbers
