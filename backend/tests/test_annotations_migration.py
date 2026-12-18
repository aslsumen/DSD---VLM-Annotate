"""Upgrade a populated single-annotation database to per-reviewer decisions."""

from __future__ import annotations

import sqlite3
from io import StringIO
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

PREVIOUS = "a1c5e9b7d3f4"
SUCCESSOR = "b9e4d2c6a7f1"


@pytest.fixture()
def migration_config():
    config = Config(output_buffer=StringIO())
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    return config


def _seed_old(database: Path) -> None:
    now = "2026-12-18 12:00:00.000000"
    with sqlite3.connect(database) as conn:
        for user_id, email, name, role in (
            (1, "admin@example.com", "Admin", "administrator"),
            (2, "ana@example.com", "Ana Annotator", "annotator"),
        ):
            conn.execute(
                "INSERT INTO users (id,email,full_name,password_hash,role,is_active,"
                "failed_login_count,created_at,updated_at) VALUES (?,?,?,?,?,1,0,?,?)",
                (user_id, email, name, "x", role, now, now),
            )
        for candidate_id in (1, 2):
            conn.execute(
                "INSERT INTO candidates (id,job_id,video_id,start_seconds,end_seconds,"
                "preview_start_seconds,preview_end_seconds,rank,score,model_notes,"
                "clip_status,review_version,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (candidate_id, 1, 1, 1.0, 3.0, 0.0, 4.0, candidate_id - 1, 0.9, "", "pending", candidate_id * 2 + 1, now),
            )
        conn.execute(
            "INSERT INTO annotations (id,candidate_id,verdict,note,reviewer,"
            "reviewer_user_id,created_at,updated_at) VALUES (1,1,'true_positive',"
            "'Ana note','Ana Annotator',2,?,?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO annotations (id,candidate_id,verdict,note,reviewer,"
            "reviewer_user_id,created_at,updated_at) VALUES (2,2,'false_positive',"
            "'Old legacy','Old Reviewer',NULL,?,?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO user_sessions (id,token_hash,user_id,created_at,expires_at,"
            "last_seen_at) VALUES (1,'deadbeef',2,?,?,?)",
            (now, now, "2026-12-18 11:58:00.000000"),
        )
        conn.commit()


def test_upgrade_preserves_annotations_seeds_clocks_and_backfills_activity(
    settings, tmp_path, monkeypatch, migration_config
) -> None:
    database = tmp_path / "annotations.sqlite"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{database}")
    command.upgrade(migration_config, PREVIOUS)
    _seed_old(database)

    fields = (
        "id,candidate_id,verdict,corrected_start_seconds,corrected_end_seconds,"
        "note,reviewer,reviewer_user_id,created_at,updated_at"
    )
    with sqlite3.connect(database) as conn:
        before = conn.execute(f"SELECT {fields} FROM annotations ORDER BY id").fetchall()
    command.upgrade(migration_config, SUCCESSOR)
    with sqlite3.connect(database) as conn:
        rows = conn.execute(
            f"SELECT {fields},review_version FROM annotations ORDER BY id"
        ).fetchall()
        assert [row[:10] for row in rows] == before
        assert [row[10] for row in rows] == [3, 5]
        clocks = conn.execute(
            "SELECT candidate_id,reviewer_user_id,review_version "
            "FROM annotation_clocks ORDER BY candidate_id"
        ).fetchall()
        assert clocks == [(1, 2, 3), (2, None, 5)]
        # A second reviewer may now annotate candidate 1; the same pair still cannot.
        conn.execute(
            "INSERT INTO annotations (candidate_id,verdict,note,reviewer,reviewer_user_id,"
            "created_at,updated_at,review_version) VALUES (1,'false_positive','Admin note',"
            "'Admin',1,'2026-12-18 12:05:00.000000','2026-12-18 12:05:00.000000',1)"
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO annotations (candidate_id,verdict,note,reviewer,reviewer_user_id,"
                "created_at,updated_at,review_version) VALUES (1,'false_positive','Dup note',"
                "'Ana',2,'2026-12-18 12:06:00.000000','2026-12-18 12:06:00.000000',1)"
            )
        conn.rollback()
        activity = conn.execute(
            "SELECT last_activity_at FROM user_sessions WHERE id = 1"
        ).fetchone()
        assert activity == ("2026-12-18 11:58:00.000000",)
        assert conn.execute("PRAGMA foreign_key_check(annotations)").fetchall() == []
        assert conn.execute("PRAGMA foreign_key_check(annotation_clocks)").fetchall() == []
        assert conn.execute("PRAGMA foreign_key_check(user_sessions)").fetchall() == []

    # Downgrade collapses each candidate to its latest decision and restores the old shape.
    command.downgrade(migration_config, PREVIOUS)
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT name FROM sqlite_master WHERE name='annotation_clocks'"
        ).fetchone() is None
        downgraded = conn.execute(
            "SELECT candidate_id,note,reviewer_user_id FROM annotations ORDER BY candidate_id"
        ).fetchall()
        assert downgraded == [(1, "Ana note", 2), (2, "Old legacy", None)]
        tables = conn.execute(
            "SELECT name FROM pragma_table_info('annotations')"
        ).fetchall()
        assert ("review_version",) not in tables
        sessions = conn.execute(
            "SELECT name FROM pragma_table_info('user_sessions')"
        ).fetchall()
        assert ("last_activity_at",) not in sessions
