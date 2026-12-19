"""Upgrade populated review data and check the index lifecycle on both dialects."""

import sqlite3
from io import StringIO
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from app import db
from tests.test_review_ownership import (
    _dataset_review,
    _headers,
    _project_candidate,
    _put,
)

PREVIOUS = "e7c1a4d9b2f6"
SUCCESSOR = "f3c8b1a6d4e2"
OWNER_INDEX = "ix_annotations_reviewer_user_id"


@pytest.fixture()
def migration_config():
    # Keep the CLI logging configuration out of the embedding pytest process.
    config = Config(output_buffer=StringIO())
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    return config


def test_successor_preserves_reviews_and_repairs_only_dangling_owners(
    auth_client, settings, tmp_path, monkeypatch, migration_config
):
    admin, _, people, ids = _dataset_review(auth_client)
    ids.append(_project_candidate(auth_client, admin["access_token"]))
    for index, candidate_id in enumerate(ids):
        # Dataset candidates are annotated by the member annotator; the legacy
        # project candidate now requires a manager's session.
        headers = (
            _headers(people, "annotator")
            if index < 2
            else {"Authorization": f"Bearer {admin['access_token']}"}
        )
        assert _put(auth_client, candidate_id, headers).status_code == 200

    # Migrate a private copy so Alembic never changes the API fixture's schema.
    database = tmp_path / "reviews.sqlite"
    with db.engine.connect() as source, sqlite3.connect(database) as copy:
        source.connection.driver_connection.backup(copy)
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{database}")
    command.stamp(migration_config, SUCCESSOR)
    command.downgrade(migration_config, PREVIOUS)

    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE annotations SET reviewer_user_id = NULL WHERE candidate_id = ?", (ids[1],)
        )
        conn.execute(
            "UPDATE annotations SET reviewer_user_id = -1 WHERE candidate_id = ?", (ids[2],)
        )
        fields = "id, candidate_id, verdict, reviewer, note, created_at, updated_at"
        read_reviews = f"SELECT {fields} FROM annotations ORDER BY id"
        before = conn.execute(read_reviews).fetchall()

    command.upgrade(migration_config, SUCCESSOR)
    with sqlite3.connect(database) as conn:
        assert conn.execute(read_reviews).fetchall() == before
        owners = dict(conn.execute("SELECT candidate_id, reviewer_user_id FROM annotations"))
        owner_id = people["annotator"]["user_id"]
        assert owners == {ids[0]: owner_id, ids[1]: None, ids[2]: None}
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        indexes = conn.execute("PRAGMA index_list(annotations)").fetchall()
        assert [row[1] for row in indexes].count(OWNER_INDEX) == 1
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("DELETE FROM users WHERE id = ?", (owner_id,))
        remaining = conn.execute(
            "SELECT count(*) FROM annotations WHERE reviewer_user_id IS NOT NULL"
        ).fetchone()
        assert remaining == (0,)
        assert conn.execute(read_reviews).fetchall() == before

    command.downgrade(migration_config, PREVIOUS)
    with sqlite3.connect(database) as conn:
        assert conn.execute(read_reviews).fetchall() == before
        indexes = conn.execute("PRAGMA index_list(annotations)").fetchall()
        assert [row[1] for row in indexes].count(OWNER_INDEX) == 1


@pytest.mark.parametrize("direction", ["upgrade", "downgrade"])
def test_postgresql_rebuilds_owner_index_once(settings, monkeypatch, direction, migration_config):
    monkeypatch.setattr(settings, "database_url", "postgresql://localhost/offline_ddl")
    if direction == "upgrade":
        command.upgrade(migration_config, f"{PREVIOUS}:{SUCCESSOR}", sql=True)
    else:
        command.downgrade(migration_config, f"{SUCCESSOR}:{PREVIOUS}", sql=True)
    sql = migration_config.output_buffer.getvalue()
    drop = f"DROP INDEX {OWNER_INDEX}"
    create = f"CREATE INDEX {OWNER_INDEX}"
    assert sql.count(drop) == sql.count(create) == 1
    assert sql.index(drop) < sql.index("ALTER TABLE annotations") < sql.index(create)
