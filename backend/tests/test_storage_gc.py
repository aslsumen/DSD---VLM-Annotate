"""Durable storage cleanup: deletes that survive a crash after their commit.

A delete commits the row removal before it unlinks the bytes.  The only record
of those keys used to be the row that had just been deleted, so a process that
died in the window stranded files nobody could find again.  These tests pin the
two halves of the fix: the intent rows written inside the deleting transaction,
and the sweep that drains them (plus the two directory kinds a *late writer* can
repopulate after its row is gone).
"""

from __future__ import annotations

import errno
import os
import time
from pathlib import Path

import pytest
from app import db
from app.models import Candidate, PendingDeletion, ProcessingJob, SearchVideo, Video
from app.services.pipeline import engine_job_key, feature_cache_key
from app.services.storage_gc import purge_storage, record_deletions
from sqlalchemy import func, select
from tests.conftest import make_video_bytes

# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _create_dataset(client, name: str = "Storage GC") -> dict:
    response = client.post("/api/v1/datasets", json={"name": name, "description": "fixture"})
    assert response.status_code == 201, response.text
    return response.json()


def _upload_video(client, dataset_id: int, filename: str = "clip.mp4") -> dict:
    response = client.post(
        f"/api/v1/datasets/{dataset_id}/videos",
        files={"file": (filename, make_video_bytes(), "video/mp4")},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _launch_search(client, dataset_id: int, *, prompt: str = "a person waves") -> dict:
    response = client.post(f"/api/v1/datasets/{dataset_id}/searches", json={"prompt": prompt})
    assert response.status_code == 202, response.text
    return response.json()


def _storage(client):
    return client.app.state.storage


def _pending_keys() -> list[str]:
    with db.SessionLocal() as session:
        return [row.storage_key for row in session.scalars(select(PendingDeletion))]


def _clip_keys(video_id: int) -> list[str]:
    with db.SessionLocal() as session:
        return [
            key
            for key in session.scalars(
                select(Candidate.clip_storage_key).where(Candidate.video_id == video_id)
            )
            if key
        ]


def _count(model) -> int:
    with db.SessionLocal() as session:
        return int(session.scalar(select(func.count()).select_from(model)) or 0)


def _job_id_of(video_id: int) -> int:
    with db.SessionLocal() as session:
        return int(
            session.scalar(select(ProcessingJob.id).where(ProcessingJob.video_id == video_id))
        )


def _storage_key_of(video_id: int) -> str:
    """The API never exposes storage keys, so read the row instead."""
    with db.SessionLocal() as session:
        video = session.get(Video, video_id)
        assert video is not None
        return video.storage_key


def _age(path, seconds: float) -> None:
    """Backdate a file/dir so the grace period does not protect it."""
    stamp = time.time() - seconds
    os.utime(path, (stamp, stamp))


# --------------------------------------------------------------------------- #
# 1. The happy path clears its own queue
# --------------------------------------------------------------------------- #


def test_delete_video_commits_intents_then_purges_them(client, worker) -> None:
    dataset = _create_dataset(client)
    video = _upload_video(client, dataset["id"])
    _launch_search(client, dataset["id"])
    assert worker.run_once() is True

    storage = _storage(client)
    source_key = _storage_key_of(video["id"])
    clip_keys = _clip_keys(video["id"])
    assert storage.path_for(source_key).is_file()
    assert clip_keys and all(storage.path_for(key).is_file() for key in clip_keys)

    assert client.delete(f"/api/v1/videos/{video['id']}").status_code == 204

    assert not storage.path_for(source_key).exists()
    assert all(not storage.path_for(key).exists() for key in clip_keys)
    # The fast path drained what it queued, so nothing is left for the sweep.
    assert _pending_keys() == []


# --------------------------------------------------------------------------- #
# 2. A crash after the commit leaves recoverable intents (reviewer's 3A)
# --------------------------------------------------------------------------- #


def test_interrupted_delete_leaves_recoverable_intents(client, worker, monkeypatch) -> None:
    from app.api import videos as videos_api

    dataset = _create_dataset(client)
    video = _upload_video(client, dataset["id"])
    _launch_search(client, dataset["id"])
    assert worker.run_once() is True

    storage = _storage(client)
    source_key = _storage_key_of(video["id"])
    clip_keys = _clip_keys(video["id"])
    assert clip_keys

    def crash_after_commit(session, storage_, *, keys=None, limit=200):
        raise RuntimeError("simulated crash after the delete commit")

    monkeypatch.setattr(videos_api, "flush_pending_deletions", crash_after_commit)

    with pytest.raises(RuntimeError):
        client.delete(f"/api/v1/videos/{video['id']}")

    # The rows are gone -- that is what "after the commit" means -- and the
    # bytes are still there, but they are named by the queue, not lost.
    with db.SessionLocal() as session:
        assert session.get(Video, video["id"]) is None
    assert _count(SearchVideo) == 0
    assert storage.path_for(source_key).is_file()
    assert all(storage.path_for(key).is_file() for key in clip_keys)
    queued = set(_pending_keys())
    assert source_key in queued
    assert set(clip_keys).issubset(queued)

    # A later sweep -- the one the worker runs every tick -- finishes the job.
    with db.SessionLocal() as session:
        purge_storage(session, storage, grace_seconds=300.0)
    assert not storage.path_for(source_key).exists()
    assert all(not storage.path_for(key).exists() for key in clip_keys)
    assert _pending_keys() == []


# --------------------------------------------------------------------------- #
# 3. A dead process's queue is drained by the next worker tick
# --------------------------------------------------------------------------- #


def test_worker_tick_purges_intents_from_a_dead_process(client, worker) -> None:
    storage = _storage(client)
    keys = ["videos/1/stranded.mp4", "clips/stranded-1-2.mp4"]
    for key in keys:
        path = storage.path_for(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"stranded")
    with db.SessionLocal() as session:
        record_deletions(session, keys=keys, reason="video")
        session.commit()

    # No queued job, so the tick returns False -- but the sweep still runs.
    assert worker.run_once() is False

    assert all(not storage.path_for(key).exists() for key in keys)
    assert _pending_keys() == []


# --------------------------------------------------------------------------- #
# 4. A clip written after its video was deleted is not left behind (3B)
# --------------------------------------------------------------------------- #


def test_late_clip_written_after_the_delete_is_collected(client, worker, monkeypatch) -> None:
    dataset = _create_dataset(client)
    video = _upload_video(client, dataset["id"], "late.mp4")
    _launch_search(client, dataset["id"])
    storage = _storage(client)
    url = f"/api/v1/videos/{video['id']}"
    extractor = client.app.state.extractor
    written: list[str] = []

    def extract_after_delete(source, destination, start, end):
        # Exactly the reviewer's scenario: the extractor is paused before it
        # writes, the video is deleted, and only then does the file appear.
        assert client.delete(url).status_code == 204
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"late-clip")
        written.append(str(destination))

    monkeypatch.setattr(extractor, "extract", extract_after_delete)

    assert worker.run_once() is True

    # The worker noticed the candidate was gone and dropped the bytes it had
    # just written instead of leaving an unreferenced clip on disk.
    assert written
    assert all(not os.path.exists(path) for path in written)
    assert _count(Candidate) == 0
    with db.SessionLocal() as session:
        purge_storage(session, storage, grace_seconds=300.0)
    for path in written:
        assert not os.path.exists(path)


