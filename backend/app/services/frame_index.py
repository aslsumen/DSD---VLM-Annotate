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
_SNAP_TOLERANCE = 2e-4  # 24 vs 23.976 differ by 1e-3; stays well clear of that

#: A timestamp tick may not exceed this share of a frame, or "within one tick" would
#: no longer pin a frame down.
_MAX_TICK_FRAME_SHARE = 0.25

#: Largest accepted offset of the first frame from time zero, in frames.
_MAX_START_OFFSET_FRAMES = 0.1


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


def _candidate_rates(span_ticks: int, intervals: int, time_base: Fraction) -> list[Fraction]:
    measured = Fraction(intervals) / (Fraction(span_ticks) * time_base)
    rates = [
        nominal
        for nominal in _NOMINAL_RATES
        if abs(float(measured / nominal) - 1.0) <= _SNAP_TOLERANCE
    ]
    rates.append(measured)
    return rates


def _fits(pts: list[int], rate: Fraction, time_base: Fraction) -> bool:
    """Whether frame ``i`` lies within one timestamp tick of ``i / rate`` for every ``i``.

    One tick, because the container stores integer ticks: a constant-rate stream whose
    frame length is not a whole number of ticks (e.g. 3753.75 ticks at 90 kHz) rounds
    each timestamp by less than a tick, so deltas differ by one tick without the video
    being variable-rate.  Checking each frame against the fitted rate rather than just
    delta-against-median also stops a slow drift from accumulating.
    """
    ticks_per_frame = 1 / (rate * time_base)
    if float(time_base * rate) > _MAX_TICK_FRAME_SHARE:
        return False
    num, den = ticks_per_frame.numerator, ticks_per_frame.denominator
    origin = pts[0]
    return all(abs((value - origin) * den - index * num) <= den for index, value in enumerate(pts))


def analyse_frame_index(
    extension: str, time_base: Fraction, raw_pts: list[int]
) -> FrameIndex | None:
    """``FrameIndex`` for a frame-accurate video, ``None`` otherwise."""
    if extension.lower() not in FRAME_ACCURATE_EXTENSIONS:
        return None
    pts = sorted(raw_pts)
    if len(pts) < 2 or pts[0] == pts[-1]:
        return None
    for rate in _candidate_rates(pts[-1] - pts[0], len(pts) - 1, time_base):
        if not _fits(pts, rate, time_base):
            continue
        # Frame 0 must sit at the start of the timeline.  An offset of half a frame
        # would already make `frame_at` and the browser's frame disagree; clip cutting
        # (`frames.frame_cut_window`) needs more headroom, hence the stricter 0.1 frame,
        # and a negative start would be dropped by `-ss 0`.
        if not 0 <= float(pts[0] * time_base * rate) < _MAX_START_OFFSET_FRAMES:
            return None
        return FrameIndex(frame_count=len(pts), fps=float(rate), fps_exact=rate)
    return None
