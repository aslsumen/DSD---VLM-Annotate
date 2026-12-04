import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "heldout_bench.py"


def test_score_fails_when_default_selection_has_no_results(tmp_path):
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "score", str(tmp_path)],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert not result.stdout
    assert "yc/" in result.stderr and "road/" in result.stderr


def test_score_uses_selection_and_rejects_incomplete_results(tmp_path):
    selection = tmp_path / "selection"
    selection.mkdir()
    for name, video_id in (("youcook2", "cooking"), ("road", "driving")):
        (selection / f"heldout_{name}.json").write_text(json.dumps({"videos": [{"id": video_id}]}))

    out = tmp_path / "output"
    for domain, video_id in (("yc", "cooking"), ("road", "driving"), ("yc", "extra")):
        unit = out / domain / video_id
        run = unit / "custom-run"
        run.mkdir(parents=True)
        (unit / "gt.json").write_text(json.dumps({"events": [
            {"video": video_id, "query_id": "q", "start_sec": 1.0, "end_sec": 3.0},
        ]}))
        (unit / "prompts.json").write_text('[{"query_id":"q"}]')
        (run / "manifest.json").write_text('{"timings":{"scan_s":5.0}}')
        (run / "events.json").write_text(json.dumps({"video_duration_sec": 10.0, "events": [
            {"query_id": "q", "event_start_sec": 1.0, "event_end_sec": 3.0,
             "clip_start_sec": 1.0, "clip_end_sec": 3.0},
        ]}))

    command = [
        sys.executable, str(SCRIPT), "score", str(out), "custom-run",
        "--selection", str(selection),
    ]
    result = subprocess.run(command, check=True, capture_output=True, text=True)
    report = json.loads(result.stdout)
    assert set(report) == {"yc", "road"}
    assert all(domain["videos"] == 1 for domain in report.values())
    assert all(domain["before_verify"]["recall"] == [1.0, 1.0, 1.0] for domain in report.values())

    (out / "road" / "driving" / "custom-run" / "events.json").unlink()

    result = subprocess.run(command, check=False, capture_output=True, text=True)
    assert result.returncode != 0
    assert not result.stdout
    assert "road/driving" in result.stderr


def _bench():
    spec = importlib.util.spec_from_file_location("heldout_bench", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _unit(root, domain, uid, gt, prompts, events, duration=100.0, offsets=None):
    """gt: [(q, start, end)]; events: [(q, start, end)] or [(q, start, end, clip_start, clip_end)]."""
    d = root / domain / uid
    (d / "run").mkdir(parents=True)
    vid = uid if offsets is None else next(iter(offsets))
    g = {"events": [{"video": vid, "query_id": q, "start_sec": s, "end_sec": e} for q, s, e in gt]}
    if offsets:
        g["offsets"] = offsets
    (d / "gt.json").write_text(json.dumps(g))
    (d / "prompts.json").write_text(json.dumps([{"query_id": q, "text": q} for q in prompts]))
    (d / "run" / "manifest.json").write_text("{}")
    evs = [{"query_id": x[0], "event_start_sec": x[1], "event_end_sec": x[2],
            "clip_start_sec": x[3] if len(x) > 3 else x[1], "clip_end_sec": x[4] if len(x) > 4 else x[2]}
           for x in events]
    (d / "run" / "events.json").write_text(json.dumps({"video_duration_sec": duration, "events": evs}))
    return d


def _rows(tmp_path, gt, events, prompts=("q",), **kw):
    d = _unit(tmp_path, "yc", "v", gt, list(prompts), events, **kw)
    ev = json.loads((d / "run" / "events.json").read_text())
    return _bench()._outcomes(d, ev["events"], ev["video_duration_sec"])


def test_long_candidate_covers_but_misses_iou(tmp_path):
    (r,) = _rows(tmp_path, [("q", 40, 50)], [("q", 0, 100)])
    assert (r["hit"], r["covered"], r["in_clip"]) == (0, 1, 1)
    assert r["by_query"]["q"] == [1, 0, 1]


def test_coverage_needs_half_of_the_event(tmp_path):
    (r40,) = _rows(tmp_path, [("q", 0, 10)], [("q", 6, 20)])  # 4 of 10 s inside
    assert (r40["covered"], r40["in_clip"]) == (0, 0)
    (r60,) = _rows(tmp_path / "b", [("q", 0, 10)], [("q", 4, 20)])  # 6 of 10 s inside
    assert (r60["covered"], r60["in_clip"]) == (1, 0)


def test_review_load_is_union_over_all_prompts(tmp_path):
    # q events [0,20] + [10,30] -> union 30 s; absent prompt: one 10 s event; 2 prompts x 100 s
    (r,) = _rows(tmp_path, [("q", 0, 5)], [("q", 0, 20), ("q", 10, 30), ("absent", 50, 60)], prompts=("q", "absent"))
    assert (r["cand_sec"], r["denom_sec"]) == (40.0, 200.0)
    assert _bench()._kpis([r])["review_load"] == 0.2


def test_review_load_multi_video_unit(tmp_path):
    # videos a [0,60) and b [60,100); an event starting in a is clipped at 60, charged to a
    rows = _rows(tmp_path, [("q", 10, 20)], [("q", 50, 80), ("q", 70, 90)],
                 offsets={"a": 0.0, "b": 60.0})
    ra, rb = rows
    assert (ra["cand_sec"], ra["denom_sec"], rb["cand_sec"], rb["denom_sec"]) == (10.0, 60.0, 20.0, 40.0)
    assert _bench()._kpis(rows)["review_load"] == 0.3


def test_only_restricts_scoring_to_listed_ids(tmp_path):
    selection = tmp_path / "selection"
    selection.mkdir()
    (selection / "heldout_youcook2.json").write_text(json.dumps({"videos": [{"id": "a"}, {"id": "b"}]}))
    (selection / "heldout_road.json").write_text(json.dumps({"videos": []}))
    out = tmp_path / "out"
    _unit(out, "yc", "a", [("q", 10, 20)], ["q"], [("q", 0, 50)])
    # b has no results at all: fine while excluded by `only`
    bench = _bench()
    report = bench.score(out, selection=selection, only={"a"})
    assert report["yc"]["videos"] == 1
    assert report["yc"]["before_verify"]["coverage"] == [1.0, 1.0, 1.0]
    assert report["yc"]["coverage_by_prompt"] == {"q": "1/1"}
    with pytest.raises(ValueError, match="b"):
        bench.score(out, selection=selection)
    with pytest.raises(ValueError, match="zzz"):
        bench.score(out, selection=selection, only={"a", "zzz"})


def test_selfcheck_passes():
    _bench()._selfcheck()
