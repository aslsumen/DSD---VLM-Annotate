"""Frame index: which uploads are frame-accurate, and the exact fps/frame count."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import pytest
from app import db
from app.models import Video
from app.reprobe_frames import reprobe
from app.services.frame_index import (
    PacketTimeline,
    analyse_frame_index,
    parse_framemd5,
    parse_framemd5_packets,
)
from app.services.media import FFmpegMediaProbe
from app.services.storage import LocalStorage
from tests.frame_media import _run, _run_vfr, frame_source, jittered_source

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


def test_parse_framemd5_packets_reads_every_stream() -> None:
    text = (
        "#tb 0: 1/90000\n"
        "#media_type 0: video\n"
        "#tb 1: 1/44100\n"
        "#media_type 1: audio\n"
        "0, 0, 0, 3600, 240, aa\n"
        "0, 3600, 3600, 3600, 240, bb\n"
        "1, 0, 0, 1024, 120, cc\n"
    )
    timeline = parse_framemd5_packets(text)
    assert timeline is not None
    assert timeline.time_bases == {0: Fraction(1, 90000), 1: Fraction(1, 44100)}
    assert timeline.media_types == {0: "video", 1: "audio"}
    assert timeline.packets == {0: [(0, 3600), (3600, 3600)], 1: [(0, 1024)]}
    assert parse_framemd5_packets("garbage") is None
    assert parse_framemd5_packets("#tb 0: 1/90000\n0, 0, bad, 1, 1, aa\n") is None


def test_media_end_infers_missing_last_packet_duration() -> None:
    """A last packet with ``duration == 0`` still spans a frame (e.g. 5 fps, 3 s)."""
    timeline = PacketTimeline(
        time_bases={0: Fraction(1, 5)},
        media_types={0: "video"},
        packets={0: [(0, 1), (1, 1), (14, 0)]},
    )
    assert FFmpegMediaProbe._media_end_seconds(timeline) == 3.0


def test_source_frame_count_tolerates_millisecond_rounding() -> None:
    """Stored bounds round to ms; a frame stamped 1/3 s must still count."""
    timeline = PacketTimeline(
        time_bases={0: Fraction(1, 3)},
        media_types={0: "video"},
        packets={0: [(0, 1), (1, 1), (2, 1)]},
    )
    # Frame 2 sits at 2/3 s; a start stored as 0.667 (2/3 rounded up) would put it
    # just outside a strict [start, end) comparison.
    assert FFmpegMediaProbe._source_video_frames(timeline, 0.667, 1.0) == 1


def test_source_frame_count_does_not_include_a_frame_at_the_end() -> None:
    """A label ending exactly on a frame may not count the next frame."""
    timeline = PacketTimeline(
        time_bases={0: Fraction(1, 100)},
        media_types={0: "video"},
        packets={0: [(0, 1), (1, 1), (2, 1)]},
    )
    assert FFmpegMediaProbe._source_video_frames(timeline, 0.0, 0.02) == 2


def test_decode_order_does_not_matter_and_rate_is_exact() -> None:
    index = analyse_frame_index(".mp4", Fraction(1, 24000), [0, 3003, 1001, 2002])
    assert index is not None
    assert (index.frame_count, index.fps_exact) == (4, Fraction(24000, 1001))
    assert index.fps == 24000 / 1001


@pytest.mark.parametrize("extension", [".mkv", ".webm", ".avi", ""])
def test_only_mp4_family_containers_qualify(extension: str) -> None:
    assert analyse_frame_index(extension, Fraction(1, 24000), [0, 1001, 2002]) is None


def test_encoder_jitter_and_drift_count_as_frame_accurate() -> None:
    # The lecture video of the demo: 30 fps in a 1/30000 time base, deltas of 1000 with
    # some 999 and 1001, so the stamps drift by up to 84 ticks (0.08 frame) by the end.
    deltas = ([1000] * 5 + [999]) * 140 + ([1000] * 5 + [1001]) * 56
    pts = [0]
    for delta in deltas:
        pts.append(pts[-1] + delta)
    index = analyse_frame_index(".mp4", Fraction(1, 30000), pts)
    assert index is not None and index.frame_count == len(pts)
    assert index.fps_exact == 30


def test_deviation_limit_is_a_quarter_of_a_frame() -> None:
    tb = Fraction(1, 1000)  # 25 fps: a frame is 40 ticks, a quarter 10 ticks

    def stamps(extra: int) -> list[int]:
        # One stray frame in the middle of a long, otherwise regular run.
        return [40 * i + (extra if i == 50 else 0) for i in range(100)]

    assert analyse_frame_index(".mp4", tb, stamps(10)) is not None
    assert analyse_frame_index(".mp4", tb, stamps(-10)) is not None
    assert analyse_frame_index(".mp4", tb, stamps(11)) is None
    # The start counts too: 10 ticks late is fine, 11 is not, and early is never.
    assert analyse_frame_index(".mp4", tb, [10, 50, 90, 130]) is not None
    assert analyse_frame_index(".mp4", tb, [11, 51, 91, 131]) is None
    assert analyse_frame_index(".mp4", tb, [-1, 39, 79, 119]) is None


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
    # +-0.03 s is about one frame at 30 fps: far outside the quarter frame that is accepted.
    _run_vfr(["-i", str(source), "-vf", "setpts='PTS+0.03*sin(N)/TB'",
              "-c:v", "libx264", "-qp", "20"], vfr)  # fmt: skip
    metadata = PROBE.probe(vfr)
    assert metadata.frame_count is None and metadata.fps  # falls back to seconds mode


@pytest.mark.parametrize(("rate", "fps"), [("24000/1001", 24000 / 1001), ("30", 30.0)])
def test_real_encoder_jitter_is_accepted(tmp_path: Path, rate: str, fps: float) -> None:
    path = jittered_source(tmp_path / "j.mp4", rate, 240, jitter=0.2, drift=0.04, audio=False)
    metadata = PROBE.probe(path)
    assert metadata.frame_count == 240
    assert metadata.fps == fps


def test_jitter_past_the_limit_is_rejected(tmp_path: Path) -> None:
    path = jittered_source(tmp_path / "w.mp4", "30", 240, jitter=0.3, drift=0.1, audio=False)
    assert PROBE.probe(path).frame_count is None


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
