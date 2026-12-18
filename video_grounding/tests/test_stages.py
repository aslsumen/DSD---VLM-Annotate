"""Stage events: the optional second progress channel (`on_stage`) next to the float callback."""
import json

import pytest
from conftest import make_info, make_settings
from test_resume import CountingBackend, Crash

from video_grounding.adapters.base import SyntheticBackend
from video_grounding.models import Query
from video_grounding.scheduler import resume, run_scan

QS = [Query("q", "x")]


def _run(tmp_path, *, events=None, duration=100.0, backend=None, settings=None, **kw):
    seen: list = []
    be = backend or SyntheticBackend({"q": events if events is not None else [(40, 46)]})
    doc = run_scan("v.mp4", QS, settings or make_settings(), tmp_path, video_info=make_info(duration), backend=be,
                   on_stage=seen.append, **kw)
    return doc, seen


def _last(seen, stage, phase):
    return [e for e in seen if e.stage == stage and e.phase == phase][-1]


def test_stage_sequence_and_scan_counters(tmp_path):
    doc, seen = _run(tmp_path)
    order = [(e.stage, e.phase) for e in seen if e.phase != "tick"]
    assert order == [("preparing", "start"), ("preparing", "end"), ("scanning", "start"), ("scanning", "end"),
                     ("refining", "start"), ("refining", "end"), ("finalizing", "start"), ("finalizing", "end")]
    scan = _last(seen, "scanning", "end")
    assert scan.total == scan.done == scan.processed > 1
    assert (scan.skipped, scan.failed, scan.empty) == (0, 0, False)
    ticks = [e for e in seen if e.stage == "scanning" and e.phase == "tick"]
    assert [e.done for e in ticks] == [0, *range(1, scan.total + 1)]  # batch start, then one per window
    assert not _last(seen, "refining", "end").empty  # the scripted event gets refined
    assert doc["scan_complete"]


def test_float_progress_is_unchanged_by_stage_events(tmp_path):
    a, b = [], []
    run_scan("v.mp4", QS, make_settings(), tmp_path / "a", video_info=make_info(100.0),
             backend=SyntheticBackend({"q": [(40, 46)]}), progress=a.append)
    run_scan("v.mp4", QS, make_settings(), tmp_path / "b", video_info=make_info(100.0),
             backend=SyntheticBackend({"q": [(40, 46)]}), progress=b.append, on_stage=lambda e: None)
    assert a == b and a == sorted(a) and a[-1] == 1.0


def test_cancel_from_a_stage_event_stops_the_job_without_a_failed_window(tmp_path):
    class Cancel(Exception):
        pass

    seen = []

    def on_stage(ev):
        seen.append(ev)
        if ev.stage == "scanning" and ev.phase == "tick" and ev.done == 3:
            raise Cancel

    with pytest.raises(Cancel):
        run_scan("v.mp4", QS, make_settings(), tmp_path, video_info=make_info(300.0),
                 backend=SyntheticBackend({"q": [(40, 46)]}), on_stage=on_stage)
    import sqlite3

    states = {r[0] for r in sqlite3.connect(tmp_path / "job.sqlite").execute("select state from windows")}
    assert states == {"succeeded"}  # nothing failed, retried or marked permanent_failed
    assert seen[-1].done == 3  # and no event after the cancel


def test_cancel_from_the_stage_start_events_propagates(tmp_path):
    for target in (("preparing", "start"), ("preparing", "end"), ("scanning", "start"), ("finalizing", "start")):
        class Cancel(Exception):
            pass

        def on_stage(ev, target=target):
            if (ev.stage, ev.phase) == target:
                raise Cancel

        with pytest.raises(Cancel):
            run_scan("v.mp4", QS, make_settings(), tmp_path / "_".join(target), video_info=make_info(100.0),
                     backend=SyntheticBackend({"q": [(40, 46)]}), on_stage=on_stage)


def test_resume_counts_replayed_windows_as_skipped_not_processed(tmp_path):
    be = CountingBackend({"q": [(40, 46)]}, crash_after=3)
    with pytest.raises(Crash):
        run_scan("v.mp4", QS, make_settings(), tmp_path, video_info=make_info(100.0), backend=be)
    be.crash_after, seen = None, []
    resume(tmp_path, backend=be, video_info=make_info(100.0), on_stage=seen.append)
    scan = _last(seen, "scanning", "end")
    assert scan.skipped == 3 and scan.processed == scan.total - 3 and scan.done == scan.total
    assert [e for e in seen if e.stage == "scanning" and e.phase == "tick"][1].skipped == 1  # replay is visible


def test_refine_off_and_no_spans_are_skipped_stages(tmp_path):
    _, seen = _run(tmp_path / "off", settings=make_settings(refine={"enabled": False}))
    assert _last(seen, "refining", "end").empty
    _, seen = _run(tmp_path / "none", events=[])  # refine on, but nothing to refine
    ref = _last(seen, "refining", "end")
    assert ref.empty and ref.processed == ref.skipped == 0
    assert not _last(seen, "scanning", "end").empty


def test_single_window_video(tmp_path):
    _, seen = _run(tmp_path, duration=12.0, events=[], settings=make_settings(refine={"enabled": False}))
    scan = _last(seen, "scanning", "end")
    assert scan.total == scan.done == scan.processed == 1


def test_oom_retries_counted_once_and_model_time_spans_the_whole_call(tmp_path):
    st = make_settings(refine={"enabled": False}, coarse={"max_frames": 16})
    be = SyntheticBackend({"q": [(20, 25)]}, oom_above_frames=8)
    _, seen = _run(tmp_path, duration=60.0, backend=be, settings=st)
    scan = _last(seen, "scanning", "end")
    metrics = json.loads((tmp_path / "metrics.json").read_text())
    assert scan.oom_retries == metrics["oom_downgrades"] == 2 * scan.total  # 16->12->8 per window
    assert scan.processed == scan.total and scan.failed == 0
    assert scan.model_s >= 0.0 and scan.cut_s == 0.0  # synthetic backend needs no clip


def test_permanent_failure_is_counted_apart_from_done(tmp_path):
    st = make_settings(refine={"enabled": False})
    _, seen = _run(tmp_path, duration=30.0, backend=SyntheticBackend({}, fail_plan={"w00000": 3}), settings=st)
    scan = _last(seen, "scanning", "end")
    assert (scan.failed, scan.processed, scan.done) == (1, scan.total, scan.total)


def test_cache_hits_follow_feature_source(tmp_path):
    class Cached(SyntheticBackend):
        def ground(self, window, query_id, query):
            res = super().ground(window, query_id, query)
            res.raw_response["feature_source"] = "disk" if window.window_id != "w00001" else "encoded"
            return res

    _, seen = _run(tmp_path, duration=100.0, backend=Cached({}), settings=make_settings(refine={"enabled": False}))
    scan = _last(seen, "scanning", "end")
    assert scan.cache_hits == scan.total - 1


def test_refine_reports_pass_numbers(tmp_path):
    _, seen = _run(tmp_path, duration=1800.0, events=[(885, 915)])
    passes = {e.pass_no for e in seen if e.stage == "refining" and e.phase == "tick"}
    assert 1 in passes and max(passes) >= 1
    assert {e.query_count for e in seen if e.stage == "refining"} == {1}
