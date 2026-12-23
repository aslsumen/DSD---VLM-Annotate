"""EXP-2: rejected candidates are exported as negatives only when asked for."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
from contextlib import closing
from io import StringIO
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import event
from sqlalchemy.engine import Engine
from tests.test_dataset_export import _search_with_candidates
from tests.test_export_formats import _export, _reviewed_dataset


def _manifest(archive) -> dict:
    return json.loads(archive.read("manifest.json"))


def test_rejected_candidates_are_left_out_by_default(client, worker) -> None:
    dataset, _search, accepted, _rejected, _corrected = _reviewed_dataset(client, worker)
    export_id, archive, _content = _export(client, worker, dataset["id"], format="zip")

    manifest = _manifest(archive)
    assert manifest["include_rejected"] is False
    assert [item["candidate_id"] for item in manifest["items"]] == [accepted["id"]]
    assert {item["label_polarity"] for item in manifest["items"]} == {"positive"}
    labels = list(csv.DictReader(io.StringIO(archive.read("labels.csv").decode())))
    assert [row["label_polarity"] for row in labels] == ["positive"]
    actions = json.loads(archive.read("openlabel.json"))["openlabel"]["actions"]
    assert set(actions) == {str(accepted["id"])}
    assert len([name for name in archive.namelist() if name.startswith("clips/")]) == 1
    assert "Rejected candidates are LEFT OUT" in archive.read("README.txt").decode()
    assert client.get(f"/api/v1/exports/{export_id}").json()["include_rejected"] is False


def test_rejected_candidates_are_negatives_with_clips_when_asked_for(client, worker) -> None:
    dataset, _search, accepted, rejected, _corrected = _reviewed_dataset(client, worker)
    export_id, archive, _content = _export(
        client, worker, dataset["id"], format="zip", include_rejected=True
    )

    manifest = _manifest(archive)
    assert manifest["include_rejected"] is True
    by_candidate = {item["candidate_id"]: item for item in manifest["items"]}
    assert by_candidate[accepted["id"]]["label_polarity"] == "positive"
    assert by_candidate[rejected["id"]]["label_polarity"] == "negative"
    assert by_candidate[rejected["id"]]["clip"]["file"] in archive.namelist()
    assert "Rejected candidates are INCLUDED" in archive.read("README.txt").decode()
    assert client.get(f"/api/v1/exports/{export_id}").json()["include_rejected"] is True


def test_an_export_with_only_rejected_candidates_needs_the_option(client, worker) -> None:
    dataset, _search, candidates = _search_with_candidates(client, worker)
    saved = client.put(
        f"/api/v1/candidates/{candidates[0]['id']}/annotation", json={"verdict": "false_positive"}
    )
    assert saved.status_code == 200, saved.text
    url = f"/api/v1/datasets/{dataset['id']}/exports"

    refused = client.post(url, json={})
    assert refused.status_code == 409
    assert refused.json()["code"] == "NO_ACCEPTED_CANDIDATES"

    _id, archive, _content = _export(client, worker, dataset["id"], format="zip", include_rejected=True)
    assert [item["label_polarity"] for item in _manifest(archive)["items"]] == ["negative"]
    # Unreviewed candidates alone are a valid (unlabelled) snapshot too.
    assert client.post(url, json={"include_unreviewed": True}).status_code == 202


def test_the_latest_decision_decides_whether_a_candidate_counts_as_accepted(client, worker) -> None:
    dataset, _search, candidates = _search_with_candidates(client, worker)
    url = f"/api/v1/candidates/{candidates[0]['id']}/annotation"
    assert client.put(url, json={"verdict": "true_positive"}).status_code == 200
    changed = client.put(url, json={"verdict": "false_positive"})
    assert changed.status_code == 200, changed.text
    refused = client.post(f"/api/v1/datasets/{dataset['id']}/exports", json={})
    assert refused.json()["code"] == "NO_ACCEPTED_CANDIDATES"


def test_a_second_click_joins_only_an_export_with_the_same_options(client, worker) -> None:
    dataset, _search, _accepted, _rejected, _corrected = _reviewed_dataset(client, worker)
    url = f"/api/v1/datasets/{dataset['id']}/exports"
    first = client.post(url, json={}).json()["export"]
    assert first["status"] == "queued"
    with_rejected = client.post(url, json={"include_rejected": True}).json()["export"]
    again = client.post(url, json={"include_rejected": False}).json()["export"]
    assert with_rejected["id"] != first["id"]
    assert again["id"] == first["id"]


def test_upgrade_marks_existing_exports_as_including_rejected(tmp_path, monkeypatch, settings) -> None:
    config = Config(output_buffer=StringIO())
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    database = tmp_path / "before.sqlite"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{database}")
    command.upgrade(config, "a6d9c3e71b42")
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO datasets (id, name, description, created_at, updated_at) "
            "VALUES (1, 'Old', '', '2026-01-01', '2026-01-01')"
        )
        conn.execute(
            "INSERT INTO dataset_exports (id, dataset_id, format, status, include_unreviewed, "
            "item_count, created_at) VALUES (1, 1, 'zip', 'ready', 0, 3, '2026-01-01')"
        )
    command.upgrade(config, "f4c7a2e9d1b6")
    with sqlite3.connect(database) as conn:
        # Built before the option existed: it did contain the rejected candidates.
        assert conn.execute("SELECT include_rejected FROM dataset_exports").fetchone() == (1,)
        conn.execute(
            "INSERT INTO dataset_exports (id, dataset_id, format, status, include_unreviewed, "
            "item_count, created_at) VALUES (2, 1, 'zip', 'queued', 0, 0, '2026-01-02')"
        )
        assert conn.execute("SELECT include_rejected FROM dataset_exports WHERE id = 2").fetchone() == (0,)
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'dataset_exports'").fetchone()[0]
        assert "AUTOINCREMENT" in sql  # added in place, not rebuilt
    command.downgrade(config, "a6d9c3e71b42")
    with sqlite3.connect(database) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(dataset_exports)")}
    assert "include_rejected" not in columns


BEFORE, AFTER = "a6d9c3e71b42", "f4c7a2e9d1b6"


@pytest.fixture
def old_exports(tmp_path, monkeypatch, settings):
    """A database just before the migration, with one export."""
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    database = tmp_path / "exports.sqlite"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{database}")
    command.upgrade(config, BEFORE)
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute(
            "INSERT INTO datasets (id, name, description, created_at, updated_at) "
            "VALUES (1, 'Old', '', '2026-01-01', '2026-01-01')"
        )
        conn.execute(
            "INSERT INTO dataset_exports (id, dataset_id, format, status, include_unreviewed, "
            "item_count, created_at) VALUES (1, 1, 'zip', 'ready', 0, 3, '2026-01-01')"
        )
    return config, database


def test_offline_sql_marks_existing_exports_and_can_be_reverted(old_exports) -> None:
    config, database = old_exports
    with closing(sqlite3.connect(database)) as conn:
        for migrate, start, end in ((command.upgrade, BEFORE, AFTER), (command.downgrade, AFTER, BEFORE)):
            config.output_buffer = StringIO()
            migrate(config, f"{start}:{end}", sql=True)
            conn.executescript(config.output_buffer.getvalue())
            assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == (end,)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(dataset_exports)")}
            assert ("include_rejected" in columns) == (end == AFTER)
            if end == AFTER:
                assert conn.execute("SELECT include_rejected FROM dataset_exports").fetchall() == [(1,)]


@pytest.mark.parametrize(("direction", "statement"), [
    ("upgrade", "ALTER TABLE dataset_exports ADD COLUMN include_rejected"),
    ("upgrade", "UPDATE dataset_exports SET include_rejected"),
    ("downgrade", "ALTER TABLE dataset_exports DROP COLUMN include_rejected"),
])
def test_interrupted_export_migration_can_be_run_again(old_exports, direction, statement) -> None:
    config, database = old_exports
    migrate, target = command.upgrade, AFTER
    if direction == "downgrade":
        command.upgrade(config, AFTER)
        migrate, target = command.downgrade, BEFORE

    def dump() -> list[str]:
        with closing(sqlite3.connect(database)) as conn:
            return list(conn.iterdump())

    before, reached = dump(), []

    def interrupt(_conn, _cursor, sql, *_rest) -> None:
        if " ".join(sql.split()).startswith(statement):
            reached.append(sql)
            raise KeyboardInterrupt

    event.listen(Engine, "after_cursor_execute", interrupt)
    try:
        with pytest.raises(KeyboardInterrupt):
            migrate(config, target)
    finally:
        event.remove(Engine, "after_cursor_execute", interrupt)
    assert reached
    assert dump() == before
    migrate(config, target)
    with closing(sqlite3.connect(database)) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == (target,)


@pytest.mark.parametrize("include_rejected", [False, True])
def test_export_requests_record_the_option(client, worker, include_rejected) -> None:
    dataset, _search, _accepted, _rejected, _corrected = _reviewed_dataset(client, worker)
    created = client.post(
        f"/api/v1/datasets/{dataset['id']}/exports", json={"include_rejected": include_rejected}
    )
    assert created.status_code == 202, created.text
    assert created.json()["export"]["include_rejected"] is include_rejected
    listed = client.get(f"/api/v1/datasets/{dataset['id']}/exports").json()
    assert listed[0]["include_rejected"] is include_rejected


def _decide(client, candidate, verdict):
    response = client.put(
        f"/api/v1/candidates/{candidate['id']}/annotation", json={"verdict": verdict}
    )
    assert response.status_code == 200, response.text


def test_all_rejected_cannot_be_exported_as_unreviewed(client, worker):
    dataset, _, candidates = _search_with_candidates(client, worker)
    url = f"/api/v1/datasets/{dataset['id']}/exports"
    for candidate in candidates:
        _decide(client, candidate, "false_positive")
    for unreviewed in (False, True):
        response = client.post(url, json={"include_unreviewed": unreviewed})
        assert response.status_code == 409
        assert response.json()["code"] == "NO_ACCEPTED_CANDIDATES"
    assert client.get(url).json() == []
    assert not worker.run_once()
    _, archive, _ = _export(client, worker, dataset["id"], format="zip", include_rejected=True)
    items = _manifest(archive)["items"]
    assert len(items) == len(candidates)
    assert all(item["label_polarity"] == "negative" for item in items)


def test_rejected_option_cannot_export_an_unreviewed_dataset(client, worker):
    dataset, _, _ = _search_with_candidates(client, worker)
    response = client.post(
        f"/api/v1/datasets/{dataset['id']}/exports", json={"include_rejected": True}
    )
    assert response.status_code == 409
    assert response.json()["code"] == "NO_REVIEWED_CANDIDATES"


@pytest.mark.parametrize("rejected", [False, True])
@pytest.mark.parametrize("unreviewed", [False, True])
def test_export_flags_select_exactly_the_matching_candidates(client, worker, rejected, unreviewed):
    dataset, _, candidates = _search_with_candidates(client, worker)
    assert len(candidates) >= 3
    _decide(client, candidates[0], "true_positive")
    _decide(client, candidates[1], "false_positive")
    expected = {candidates[0]["id"]: "positive"}
    if rejected:
        expected[candidates[1]["id"]] = "negative"
    if unreviewed:
        expected.update({c["id"]: "unreviewed" for c in candidates[2:]})
    _, archive, _ = _export(
        client,
        worker,
        dataset["id"],
        format="zip",
        include_rejected=rejected,
        include_unreviewed=unreviewed,
    )
    items = _manifest(archive)["items"]
    assert {item["candidate_id"]: item["label_polarity"] for item in items} == expected
    assert len([name for name in archive.namelist() if name.startswith("clips/")]) == len(expected)


def test_last_acceptance_reversed_before_worker_never_publishes_empty_zip(client, worker):
    dataset, _, candidates = _search_with_candidates(client, worker)
    _decide(client, candidates[0], "true_positive")
    created = client.post(f"/api/v1/datasets/{dataset['id']}/exports", json={})
    assert created.status_code == 202
    export_url = f"/api/v1/exports/{created.json()['export']['id']}"
    job_url = f"/api/v1/jobs/{created.json()['job']['id']}"
    _decide(client, candidates[0], "false_positive")

    directory = client.app.state.storage.path_for("exports")
    existing = set(directory.rglob("*.zip"))
    assert worker.run_once()
    job = client.get(job_url).json()
    assert (job["status"], job["attempts"], job["error_code"]) == (
        "failed",
        1,
        "NO_EXPORTABLE_CANDIDATES",
    )
    export = client.get(export_url).json()
    assert export["status"] == "failed" and export["error_message"] == job["error_message"]
    assert not export["has_file"] and export["size_bytes"] is None
    assert client.get(export_url + "/download").json()["code"] == "EXPORT_NOT_READY"
    assert set(directory.rglob("*.zip")) == existing
    assert not worker.run_once()


def test_simultaneous_requests_share_one_export_and_job(client, worker, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import closing
    from threading import Event

    from app import db
    from app.api import exports
    from app.models import Dataset
    from sqlalchemy import select
    from sqlalchemy.exc import OperationalError

    dataset, _, candidates = _search_with_candidates(client, worker)
    _decide(client, candidates[0], "false_positive")
    url = f"/api/v1/datasets/{dataset['id']}/exports"
    paused, resume, second_started = Event(), Event(), Event()
    enqueue, lock = exports.enqueue_export_job, exports.lock_dataset

    def before_insert(*args, **kwargs):
        paused.set()
        assert resume.wait(10)
        return enqueue(*args, **kwargs)

    def signal_lock(*args, **kwargs):
        if paused.is_set():
            second_started.set()
        return lock(*args, **kwargs)

    monkeypatch.setattr(exports, "enqueue_export_job", before_insert)
    monkeypatch.setattr(exports, "lock_dataset", signal_lock)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(client.post, url, json={"include_rejected": True})
        try:
            assert paused.wait(10)
            # Verify actual contention before resuming the first request. Two
            # PostgreSQL KEY SHARE locks would allow concurrent inserts.
            if db.engine.dialect.name == "postgresql":
                with db.SessionLocal() as peer, pytest.raises(OperationalError) as error:
                    peer.execute(
                        select(Dataset.id)
                        .where(Dataset.id == dataset["id"])
                        .with_for_update(read=True, key_share=True, nowait=True)
                    )
                cause = error.value.orig
                assert (getattr(cause, "sqlstate", None) or cause.pgcode) == "55P03"
            elif db.engine.dialect.name == "sqlite":
                with (
                    closing(sqlite3.connect(db.engine.url.database, timeout=0)) as peer,
                    pytest.raises(sqlite3.OperationalError, match="database is locked"),
                ):
                    peer.execute("BEGIN IMMEDIATE")
            second = pool.submit(client.post, url, json={"include_rejected": True})
            assert second_started.wait(10)
        finally:
            resume.set()
        a, b = first.result(timeout=10), second.result(timeout=10)
    assert a.status_code == b.status_code == 202
    for key in ("export", "job"):
        assert a.json()[key]["id"] == b.json()[key]["id"]
    assert len(client.get(url).json()) == 1
