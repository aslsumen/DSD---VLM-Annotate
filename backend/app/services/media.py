"""ffmpeg-backed media probing and clip extraction.

The ffmpeg binary is provided by the ``imageio-ffmpeg`` wheel (no system install
required); ``VLM_FFMPEG_BINARY`` can override it.  Both operations are blocking
and are called from the worker thread, never from the HTTP request that starts a
job.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import shutil
import subprocess
import tempfile
from bisect import bisect_left
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Protocol

from ..frames import frame_select_window
from ..validation import round_seconds
from .frame_index import (
    FRAME_ACCURATE_EXTENSIONS,
    FrameIndex,
    PacketTimeline,
    analyse_frame_index,
    parse_framemd5,
    parse_framemd5_packets,
)

logger = logging.getLogger(__name__)

#: A demux-only pass reads container metadata, not pixels: seconds for an 800 MB file.
FRAME_INDEX_TIMEOUT_SECONDS = 180

#: A full decode pass (used to verify an exported clip) is bounded by the clip length.
DECODE_COUNT_TIMEOUT_SECONDS = 300

#: Tolerance when checking that the source data reaches the end of the clip interval.
SOURCE_END_TOLERANCE_SECONDS = 0.1

#: Stored seconds are rounded to milliseconds, so the start of an interval can sit
#: just before a frame stamped exactly on its edge (e.g. 1/3 s stored as 0.333).
#: The end bound moves in instead, so the frame after a label is not counted.
TIMESTAMP_EPSILON_SECONDS = 1e-3

#: Extra input read past the cut end.  ``trim``/``atrim`` bound the clip, so this only
#: keeps the read bound clear of the last kept frame.
CUT_READ_MARGIN_SECONDS = 1.0


@dataclass(frozen=True)
class _SourceTimeline:
    """What clip verification needs from a source file, computed once per file state."""

    media_end_seconds: float
    #: Every video packet timestamp in seconds, sorted.
    video_times: tuple[float, ...]


class MediaError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class VideoMetadata:
    duration_seconds: float
    width: int | None
    height: int | None
    fps: float | None
    codec: str | None
    #: Number of frames when the video is frame-accurate (``fps`` is then exact), else None.
    frame_count: int | None = None


class MediaProbe(Protocol):
    def probe(self, path: Path) -> VideoMetadata: ...

    def verify_clip(
        self,
        path: Path,
        *,
        source: Path,
        expected_frames: int | None,
        start_seconds: float,
        end_seconds: float,
    ) -> None:
        """Raise :class:`MediaError` unless the clip decodes completely."""
        ...


class ClipExtractor(Protocol):
    def extract(self, source: Path, destination: Path, start: float, end: float) -> None: ...

    def extract_frames(
        self, source: Path, destination: Path, first: int, last: int, fps: float
    ) -> None:
        """Cut exactly source frames ``first..last`` (inclusive) of a frame-accurate video."""
        ...


class FrameExtractor(Protocol):
    def extract_frame(self, source: Path, destination: Path, at: float) -> None: ...


def resolve_ffmpeg_binary(explicit: str | None = None) -> str:
    if explicit:
        candidate = Path(explicit)
        if not candidate.is_file():
            raise MediaError("FFMPEG_NOT_FOUND", f"configured ffmpeg binary not found: {explicit}")
        return str(candidate)
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover - environment dependent
        raise MediaError(
            "FFMPEG_NOT_FOUND",
            "ffmpeg is unavailable: install imageio-ffmpeg or set VLM_FFMPEG_BINARY",
        ) from exc


class FFmpegMediaProbe:
    def __init__(self, ffmpeg_binary: str | None = None) -> None:
        self._ffmpeg = ffmpeg_binary
        self._timeline_cache: dict[tuple[str, int, int], _SourceTimeline] = {}

    def probe(self, path: Path) -> VideoMetadata:
        # `read_frames` starts ffmpeg and yields a metadata dict first; we never
        # decode a frame, so this is cheap even for long videos.
        try:
            import imageio_ffmpeg

            generator = imageio_ffmpeg.read_frames(str(path), pix_fmt="rgb24")
            meta = next(generator)
            with contextlib.suppress(Exception):
                generator.close()
        except MediaError:
            raise
        except Exception as exc:
            raise MediaError("MEDIA_PROBE_FAILED", f"could not read video metadata: {exc}") from exc

        duration = meta.get("duration")
        if not duration:
            raise MediaError("MEDIA_PROBE_FAILED", "video duration is missing or zero")
        size = meta.get("size") or (None, None)
        fps = float(meta["fps"]) if meta.get("fps") else None
        frame_count: int | None = None
        index = self.frame_index(path)
        if index is not None:
            # imageio rounds fps to 2 decimals (23.976 -> 23.98), which drifts ~7 frames
            # over 30 min; the container timestamps give the exact rate.
            fps, frame_count = index.fps, index.frame_count
        return VideoMetadata(
            duration_seconds=round_seconds(float(duration)),
            width=int(size[0]) if size and size[0] else None,
            height=int(size[1]) if size and size[1] else None,
            fps=fps,
            codec=meta.get("codec"),
            frame_count=frame_count,
        )

    def verify_clip(
        self,
        path: Path,
        *,
        source: Path,
        expected_frames: int | None,
        start_seconds: float,
        end_seconds: float,
    ) -> None:
        """Fail unless the clip decodes every frame the source interval holds.

        The check is on the *decoded* content, not metadata: a truncated MP4 keeps
        its header (codec, size, duration), and a 4 ms single frame rounds to a
        0.00 s duration, so neither a metadata probe nor a packet count can tell
        a complete clip from a broken one.

        Frame-accurate videos are checked against the exact frame count.  For
        every other video (variable frame rate, WebM/MKV, unknown fps) the source
        timestamps decide: the clip must decode as many video frames as the source
        has in ``[start_seconds, end_seconds)``, and the source data (sound
        included) must reach the end of the interval.  A whole-video average fps
        cannot answer either question: it is too high for slow sections (rejecting
        valid clips) and too low for fast sections (accepting incomplete ones).
        """
        decoded = self.decode_frame_count(path)
        if decoded <= 0:
            raise MediaError("CLIP_EXTRACTION_FAILED", "extracted clip has no usable video stream")
        timeline = self._source_timeline(source)
        media_end = timeline.media_end_seconds
        if media_end < end_seconds - SOURCE_END_TOLERANCE_SECONDS:
            raise MediaError(
                "CLIP_EXTRACTION_FAILED",
                "source data ends before the end of the clip interval",
            )
        if expected_frames is not None:
            if decoded != expected_frames:
                raise MediaError(
                    "CLIP_EXTRACTION_FAILED",
                    f"extracted clip is incomplete: {decoded} of {expected_frames} frames decoded",
                )
            return
        source_frames = self._count_video_times(
            timeline.video_times, start_seconds, end_seconds
        )
        if source_frames == 0:
            raise MediaError(
                "CLIP_EXTRACTION_FAILED",
                "the clip interval contains no source video frames",
            )
        # Allow one frame of rounding slack at the cut edges; a truncated
        # clip or source loses far more.
        if decoded < source_frames - 1:
            raise MediaError(
                "CLIP_EXTRACTION_FAILED",
                f"extracted clip is incomplete: {decoded} of about "
                f"{source_frames} source frames decoded",
            )

    def _source_timeline(self, source: Path) -> _SourceTimeline:
        """Source media times, normalized like ``extract``'s ``-ss`` and cached per file state.

        Without ``-copyts`` ffmpeg shifts every stream by the same offset, so files whose
        timestamps start at 5 s are checked on the zero-based timeline the cut uses.  A
        real delay between sound and picture survives that common shift.
        """
        try:
            stat = source.stat()
        except OSError as exc:
            raise MediaError("CLIP_EXTRACTION_FAILED", "could not read the source video") from exc
        key = (str(source), stat.st_size, stat.st_mtime_ns)
        cached = self._timeline_cache.get(key)
        if cached is not None:
            return cached
        try:
            ffmpeg = resolve_ffmpeg_binary(self._ffmpeg)
            result = subprocess.run(
                [
                    ffmpeg,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    "-i",
                    str(source),
                    "-map",
                    "0:v:0",
                    "-map",
                    "0:a?",
                    "-c",
                    "copy",
                    "-f",
                    "framemd5",
                    "-",
                ],
                capture_output=True,
                text=True,
                timeout=FRAME_INDEX_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise MediaError(
                "CLIP_EXTRACTION_FAILED", "could not verify clip against the source"
            ) from exc
        except OSError as exc:
            raise MediaError("FFMPEG_NOT_FOUND", f"could not start ffmpeg: {exc}") from exc
        packets = parse_framemd5_packets(result.stdout) if result.returncode == 0 else None
        if packets is None:
            raise MediaError(
                "CLIP_EXTRACTION_FAILED", "could not verify clip against the source"
            )
        timeline = _SourceTimeline(
            media_end_seconds=self._media_end_seconds(packets),
            video_times=self._video_times(packets),
        )
        self._timeline_cache[key] = timeline
        while len(self._timeline_cache) > 4:
            self._timeline_cache.pop(next(iter(self._timeline_cache)))
        return timeline

    @staticmethod
    def _media_end_seconds(timeline: PacketTimeline) -> float:
        """Latest timestamp reached by any video or audio packet of the source.

        A container may omit the duration of the last packet (``duration == 0`` in
        framemd5), which would make the stream look like it ends at that packet's
        start.  Infer the missing span from the previous packet's duration (or the
        spacing between the last two packets) so a valid clip is not rejected.
        """
        end = 0.0
        for stream, packets in timeline.packets.items():
            media_type = timeline.media_types.get(stream)
            time_base = timeline.time_bases.get(stream)
            if media_type not in {"video", "audio"} or time_base is None:
                continue
            ordered = sorted(packets)
            last_pts, last_duration = ordered[-1]
            if last_duration <= 0 and len(ordered) > 1:
                previous_pts, previous_duration = ordered[-2]
                if previous_duration > 0:
                    last_duration = previous_duration
                else:
                    last_duration = last_pts - previous_pts
            end = max(end, float((last_pts + max(last_duration, 0)) * time_base))
            for pts, duration in ordered[:-1]:
                end = max(end, float((pts + max(duration, 0)) * time_base))
        return end

    @staticmethod
    def _source_video_frames(
        timeline: PacketTimeline, start_seconds: float, end_seconds: float
    ) -> int:
        """Number of source video packets whose timestamp lies in the interval.

        The lower bound is widened by a millisecond because stored seconds are rounded
        to milliseconds: an exact frame stamp like ``1/3`` is stored as ``0.333`` and
        would otherwise fall outside ``[0.333, ...)``.  The upper bound moves in so a
        label ending on a frame edge does not include the frame after it.
        """
        return FFmpegMediaProbe._count_video_times(
            FFmpegMediaProbe._video_times(timeline), start_seconds, end_seconds
        )

    @staticmethod
    def _video_times(timeline: PacketTimeline) -> tuple[float, ...]:
        """Return every video packet timestamp in seconds, sorted."""
        times: list[float] = []
        for stream, packets in timeline.packets.items():
            if timeline.media_types.get(stream) != "video":
                continue
            time_base = timeline.time_bases.get(stream)
            if time_base is None:
                continue
            times.extend(float(pts * time_base) for pts, _duration in packets)
        return tuple(sorted(times))

    @staticmethod
    def _count_video_times(
        video_times: tuple[float, ...], start_seconds: float, end_seconds: float
    ) -> int:
        """Count timestamps in ``[start - eps, end - eps)`` with two binary searches.

        The lower slack absorbs millisecond rounding of a boundary stored just before
        its frame.  The upper bound moves in, so a label ending exactly on a frame edge
        does not count the next frame.
        """
        lower = start_seconds - TIMESTAMP_EPSILON_SECONDS
        upper = end_seconds - TIMESTAMP_EPSILON_SECONDS
        lo = bisect_left(video_times, lower)
        hi = bisect_left(video_times, upper)
        return max(0, hi - lo)

    def decode_frame_count(self, path: Path) -> int:
        """Number of video frames that actually decode from ``path``.

        A full decode pass, not a metadata read: a truncated MP4 can still report
        its original codec, size and duration from the header while only the frames
        present before the truncation point decode.  ffmpeg's packet count is not
        used either (it counts demuxed packets, which can exceed decoded frames).
        """
        try:
            ffmpeg = resolve_ffmpeg_binary(self._ffmpeg)
            result = subprocess.run(
                [
                    ffmpeg,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    "-i",
                    str(path),
                    "-map",
                    "0:v:0",
                    "-an",
                    "-f",
                    "null",
                    "-progress",
                    "pipe:1",
                    "-",
                ],
                capture_output=True,
                text=True,
                timeout=DECODE_COUNT_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise MediaError("CLIP_EXTRACTION_TIMEOUT", "clip verification timed out") from exc
        except OSError as exc:
            raise MediaError("FFMPEG_NOT_FOUND", f"could not start ffmpeg: {exc}") from exc
        if result.returncode != 0:
            tail = (result.stderr or "").strip().splitlines()[-3:]
            raise MediaError(
                "CLIP_EXTRACTION_FAILED", "could not decode clip: " + " | ".join(tail)
            )
        matches = re.findall(r"^frame=(\d+)$", result.stdout or "", flags=re.MULTILINE)
        return int(matches[-1]) if matches else 0

    def frame_index(self, path: Path) -> FrameIndex | None:
        """Frame count and exact fps if the video is frame-accurate, else ``None``.

        Never raises: this pass only upgrades the review UI, so a timeout or an ffmpeg
        error must not fail an upload.
        """
        if path.suffix.lower() not in FRAME_ACCURATE_EXTENSIONS:
            return None
        try:
            ffmpeg = resolve_ffmpeg_binary(self._ffmpeg)
            result = subprocess.run(
                [
                    ffmpeg,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    # Raw container timestamps: without it ffmpeg re-bases the stream to
                    # start at 0 and a video that starts late would look frame-accurate.
                    "-copyts",
                    "-i",
                    str(path),
                    "-map",
                    "0:v:0",
                    "-c",
                    "copy",
                    "-f",
                    "framemd5",
                    "-",
                ],
                capture_output=True,
                text=True,
                timeout=FRAME_INDEX_TIMEOUT_SECONDS,
                check=False,
            )
            if result.returncode != 0:
                return None
            parsed = parse_framemd5(result.stdout)
            if parsed is None:
                return None
            return analyse_frame_index(path.suffix, *parsed)
        except (MediaError, OSError, subprocess.SubprocessError, ValueError) as exc:
            logger.warning("frame index unavailable for %s: %s", path.name, exc)
            return None


_FPS_PASSTHROUGH_SUPPORT: dict[str, bool] = {}


def _fps_passthrough_args(ffmpeg: str) -> list[str]:
    """Output sync mode that keeps every frame with its own timestamp.

    ``-fps_mode`` exists since ffmpeg 5.1; older builds only know ``-vsync``.
    The support is probed once per binary and cached.
    """
    supported = _FPS_PASSTHROUGH_SUPPORT.get(ffmpeg)
    if supported is None:
        try:
            result = subprocess.run(
                [ffmpeg, "-hide_banner", "-h", "full"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            help_text = (result.stdout or "") + (result.stderr or "")
            supported = "-fps_mode" in help_text
        except (OSError, subprocess.SubprocessError):
            supported = False
        _FPS_PASSTHROUGH_SUPPORT[ffmpeg] = supported
    return ["-fps_mode", "passthrough"] if supported else ["-vsync", "passthrough"]


class FFmpegClipExtractor:
    """Cuts a small, browser-playable H.264/AAC clip from the source video."""

    def __init__(self, ffmpeg_binary: str | None = None, timeout_seconds: int = 600) -> None:
        self._ffmpeg = ffmpeg_binary
        self._timeout = timeout_seconds
        self._audio_cache: dict[tuple[str, int, int], bool] = {}

    def extract(self, source: Path, destination: Path, start: float, end: float) -> None:
        """Cut by seconds, keeping every decoded frame on its own timestamp.

        The picture interval is bounded by ``trim`` and the sound by ``atrim`` (only
        when the file has an audio stream); ``-t`` is only an input read bound.  An
        output ``-t`` must not bound the cut: ffmpeg 7.1.1 tears the output down as
        soon as one stream reaches it, so a picture that starts after its sound loses
        the last frame still queued in the video pipeline (75 frames become 74).
        ffmpeg 9.0 flushes each stream and is unaffected; ``extract_frames`` avoids the
        same trap by bounding the read with an input ``-t``.
        """
        duration = round(end - start, 3)
        if duration <= 0:
            raise MediaError("INVALID_CLIP_INTERVAL", f"invalid clip interval {start}-{end}")
        ffmpeg = resolve_ffmpeg_binary(self._ffmpeg)
        destination.parent.mkdir(parents=True, exist_ok=True)
        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            f"{round(start, 3):.3f}",
            "-t",
            f"{duration + CUT_READ_MARGIN_SECONDS:.3f}",
            "-i",
            str(source),
            "-vf",
            f"trim=end={duration:.6f},scale='min(1280,iw)':-2",
            # `-af` makes ffmpeg exit with "matches no streams" on a source without
            # sound, so the audio trim is only passed for files that have an audio stream.
            *(["-af", f"atrim=end={duration:.6f}"] if self._has_audio(source) else []),
            *_fps_passthrough_args(ffmpeg),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "26",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-movflags",
            "+faststart",
            str(destination),
        ]
        self._run(command, destination)

    def extract_frames(
        self, source: Path, destination: Path, first: int, last: int, fps: float
    ) -> None:
        """Cut exactly frames ``first..last`` (inclusive) of a frame-accurate video.

        Frames are chosen by their *original* timestamps, so the result does not depend
        on how precisely ``-ss`` seeks (that differs between ffmpeg versions and loses a
        frame when the millisecond-rounded value lands past it):

        * ``-copyts`` keeps source timestamps, ``-ss``/``-t`` before ``-i`` only narrow what is read
          (one second of slack each side, so seek precision cannot matter);
        * ``select`` keeps frames with ``start <= t < end`` where the bounds sit half a
          frame outside the first and last frame (``frames.frame_select_window``);
        * ``scale`` runs before ``setpts``: on ffmpeg 7.1 ``setpts`` drops the frame
          rate and a following ``scale`` ends the stream at the last frame's start,
          which makes the default output sync drop the last frame;
        * ``setpts=N/fps/TB`` restamps the kept frames on the exact frame grid, and
          ``fps`` immediately after it writes on that grid; source jitter cannot make
          the encoder duplicate or drop one, and ffmpeg 7.1.1 keeps the final frame;
        * the output is written in passthrough mode so ffmpeg keeps every selected frame
          with the timestamp the filters assigned; output sync does no frame timing;
        * audio is trimmed to the same frame edges and restarted at zero.
        """
        if last < first or first < 0 or fps <= 0:
            raise MediaError("INVALID_CLIP_INTERVAL", f"invalid frame range {first}-{last}")
        begin, end = frame_select_window(first, last, fps)
        rate = Fraction(fps).limit_denominator(100000)
        rate_text = f"{rate.numerator}/{rate.denominator}"
        read_from = max(0.0, begin - 1.0)
        read_for = end - read_from + 1.0
        ffmpeg = resolve_ffmpeg_binary(self._ffmpeg)
        command = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-copyts", "-ss", f"{read_from:.3f}", "-t", f"{read_for:.3f}",
            "-i", str(source),
            "-vf",
            f"select='gte(t,{begin:.6f})*lt(t,{end:.6f})',"
            f"scale='min(1280,iw)':-2,setpts=N/({rate_text})/TB,"
            f"fps={rate_text}",
            "-af", f"atrim=start={first / fps:.6f}:end={(last + 1) / fps:.6f},asetpts=PTS-STARTPTS",
            # Do NOT use `-r` here.  The frames already carry exact timestamps from
            # setpts, which `fps` then writes on the grid.  `-r` maps the original
            # jittered stamps instead and makes ffmpeg 9 duplicate frames near the
            # half-frame boundary (e.g. 35,35 instead of 35).
            *_fps_passthrough_args(ffmpeg),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
            "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
            str(destination),
        ]  # fmt: skip
        destination.parent.mkdir(parents=True, exist_ok=True)
        self._run(command, destination)

    def _has_audio(self, source: Path) -> bool:
        """Whether ``source`` has an audio stream, cached per file state.

        ``-af`` makes ffmpeg exit with "matches no streams" when the input has no
        audio, so the audio trim is only passed for files that have one.  The check
        reads a single audio packet, so it costs one short ffmpeg call per file.
        """
        try:
            stat = source.stat()
        except OSError:
            return False
        key = (str(source), stat.st_size, stat.st_mtime_ns)
        cached = self._audio_cache.get(key)
        if cached is not None:
            return cached
        has_audio = False
        try:
            result = subprocess.run(
                [
                    resolve_ffmpeg_binary(self._ffmpeg),
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    "-i",
                    str(source),
                    "-map",
                    "0:a:0",
                    "-frames:a",
                    "1",
                    "-c",
                    "copy",
                    "-f",
                    "null",
                    "-",
                ],
                capture_output=True,
                text=True,
                timeout=FRAME_INDEX_TIMEOUT_SECONDS,
                check=False,
            )
            has_audio = result.returncode == 0
        except (OSError, subprocess.SubprocessError):
            has_audio = False
        self._audio_cache[key] = has_audio
        while len(self._audio_cache) > 4:
            self._audio_cache.pop(next(iter(self._audio_cache)))
        return has_audio

    def _run(self, command: list[str], destination: Path) -> None:
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=self._timeout, check=False
            )
        except subprocess.TimeoutExpired as exc:
            raise MediaError("CLIP_EXTRACTION_TIMEOUT", "clip extraction timed out") from exc
        except OSError as exc:
            raise MediaError("FFMPEG_NOT_FOUND", f"could not start ffmpeg: {exc}") from exc
        if result.returncode != 0 or not destination.exists():
            tail = (result.stderr or "").strip().splitlines()[-3:]
            raise MediaError("CLIP_EXTRACTION_FAILED", "ffmpeg failed: " + " | ".join(tail))

    def extract_frame(self, source: Path, destination: Path, at: float) -> None:
        """Write a single downscaled JPEG frame at ``at`` seconds (a thumbnail).

        ``-ss`` goes *before* ``-i`` so ffmpeg seeks on the keyframe index
        instead of decoding everything up to that point.
        """
        moment = round(max(0.0, at), 3)
        ffmpeg = resolve_ffmpeg_binary(self._ffmpeg)
        destination.parent.mkdir(parents=True, exist_ok=True)
        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            f"{moment:.3f}",
            "-i",
            str(source),
            "-frames:v",
            "1",
            "-vf",
            "scale=320:-2",
            "-q:v",
            "4",
            "-f",
            "image2",
            str(destination),
        ]
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=self._timeout, check=False
            )
        except subprocess.TimeoutExpired as exc:
            raise MediaError("THUMBNAIL_TIMEOUT", "thumbnail extraction timed out") from exc
        except OSError as exc:
            raise MediaError("FFMPEG_NOT_FOUND", f"could not start ffmpeg: {exc}") from exc
        if result.returncode != 0 or not destination.exists():
            tail = (result.stderr or "").strip().splitlines()[-3:]
            raise MediaError("THUMBNAIL_EXTRACTION_FAILED", "ffmpeg failed: " + " | ".join(tail))


class UnavailableMediaProbe:
    """Explicit stub used when tests want to bypass ffmpeg."""

    def probe(self, path: Path) -> VideoMetadata:  # pragma: no cover - test helper
        raise MediaError("MEDIA_PROBE_UNAVAILABLE", "media probing is not configured")

    def verify_clip(  # pragma: no cover - test helper
        self,
        path: Path,
        *,
        source: Path,
        expected_frames: int | None,
        start_seconds: float,
        end_seconds: float,
    ) -> None:
        raise MediaError("MEDIA_PROBE_UNAVAILABLE", "media probing is not configured")


def ffmpeg_available(ffmpeg_binary: str | None = None) -> bool:
    try:
        resolve_ffmpeg_binary(ffmpeg_binary)
        return True
    except MediaError:
        return False


def media_info_json(ffmpeg_binary: str | None = None) -> dict[str, object]:
    """Small diagnostics payload; never reveals a local executable path."""
    unavailable: dict[str, object] = {
        "available": False,
        "ffmpeg": {"available": False, "version": None},
        "version": None,
        "capabilities": [],
    }
    try:
        binary = resolve_ffmpeg_binary(ffmpeg_binary)
    except MediaError:
        return unavailable
    version = None
    try:
        result = subprocess.run(
            [binary, "-version"], capture_output=True, text=True, timeout=10, check=False
        )
        version = result.stdout.splitlines()[0] if result.stdout else None
    except Exception:  # pragma: no cover - diagnostics only
        version = None
    if not version:
        return unavailable
    # Keep only the human-readable version banner, never stdout with local paths.
    version = version.replace(binary, "<ffmpeg>")
    return {
        "available": True,
        "ffmpeg": {"available": True, "version": version},
        "version": version,
        "capabilities": ["probe", "clip-extraction", "frame-extraction", "thumbnail-extraction"],
    }


def _json_or_none(raw: str) -> dict[str, object] | None:
    try:
        return json.loads(raw)
    except (TypeError, ValueError):  # pragma: no cover
        return None


__all__ = [
    "ClipExtractor",
    "FFmpegClipExtractor",
    "FFmpegMediaProbe",
    "FrameExtractor",
    "MediaError",
    "MediaProbe",
    "UnavailableMediaProbe",
    "VideoMetadata",
    "ffmpeg_available",
    "media_info_json",
    "resolve_ffmpeg_binary",
    "tempfile",
]
