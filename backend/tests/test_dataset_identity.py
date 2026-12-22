"""Deleting a dataset never lets its IDs, paths or in-flight requests reach other data (#136 review)."""

from __future__ import annotations

import sqlite3
from io import StringIO
from pathlib import Path
from threading import Event, Thread

import pytest
from alembic import command
from alembic.config import Config
from app import db
from app.api import candidates as candidates_api
from app.api import searches as searches_api
from app.models import Annotation, Base, Dataset, PendingDeletion, Video
from app.services import storage_gc
from app.services.pipeline import engine_job_key
from app.worker import JobWorker
from sqlalchemy import func, select
from tests.conftest import (
    accept_invitation,
    auth_header,
    bootstrap_admin,
    create_dataset,
    invite_user,
    make_video_bytes,
)

PREVIOUS = "a3d5c7e9b1f2"
SUCCESSOR = "b7f3e1a9c5d2"


def _reviewed(client, worker, token: str, name: str, member_id: int) -> dict:
    """A dataset with one member, one processed video and one decision."""
    headers = auth_header(token)
    dataset = create_dataset(client, token, name)
    added = client.post(
        f"/api/v1/datasets/{dataset['id']}/members", json={"user_id": member_id}, headers=headers
    )
    assert added.status_code == 201, added.text
    video = client.post(
        f"/api/v1/datasets/{dataset['id']}/videos",
        files={"file": (f"{name}.mp4", make_video_bytes(), "video/mp4")},
        headers=headers,
    ).json()
    search = client.post(
        f"/api/v1/datasets/{dataset['id']}/searches", json={"prompt": "a person waves"}, headers=headers
    ).json()
    assert worker.run_once() is True
    candidate = client.get(f"/api/v1/searches/{search['id']}/candidates", headers=headers).json()[0]
    decided = client.put(
        f"/api/v1/candidates/{candidate['id']}/annotation",
        json={"verdict": "true_positive", "note": name},
        headers={**headers, "If-None-Match": "*"},
    )
    assert decided.status_code == 200, decided.text
    dataset = client.get(f"/api/v1/datasets/{dataset['id']}", headers=headers).json()
    return {"dataset": dataset, "video": video, "search": search, "candidate": candidate}


def test_stale_requests_never_reach_the_replacement_dataset(auth_client, auth_app, probe, extractor):
    admin = bootstrap_admin(auth_client)
    token = admin["access_token"]
    headers = auth_header(token)
    invitation = invite_user(auth_client, token, "ana@example.com", role="annotator")
    ana = accept_invitation(auth_client, invitation["token"], "Ana")["user"]["id"]
    worker = JobWorker(
        auth_app.state.settings, storage=auth_app.state.storage, probe=probe, extractor=extractor
    )

    old = _reviewed(auth_client, worker, token, "Original", ana)
    deleted = auth_client.delete(
        f"/api/v1/datasets/{old['dataset']['id']}",
        headers={**headers, "If-Match": old["dataset"]["deletion_etag"]},
    )
    assert deleted.status_code == 204
    new = _reviewed(auth_client, worker, token, "Replacement", ana)
    for kind in ("dataset", "video", "search", "candidate"):
        assert new[kind]["id"] != old[kind]["id"], kind

    # The requests a client still holding the old page could send.
    stale = [
        auth_client.put(
            f"/api/v1/candidates/{old['candidate']['id']}/annotation",
            json={"verdict": "false_positive"},
            headers={**headers, "If-Match": '"1"'},
        ),
        auth_client.delete(
            f"/api/v1/candidates/{old['candidate']['id']}/annotation",
            headers={**headers, "If-Match": '"1"'},
        ),
        auth_client.delete(f"/api/v1/videos/{old['video']['id']}", headers=headers),
        auth_client.delete(
            f"/api/v1/datasets/{old['dataset']['id']}/members/{ana}", headers=headers
        ),
    ]
    assert [response.status_code for response in stale] == [404, 404, 404, 404]

    candidate = auth_client.get(f"/api/v1/candidates/{new['candidate']['id']}", headers=headers)
    assert candidate.json()["annotation"]["verdict"] == "true_positive"
    assert candidate.json()["annotation"]["note"] == "Replacement"
    assert auth_client.get(f"/api/v1/videos/{new['video']['id']}", headers=headers).status_code == 200
    members = auth_client.get(
        f"/api/v1/datasets/{new['dataset']['id']}/members", headers=headers
    ).json()
    assert ana in {member["user_id"] for member in members}


