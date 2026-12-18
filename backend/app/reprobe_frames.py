"""Backfill the frame index (``videos.frame_count`` and exact ``videos.fps``).

    python -m app.reprobe_frames [--all]

Videos uploaded before frame-accurate review have ``frame_count`` NULL and a 2-decimal
fps.  This runs the same demux-only pass as the upload probe on each stored file and
updates the row when the video is frame-accurate.  Safe to repeat: by default only
videos without a frame index are visited; ``--all`` re-indexes every video (and clears
the index of one that no longer qualifies).  Saved review bounds are never touched; they
snap to frames only when a reviewer saves them again.
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import session_scope
from .models import Video
from .services.media import FFmpegMediaProbe
from .services.storage import LocalStorage


def reprobe(
    session: Session,
    storage: LocalStorage,
    probe: FFmpegMediaProbe,
    *,
    include_indexed: bool = False,
) -> dict[str, int]:
    """Index videos in ``session`` (the caller commits); returns counts by outcome."""
    statement = select(Video).order_by(Video.id)
    if not include_indexed:
        statement = statement.where(Video.frame_count.is_(None))
    counts = {"indexed": 0, "unchanged": 0, "not_frame_accurate": 0, "missing_file": 0}
    for video in session.scalars(statement):
        if not storage.exists(video.storage_key):
            counts["missing_file"] += 1
            continue
        index = probe.frame_index(storage.path_for(video.storage_key))
        if index is None:
            if video.frame_count is not None:  # --all: no longer qualifies
                video.frame_count = None
            counts["not_frame_accurate"] += 1
        elif video.frame_count == index.frame_count and video.fps == index.fps:
            counts["unchanged"] += 1
        else:
            video.fps, video.frame_count = index.fps, index.frame_count
            counts["indexed"] += 1
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.reprobe_frames")
    parser.add_argument(
        "--all", action="store_true", help="re-index videos that already have a frame index"
    )
    args = parser.parse_args(argv)
    settings = get_settings()
    storage = LocalStorage(settings.storage_root)
    probe = FFmpegMediaProbe(settings.ffmpeg_binary)
    with session_scope() as session:
        counts = reprobe(session, storage, probe, include_indexed=args.all)
    print(", ".join(f"{name}: {value}" for name, value in counts.items()))
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main())
