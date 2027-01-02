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
from tests.frame_media import (
    _run,
    audio_longer_source,
    decode_frame_numbers,
    delayed_picture_source,
    frame_source,
    jittered_source,
    mux_audio,
    shift_timestamps,
    truncate_copy,
    variable_rate_source,
)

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


def _seconds_item(
    candidate_id: int,
    start_seconds: float,
    end_seconds: float,
    *,
    fps: float | None = None,
    frame_count: int | None = None,
) -> dict:
    """A seconds-mode export item (no exact frame numbers)."""
    return {
        "candidate_id": candidate_id,
        "clip": {
            "file": None,
            "status": "failed",
            "start_seconds": start_seconds,
            "end_seconds": end_seconds,
        },
        "final": {
            "start_seconds": start_seconds,
            "end_seconds": end_seconds,
            "start_frame": None,
            "end_frame": None,
        },
        "video": {"fps": fps, "frame_count": frame_count},
    }


def _run_cut(
    tmp_path: Path,
    source: Path,
    item: dict,
    extractor: FFmpegClipExtractor | None = None,
) -> dict:
    storage = LocalStorage(source.parent)
    archive_path = tmp_path / "a.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        _cut_export_clip(
            item,
            archive,
            tmp_path,
            storage,
            extractor or FFmpegClipExtractor(),
            {item["candidate_id"]: source.name},
            probe=FFmpegMediaProbe(),
        )
    return item


def _clip_frames(tmp_path: Path, item: dict) -> list[int]:
    archive_path = tmp_path / "a.zip"
    with zipfile.ZipFile(archive_path) as archive:
        clip = tmp_path / "clip.mp4"
        clip.write_bytes(archive.read(item["clip"]["file"]))
    return decode_frame_numbers(clip)


def test_complete_clip_from_slow_vfr_section_is_ready(tmp_path: Path) -> None:
    """The whole-video average fps is too high for the slow section; it must pass."""
    source = variable_rate_source(tmp_path / "vfr.mp4")
    item = _seconds_item(next(_candidate_ids), 0.0, 3.0, fps=17.5)
    item = _run_cut(tmp_path, source, item)
    assert item["clip"]["status"] == "ready", item
    numbers = _clip_frames(tmp_path, item)
    assert len(numbers) >= 14
    assert set(numbers) <= set(range(15))


def test_complete_clip_from_fast_vfr_section_is_ready(tmp_path: Path) -> None:
    """The whole-video average fps is too low for the fast section; it must pass."""
    source = variable_rate_source(tmp_path / "vfr.mp4")
    item = _seconds_item(next(_candidate_ids), 4.0, 7.0, fps=17.5)
    item = _run_cut(tmp_path, source, item)
    assert item["clip"]["status"] == "ready", item
    numbers = _clip_frames(tmp_path, item)
    assert len(numbers) >= 89
    assert set(numbers) <= set(range(20, 110))


def test_truncated_vfr_clip_from_fast_section_is_not_ready(tmp_path: Path) -> None:
    """A truncated VFR source must not be accepted because the average fps is low."""
    complete = variable_rate_source(tmp_path / "vfr.mp4")
    source = truncate_copy(complete, tmp_path / "truncated.mp4", 0.5)
    item = _seconds_item(next(_candidate_ids), 4.0, 7.0, fps=17.5)
    item = _run_cut(tmp_path, source, item)
    assert item["clip"]["status"] == "failed", item


def test_truncated_vfr_clip_with_unknown_fps_is_not_ready(tmp_path: Path) -> None:
    """With fps=None the check must still run (previously it was skipped)."""
    complete = variable_rate_source(tmp_path / "vfr.mp4")
    source = truncate_copy(complete, tmp_path / "truncated.mp4", 0.5)
    item = _seconds_item(next(_candidate_ids), 4.0, 7.0, fps=None, frame_count=None)
    item = _run_cut(tmp_path, source, item)
    assert item["clip"]["status"] == "failed", item


