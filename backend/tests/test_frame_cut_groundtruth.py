"""Ground truth: frame n picked in the review UI is frame n of the exported clip.

Sources are lossless mp4s whose every frame encodes its own index in pixels, so the
exported clip is decoded and compared frame by frame - no timestamps are trusted.  Besides
exact constant-frame-rate sources there are sources stamped like real encoders do (jitter
and a slow drift), which the cut must survive without dropping or repeating a frame.
"""

from __future__ import annotations

import itertools
import zipfile
from fractions import Fraction
from pathlib import Path

import pytest
from app.frames import frame_edge
from app.models import Video
from app.services.media import FFmpegClipExtractor, FFmpegMediaProbe
from app.services.pipeline import _cut_export_clip, _final_frames
from app.services.storage import LocalStorage
from tests.frame_media import decode_frame_numbers, frame_source, jittered_source

RATES = [
    ("24000/1001", "23.976"),
    ("25", "25"),
    ("30000/1001", "29.97"),
    ("30", "30"),
]
FRAMES = 96

#: (rate, label, frames, jitter, drift, expect frame-accurate): ``jitter`` frames of sine noise
#: plus ``drift`` frames of drift at the last frame.  The last row deviates by up to 0.4 frame,
#: beyond what the probe accepts (0.25) but still inside what the cut tolerates (< 0.5).
CASES = [
    *[(rate, label, FRAMES, 0.0, 0.0, True) for rate, label in RATES],
    ("24000/1001", "23.976-jitter", 240, 0.2, 0.04, True),
    ("30", "30-jitter", 240, 0.2, 0.04, True),
    ("24000/1001", "23.976-wide", 240, 0.3, 0.1, False),
    ("30", "30-wide", 240, 0.3, 0.1, False),
]


@pytest.fixture(scope="module")
def sources(tmp_path_factory) -> dict[str, tuple[Path, float, int]]:
    root = tmp_path_factory.mktemp("gt")
    out = {}
    for rate, label, frames, jitter, drift, accurate in CASES:
        if jitter == 0.0:
            path = frame_source(root / f"src_{label}.mp4", rate, frames)
        else:
            path = jittered_source(
                root / f"src_{label}.mp4", rate, frames, jitter=jitter, drift=drift
            )
        metadata = FFmpegMediaProbe().probe(path)
        # What the pipeline would store: the exact rate and count when frame-accurate.
        assert (metadata.frame_count == frames) is accurate, (label, metadata)
        out[label] = (path, float(Fraction(rate)), frames)
    return out


_candidate_ids = itertools.count(1)


def _export_cut(
    storage: LocalStorage, key: str, fps: float, frames: int, first: int, last: int, tmp: Path
):
    """Run one item through the real export clip path; return decoded source frame numbers."""
    video = Video(fps=fps, frame_count=frames, duration_seconds=frames / fps)
    # What the pipeline derives from the saved bounds: frame edges as stored in the DB.
    start, end = frame_edge(first, fps), frame_edge(last + 1, fps)
    assert _final_frames(video, start, end) == (first, last)
    # A fresh id per cut: the clip is named after it, and a name reused right after its file
    # was deleted trips bind-mounted filesystems (ffmpeg in a container on macOS).
    candidate_id = next(_candidate_ids)
    item = {
        "candidate_id": candidate_id,
        "clip": {"file": None, "status": "failed", "start_seconds": start, "end_seconds": end},
        "final": {
            "start_seconds": start, "end_seconds": end,
            "start_frame": first, "end_frame": last,
        },
        "video": {"fps": fps, "frame_count": frames},
    }  # fmt: skip
    archive_path = tmp / "a.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        _cut_export_clip(
            item,
            archive,
            tmp,
            storage,
            FFmpegClipExtractor(),
            {candidate_id: key},
            probe=FFmpegMediaProbe(),
        )
    assert item["clip"]["status"] == "ready", item
    with zipfile.ZipFile(archive_path) as archive:
        clip = tmp / "clip.mp4"
        clip.write_bytes(archive.read(item["clip"]["file"]))
    return decode_frame_numbers(clip)


@pytest.mark.parametrize(("rate", "label", "frames", "jitter", "drift", "accurate"), CASES)
def test_exported_clip_is_exactly_the_selected_frames(
    sources, tmp_path: Path, rate, label, frames, jitter, drift, accurate
) -> None:
    path, fps, count = sources[label]
    storage = LocalStorage(path.parent)
    key = path.name
    # Single frames across the file, short and long runs, and both file edges.
    cases = [(n, n) for n in range(0, count, count // 32)] + [(count - 1, count - 1)]
    cases += [
        (0, 9),
        (5, 17),
        (17, 17),
        (40, 41),
        (3, 80),
        (0, count - 1),
        (count - 6, count - 1),
        (count // 2, count // 2 + 20),
    ]
    failures = []
    for first, last in cases:
        got = _export_cut(storage, key, fps, count, first, last, tmp_path)
        if got != list(range(first, last + 1)):
            failures.append((first, last, got[:3], got[-3:], len(got)))
    assert not failures, failures
