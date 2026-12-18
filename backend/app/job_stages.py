"""Per-video staged progress of a processing job.

A job's overall ``progress`` is one float. ``stages_json`` keeps the detail behind it: which stage the job
is in, how many windows are done, how the time splits. The shape is fixed and bounded (a handful of stages,
a dozen numbers each), so it is safe to rewrite about once a second::

    {"v": 1, "attempt": 2, "resumed": true,
     "plan": ["queued", "preparing", "scanning", "refining", "finalizing", "clips"],
     "live": {"stage": "scanning", "started_at": "...", "total": 149, "done": 112, "processed": 112,
              "skipped": 0, "failed": 0, "cut_s": 65.2, "model_s": 615.4, "cache_hits": 0,
              "oom_retries": 0, "pass": 1, "query_index": 0, "query_count": 1} | null,
     "summary": {"scanning": {"status": "done" | "empty" | "interrupted", "seconds": 680.1, ...counters}}}

``live`` describes the stage in progress and only means something while the job is running and ``attempt``
equals the job's current attempt; the summary stays after the job finishes so stage durations can feed speed
reports. Everything here is pure (no database): the pipeline decides when to write.

Stage events come from the engine as ``video_grounding.stages.StageEvent`` objects; they are read by
attribute so the backend does not import the engine.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

VERSION = 1
STAGED_PLAN = ("queued", "preparing", "scanning", "refining", "finalizing", "clips")
GENERIC_PLAN = ("queued", "analyzing", "finalizing", "clips")
_COUNTERS = (
    "total",
    "done",
    "processed",
    "skipped",
    "failed",
    "cut_s",
    "model_s",
    "cache_hits",
    "oom_retries",
)
_SUMMARY_COUNTERS = (
    "processed",
    "skipped",
    "failed",
    "cut_s",
    "model_s",
    "cache_hits",
    "oom_retries",
)
ENGINE_STAGES = ("preparing", "scanning", "refining", "finalizing")
WRITE_INTERVAL_SECONDS = 1.0


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _blank_live(stage: str, started_at: datetime) -> dict[str, Any]:
    live: dict[str, Any] = {"stage": stage, "started_at": started_at.isoformat()}
    live.update({k: 0 for k in _COUNTERS})
    live.update({"cut_s": 0.0, "model_s": 0.0, "pass": 0, "query_index": 0, "query_count": 0})
    return live


class StageRecorder:
    """In-memory state of one attempt's stages. Not thread safe: the worker thread owns it."""

    def __init__(
        self,
        *,
        attempt: int,
        staged: bool,
        queued_seconds: float | None = None,
        now: Callable[[], datetime] = _utc_now,
        monotonic: Callable[[], float] = time.monotonic,
        interval: float = WRITE_INTERVAL_SECONDS,
    ) -> None:
        self.attempt = attempt
        self.staged = staged
        self.resumed = attempt > 1
        self.plan = STAGED_PLAN if staged else GENERIC_PLAN
        self.summary: dict[str, dict[str, Any]] = {}
        self.live: dict[str, Any] | None = None
        self._now, self._mono, self._interval = now, monotonic, interval
        self._dirty = True
        self._force = True
        self._last_write = float("-inf")
        if queued_seconds is not None:
            self.summary["queued"] = {
                "status": "done",
                "seconds": round(max(0.0, queued_seconds), 1),
            }
        self.open_stage("preparing" if staged else "analyzing")

    # ---- state transitions -------------------------------------------------

    def open_stage(self, stage: str, *, total: int = 0) -> None:
        """Start `stage`, closing the one in progress. A repeated open of the live stage is a no-op."""
        if self.live is not None:
            if self.live["stage"] == stage:
                return
            self.close_stage()
        self.live = _blank_live(stage, self._now())
        self.live["total"] = total
        self._touch(force=True)

    def close_stage(
        self,
        *,
        empty: bool = False,
        counters: dict[str, Any] | None = None,
        interrupted: bool = False,
    ) -> None:
        """Move the live stage into the summary. `counters` (cumulative engine values) win over live ones."""
        live = self.live
        if live is None:
            return
        started = datetime.fromisoformat(live["started_at"])
        entry: dict[str, Any] = {
            "status": "interrupted" if interrupted else ("empty" if empty else "done"),
            "seconds": round(max(0.0, (self._now() - started).total_seconds()), 1),
        }
        source = {**live, **(counters or {})}
        if live["stage"] in ("scanning", "refining", "clips") and not empty:
            for key in _SUMMARY_COUNTERS:
                entry[key] = (
                    round(source[key], 2) if isinstance(source[key], float) else source[key]
                )
            if live["stage"] in ("scanning", "clips"):
                entry["total"] = source["total"]
            if live["stage"] == "refining":
                entry["passes"] = source["pass"]
        self.summary[live["stage"]] = entry
        self.live = None
        self._touch(force=True)

    def update(self, **values: Any) -> None:
        """Set live counters (used by the backend for the clips stage)."""
        if self.live is not None:
            self.live.update(values)
            self._touch()

    def on_engine(self, ev: Any) -> bool:
        """Apply one engine StageEvent. True when it is a transition the caller must write at once."""
        stage, phase = ev.stage, ev.phase
        if stage not in ENGINE_STAGES or stage not in self.plan:
            return False  # e.g. the CLI-only verify stage: the product never shows or records it
        if stage == "finalizing":
            # The backend closes finalizing itself: the engine export is only half of it.
            if phase == "start":
                self.open_stage("finalizing")
            return phase == "start"
        if phase == "start":
            self.open_stage(stage)
            self._apply(ev)
            return True
        if self.live is None or self.live["stage"] != stage:
            self.open_stage(stage)
        self._apply(ev)
        if phase == "end":
            self.close_stage(empty=bool(ev.empty), counters={k: getattr(ev, k) for k in _COUNTERS})
            return True
        # tick: batch start (done == 0) or last window of a batch are transitions; the rest is throttled
        transition = ev.done == 0 or (ev.total > 0 and ev.done >= ev.total)
        if transition:
            self._touch(force=True)
        return transition

    def _apply(self, ev: Any) -> None:
        live = self.live
        assert live is not None
        for key in _COUNTERS:
            live[key] = getattr(ev, key)
        live["pass"], live["query_index"], live["query_count"] = (
            ev.pass_no,
            ev.query_index,
            ev.query_count,
        )
        if ev.skipped > 0:
            self.resumed = True
        self._touch()

    def interrupted(self) -> None:
        """The attempt stopped (failure, cancel, requeue): fold the live stage into the summary."""
        self.close_stage(interrupted=True)

    def finish(self) -> None:
        """Success: close the last stage. Counters of clips are whatever was last set."""
        if self.live is not None:
            stage = self.live["stage"]
            self.close_stage(empty=stage == "clips" and self.live["total"] == 0)

    # ---- writing -----------------------------------------------------------

    def _touch(self, *, force: bool = False) -> None:
        self._dirty = True
        self._force = self._force or force

    def take_payload(self) -> str | None:
        """The JSON to write now, or None when nothing changed or the ~1 s throttle holds it back.
        Stage transitions bypass the throttle."""
        if not self._dirty:
            return None
        mono = self._mono()
        if not self._force and mono - self._last_write < self._interval:
            return None
        self._dirty = self._force = False
        self._last_write = mono
        return self.snapshot()

    def mark_unwritten(self) -> None:
        """A write failed: keep the state dirty so the next commit retries it."""
        self._dirty = True

    def snapshot(self) -> str:
        return json.dumps(
            {
                "v": VERSION,
                "attempt": self.attempt,
                "resumed": self.resumed,
                "plan": list(self.plan),
                "live": self.live,
                "summary": self.summary,
            },
            separators=(",", ":"),
        )