def test_clip_to_the_end_of_audio_longer_than_picture_is_ready(tmp_path: Path) -> None:
    source = audio_longer_source(tmp_path / "long_audio.mkv")
    item = _seconds_item(next(_candidate_ids), 0.0, 3.05, fps=30.0)
    item = _run_cut(tmp_path, source, item)
    assert item["clip"]["status"] == "ready", item
    assert len(_clip_frames(tmp_path, item)) >= 90


def test_frame_accurate_mp4_label_to_longer_sound_end_is_ready(tmp_path: Path) -> None:
    """The container ends in the sound, not in an extra picture frame."""
    source = audio_longer_source(
        tmp_path / "long_audio.mp4", video_seconds=3.0, rate="30", audio_seconds=3.04
    )
    metadata = FFmpegMediaProbe().probe(source)
    assert metadata.frame_count == 90
    assert metadata.duration_seconds > 3.0
    fps = 30.0
    candidate_id = next(_candidate_ids)
    item = {
        "candidate_id": candidate_id,
        "clip": {
            "file": None,
            "status": "failed",
            "start_seconds": frame_edge(60, fps),
            "end_seconds": metadata.duration_seconds,
        },
        "final": {
            "start_seconds": frame_edge(60, fps),
            "end_seconds": metadata.duration_seconds,
            "start_frame": 60,
            "end_frame": 89,
        },
        "video": {"fps": fps, "frame_count": 90},
    }  # fmt: skip
    item = _run_cut(tmp_path, source, item)
    assert item["clip"]["status"] == "ready", item
    assert len(_clip_frames(tmp_path, item)) == 30


@pytest.mark.parametrize("extension", ["mp4", "mkv", "webm"])
def test_complete_shifted_video_keeps_labels_at_start_and_end(
    tmp_path: Path, extension: str
) -> None:
    base = frame_source(tmp_path / "base.mp4", "25", 225)
    encoded = base
    if extension == "webm":
        encoded = tmp_path / "encoded.webm"
        _run(
            ["-i", str(base), "-c:v", "libvpx-vp9", "-b:v", "1M", "-an", str(encoded)]
        )  # fmt: skip
    shifted = shift_timestamps(encoded, tmp_path / f"shifted.{extension}", 5.0)
    for start, end in ((0.0, 3.0), (6.0, 9.0)):
        item = _seconds_item(next(_candidate_ids), start, end, fps=25.0)
        item = _run_cut(tmp_path, shifted, item)
        assert item["clip"]["status"] == "ready", (start, end, item)
        assert len(_clip_frames(tmp_path, item)) == 75


def test_shifted_clip_from_picture_starting_after_sound_is_ready(tmp_path: Path) -> None:
    delayed = delayed_picture_source(tmp_path / "delayed.mkv")
    source = shift_timestamps(delayed, tmp_path / "shifted.mkv", 5.0)
    item = _seconds_item(next(_candidate_ids), 0.0, 3.0, fps=30.0)
    item = _run_cut(tmp_path, source, item)
    assert item["clip"]["status"] == "ready", item
    assert sorted(set(_clip_frames(tmp_path, item))) == list(range(75))


def test_truncated_shifted_source_with_a_late_label_is_not_ready(tmp_path: Path) -> None:
    complete = frame_source(tmp_path / "complete.mkv", "25", 225)
    shifted = shift_timestamps(complete, tmp_path / "shifted.mkv", 5.0)
    source = truncate_copy(shifted, tmp_path / "truncated.mkv", 0.8)
    item = _seconds_item(next(_candidate_ids), 6.0, 9.0, fps=25.0)
    item = _run_cut(tmp_path, source, item)
    assert item["clip"]["status"] == "failed", item


