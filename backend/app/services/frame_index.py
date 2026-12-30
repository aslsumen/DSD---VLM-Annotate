"""Frame index of a video from its container timestamps (pure parsing and checks).

``ffmpeg -c copy -f framemd5`` lists one line per video packet (no decoding), which
gives the presentation timestamp of every frame.  A video is *frame-accurate* when
frame ``i`` sits at ``i / fps`` seconds: then a frame number and a time in seconds
convert to each other without ambiguity (see ``app/frames.py``).  Anything else
(variable frame rate, a start offset, a container other than MP4/MOV) keeps the
seconds-based review.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

#: Containers whose timestamps the browser plays back exactly as ffmpeg reads them.
FRAME_ACCURATE_EXTENSIONS = frozenset({".mp4", ".mov", ".m4v"})

#: Common nominal frame rates; a measured rate within ``_SNAP_TOLERANCE`` of one is
#: replaced by it so 23.976 is stored as 24000/1001, not as 23.9760239...-ish noise.
_NOMINAL_RATES = tuple(
    Fraction(value)
    for value in (
        Fraction(10),
        Fraction(12),
        Fraction(15),
        Fraction(24000, 1001),
        Fraction(24),
        Fraction(25),
        Fraction(30000, 1001),
        Fraction(30),
        Fraction(48000, 1001),
        Fraction(48),
        Fraction(50),
        Fraction(60000, 1001),
        Fraction(60),
        Fraction(120000, 1001),
        Fraction(120),
    )
)
_SNAP_TOLERANCE = 5e-4  # 24 vs 23.976 differ by 1e-3, so half of that; `_fits` is the real check

#: Largest deviation of any frame's timestamp from ``i / rate``, in frames.  Real
#: encoders stamp frames with jitter and drift (a two-hour lecture recording sits 0.08
#: frame off at the end), so exact spacing would reject nearly every long video.  The
#: review maps seconds to frames by rounding to the nearest frame (``frame_at``) and
#: seeks to frame centres, which tolerate half a frame; accepting a quarter leaves
#: the other half as headroom for the stored-millisecond rounding and the browser's
#: own timestamp rounding.  A variable-frame-rate video deviates by more than this.
MAX_PTS_DEVIATION_FRAMES = Fraction(1, 4)


@dataclass(frozen=True)
class FrameIndex:
    frame_count: int
    fps: float
    fps_exact: Fraction


def parse_framemd5(text: str) -> tuple[Fraction, list[int]] | None:
    """Return ``(time_base, presentation timestamps)`` from ``framemd5`` output."""
    time_base: Fraction | None = None
    pts: list[int] = []
    for line in text.splitlines():
        if line.startswith("#tb"):
            try:
                _, ratio = line.split(":", 1)
                numerator, denominator = ratio.strip().split("/")
                time_base = Fraction(int(numerator), int(denominator))
            except (ValueError, ZeroDivisionError):
                return None
            continue
        if not line or line.startswith("#"):
            continue
        fields = [field.strip() for field in line.split(",")]
        if len(fields) < 3:
            return None
        try:
            pts.append(int(fields[2]))
        except ValueError:
            return None
    if time_base is None or time_base <= 0 or not pts:
        return None
    return time_base, pts


@dataclass(frozen=True)
class PacketTimeline:
    """Per-stream container timestamps of a file, read without decoding.

    ``packets[stream]`` holds ``(pts, duration)`` in ticks of ``time_bases[stream]``;
    ``media_types[stream]`` is the framemd5 media type (``"video"``, ``"audio"``, ...).
    """

    time_bases: dict[int, Fraction]
    media_types: dict[int, str]
    packets: dict[int, list[tuple[int, int]]]


def parse_framemd5_packets(text: str) -> PacketTimeline | None:
    """Return the per-stream packet timeline of ``framemd5`` output, or ``None``."""
    time_bases: dict[int, Fraction] = {}
    media_types: dict[int, str] = {}
    packets: dict[int, list[tuple[int, int]]] = {}
    for line in text.splitlines():
        if line.startswith("#tb "):
            try:
                stream_field, _, ratio = line.removeprefix("#tb ").partition(":")
                stream = int(stream_field.strip())
                numerator, denominator = ratio.strip().split("/")
                time_bases[stream] = Fraction(int(numerator), int(denominator))
            except (ValueError, ZeroDivisionError):
                return None
            continue
        if line.startswith("#media_type"):
            try:
                stream_field, _, media_type = line.removeprefix("#media_type").partition(":")
                media_types[int(stream_field.strip())] = media_type.strip()
            except ValueError:
                return None
            continue
        if not line or line.startswith("#"):
            continue
        fields = [field.strip() for field in line.split(",")]
        if len(fields) < 4:
            return None
        try:
            stream = int(fields[0])
            pts = int(fields[2])
            duration = int(fields[3])
        except ValueError:
            return None
        packets.setdefault(stream, []).append((pts, duration))
    if not time_bases or not packets:
        return None
    return PacketTimeline(time_bases=time_bases, media_types=media_types, packets=packets)


def _fitted_rate(pts: list[int], time_base: Fraction) -> Fraction:
    """Frame rate of the least-squares line through ``(index, pts)``.

    Not the first-to-last span: jitter on those two stamps alone would skew the rate by
    ``jitter / frame_count``, which is a whole frame over a long video.  Exact integer sums.
    """
    n = len(pts)
    sum_i = n * (n - 1) // 2
    sum_ii = (n - 1) * n * (2 * n - 1) // 6
    sum_p = sum(pts)
    sum_ip = sum(index * value for index, value in enumerate(pts))
    ticks_per_frame = Fraction(n * sum_ip - sum_i * sum_p, n * sum_ii - sum_i * sum_i)
    return 1 / (ticks_per_frame * time_base)


def _candidate_rates(pts: list[int], time_base: Fraction) -> list[Fraction]:
    measured = _fitted_rate(pts, time_base)
    rates = [
        nominal
        for nominal in _NOMINAL_RATES
        if abs(float(measured / nominal) - 1.0) <= _SNAP_TOLERANCE
    ]
    rates.append(measured)
    return rates


def _fits(pts: list[int], rate: Fraction, time_base: Fraction) -> bool:
    """Whether frame ``i`` lies within ``MAX_PTS_DEVIATION_FRAMES`` of ``i / rate`` for every ``i``.

    Checked against the fitted rate rather than frame-to-frame, so a slow drift cannot
    accumulate unnoticed and a single late frame cannot hide behind its neighbours.  The
    first frame is compared too: it must start at time zero within the same bound.
    Exact integer arithmetic throughout (no float rounding at the boundary).
    """
    scale = time_base * rate  # frames per tick
    limit = MAX_PTS_DEVIATION_FRAMES
    return all(abs(value * scale - index) <= limit for index, value in enumerate(pts))


def analyse_frame_index(
    extension: str, time_base: Fraction, raw_pts: list[int]
) -> FrameIndex | None:
    """``FrameIndex`` for a frame-accurate video, ``None`` otherwise."""
    if extension.lower() not in FRAME_ACCURATE_EXTENSIONS:
        return None
    pts = sorted(raw_pts)
    if len(pts) < 2 or pts[0] == pts[-1]:
        return None
    # Frame 0 starts at time zero or just after it.  A negative start is excluded: the
    # export seeks from `max(0, ...)` and the browser plays the file from 0.
    if pts[0] < 0:
        return None
    for rate in _candidate_rates(pts, time_base):
        if _fits(pts, rate, time_base):
            return FrameIndex(frame_count=len(pts), fps=float(rate), fps_exact=rate)
    return None
