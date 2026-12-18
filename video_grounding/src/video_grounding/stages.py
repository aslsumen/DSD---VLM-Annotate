"""Typed stage events: the engine's second, optional progress channel next to the float callback.

The float callback stays the cancel/preemption checkpoint and keeps one monotonic overall percentage.
`on_stage` carries the detail behind it (which stage, windows done/total, cut vs model time) so a UI can
show *where* a long job is. Events are emitted only from scheduler code that is not inside a
``try/except Exception`` (never from the per-window retry loop or the backend), so an exception raised by
the receiver (a cancel) propagates instead of being recorded as a failed window.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

STAGES = ("preparing", "scanning", "refining", "verifying", "finalizing")


@dataclass(frozen=True)
class StageEvent:
    """One stage transition or progress tick.

    phase "start" / "end" mark transitions; "tick" is progress inside a stage. ``total`` / ``done`` describe
    the current batch of windows (refine runs several batches: ``pass_no`` 1 is the initial tiles, later
    numbers are Stage-C extension passes; verify counts events). The remaining counters are cumulative for
    the stage in this run:

    processed  windows actually scored this run (the only ones that say anything about speed)
    skipped    windows already finished before this run, replayed on resume
    failed     windows that ended permanent_failed (coverage gaps), whether now or in an earlier run
    cut_s      wall time spent cutting window clips
    model_s    wall time around the whole per-window grounding call: OOM downgrade retries, decoding,
               feature-cache reads and the GPU, not just the forward pass
    """

    stage: str
    phase: Literal["start", "tick", "end"]
    total: int = 0
    done: int = 0
    processed: int = 0
    skipped: int = 0
    failed: int = 0
    cut_s: float = 0.0
    model_s: float = 0.0
    cache_hits: int = 0
    oom_retries: int = 0
    pass_no: int = 0
    query_index: int = 0
    query_count: int = 0
    empty: bool = False  # on "end": the stage had nothing to do (refine off / no spans, zero windows)


StageCallback = Callable[[StageEvent], None]
