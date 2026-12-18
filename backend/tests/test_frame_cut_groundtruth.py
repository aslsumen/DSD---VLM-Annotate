"""Ground truth: frame n picked in the review UI is frame n of the exported clip.

Sources are lossless CFR mp4s whose every frame encodes its own index in pixels, so the
exported clip is decoded and compared frame by frame - no timestamps are trusted.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from app.frames import frame_edge
from app.models import Video
from app.services.media import FFmpegClipExtractor, FFmpegMediaProbe
from app.services.pipeline import _cut_export_clip, _final_frames
from app.services.storage import LocalStorage
from tests.frame_media import decode_frame_numbers, frame_source

RATES = [
    ("24000/1001", "23.976"),
    ("25", "25"),
    ("30000/1001", "29.97"),
    ("30", "30"),
]
FRAMES = 96


@pytest.fixture(scope="module")
def sources(tmp_path_factory) -> dict[str, tuple[Path, float]]:
    root = tmp_path_factory.mktemp("gt")
    out = {}
    for rate, label in RATES:
        path = frame_source(root / f"src_{label}.mp4", rate, FRAMES)
        metadata = FFmpegMediaProbe().probe(path)
        assert metadata.frame_count == FRAMES
        out[label] = (path, metadata.fps)
    return out


def _export_cut(storage: LocalStorage, key: str, fps: float, first: int, last: int, tmp: Path):
    """Run one item through the real export clip path; return decoded source frame numbers."""
    video = Video(fps=fps, frame_count=FRAMES, duration_seconds=FRAMES / fps)
    # What the pipeline derives from the saved bounds: frame edges as stored in the DB.
    start, end = frame_edge(first, fps), frame_edge(last + 1, fps)
    frames = _final_frames(video, start, end)
    assert frames == (first, last)
    item = {
        "candidate_id": 1,
        "clip": {"file": None, "status": "failed", "start_seconds": start, "end_seconds": end},
        "final": {
            "start_seconds": start, "end_seconds": end,
            "start_frame": first, "end_frame": last,
        },
        "video": {"fps": fps, "frame_count": FRAMES},
    }  # fmt: skip
    archive_path = tmp / "a.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        _cut_export_clip(item, archive, tmp, storage, FFmpegClipExtractor(), {1: key})
    assert item["clip"]["status"] == "ready", item
    with zipfile.ZipFile(archive_path) as archive:
        clip = tmp / "clip.mp4"
        clip.write_bytes(archive.read(item["clip"]["file"]))
    return decode_frame_numbers(clip)


@pytest.mark.parametrize(("rate", "label"), RATES)
def test_exported_clip_is_exactly_the_selected_frames(sources, tmp_path: Path, rate, label) -> None:
    path, fps = sources[label]
    storage = LocalStorage(path.parent)
    key = path.name
    # Single frames across the file, short and long runs, and both file edges.
    cases = [(n, n) for n in range(0, FRAMES, 3)] + [(FRAMES - 1, FRAMES - 1)]
    cases += [
        (0, 9),
        (5, 17),
        (17, 17),
        (40, 41),
        (3, 80),
        (0, FRAMES - 1),
        (FRAMES - 6, FRAMES - 1),
    ]
    failures = []
    for first, last in cases:
        got = _export_cut(storage, key, fps, first, last, tmp_path)
        if got != list(range(first, last + 1)):
            failures.append((first, last, got[:3], got[-3:], len(got)))
    assert not failures, failures
