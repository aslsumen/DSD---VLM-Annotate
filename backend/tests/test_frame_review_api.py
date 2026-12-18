"""Frame mode through the API: saved bounds snap to frames, exports carry frame numbers."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import pytest
from app.frames import frame_at, frame_edge
from jsonschema import Draft7Validator
from tests.test_dataset_export import _export_archive, _search_with_candidates

FPS = 24000 / 1001
FRAME_COUNT = 14385  # 599.9 s


@pytest.fixture()
def frame_video(probe):
    """Uploads probe as frame-accurate 23.976 fps (no 2-decimal fps)."""
    probe.duration, probe.fps, probe.frame_count = FRAME_COUNT / FPS, FPS, FRAME_COUNT
    return probe


def _put(client, candidate_id: int, start=None, end=None, verdict="true_positive"):
    body = {"verdict": verdict}
    if start is not None:
        body.update(corrected_start_seconds=start, corrected_end_seconds=end)
    return client.put(f"/api/v1/candidates/{candidate_id}/annotation", json=body)


def _candidate(client, candidate_id: int) -> dict:
    return client.get(f"/api/v1/candidates/{candidate_id}").json()


def test_video_out_carries_frame_count(frame_video, client, worker) -> None:
    dataset, _, _ = _search_with_candidates(client, worker)
    (video,) = client.get(f"/api/v1/datasets/{dataset['id']}/videos").json()
    assert video["frame_count"] == FRAME_COUNT and video["fps"] == FPS


def test_put_snaps_corrected_bounds_to_frames_and_is_idempotent(
    frame_video, client, worker
) -> None:
    _, _, candidates = _search_with_candidates(client, worker)
    cid = candidates[0]["id"]
    # A reviewer's frames 1000..1121 (inclusive), stored the way the UI does (3 decimals).
    start, end = round(1000 / FPS, 3), round(1122 / FPS, 3)
    saved = _put(client, cid, start, end)
    assert saved.status_code == 200, saved.text
    annotation = saved.json()["annotation"]
    assert frame_at(annotation["corrected_start_seconds"], FPS) == 1000
    assert frame_at(annotation["corrected_end_seconds"], FPS) == 1122
    assert annotation["corrected_start_seconds"] == frame_edge(1000, FPS)
    # Off-grid input (the old seconds UI, an API client) snaps to the nearest frame edge.
    again = _put(client, cid, start + 0.004, end - 0.003).json()["annotation"]
    assert again["corrected_start_seconds"] == annotation["corrected_start_seconds"]
    assert again["corrected_end_seconds"] == annotation["corrected_end_seconds"]
    # Re-saving what came back changes nothing.
    third = _put(client, cid, again["corrected_start_seconds"], again["corrected_end_seconds"])
    assert third.json()["annotation"]["corrected_end_seconds"] == again["corrected_end_seconds"]


def test_put_requires_one_whole_frame_and_clamps_to_the_last_frame(
    frame_video, client, worker
) -> None:
    _, _, candidates = _search_with_candidates(client, worker)
    cid = candidates[0]["id"]
    empty = _put(client, cid, frame_edge(500, FPS), frame_edge(500, FPS) + 0.001)
    assert empty.status_code == 422 and empty.json()["code"] == "INVALID_CORRECTED_INTERVAL"
    nearly = _put(client, cid, 10.0, 10.0 + 0.4 / FPS)
    assert nearly.status_code == 422

    # Ends past the last frame (duration has 10 ms precision): clamp to frame_count.
    clamped = _put(client, cid, frame_edge(FRAME_COUNT - 5, FPS), FRAME_COUNT / FPS + 0.4 / FPS)
    assert clamped.status_code == 200, clamped.text
    annotation = clamped.json()["annotation"]
    assert frame_at(annotation["corrected_end_seconds"], FPS) == FRAME_COUNT
    # A single last frame is still a valid interval.
    last = _put(client, cid, frame_edge(FRAME_COUNT - 1, FPS), FRAME_COUNT / FPS)
    assert last.status_code == 200, last.text


def test_untouched_proposal_is_not_stored_as_corrected(frame_video, client, worker) -> None:
    _, _, candidates = _search_with_candidates(client, worker)
    candidate = candidates[0]
    # Proposals sit on a 0.5 s grid, which is not on 23.976 fps frame edges.
    assert frame_edge(frame_at(candidate["start_seconds"], FPS), FPS) != candidate["start_seconds"]
    same = _put(client, candidate["id"], candidate["start_seconds"], candidate["end_seconds"])
    assert same.status_code == 200
    annotation = same.json()["annotation"]
    assert annotation["corrected_start_seconds"] is None
    assert annotation["corrected_end_seconds"] is None
    # The UI's snapped version of the proposal (its frames) is the same thing.
    first = frame_at(candidate["start_seconds"], FPS)
    last_excl = frame_at(candidate["end_seconds"], FPS)
    snapped = _put(client, candidate["id"], frame_edge(first, FPS), frame_edge(last_excl, FPS))
    assert snapped.json()["annotation"]["corrected_start_seconds"] is None
    # One frame off is a real correction.
    moved = _put(client, candidate["id"], frame_edge(first + 1, FPS), frame_edge(last_excl, FPS))
    assert moved.json()["annotation"]["corrected_start_seconds"] == frame_edge(first + 1, FPS)


def test_seconds_mode_video_is_unchanged(client, worker, probe) -> None:
    assert probe.frame_count is None
    _, _, candidates = _search_with_candidates(client, worker)
    candidate = candidates[0]
    saved = _put(client, candidate["id"], 0.137, 1.843).json()["annotation"]
    assert (saved["corrected_start_seconds"], saved["corrected_end_seconds"]) == (0.137, 1.843)
    same = _put(client, candidate["id"], candidate["start_seconds"], candidate["end_seconds"])
    # Seconds mode keeps its old behaviour: whatever is sent is stored.
    assert same.json()["annotation"]["corrected_start_seconds"] == candidate["start_seconds"]


def test_export_carries_frame_numbers(frame_video, client, worker, extractor) -> None:
    dataset, _, candidates = _search_with_candidates(client, worker)
    first = candidates[0]
    _put(client, first["id"], frame_edge(1000, FPS), frame_edge(1122, FPS))
    extractor.calls.clear()
    with _export_archive(client, worker, dataset["id"], include_unreviewed=True) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        rows = list(csv.DictReader(io.StringIO(archive.read("labels.csv").decode())))
        openlabel = json.loads(archive.read("openlabel.json"))
    assert manifest["schema_version"] == "1.2"
    by_id = {item["candidate_id"]: item for item in manifest["items"]}
    edited = by_id[first["id"]]
    assert (edited["final"]["start_frame"], edited["final"]["end_frame"]) == (1000, 1121)
    assert edited["video"]["fps"] == FPS and edited["video"]["frame_count"] == FRAME_COUNT
    assert edited["corrected"] is not None
    # The clip is cut with the frame window, not the stored seconds.
    from app.frames import frame_cut_window

    assert frame_cut_window(1000, 1121, FPS) in extractor.calls
    # An untouched item reports the frames of its proposal and no correction.
    other = by_id[candidates[1]["id"]]
    assert other["corrected"] is None
    assert other["final"]["start_frame"] == frame_at(candidates[1]["start_seconds"], FPS)
    assert other["final"]["end_frame"] == frame_at(candidates[1]["end_seconds"], FPS) - 1
    row = next(r for r in rows if r["candidate_id"] == str(first["id"]))
    assert (row["start_frame"], row["end_frame"]) == ("1000", "1121")
    entries = [a for a in openlabel["openlabel"]["actions"].values() if "frame_intervals" in a]
    assert {"frame_start": 1000, "frame_end": 1121} in [
        i for a in entries for i in a["frame_intervals"]
    ]
    stream = next(iter(openlabel["openlabel"]["streams"].values()))
    assert stream["stream_properties"]["frame_count"] == FRAME_COUNT
    # Both the ASAM schema and the project schema accept the frame fields.
    docs = Path(__file__).resolve().parents[2] / "docs" / "export"
    for name in ("openlabel_json_schema-v1.0.0.json", "export-schema.json"):
        schema = json.loads((docs / name).read_text(encoding="utf-8"))
        errors = [e.message for e in Draft7Validator(schema).iter_errors(openlabel)]
        assert not errors, errors


def test_export_without_frame_mode_has_null_frame_fields(client, worker, extractor) -> None:
    dataset, _, _ = _search_with_candidates(client, worker)
    with _export_archive(client, worker, dataset["id"], include_unreviewed=True) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        rows = list(csv.DictReader(io.StringIO(archive.read("labels.csv").decode())))
        openlabel = json.loads(archive.read("openlabel.json"))
    item = manifest["items"][0]
    assert item["final"]["start_frame"] is None and item["final"]["end_frame"] is None
    assert item["video"]["frame_count"] is None
    assert rows[0]["start_frame"] == "" and rows[0]["end_frame"] == ""
    assert not any("frame_intervals" in a for a in openlabel["openlabel"]["actions"].values())
    # Seconds mode cuts exactly at the final interval, as before.
    assert (item["final"]["start_seconds"], item["final"]["end_seconds"]) in extractor.calls