# --------------------------------------------------------------------------- #
# 5. The orphan sweep respects the grace period
# --------------------------------------------------------------------------- #


def test_orphan_sweep_respects_the_grace_period(client) -> None:
    storage = _storage(client)
    fresh = storage.path_for("clips/fresh-orphan.mp4")
    stale = storage.path_for("clips/stale-orphan.mp4")
    for path in (fresh, stale):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"orphan")
    _age(stale, 3600)

    with db.SessionLocal() as session:
        purge_storage(session, storage, grace_seconds=300.0)

    assert fresh.is_file(), "a writer may still be producing this file"
    assert not stale.exists()


# --------------------------------------------------------------------------- #
# 5b. The engine sweep keeps what is still owned, however old it is
# --------------------------------------------------------------------------- #


def test_orphan_sweep_keeps_engine_dirs_that_are_still_owned(client) -> None:
    """Ownership decides, not age.

    A worker can be mid-inference on ``engine/job-N`` and silent for minutes, so
    its directory must survive even when it looks abandoned; and
    ``engine/features/video-N`` is a cache the next search on that video reuses.
    Both are older than the grace period here, which is exactly the case a pure
    age sweep would get wrong.
    """
    storage = _storage(client)
    dataset = _create_dataset(client)
    video = _upload_video(client, dataset["id"])
    _launch_search(client, dataset["id"])
    job_id = _job_id_of(video["id"])

    live_job_dir = storage.path_for(engine_job_key(job_id))
    live_cache_dir = storage.path_for(feature_cache_key(video["id"]))
    dead_job_dir = storage.path_for(engine_job_key(999_999))
    dead_cache_dir = storage.path_for(feature_cache_key(999_999))
    for path in (live_job_dir, live_cache_dir, dead_job_dir, dead_cache_dir):
        path.mkdir(parents=True, exist_ok=True)
        _age(path, 3600)

    with db.SessionLocal() as session:
        purge_storage(session, storage, grace_seconds=300.0)

    assert live_job_dir.is_dir(), "the engine may be mid-inference and silent for minutes"
    assert live_cache_dir.is_dir(), "the next search on this video reuses the cache"
    assert not dead_job_dir.exists()
    assert not dead_cache_dir.exists()


