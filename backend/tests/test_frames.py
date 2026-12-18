"""The shared seconds<->frame rule (mirrored in frontend/src/lib/frames.ts)."""

from __future__ import annotations

import pytest
from app.frames import (
    frame_at,
    frame_edge,
    frame_select_window,
    frame_span,
    last_included_frame,
    snap_to_frames,
)

FPS_VALUES = [12, 24000 / 1001, 24, 25, 30000 / 1001, 30, 50, 60000 / 1001, 60]
THREE_HOURS = 3 * 3600


@pytest.mark.parametrize("fps", FPS_VALUES)
def test_every_stored_edge_maps_back_to_its_frame(fps: float) -> None:
    # The stored edge is rounded to ms (+-0.5 ms); nearest-frame rounding absorbs that.
    for n in range(int(THREE_HOURS * fps)):
        assert frame_at(frame_edge(n, fps), fps) == n


@pytest.mark.parametrize("fps", FPS_VALUES)
def test_snapping_is_idempotent(fps: float) -> None:
    total = int(THREE_HOURS * fps)
    for n in range(0, total - 3, 7):
        start, end = frame_edge(n, fps), frame_edge(n + 3, fps)
        first = snap_to_frames(start, end, fps, total)
        assert first == (start, end)
        assert snap_to_frames(*first, fps, total) == first


@pytest.mark.parametrize("fps", FPS_VALUES)
def test_off_grid_seconds_snap_to_the_nearest_boundary(fps: float) -> None:
    total = int(THREE_HOURS * fps)
    for n in range(0, 5000):
        # A quarter frame either side still names frame n.
        assert frame_at((n - 0.25) / fps, fps) == n
        assert frame_at((n + 0.25) / fps, fps) == n
        assert frame_at((n + 0.75) / fps, fps) == n + 1
    assert snap_to_frames(0.5, 2.0, fps, total) is not None


def test_half_frame_ties_round_up_not_to_even() -> None:
    # Python's round() would send both 0.5 and 2.5 to even numbers.
    assert [frame_at(t, 10) for t in (0.05, 0.25, 0.35)] == [1, 3, 4]


def test_last_included_frame_and_span() -> None:
    fps = 25.0
    start, end = frame_edge(10, fps), frame_edge(15, fps)
    assert last_included_frame(end, fps) == 14
    assert frame_span(start, end, fps, 1000) == (10, 15)
    assert frame_span(start, 9999.0, fps, 100) == (10, 100)  # clamped to the video
    assert snap_to_frames(start, frame_edge(10, fps), fps, 1000) is None  # no whole frame
    assert snap_to_frames(0.401, 0.409, fps, 1000) is None  # both snap to frame 10


@pytest.mark.parametrize("fps", FPS_VALUES)
def test_select_window_sits_half_a_frame_outside_the_cut_frames(fps: float) -> None:
    for first, last in [(0, 0), (0, 9), (5, 17), (1234, 1234), (1234, 4000)]:
        start, end = frame_select_window(first, last, fps)
        # Frame i is kept when its timestamp is in [start, end): first..last and no more,
        # even if it is stamped up to 0.5 frame off its slot i / fps.
        assert start == pytest.approx((first - 0.5) / fps)
        assert end == pytest.approx((last + 0.5) / fps)
        for deviation in (-0.49, 0.0, 0.49):
            kept = [i for i in range(first - 2, last + 3) if start <= (i + deviation) / fps < end]
            assert kept == [i for i in range(first - 2, last + 3) if first <= i <= last]
