"""Upgrade and roll back the sign-in history on a populated SQLite database."""

import sqlite3
from contextlib import closing
from io import StringIO
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import event
from sqlalchemy.engine import Engine


def test_login_window_migrations_preserve_locks_and_deleted_ids(settings, tmp_path, monkeypatch) -> None:
    database = tmp_path / "login-window.db"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{database}")
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    command.upgrade(config, "b7f3e1a9c5d2")
    insert = (
        "INSERT INTO users (email,full_name,password_hash,role,is_active,failed_login_count,"
        "locked_until,created_at,updated_at) VALUES (?, 'Test', 'fixture', 'annotator', 1, 4, "
        "?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
    )
    lock = "2030-01-01 10:00:00"
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute(insert, ("locked@example.com", lock))
        conn.execute(insert, ("recent@example.com", None))
        conn.execute(insert, ("deleted@example.com", None))
        conn.execute("DELETE FROM users WHERE id = 3")

    command.upgrade(config, "c5e8a2d4f6b1")
    first = "2026-12-23 09:00:00"
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute("UPDATE users SET first_failed_login_at = ? WHERE id = 2", (first,))
    command.upgrade(config, "a6d9c3e71b42")
    with closing(sqlite3.connect(database)) as conn:
        rows = conn.execute(
            "SELECT failed_login_count, first_failed_login_at, additional_failed_login_times, "
            "locked_until FROM users ORDER BY id"
        ).fetchall()
        assert rows == [(0, None, None, lock), (1, first, None, None)]

    command.downgrade(config, "b7f3e1a9c5d2")
    with closing(sqlite3.connect(database)) as conn, conn:
        ddl = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'users'").fetchone()[0]
        assert "AUTOINCREMENT" in ddl.upper()
        assert conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'users'").fetchone() == (3,)
        assert conn.execute(insert, ("new@example.com", None)).lastrowid > 3
    command.upgrade(config, "a6d9c3e71b42")
    with closing(sqlite3.connect(database)) as conn:
        assert conn.execute("SELECT locked_until FROM users WHERE id = 1").fetchone() == (lock,)


BASE, FIRST, SLIDING = "b7f3e1a9c5d2", "c5e8a2d4f6b1", "a6d9c3e71b42"


def test_offline_sql_round_trip_preserves_users_and_locks(settings, tmp_path, monkeypatch):
    database = tmp_path / "offline.db"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{database}")
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    command.upgrade(config, BASE)
    with closing(sqlite3.connect(database)) as conn:
        conn.execute(
            "INSERT INTO users (email, full_name, password_hash, role, is_active, failed_login_count, "
            "locked_until, created_at, updated_at) VALUES ('a@example.org', 'Test', 'fixture', "
            "'annotator', 1, 4, '2030-01-01 10:00:00', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        )
        conn.commit()
        for migrate, start, end in ((command.upgrade, BASE, SLIDING), (command.downgrade, SLIDING, BASE)):
            config.output_buffer = StringIO()
            migrate(config, f"{start}:{end}", sql=True)
            sql = config.output_buffer.getvalue().strip()
            assert sql.startswith("BEGIN;") and sql.endswith("COMMIT;")
            conn.executescript(sql)
            assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == (end,)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
            for name in ("first_failed_login_at", "additional_failed_login_times"):
                assert (name in columns) == (end == SLIDING)
            assert conn.execute("SELECT failed_login_count, locked_until FROM users").fetchall() == [
                (0, "2030-01-01 10:00:00")
            ]


@pytest.mark.parametrize(("direction", "start", "target", "statement"), [
    ("upgrade", BASE, FIRST, "ALTER TABLE users ADD COLUMN first_failed_login_at"),
    ("upgrade", BASE, FIRST, "UPDATE alembic_version"),
    ("upgrade", FIRST, SLIDING, "ALTER TABLE users ADD COLUMN additional_failed_login_times"),
    ("upgrade", FIRST, SLIDING, "UPDATE users SET failed_login_count"),
    ("upgrade", FIRST, SLIDING, "UPDATE alembic_version"),
    ("downgrade", SLIDING, FIRST, "ALTER TABLE users DROP COLUMN additional_failed_login_times"),
    ("downgrade", SLIDING, FIRST, "UPDATE alembic_version"),
    ("downgrade", FIRST, BASE, "ALTER TABLE users DROP COLUMN first_failed_login_at"),
    ("downgrade", FIRST, BASE, "UPDATE alembic_version"),
])
@pytest.mark.parametrize("moment", ["before_cursor_execute", "after_cursor_execute"])
def test_interrupted_login_window_migration_can_be_run_again(
    settings, tmp_path, monkeypatch, direction, start, target, statement, moment
) -> None:
    database = tmp_path / "interrupted.db"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{database}")
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    command.upgrade(config, BASE)
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.executemany(
            "INSERT INTO users (email,full_name,password_hash,role,is_active,failed_login_count,"
            "locked_until,created_at,updated_at) VALUES (?, 'Test', 'fixture', 'annotator', 1, 4, "
            "?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
            [("locked@example.com", "2030-01-01 10:00:00"), ("recent@example.com", None), ("gone@example.com", None)],
        )
        conn.execute("DELETE FROM users WHERE id = 3")
        conn.execute(
            "INSERT INTO user_sessions (token_hash,user_id,created_at,expires_at,last_seen_at,last_activity_at) "
            "VALUES ('hash', 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        )
    if start != BASE:
        command.upgrade(config, start)
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.execute("UPDATE users SET first_failed_login_at = '2026-12-23 09:00:00' WHERE id = 2")
            if start == SLIDING:
                conn.execute(
                    "UPDATE users SET additional_failed_login_times = '[\"2026-12-23T09:01:00+00:00\"]' WHERE id = 2"
                )

    def dump() -> list[str]:
        with closing(sqlite3.connect(database)) as conn:
            assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
            return list(conn.iterdump())  # Schema, indexes, rows, sequences and Alembic revision.

    before = dump()
    reached = []

    def interrupt(_conn, _cursor, sql, *_rest) -> None:
        if " ".join(sql.split()).startswith(statement):
            reached.append(sql)
            raise KeyboardInterrupt

    move = getattr(command, direction)
    event.listen(Engine, moment, interrupt)
    try:
        with pytest.raises(KeyboardInterrupt):
            move(config, target)
    finally:
        event.remove(Engine, moment, interrupt)
    assert reached and dump() == before

    move(config, target)
    dump()
    with closing(sqlite3.connect(database)) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(target,)]
        assert conn.execute("SELECT id, locked_until FROM users ORDER BY id").fetchall() == [
            (1, "2030-01-01 10:00:00"), (2, None)
        ]
        assert conn.execute("SELECT token_hash, user_id FROM user_sessions").fetchall() == [("hash", 1)]
        assert conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'users'").fetchone() == (3,)