def test_variable_rate_frame_aligned_labels_are_ready(tmp_path: Path) -> None:
    source = variable_rate_source(
        tmp_path / "vfr.mp4",
        slow_seconds=1.0,
        slow_rate=10,
        fast_seconds=4.0,
        fast_rate=30,
        audio=False,
    )
    dropped = []
    for frame in range(40):
        start = round(1.0 + frame / 30, 3)
        end = round(start + 0.1, 3)
        item = _seconds_item(next(_candidate_ids), start, end, fps=None)
        item = _run_cut(tmp_path, source, item)
        if item["clip"]["status"] != "ready":
            dropped.append((start, end))
    assert not dropped, dropped


def test_clip_from_picture_starting_after_sound_is_ready(tmp_path: Path) -> None:
    source = delayed_picture_source(tmp_path / "delayed.mkv")
    item = _seconds_item(next(_candidate_ids), 0.0, 3.0, fps=30.0)
    item = _run_cut(tmp_path, source, item)
    assert item["clip"]["status"] == "ready", item
    assert sorted(set(_clip_frames(tmp_path, item))) == list(range(75))


def _frame_accurate_with_audio(tmp_path: Path, name: str) -> Path:
    """A 2 s, 30 fps, 60-frame MP4 with a sound track (frame-accurate)."""
    video = frame_source(tmp_path / f"{name}_v.mp4", "30", 60)
    return mux_audio(video, tmp_path / name, audio_seconds=2.0)


def test_frame_accurate_label_crossing_the_data_end_is_not_ready(tmp_path: Path) -> None:
    """The label runs past the picture; clamping it to the file must not hide the gap."""
    source = _frame_accurate_with_audio(tmp_path, "short.mp4")
    fps = 30.0
    candidate_id = next(_candidate_ids)
    item = {
        "candidate_id": candidate_id,
        "clip": {"file": None, "status": "failed", "start_seconds": 1.0, "end_seconds": 2.0},
        "final": {
            "start_seconds": 1.0,
            "end_seconds": 5.0,
            "start_frame": 30,
            "end_frame": 59,
        },
        "video": {"fps": fps, "frame_count": 60},
    }
    item = _run_cut(tmp_path, source, item)
    assert item["clip"]["status"] == "failed", item


def test_frame_accurate_label_entirely_after_picture_is_not_ready(tmp_path: Path) -> None:
    source = _frame_accurate_with_audio(tmp_path, "short.mp4")
    fps = 30.0
    candidate_id = next(_candidate_ids)
    item = {
        "candidate_id": candidate_id,
        "clip": {"file": None, "status": "failed", "start_seconds": 1.967, "end_seconds": 2.0},
        "final": {
            "start_seconds": 3.0,
            "end_seconds": 4.0,
            "start_frame": 59,
            "end_frame": 59,
        },
        "video": {"fps": fps, "frame_count": 60},
    }
    item = _run_cut(tmp_path, source, item)
    assert item["clip"]["status"] == "failed", item


def test_extract_frames_command_keeps_timestamps_on_ffmpeg_7_1(
    monkeypatch, tmp_path: Path
) -> None:
    """scale must run before setpts; fps follows setpts and sync stays passthrough."""
    from app.services import media as media_module

    monkeypatch.setattr(media_module, "resolve_ffmpeg_binary", lambda *_a, **_k: "ffmpeg")
    monkeypatch.setattr(
        media_module, "_fps_passthrough_args", lambda _ffmpeg: ["-fps_mode", "passthrough"]
    )
    captured: list[list[str]] = []

    def fake_run(self, command, destination) -> None:
        captured.append(command)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"clip")

    monkeypatch.setattr(FFmpegClipExtractor, "_run", fake_run)
    extractor = FFmpegClipExtractor()
    extractor.extract_frames(tmp_path / "source.mp4", tmp_path / "out.mp4", 0, 9, 25.0)
    command = captured[0]
    vf = command[command.index("-vf") + 1]
    assert "scale=" in vf and "setpts=" in vf
    assert vf.index("scale=") < vf.index("setpts=")
    assert vf.index("setpts=") < vf.index("fps=")
    assert "-fps_mode" in command and "passthrough" in command
    assert "-r" not in command
