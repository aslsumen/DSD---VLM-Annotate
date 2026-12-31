"""SQLite: never reuse a deleted row's ID (AUTOINCREMENT on every table).

Revision ID: b7f3e1a9c5d2
Revises: a3d5c7e9b1f2
Create Date: 2026-12-22

Without AUTOINCREMENT, SQLite gives a new row the highest live rowid plus one.
Deleting the newest dataset therefore hands its video, job, search, candidate,
annotation and membership IDs to the next rows, and a stale request or a
deferred storage cleanup acts on the replacement. PostgreSQL sequences never
reuse a value, so this migration only touches SQLite.

SQLite cannot add AUTOINCREMENT in place. Each table is rebuilt with SQLite's
documented procedure (create the new table, copy, drop, rename, recreate the
indexes) from its own stored ``CREATE TABLE`` text, so every column, default,
CHECK, UNIQUE and foreign key is kept verbatim; only the primary key clause
changes. Foreign key enforcement must be off, as it is on Alembic's connection,
or dropping a parent table would cascade.

The new sequences start at the highest ID still present. IDs deleted before this
migration and still named by a pending storage cleanup are reserved as well, so
the cleanup cannot meet a new owner of that path.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from alembic import op

revision: str = "b7f3e1a9c5d2"
down_revision: str | Sequence[str] | None = "a3d5c7e9b1f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ID_COLUMN = re.compile(r"(\n\s*id INTEGER NOT NULL)(?=\s*,)")
_TABLE_PK = re.compile(r",\s*PRIMARY KEY \(id\)(?=\s*[,)])")
# The application's tables at this revision. Tables another tool added are left alone.
_TABLES = (
    "action_definitions", "annotation_clocks", "annotations", "candidates", "dataset_exports",
    "dataset_memberships", "datasets", "invitations", "password_reset_tokens", "pending_deletions",
    "processing_jobs", "projects", "search_videos", "searches", "user_sessions", "users", "videos",
)
# Storage keys that embed the ID of the row that owns them.
_OWNED_KEYS = (
    (re.compile(r"^engine/job-(\d+)$"), "processing_jobs"),
    (re.compile(r"^engine/features/video-(\d+)$"), "videos"),
    (re.compile(r"^clips/(\d+)-"), "candidates"),
)


def _autoincrement_sql(name: str, sql: str, temporary: str) -> str:
    header = re.compile(rf'^CREATE TABLE\s+("?){re.escape(name)}\1\s*\(')
    if not header.match(sql) or "AUTOINCREMENT" in sql.upper():
        raise RuntimeError(f"unexpected CREATE TABLE for {name}: {sql[:120]!r}")
    rewritten, columns = _ID_COLUMN.subn(r"\1 PRIMARY KEY AUTOINCREMENT", sql, count=1)
    rewritten, keys = _TABLE_PK.subn("", rewritten, count=1)
    if columns != 1 or keys != 1:
        raise RuntimeError(f"cannot add AUTOINCREMENT to {name}: unexpected primary key")
    return header.sub(f'CREATE TABLE "{temporary}" (', rewritten, count=1)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    if bind.exec_driver_sql("PRAGMA foreign_keys").scalar():
        raise RuntimeError("run this migration with SQLite foreign keys off; dropping a table would cascade")
    # Alembic treats SQLite DDL as non-transactional, and Python's sqlite3 module
    # opens no transaction before DDL. Open one, so a failure on any table leaves
    # the whole database, alembic_version included, exactly as it was.
    if not bind.connection.driver_connection.in_transaction:
        bind.exec_driver_sql("BEGIN IMMEDIATE")

    # Orphans written before this migration stay as they were; the rebuild adds none.
    orphans_before = sorted(map(tuple, bind.exec_driver_sql("PRAGMA foreign_key_check")))
    tables = [
        row
        for row in bind.exec_driver_sql(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table' ORDER BY name"
        )
        if row[0] in _TABLES
    ]
    for name, sql in tables:
        if "AUTOINCREMENT" in sql.upper():
            continue  # Created by a model that already declares it.
        indexes = [
            row[0]
            for row in bind.exec_driver_sql(
                "SELECT sql FROM sqlite_master WHERE type = 'index' AND tbl_name = ? AND sql IS NOT NULL",
                (name,),
            )
        ]
        columns = ", ".join(
            f'"{row[1]}"' for row in bind.exec_driver_sql(f'PRAGMA table_info("{name}")')
        )
        temporary = f"_autoincrement_{name}"
        bind.exec_driver_sql(_autoincrement_sql(name, sql, temporary))
        bind.exec_driver_sql(
            f'INSERT INTO "{temporary}" ({columns}) SELECT {columns} FROM "{name}"'
        )
        bind.exec_driver_sql(f'DROP TABLE "{name}"')
        bind.exec_driver_sql(f'ALTER TABLE "{temporary}" RENAME TO "{name}"')
        for index in indexes:
            bind.exec_driver_sql(index)

    reserved: dict[str, int] = {}
    for (key,) in bind.exec_driver_sql("SELECT storage_key FROM pending_deletions"):
        for pattern, table in _OWNED_KEYS:
            match = pattern.match(key or "")
            if match:
                reserved[table] = max(reserved.get(table, 0), int(match.group(1)))
    for table, highest in reserved.items():
        current = bind.exec_driver_sql(
            "SELECT seq FROM sqlite_sequence WHERE name = ?", (table,)
        ).scalar()
        if current is None:
            bind.exec_driver_sql(
                "INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (table, highest)
            )
        elif current < highest:
            bind.exec_driver_sql(
                "UPDATE sqlite_sequence SET seq = ? WHERE name = ?", (highest, table)
            )

    orphans_after = sorted(map(tuple, bind.exec_driver_sql("PRAGMA foreign_key_check")))
    if orphans_after != orphans_before:
        raise RuntimeError("the rebuild changed the foreign key check; nothing was migrated")


def downgrade() -> None:
    # AUTOINCREMENT is compatible with the previous schema; keeping it is safe and
    # rebuilding every table again would only reopen the ID reuse.
    pass
