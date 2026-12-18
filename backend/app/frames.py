"""Frame <-> seconds conversion for frame-accurate videos.

One rule, mirrored in ``frontend/src/lib/frames.ts`` (keep them identical):

* A boundary in seconds names the first frame at or after that boundary:
  ``frame_at(t, fps) = floor(t * fps + 0.5 + 1e-9)``.  Round-to-nearest rather than
  ``floor`` because stored seconds are rounded to milliseconds, so the edge of frame
  ``n`` is stored up to 0.5 ms off ``n / fps`` in either direction; half a frame of
  slack absorbs that.  It is *not* Python's ``round`` (banker's rounding).
* The edge of frame ``n`` is ``n / fps`` seconds (stored through ``round_seconds``).
* An interval ``[start, end)`` covers frames ``frame_at(start) .. frame_at(end) - 1``;
  the review UI shows that last frame as the end.
"""

from __future__ import annotations

import math

from .validation import round_seconds

#: Absorbs float noise when ``t * fps`` lands exactly on a half-frame.
_NUDGE = 1e-9


def frame_at(seconds: float, fps: float) -> int:
    return math.floor(seconds * fps + 0.5 + _NUDGE)


def frame_edge(frame: int, fps: float) -> float:
    """Seconds (as stored) of the leading edge of ``frame``."""
    return round_seconds(frame / fps)


def last_included_frame(end_seconds: float, fps: float) -> int:
    """Index of the last frame inside the half-open interval ending at ``end_seconds``."""
    return frame_at(end_seconds, fps) - 1


def frame_span(
    start_seconds: float, end_seconds: float, fps: float, frame_count: int
) -> tuple[int, int]:
    """Frames ``[first, end_exclusive)`` covered by an interval, clamped to the video.

    ``end_exclusive - first`` is below 1 when the interval holds no whole frame.
    """
    first = max(0, frame_at(start_seconds, fps))
    return first, min(frame_count, frame_at(end_seconds, fps))


def snap_to_frames(
    start_seconds: float, end_seconds: float, fps: float, frame_count: int
) -> tuple[float, float] | None:
    """Snap an interval to frame edges; ``None`` when no whole frame fits in it."""
    first, end_exclusive = frame_span(start_seconds, end_seconds, fps, frame_count)
    if end_exclusive <= first:
        return None
    return frame_edge(first, fps), frame_edge(end_exclusive, fps)


def frame_cut_window(first: int, last: int, fps: float) -> tuple[float, float]:
    """``(start, end)`` seconds for a clip holding exactly frames ``first..last`` (inclusive).

    The extractor rounds both arguments to milliseconds and ffmpeg re-times the kept
    frames onto a constant-frame-rate grid relative to ``-ss``, so neither end may sit
    on a frame edge or half a frame from one (measured on ffmpeg 9.0 at 23.976 fps:
    ``-ss`` exactly on frame n's timestamp rounded up by 0.5 ms drops that frame, and a
    first frame landing 0.5 frame after ``-ss`` makes the clip length depend on the
    frame number):

    * start = 1-2 ms before frame ``first``: far enough that the ms rounding cannot
      push ``-ss`` past it, far closer than a frame so the previous frame stays out and
      the first kept frame lands in output slot 0;
    * end = half a frame after frame ``last``: the next frame starts a full frame later
      and the ms rounding of ``-t`` is two orders of magnitude smaller than the margin.
    """
    count = last - first + 1
    edge = first / fps
    start = max(0.0, math.floor(edge * 1000) / 1000 - 0.001)
    return start, edge + (count - 0.5) / fps
