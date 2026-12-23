"""Retain individual failure times for a sliding sign-in window (NFR-14)."""

import sqlalchemy as sa
from alembic import op

revision = "a6d9c3e71b42"
down_revision = "c5e8a2d4f6b1"
branch_labels = None
depends_on = None


def _begin_sqlite_transaction() -> None:
    # sqlite3 opens no transaction before DDL. Keep schema, data and version
    # changes atomic. Offline scripts already include BEGIN and COMMIT.
    if op.get_context().as_sql:
        return
    bind = op.get_bind()
    if bind.dialect.name == "sqlite" and not bind.connection.driver_connection.in_transaction:
        bind.exec_driver_sql("BEGIN IMMEDIATE")


def upgrade() -> None:
    _begin_sqlite_transaction()
    op.add_column("users", sa.Column("additional_failed_login_times", sa.JSON(), nullable=True))
    # Only the first failure was dated. Keep it and any lock already in force.
    op.execute(
        "UPDATE users SET failed_login_count = CASE WHEN first_failed_login_at IS NULL THEN 0 ELSE 1 END "
        "WHERE failed_login_count > 0"
    )


def downgrade() -> None:
    _begin_sqlite_transaction()
    op.drop_column("users", "additional_failed_login_times")
