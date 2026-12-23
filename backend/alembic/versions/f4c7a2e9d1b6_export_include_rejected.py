"""exports: rejected candidates become optional (EXP-2)

Adds ``dataset_exports.include_rejected``. New exports leave rejected
(false_positive) candidates out unless asked for. Every export built before this
revision contained them, so existing rows are marked ``true`` to stay accurate.

Revision ID: f4c7a2e9d1b6
Revises: a6d9c3e71b42
Create Date: 2026-12-22 15:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f4c7a2e9d1b6"
down_revision: str | Sequence[str] | None = "a6d9c3e71b42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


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
    # A plain ADD COLUMN: no table rebuild, so AUTOINCREMENT (b7f3e1a9c5d2) is kept.
    op.add_column(
        "dataset_exports",
        sa.Column("include_rejected", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.execute(sa.text("UPDATE dataset_exports SET include_rejected = :yes").bindparams(yes=True))


def downgrade() -> None:
    _begin_sqlite_transaction()
    op.drop_column("dataset_exports", "include_rejected")
