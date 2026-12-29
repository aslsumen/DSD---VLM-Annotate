"""Generate small videos whose frames can be told apart, with the bundled ffmpeg.

Frame ``i`` of a ``frame_source`` video carries ``i`` as 16 black/white 10 px blocks in
one row, so a decoded frame (even after lossy re-encoding) reads back as its source
frame number.  Used by the frame-accuracy tests; needs no font or ffprobe.
"""

from __future__ import annotations

import subprocess
from fractions import Fraction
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
            "-enc_time_base", "1/90000", "-video_track_timescale", "90000",
            "-movflags", "+faststart", *(["-c:a", "aac"] if audio else []),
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


def variable_rate_source(
    path: Path,
    *,
    slow_seconds: float = 4.0,
    slow_rate: int = 5,
    fast_seconds: float = 4.0,
    fast_rate: int = 30,
    audio: bool = True,
) -> Path:
    """A variable-frame-rate source: a slow section followed by a fast section.

    Frame ``i`` is stamped ``i/slow_rate`` in the slow part and
    ``slow_seconds + (i-slow_frames)/fast_rate`` in the fast part.  The whole-video
    average fps lies between the two rates, so it is wrong for both sections.
    """
    slow_frames = round(slow_seconds * slow_rate)
    fast_frames = round(fast_seconds * fast_rate)
    base = frame_source(
        path.with_name(path.stem + "_base.mp4"), str(fast_rate), slow_frames + fast_frames
    )
    stamp = (
        f"setpts='if(lt(N,{slow_frames}),N/{slow_rate},"
        f"{slow_seconds}+(N-{slow_frames})/{fast_rate})/TB'"
    )
    inputs = ["-i", str(base)]
    if audio:
        inputs += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100"]
    _run_vfr(
        [
            *inputs, "-map", "0:v:0", *(["-map", "1:a:0", "-shortest"] if audio else []),
            "-vf", stamp, "-c:v", "libx264", "-qp", "0", "-bf", "2", "-pix_fmt", "yuv420p",
            "-enc_time_base", "1/90000", "-video_track_timescale", "90000",
            "-movflags", "+faststart", *(["-c:a", "aac"] if audio else []),
        ],
        str(path),
    )  # fmt: skip
    return path


def audio_longer_source(
    path: Path, *, video_seconds: float = 3.0, rate: str = "30", audio_seconds: float = 3.05
) -> Path:
    """A source whose sound runs slightly past the picture.

    An MP4 with exact video stays frame-accurate; MKV uses the seconds path.
    """
    video = frame_source(
        path.with_name(path.stem + "_v.mp4"),
        rate,
        round(video_seconds * float(Fraction(rate))),
    )
    _run(
        [
            "-i", str(video),
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={audio_seconds}",
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", str(path),
        ]
    )  # fmt: skip
    return path


def delayed_picture_source(
    path: Path, *, delay: float = 0.5, video_seconds: float = 3.0, rate: str = "30"
) -> Path:
    """A non-frame-accurate (MKV) source whose picture starts ``delay`` s after the sound."""
    video = frame_source(
        path.with_name(path.stem + "_v.mp4"),
        rate,
        round(video_seconds * float(Fraction(rate))),
    )
    _run(
        [
            "-itsoffset", f"{delay}", "-i", str(video),
            "-f", "lavfi", "-i",
            f"sine=frequency=440:sample_rate=44100:duration={delay + video_seconds}",
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", str(path),
        ]
    )  # fmt: skip
    return path


def mux_audio(video: Path, destination: Path, *, audio_seconds: float) -> Path:
    """Remux ``video`` with a tone track into a faststart MP4."""
    _run(
        [
            "-i", str(video),
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={audio_seconds}",
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-movflags", "+faststart", str(destination),
        ]
    )  # fmt: skip
    return destination


def shift_timestamps(source: Path, destination: Path, seconds: float) -> Path:
    """Remux ``source`` with every stream's timestamps moved by ``seconds``."""
    _run(
        [
            "-i", str(source),
            "-c", "copy",
            "-output_ts_offset", f"{seconds:g}",
            str(destination),
        ]
    )  # fmt: skip
    return destination


def truncate_copy(source: Path, destination: Path, keep_fraction: float) -> Path:
    """Copy ``source`` keeping only a prefix of its bytes (a truncated file)."""
    data = source.read_bytes()
    destination.write_bytes(data[: max(1, int(len(data) * keep_fraction))])
    return destination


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
