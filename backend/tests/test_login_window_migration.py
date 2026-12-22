"""Upgrade and roll back the sign-in history on a populated SQLite database."""

import sqlite3
from contextlib import closing
from pathlib import Path

from alembic import command
from alembic.config import Config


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
