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


def test_one_frame_clip_at_240_fps_is_ready(tmp_path: Path) -> None:
    """A valid 4 ms clip has a duration ffmpeg reports as 0.00 s, not zero frames."""
    source = frame_source(tmp_path / "src_240.mp4", "240", 1)
    storage = LocalStorage(tmp_path)
    assert _export_cut(storage, source.name, 240.0, 1, 0, 0, tmp_path) == [0]


class _TruncatingExtractor(FFmpegClipExtractor):
    """Cuts a valid clip, then keeps only a prefix of its bytes (a truncated file)."""

    def __init__(self, keep: float) -> None:
        super().__init__()
        self.keep = keep

    def _run(self, command, destination) -> None:
        super()._run(command, destination)
        data = destination.read_bytes()
        destination.write_bytes(data[: max(1, int(len(data) * self.keep))])


def _item(candidate_id: int, fps: float, frames: int, first: int, last: int) -> dict:
    start, end = frame_edge(first, fps), frame_edge(last + 1, fps)
    return {
        "candidate_id": candidate_id,
        "clip": {"file": None, "status": "failed", "start_seconds": start, "end_seconds": end},
        "final": {
            "start_seconds": start,
            "end_seconds": end,
            "start_frame": first,
            "end_frame": last,
        },
        "video": {"fps": fps, "frame_count": frames},
    }


@pytest.mark.parametrize("frame_accurate", [True, False])
def test_truncated_clip_that_keeps_its_metadata_is_not_ready(
    tmp_path: Path, frame_accurate: bool
) -> None:
    """A truncated MP4 still probes as h264/320x240/2 s; only decoding reveals the loss."""
    source = frame_source(tmp_path / "src.mp4", "25", 50)
    storage = LocalStorage(tmp_path)
    candidate_id = next(_candidate_ids)
    fps = 25.0
    item = _item(candidate_id, fps, 50, 0, 49)
    if not frame_accurate:
        # Seconds mode: no frame numbers, so the check compares decoded duration.
        item["final"]["start_frame"] = item["final"]["end_frame"] = None
        item["video"]["fps"] = fps
    archive_path = tmp_path / "a.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        _cut_export_clip(
            item,
            archive,
            tmp_path,
            storage,
            _TruncatingExtractor(1 / 3),
            {candidate_id: source.name},
            probe=FFmpegMediaProbe(),
        )
    assert item["clip"]["status"] == "failed", item
    with zipfile.ZipFile(archive_path) as archive:
        assert not [n for n in archive.namelist() if n.startswith("clips/")]