# ---- reading / clearing stored JSON ---------------------------------------


def parse(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) and value.get("v") == VERSION else None


def fold_live(raw: str | None, *, now: datetime | None = None) -> str | None:
    """Drop the live part of stored stages (requeue, retry, cancel, reclaim): a half-finished stage is kept
    in the summary as "interrupted" with the time it had used, so nothing claims to be running."""
    data = parse(raw)
    if data is None or data.get("live") is None:
        return raw
    live = data["live"]
    try:
        seconds = ((now or _utc_now()) - datetime.fromisoformat(live["started_at"])).total_seconds()
    except (KeyError, TypeError, ValueError):
        seconds = 0.0
    entry: dict[str, Any] = {"status": "interrupted", "seconds": round(max(0.0, seconds), 1)}
    for key in _SUMMARY_COUNTERS:
        if key in live:
            entry[key] = live[key]
    data.setdefault("summary", {})[live["stage"]] = entry
    data["live"] = None
    return json.dumps(data, separators=(",", ":"))


def public_view(raw: str | None, *, status: str, attempts: int) -> dict[str, Any] | None:
    """What the API exposes: live only while the job runs and the live part belongs to the current attempt."""
    data = parse(raw)
    if data is None:
        return None
    if not (status == "running" and data.get("attempt") == attempts):
        data["live"] = None
    return data