def test_every_table_never_reuses_ids() -> None:
    for table in Base.metadata.tables.values():
        assert table.dialect_kwargs.get("sqlite_autoincrement") is True, table.name


@pytest.fixture()
def migration_config():
    config = Config(output_buffer=StringIO())
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    return config


def _tables(conn) -> dict[str, str]:
    return dict(
        conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version'"
        )
    )


def test_migration_rebuilds_existing_sqlite_tables_without_losing_anything(
    tmp_path, monkeypatch, settings, migration_config
):
    database = tmp_path / "existing.sqlite"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{database}")
    command.upgrade(migration_config, PREVIOUS)
    with sqlite3.connect(database) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("INSERT INTO datasets (id, name, description, created_at, updated_at) "
                     "VALUES (1, 'Kept', '', '2026-01-01', '2026-01-01'), "
                     "(2, 'Newest', '', '2026-01-01', '2026-01-01')")
        conn.execute(
            "INSERT INTO videos (id, dataset_id, original_filename, storage_key, content_type, "
            "size_bytes, checksum_sha256, status, created_at) VALUES "
            "(7, 1, 'a.mp4', 'videos/a.mp4', 'video/mp4', 1, ?, 'ready', '2026-01-01')",
            ("0" * 64,),
        )
        # A cleanup still owed for job 40, deleted before the upgrade.
        conn.execute("INSERT INTO pending_deletions (storage_key, is_tree, reason, created_at, attempts) "
                     "VALUES ('engine/job-40', 1, 'video', '2026-01-01', 0)")
        before = _tables(conn)
        indexes = sorted(conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'index'"))
        rows = sorted(conn.execute("SELECT * FROM videos"))

    command.upgrade(migration_config, SUCCESSOR)

    with sqlite3.connect(database) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        after = _tables(conn)
        assert after.keys() == before.keys()
        for name, sql in after.items():
            expected = before[name].replace(
                "id INTEGER NOT NULL,", "id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,", 1
            )
            expected = expected.replace(", \n\tPRIMARY KEY (id)", "", 1)
            # SQLite quotes the name it writes back on RENAME; nothing else may change.
            expected = expected.replace(f"CREATE TABLE {name} (", f'CREATE TABLE "{name}" (', 1)
            assert sql == expected, name
        assert sorted(conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'index'")) == indexes
        assert sorted(conn.execute("SELECT * FROM videos")) == rows
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        # CHECK constraints survived the rebuild.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO videos (dataset_id, original_filename, storage_key, content_type, "
                "size_bytes, checksum_sha256, status, created_at) VALUES "
                "(1, 'b.mp4', 'videos/b.mp4', 'video/mp4', -1, ?, 'ready', '2026-01-01')",
                ("0" * 64,),
            )
        # From now on a deleted newest row keeps its ID.
        conn.execute("DELETE FROM datasets WHERE id = 2")
        new = conn.execute("INSERT INTO datasets (name, description, created_at, updated_at) "
                           "VALUES ('Next', '', '2026-01-01', '2026-01-01')").lastrowid
        assert new == 3
        # The job ID still owed a cleanup is never handed out again.
        sequence = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'processing_jobs'").fetchone()
        assert sequence == (40,)
        # The cascades still work through the rebuilt tables.
        conn.execute("DELETE FROM datasets WHERE id = 1")
        assert conn.execute("SELECT count(*) FROM videos").fetchone() == (0,)
        conn.commit()

    command.downgrade(migration_config, PREVIOUS)
    command.upgrade(migration_config, "head")


def test_migration_failure_leaves_the_database_unchanged(
    tmp_path, monkeypatch, settings, migration_config
):
    database = tmp_path / "unexpected.sqlite"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{database}")
    command.upgrade(migration_config, PREVIOUS)
    with sqlite3.connect(database) as conn:
        # "videos" is rebuilt last; give it a primary key the migration does not expect.
        conn.execute("DROP TABLE videos")
        conn.execute("CREATE TABLE videos (id INTEGER PRIMARY KEY, note TEXT)")
        before = _tables(conn)
    with pytest.raises(RuntimeError, match="unexpected"):
        command.upgrade(migration_config, SUCCESSOR)
    with sqlite3.connect(database) as conn:
        assert _tables(conn) == before
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == (PREVIOUS,)


def test_failing_cleanup_entries_do_not_block_later_ones(client, monkeypatch) -> None:
    storage = client.app.state.storage
    blocked = [engine_job_key(100_000 + index) for index in range(200)]
    with db.SessionLocal() as session:
        storage_gc.record_deletions(session, keys=blocked, reason="video", is_tree=True)
        session.commit()
    for key in blocked:
        storage.path_for(key).mkdir(parents=True)
    rmtree = storage_gc.shutil.rmtree

    def inaccessible(path, *args, **kwargs):
        if "job-1000" in str(path) or "job-1001" in str(path):
            raise PermissionError("locked by another program")
        return rmtree(path, *args, **kwargs)

    monkeypatch.setattr(storage_gc.shutil, "rmtree", inaccessible)
    with db.SessionLocal() as session:
        assert storage_gc.flush_pending_deletions(session, storage) == 0

    dataset = client.post("/api/v1/datasets", json={"name": "Later"}).json()
    video = client.post(
        f"/api/v1/datasets/{dataset['id']}/videos",
        files={"file": ("later.mp4", make_video_bytes(), "video/mp4")},
    ).json()
    with db.SessionLocal() as session:
        key = session.get(Video, video["id"]).storage_key
        path = storage.path_for(key)
        storage_gc.record_deletions(session, keys=[key], reason="video")
        session.commit()
    assert path.exists()
    # One bounded worker sweep reaches the new entry despite 200 older failures.
    with db.SessionLocal() as session:
        assert storage_gc.flush_pending_deletions(session, storage) == 1
    assert not path.exists()
    with db.SessionLocal() as session:
        assert session.scalar(select(func.count()).select_from(PendingDeletion)) == 200
        assert session.scalar(select(func.min(PendingDeletion.attempts))) >= 1


def test_first_review_save_and_dataset_deletion_serialize(client, worker, monkeypatch) -> None:
    dataset = client.post("/api/v1/datasets", json={"name": "Racing review"}).json()
    client.post(
        f"/api/v1/datasets/{dataset['id']}/videos",
        files={"file": ("a.mp4", make_video_bytes(), "video/mp4")},
    )
    search = client.post(
        f"/api/v1/datasets/{dataset['id']}/searches", json={"prompt": "wave"}
    ).json()
    assert worker.run_once() is True
    candidate = client.get(f"/api/v1/searches/{search['id']}/candidates").json()[0]
    dataset = client.get(f"/api/v1/datasets/{dataset['id']}").json()

    paused, resume, deleted = Event(), Event(), Event()
    original = candidates_api._set_clock_version

    def pause(*args, **kwargs):
        paused.set()
        assert resume.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(candidates_api, "_set_clock_version", pause)
    results: dict[str, object] = {}

    def save() -> None:
        results["save"] = client.put(
            f"/api/v1/candidates/{candidate['id']}/annotation", json={"verdict": "true_positive"}
        )

    def remove() -> None:
        results["delete"] = client.delete(
            f"/api/v1/datasets/{dataset['id']}", headers={"If-Match": dataset["deletion_etag"]}
        )
        deleted.set()

    saving = Thread(target=save)
    saving.start()
    assert paused.wait(10)
    removing = Thread(target=remove)
    removing.start()
    # The deletion waits for the review write instead of slipping underneath it.
    assert not deleted.wait(0.5)
    resume.set()
    saving.join(15)
    removing.join(15)
    assert results["save"].status_code == 200, results["save"].text
    assert results["delete"].status_code == 204
    with db.SessionLocal() as session:
        assert session.scalar(select(func.count()).select_from(Annotation)) == 0
    late = client.put(
        f"/api/v1/candidates/{candidate['id']}/annotation", json={"verdict": "false_positive"}
    )
    assert late.status_code == 404


def test_cancel_answers_404_when_the_dataset_vanishes_after_the_last_cancel(
    client, monkeypatch
) -> None:
    dataset = client.post("/api/v1/datasets", json={"name": "Racing cancel"}).json()
    client.post(
        f"/api/v1/datasets/{dataset['id']}/videos",
        files={"file": ("a.mp4", make_video_bytes(), "video/mp4")},
    )
    search = client.post(
        f"/api/v1/datasets/{dataset['id']}/searches", json={"prompt": "wave"}
    ).json()
    cancel = searches_api.cancel_job

    def cancel_then_delete(session, job):
        cancel(session, job)
        # A deletion lands after the final cancellation commit.
        with db.SessionLocal() as other:
            other.delete(other.get(Dataset, dataset["id"]))
            other.commit()

    monkeypatch.setattr(searches_api, "cancel_job", cancel_then_delete)
    response = client.post(f"/api/v1/datasets/{dataset['id']}/searches/{search['id']}/cancel")
    assert response.status_code == 404
    assert response.json()["code"] == "SEARCH_NOT_FOUND"
