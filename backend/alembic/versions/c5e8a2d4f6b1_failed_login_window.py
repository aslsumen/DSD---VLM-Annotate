"""Count failed sign-ins within a window (NFR-14).

Revision ID: c5e8a2d4f6b1
Revises: b7f3e1a9c5d2
Create Date: 2026-12-23

NFR-14 locks an account after 5 failed sign-ins within 15 minutes. Until now the
counter had no window, so old failures still counted until a successful sign-in.
``users.first_failed_login_at`` records when the current window opened.

Existing counters have no start time. The next failure opens a new window and
starts again from one, so a stale count from before the upgrade cannot lock an
account. A lock already in place is kept.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c5e8a2d4f6b1"
down_revision: str | Sequence[str] | None = "b7f3e1a9c5d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Python's sqlite3 opens no transaction before DDL. Open one, so an interrupted
    # upgrade leaves the schema, the data and alembic_version as they were.
    bind = op.get_bind()
    if bind.dialect.name == "sqlite" and not bind.connection.driver_connection.in_transaction:
        bind.exec_driver_sql("BEGIN IMMEDIATE")
    op.add_column("users", sa.Column("first_failed_login_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    # Python's sqlite3 opens no transaction before DDL. Open one, so an interrupted
    # downgrade leaves the schema, the data and alembic_version as they were.
    bind = op.get_bind()
    if bind.dialect.name == "sqlite" and not bind.connection.driver_connection.in_transaction:
        bind.exec_driver_sql("BEGIN IMMEDIATE")
    # Native DROP COLUMN preserves SQLite AUTOINCREMENT and its high-water mark.
    op.drop_column("users", "first_failed_login_at")
