"""Retain individual failure times for a sliding sign-in window (NFR-14)."""

import sqlalchemy as sa
from alembic import op

revision = "a6d9c3e71b42"
down_revision = "c5e8a2d4f6b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Python's sqlite3 opens no transaction before DDL. Open one, so an interrupted
    # upgrade leaves the schema, the data and alembic_version as they were.
    bind = op.get_bind()
    if bind.dialect.name == "sqlite" and not bind.connection.driver_connection.in_transaction:
        bind.exec_driver_sql("BEGIN IMMEDIATE")
    op.add_column("users", sa.Column("additional_failed_login_times", sa.JSON(), nullable=True))
    # Only the first failure was dated. Keep it and any lock already in force.
    op.execute(
        "UPDATE users SET failed_login_count = CASE WHEN first_failed_login_at IS NULL THEN 0 ELSE 1 END "
        "WHERE failed_login_count > 0"
    )


def downgrade() -> None:
    # Python's sqlite3 opens no transaction before DDL. Open one, so an interrupted
    # downgrade leaves the schema, the data and alembic_version as they were.
    bind = op.get_bind()
    if bind.dialect.name == "sqlite" and not bind.connection.driver_connection.in_transaction:
        bind.exec_driver_sql("BEGIN IMMEDIATE")
    op.drop_column("users", "additional_failed_login_times")
