"""Record when the transport of a queued email starts, so it is never started twice."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f3b86d0c7e15"
down_revision: str | Sequence[str] | None = "e92bc34a1f08"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Python's sqlite3 opens no transaction before DDL. Open one, so an interrupted
    # upgrade leaves the schema and alembic_version as they were and can be run again.
    bind = op.get_bind()
    if bind.dialect.name == "sqlite" and not bind.connection.driver_connection.in_transaction:
        bind.exec_driver_sql("BEGIN IMMEDIATE")
    op.add_column(
        "email_outbox", sa.Column("transport_started_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    # Python's sqlite3 opens no transaction before DDL. Open one, so an interrupted
    # downgrade leaves the schema and alembic_version as they were and can be run again.
    bind = op.get_bind()
    if bind.dialect.name == "sqlite" and not bind.connection.driver_connection.in_transaction:
        bind.exec_driver_sql("BEGIN IMMEDIATE")
    op.drop_column("email_outbox", "transport_started_at")