# --------------------------------------------------------------------------- #
# 6. An intent for a key that can never be removed is dropped, not retried
# --------------------------------------------------------------------------- #


def test_pending_deletion_of_a_missing_file_is_dropped(client) -> None:
    storage = _storage(client)
    with db.SessionLocal() as session:
        record_deletions(session, keys=["clips/never-existed.mp4"], reason="video")
        session.commit()

    with db.SessionLocal() as session:
        purge_storage(session, storage, grace_seconds=300.0)

    assert _pending_keys() == []


# --------------------------------------------------------------------------- #
# 7. The queue is part of the same transaction as the row deletion
# --------------------------------------------------------------------------- #


def test_queued_deletions_roll_back_with_the_row(client) -> None:
    """Intent rows and the row they belong to cannot diverge."""
    dataset = _create_dataset(client)
    video = _upload_video(client, dataset["id"])
    source_key = _storage_key_of(video["id"])

    with db.SessionLocal() as session:
        record_deletions(session, keys=[source_key], reason="video")
        session.delete(session.get(Video, video["id"]))
        session.rollback()

    # A rolled-back delete must not leave a cleanup order behind, otherwise the
    # sweep would unlink a file the surviving row still points at.
    assert _pending_keys() == []
    with db.SessionLocal() as session:
        assert session.get(Video, video["id"]) is not None

    # And the committed direction keeps both halves.
    with db.SessionLocal() as session:
        record_deletions(session, keys=[source_key], reason="video")
        session.delete(session.get(Video, video["id"]))
        session.commit()

    assert _pending_keys() == [source_key]
    with db.SessionLocal() as session:
        assert session.get(Video, video["id"]) is None


def test_failed_delete_queues_nothing(client, monkeypatch) -> None:
    from app.api import videos as videos_api

    dataset = _create_dataset(client)
    video = _upload_video(client, dataset["id"])
    _launch_search(client, dataset["id"])
    storage = _storage(client)
    source_key = _storage_key_of(video["id"])
    job_id = _job_id_of(video["id"])

    real_refresh = videos_api.refresh_searches_for_video

    def boom(session, video_id, *, commit=True):
        real_refresh(session, video_id, commit=False)
        raise RuntimeError("simulated crash before the delete commit")

    monkeypatch.setattr(videos_api, "refresh_searches_for_video", boom)

    with pytest.raises(RuntimeError):
        client.delete(f"/api/v1/videos/{video['id']}")

    with db.SessionLocal() as session:
        assert session.get(Video, video["id"]) is not None
        assert session.get(ProcessingJob, job_id) is not None
    assert storage.path_for(source_key).is_file()
    assert _pending_keys() == []


