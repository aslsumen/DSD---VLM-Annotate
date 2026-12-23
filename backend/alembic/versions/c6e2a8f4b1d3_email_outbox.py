"""queue invitation and password-reset emails for the worker

Adds ``email_outbox``: one row per email waiting for the configured mail server.
Nothing is written to it while ``VLM_EMAIL_BACKEND`` is ``disabled`` (the default).

Revision ID: c6e2a8f4b1d3
Revises: b7f3e1a9c5d2
Create Date: 2026-12-22 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c6e2a8f4b1d3"
down_revision: str | Sequence[str] | None = "b7f3e1a9c5d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Python's sqlite3 opens no transaction before DDL. Open one, so an interrupted
    # upgrade leaves the schema and alembic_version as they were and can be run again.
    bind = op.get_bind()
    if (
        not op.get_context().as_sql
        and bind.dialect.name == "sqlite"
        and not bind.connection.driver_connection.in_transaction
    ):
        bind.exec_driver_sql("BEGIN IMMEDIATE")
    op.create_table(
        "email_outbox",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("recipient", sa.String(length=320), nullable=False),
        sa.Column("subject", sa.String(length=300), nullable=False),
        sa.Column("body_text", sa.Text(), nullable=True),
        sa.Column("body_html", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum("pending", "sending", "failed", name="outbox_email_status", native_enum=False, length=32),
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_email_outbox_due", "email_outbox", ["status", "next_attempt_at"])


def downgrade() -> None:
    # Python's sqlite3 opens no transaction before DDL. Open one, so an interrupted
    # downgrade leaves the schema and alembic_version as they were and can be run again.
    bind = op.get_bind()
    if (
        not op.get_context().as_sql
        and bind.dialect.name == "sqlite"
        and not bind.connection.driver_connection.in_transaction
    ):
        bind.exec_driver_sql("BEGIN IMMEDIATE")
    op.drop_index("ix_email_outbox_due", table_name="email_outbox")
    op.drop_table("email_outbox")
