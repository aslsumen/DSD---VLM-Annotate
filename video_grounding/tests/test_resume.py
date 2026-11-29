import json
from collections import Counter
from pathlib import Path

import pytest
import yaml

from conftest import make_info, make_settings
from test_verify import FakeVerifier
from video_grounding.adapters.base import SyntheticBackend
from video_grounding.models import Query
from video_grounding.scheduler import ResumeMismatch, resume, run_scan


class Crash(BaseException):
    """Simulated process death (not swallowed by the retry logic)."""


class CountingBackend(SyntheticBackend):
    def __init__(self, *a, crash_after=None, **k):
        super().__init__(*a, **k)
        self.crash_after, self.n, self.keys = crash_after, 0, Counter()

    def ground(self, window, query_id, query):
        if self.crash_after is not None and self.n >= self.crash_after:
            raise Crash()
        self.n += 1
        self.keys[(query_id, window.sampling_profile, window.source_start_sec, window.source_end_sec)] += 1
        return super().ground(window, query_id, query)


def _setup():
    return make_settings(), make_info(100.0), [Query("q", "x")]


def test_crash_then_resume_grounds_each_window_once(tmp_path):
    st, info, qs = _setup()
    be = CountingBackend({"q": [(40, 46)]}, crash_after=3)
    with pytest.raises(Crash):
        run_scan("v.mp4", qs, st, tmp_path, video_info=info, backend=be)
    be.crash_after = None
    doc = resume(tmp_path, backend=be, video_info=info)
    assert max(be.keys.values()) == 1, "a window was grounded twice"
    lines = [json.loads(x) for x in (tmp_path / "window_predictions.jsonl").read_text().splitlines()]
    assert lines and all(r["status"] == "succeeded" for r in lines)
    assert Counter((r["query_id"], r["sampling_profile"], r["source_start_sec"], r["source_end_sec"]) for r in lines) \
        == be.keys
    assert doc["scan_complete"] and len(doc["events"]) == 1


def test_resume_rejects_changed_config_or_video(tmp_path):
    st, info, qs = _setup()
    be = CountingBackend({"q": [(40, 46)]}, crash_after=2)
    with pytest.raises(Crash):
        run_scan("v.mp4", qs, st, tmp_path, video_info=info, backend=be)
    be.crash_after = None
    with pytest.raises(ResumeMismatch, match="video"):
        resume(tmp_path, backend=be, video_info=make_info(100.0, "other"))
    cfg = Path(tmp_path / "config.yaml")
    d = yaml.safe_load(cfg.read_text())
    d["fusion"]["high"] = 0.3
    cfg.write_text(yaml.safe_dump(d))
    with pytest.raises(ResumeMismatch, match="config"):
        resume(tmp_path, backend=be, video_info=info)


def test_progress_is_monotonic_and_ends_at_one_also_after_resume(tmp_path):
    st, info, qs = _setup()
    fresh = []
    run_scan("v.mp4", qs, st, tmp_path / "a", video_info=info, backend=CountingBackend({"q": [(40, 46)]}),
             progress=fresh.append)
    assert fresh == sorted(fresh) and 0 < fresh[0] <= fresh[-1] == 1.0 and 0.45 in fresh

    be, seen = CountingBackend({"q": [(40, 46)]}, crash_after=3), []
    with pytest.raises(Crash):
        run_scan("v.mp4", qs, st, tmp_path / "b", video_info=info, backend=be, progress=seen.append)
    assert seen and seen[-1] < 0.45  # interrupted mid-scan: never reported done
    be.crash_after, seen = None, []
    resume(tmp_path / "b", backend=be, video_info=info, progress=seen.append)
    assert seen == sorted(seen) and 0 < seen[0] and seen[-1] == 1.0


def _progress_during_refine(tmp_path, **settings):
    """Progress values reported while only refine windows are being grounded, plus the full series."""
    seen, in_refine = [], []

    class Be(SyntheticBackend):
        def ground(self, window, query_id, query):
            if window.sampling_profile == "refine":
                in_refine.append(len(seen))  # how many reports had happened before this refine window
            return super().ground(window, query_id, query)

    run_scan("v.mp4", [Query("q", "x")], make_settings(**settings), tmp_path, video_info=make_info(1800.0),
             backend=Be({"q": [(100, 104), (300, 310), (885, 915)]}), verifier=FakeVerifier(), progress=seen.append)
    return seen, in_refine


def test_progress_advances_through_refine_and_verify(tmp_path):
    seen, in_refine = _progress_during_refine(tmp_path / "a")
    assert seen == sorted(seen) and seen[-1] == 1.0
    refine = seen[in_refine[0]:]  # everything from the first refine window on
    assert len(in_refine) > 3 and len(set(refine)) > 3, "bar must move during refine, not jump at the end"
    assert all(0.45 <= x for x in refine) and max(x for x in refine if x < 1.0) <= 1.0

    seen, in_refine = _progress_during_refine(tmp_path / "b", verify={"enabled": True})
    assert seen == sorted(seen) and seen[-1] == 1.0
    assert max(x for x in seen if x < 1.0) > 0.85, "verify has its own slice"
    assert sum(0.85 <= x < 1.0 for x in seen) >= 2  # advances per verified event