def test_deferred_cleanup_removes_old_directories_and_keeps_the_replacement(
    client, worker, monkeypatch
):
    """IDs are never reused, so a deferred intent still owns its path (#136 review)."""
    from app.api import videos

    dataset = _create_dataset(client)
    old = _upload_video(client, dataset["id"])
    _launch_search(client, dataset["id"])
    old_job = _job_id_of(old["id"])
    with monkeypatch.context() as pause:
        pause.setattr(videos, "flush_pending_deletions", lambda *args, **kwargs: 0)
        assert client.delete(f"/api/v1/videos/{old['id']}").status_code == 204
    replacement = _upload_video(client, dataset["id"])
    _launch_search(client, dataset["id"])
    new_job = _job_id_of(replacement["id"])
    assert replacement["id"] != old["id"] and new_job != old_job

    def populate(keys, content):
        paths = [worker.storage.path_for(key) / "current" for key in keys]
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        return paths

    stale = populate((engine_job_key(old_job), feature_cache_key(old["id"])), b"old")
    current = populate((engine_job_key(new_job), feature_cache_key(replacement["id"])), b"new")
    with db.SessionLocal() as session:
        purge_storage(session, worker.storage, grace_seconds=0)
    assert not _pending_keys()
    assert not any(path.parent.exists() for path in stale)
    assert all(path.read_bytes() == b"new" for path in current)


def test_directory_removal_failure_is_retried(client, worker, monkeypatch):
    from app.services import storage_gc

    key = engine_job_key(999)
    path = worker.storage.path_for(key)
    path.mkdir(parents=True)
    with db.SessionLocal() as session:
        record_deletions(session, keys=[key], is_tree=True, reason="video")
        session.commit()

    def locked(*args, **kwargs):
        raise PermissionError("temporarily locked")

    with monkeypatch.context() as locked_fs, db.SessionLocal() as session:
        locked_fs.setattr(storage_gc.shutil, "rmtree", locked)
        assert storage_gc.flush_pending_deletions(session, worker.storage) == 0
        assert session.scalar(select(PendingDeletion)).attempts == 1
    with db.SessionLocal() as session:
        assert storage_gc.flush_pending_deletions(session, worker.storage) == 1
        assert storage_gc.flush_pending_deletions(session, worker.storage) == 0
    assert not path.exists()


def test_operational_resolve_error_retains_the_deletion_intent(client, worker, monkeypatch):
    """A transient resolution failure must not consume the intent row.

    ``flush_pending_deletions`` deletes a row whose key raises ``StorageError``
    ("this key can never be removed") and only bumps ``attempts`` on
    ``OSError``.  If ``path_for`` wrapped an EIO from ``resolve`` in
    ``StorageError``, the very first failed sweep would drop the row and leave
    the file on disk with no record naming it again -- the crash window this
    module exists to close.  The failure has to be invisible to the second sweep.
    """
    from app.services import storage_gc

    key = "videos/1/retry.mp4"
    path = worker.storage.root / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(make_video_bytes())
    with db.SessionLocal() as session:
        record_deletions(session, keys=[key], reason="video")
        session.commit()

    target = os.path.normcase(os.fspath(path))
    real_resolve = Path.resolve

    def flaky(self: Path, *args: object, **kwargs: object) -> Path:
        # Only the queued key's resolution fails; nothing else in this sweep
        # touches the filesystem through Path.resolve.
        if os.path.normcase(os.fspath(self)) == target:
            raise OSError(errno.EIO, "Input/output error")
        return real_resolve(self, *args, **kwargs)

    with monkeypatch.context() as broken_fs, db.SessionLocal() as session:
        broken_fs.setattr(Path, "resolve", flaky)
        assert storage_gc.flush_pending_deletions(session, worker.storage) == 0

    assert path.is_file()
    with db.SessionLocal() as session:
        rows = list(session.scalars(select(PendingDeletion)))
        assert [(row.storage_key, row.attempts) for row in rows] == [(key, 1)]
        assert "Input/output error" in (rows[0].last_error or "")

    with db.SessionLocal() as session:
        assert storage_gc.flush_pending_deletions(session, worker.storage) == 1
    assert not path.exists()
    assert _pending_keys() == []


