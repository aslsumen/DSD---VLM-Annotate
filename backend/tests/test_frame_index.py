"""Frame index: which uploads are frame-accurate, and the exact fps/frame count."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import pytest
from app import db
from app.models import Video
from app.reprobe_frames import reprobe
from app.services.frame_index import analyse_frame_index, parse_framemd5
from app.services.media import FFmpegMediaProbe
from app.services.storage import LocalStorage
from tests.frame_media import _run, frame_source

PROBE = FFmpegMediaProbe()

FRAMEMD5 = """#format: frame checksums
#version: 2
#hash: MD5
#tb 0: 1/24000
#media_type 0: video
#codec_id 0: rawvideo
#dimensions 0: 160x16
#sar 0: 1/1
#stream#, dts,        pts, duration,     size, hash
0,          0,          0,     1001,      240, aa
0,       1001,       3003,     1001,      240, bb
0,       2002,       1001,     1001,      240, cc
0,       3003,       2002,     1001,      240, dd
"""


def test_parse_framemd5_reads_time_base_and_pts() -> None:
    assert parse_framemd5(FRAMEMD5) == (Fraction(1, 24000), [0, 3003, 1001, 2002])
    assert parse_framemd5("garbage") is None


def test_decode_order_does_not_matter_and_rate_is_exact() -> None:
    index = analyse_frame_index(".mp4", Fraction(1, 24000), [0, 3003, 1001, 2002])
    assert index is not None
    assert (index.frame_count, index.fps_exact) == (4, Fraction(24000, 1001))
    assert index.fps == 24000 / 1001


@pytest.mark.parametrize("extension", [".mkv", ".webm", ".avi", ""])
def test_only_mp4_family_containers_qualify(extension: str) -> None:
    assert analyse_frame_index(extension, Fraction(1, 24000), [0, 1001, 2002]) is None


def test_irregular_or_offset_timestamps_are_rejected() -> None:
    tb = Fraction(1, 1000)
    assert analyse_frame_index(".mp4", tb, [0, 40, 80, 120]) is not None
    assert analyse_frame_index(".mp4", tb, [0, 40, 95, 120]) is None  # dropped/late frame
    assert analyse_frame_index(".mp4", tb, [0, 40, 80, 160]) is None  # missing frame
    assert analyse_frame_index(".mp4", tb, [20, 60, 100, 140]) is None  # half a frame late
    assert analyse_frame_index(".mp4", tb, [-40, 0, 40, 80]) is None  # starts early
    assert analyse_frame_index(".mp4", tb, [0]) is None
    assert analyse_frame_index(".mp4", tb, []) is None


@pytest.mark.parametrize(
    ("rate", "fps", "frames"),
    [
        ("24000/1001", 24000 / 1001, 120),
        ("25", 25.0, 100),
        ("30000/1001", 30000 / 1001, 90),
        ("30", 30.0, 90),
    ],
)
def test_real_cfr_mp4_gets_exact_fps_and_count(tmp_path: Path, rate, fps, frames) -> None:
    path = frame_source(tmp_path / "cfr.mp4", rate, frames)
    metadata = PROBE.probe(path)
    assert metadata.frame_count == frames
    assert metadata.fps == fps  # not the 2-decimal figure ffmpeg prints (23.98)


def test_vfr_mp4_is_not_frame_accurate(tmp_path: Path) -> None:
    source = frame_source(tmp_path / "src.mp4", "30", 90)
    vfr = tmp_path / "vfr.mp4"
    _run(["-i", str(source), "-vf", "setpts='PTS+0.03*sin(N)/TB'", "-fps_mode", "vfr",
          "-c:v", "libx264", "-qp", "20", str(vfr)])  # fmt: skip
    metadata = PROBE.probe(vfr)
    assert metadata.frame_count is None and metadata.fps  # falls back to seconds mode


@pytest.mark.parametrize("extension", ["mkv", "webm"])
def test_other_containers_are_not_frame_accurate(tmp_path: Path, extension: str) -> None:
    source = frame_source(tmp_path / "src.mp4", "30", 60)
    other = tmp_path / f"other.{extension}"
    codec = ["-c:v", "libvpx-vp9", "-b:v", "1M"] if extension == "webm" else ["-c", "copy"]
    _run(["-i", str(source), *codec, str(other)])
    assert PROBE.probe(other).frame_count is None


def test_nonzero_start_is_not_frame_accurate(tmp_path: Path) -> None:
    source = frame_source(tmp_path / "src.mp4", "25", 50)
    shifted = tmp_path / "shifted.mp4"
    _run(["-i", str(source), "-c", "copy", "-output_ts_offset", "0.02", str(shifted)])
    assert PROBE.probe(shifted).frame_count is None


def test_unreadable_file_never_fails_the_probe_pass(tmp_path: Path) -> None:
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
    assert PROBE.frame_index(broken) is None
    assert PROBE.frame_index(tmp_path / "missing.mp4") is None


def test_reprobe_backfills_and_is_idempotent(app, tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path / "storage")
    good = frame_source(tmp_path / "good.mp4", "24000/1001", 48)
    skewed = tmp_path / "skewed.mp4"
    _run(["-i", str(good), "-c", "copy", "-output_ts_offset", "0.02", str(skewed)])
    keys = {}
    for name, path in {"good": good, "skewed": skewed}.items():
        with path.open("rb") as stream:
            keys[name] = storage.save_stream(
                stream, subdir="videos", suffix=".mp4", max_bytes=10**9
            ).key
    with db.session_scope() as session:
        from app.models import Project

        project = Project(name="p")
        session.add(project)
        session.flush()
        for name, key in {**keys, "gone": "videos/missing.mp4"}.items():
            session.add(
                Video(
                    project_id=project.id, original_filename=f"{name}.mp4", storage_key=key,
                    content_type="video/mp4", size_bytes=1, checksum_sha256=name,
                    duration_seconds=2.0, fps=23.98,
                )
            )  # fmt: skip
        session.flush()
        assert reprobe(session, storage, PROBE) == {
            "indexed": 1, "unchanged": 0, "not_frame_accurate": 1, "missing_file": 1,
        }  # fmt: skip
        by_name = {v.original_filename: v for v in session.query(Video)}
        assert (by_name["good.mp4"].frame_count, by_name["good.mp4"].fps) == (48, 24000 / 1001)
        assert by_name["skewed.mp4"].frame_count is None and by_name["skewed.mp4"].fps == 23.98
        # Second run: the indexed video is skipped, the others are still not eligible.
        assert reprobe(session, storage, PROBE)["indexed"] == 0
        assert reprobe(session, storage, PROBE, include_indexed=True)["unchanged"] == 1
