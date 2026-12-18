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


def _run_vfr(args: list[str], output: str) -> None:
    """Run ffmpeg keeping the filter-set timestamps (``-fps_mode`` on new, ``-vsync`` on old ffmpeg)."""
    try:
        _run([*args, "-fps_mode", "vfr", output])
    except AssertionError:
        _run([*args, "-vsync", "vfr", output])


def jittered_source(
    path: Path,
    rate: str,
    frames: int,
    *,
    jitter: float = 0.2,
    drift: float = 0.04,
    audio: bool = True,
) -> Path:
    """Like :func:`frame_source`, but frame ``i`` is stamped ``i/rate`` plus a deviation.

    The deviation is ``jitter`` frames of sine noise plus a slow drift reaching ``drift``
    frames at the last frame, the way real encoders stamp frames (a lecture recording
    drifts 0.08 frame in two hours).  Pixels are lossless, so a cut can be checked frame
    by frame.  ``audio`` adds a tone so the cut's audio path runs too.
    """
    base = frame_source(path.with_name(path.stem + "_base.mp4"), rate, frames)
    stamp = f"setpts='(N+{jitter}*sin(N*2.3)+{drift}*N/{frames})/({rate})/TB'"
    inputs = ["-i", str(base)]
    if audio:
        inputs += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100"]
    _run_vfr(
        [
            *inputs, "-map", "0:v:0", *(["-map", "1:a:0", "-shortest"] if audio else []),
            "-vf", stamp, "-c:v", "libx264", "-qp", "0", "-bf", "2", "-pix_fmt", "yuv420p",
            "-enc_time_base", "1/90000", "-video_track_timescale", "90000", *(["-c:a", "aac"] if audio else []),
        ],
        str(path),
    )  # fmt: skip
    return path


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