def test_active_preview_survives_sweep_until_published(client, worker, monkeypatch):
    dataset = _create_dataset(client)
    video = _upload_video(client, dataset["id"])
    _launch_search(client, dataset["id"])
    extract = worker.extractor.extract

    def slow(source, destination, start, end):
        extract(source, destination, start, end)
        _age(destination, 3600)
        with db.SessionLocal() as peer:
            purge_storage(peer, worker.storage, grace_seconds=300)
        assert destination.is_file()

    monkeypatch.setattr(worker.extractor, "extract", slow)
    assert worker.run_once()
    keys = _clip_keys(video["id"])
    assert keys and all(worker.storage.exists(key) for key in keys)


def test_stale_worker_cannot_fail_or_heartbeat_a_reused_job(client):
    from app.services.pipeline import claim_next_job, fail_job_now, heartbeat

    dataset = _create_dataset(client)
    old = _upload_video(client, dataset["id"])
    _launch_search(client, dataset["id"])
    with db.SessionLocal() as stale:
        original = claim_next_job(stale)
        old_id, old_attempt, old_start = original.id, original.attempts, original.started_at
        assert client.delete(f"/api/v1/videos/{old['id']}").status_code == 204
        replacement = _upload_video(client, dataset["id"])
        _launch_search(client, dataset["id"])
        assert replacement["id"] != old["id"]
        with db.SessionLocal() as peer:
            claimed = claim_next_job(peer)
            new_id = claimed.id
            assert new_id != old_id
            assert not heartbeat(peer, old_id, old_attempt, started_at=old_start)
        stale.expire_all()
        fail_job_now(stale, original, "OLD", "late preflight")
    with db.SessionLocal() as peer:
        assert peer.get(ProcessingJob, old_id) is None
        assert peer.get(ProcessingJob, new_id).status.value == "running"


def test_export_sweep_keeps_published_files_and_collects_abandoned_copies(client, worker):
    from app.models import DatasetExport

    storage = _storage(client)
    dataset = _create_dataset(client)
    _upload_video(client, dataset["id"])
    _launch_search(client, dataset["id"])
    assert worker.run_once()
    created = client.post(
        f"/api/v1/datasets/{dataset['id']}/exports", json={"include_unreviewed": True}
    ).json()
    assert worker.run_once()
    root = storage.path_for("exports")
    abandoned = [root / ("a" * 32 + ".zip"), root / ("42-" + "b" * 32 + ".zip.part")]
    unrelated = root / "operator-backup.zip"
    for path in [*abandoned, unrelated]:
        path.write_bytes(b"fixture")
    with db.SessionLocal() as session:
        key = session.get(DatasetExport, created["export"]["id"]).storage_key
        purge_storage(session, storage, grace_seconds=300)
        assert all(path.exists() for path in abandoned)
        purge_storage(session, storage, grace_seconds=0)
        assert not any(path.exists() for path in abandoned)
        assert unrelated.exists()
        assert storage.exists(key)


def test_cleanup_retries_progress_even_with_a_full_batch_of_new_work(client):
    from app.services.storage_gc import flush_pending_deletions

    with db.SessionLocal() as session:
        session.add(PendingDeletion(storage_key="old", reason="video", attempts=10))
        session.commit()
        record_deletions(session, keys=["new1", "new2", "new3"], reason="video")
        session.commit()
        assert flush_pending_deletions(session, _storage(client), limit=2) == 2
        assert set(session.scalars(select(PendingDeletion.storage_key))) == {"new2", "new3"}
