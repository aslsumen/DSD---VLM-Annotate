"""Identify the single-use link attached to each queued email."""

import hashlib
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from alembic.util import CommandError

revision: str = "d81f4b52a7ce"
down_revision: str | Sequence[str] | None = "c6e2a8f4b1d3"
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
    context = op.get_context()
    if context.as_sql and down_revision in context.get_current_heads():
        raise CommandError(
            "Existing email_outbox links need an online migration from c6e2a8f4b1d3. "
            "Run alembic upgrade d81f4b52a7ce without --sql."
        )
    op.add_column("email_outbox", sa.Column("token_hash", sa.String(64), nullable=True))
    if context.as_sql:
        # The same script just created the table, so there are no links to recover.
        return
    # Older custom subjects could contain a link, even on failed rows.
    op.execute(
        "UPDATE email_outbox SET subject = 'Account notification' "
        "WHERE subject LIKE '%/#/invite/%' OR subject LIKE '%/#/reset-password/%'"
    )
    # Both original routes used token_urlsafe(32). Recover unambiguous links
    # only. The worker checks the hash, recipient and validity before sending.
    last_id = 0
    while True:
        rows = bind.execute(
            sa.text(
                "SELECT id, kind, body_text, body_html FROM email_outbox "
                "WHERE id > :last_id AND status IN ('pending', 'sending') ORDER BY id LIMIT 200"
            ),
            {"last_id": last_id},
        ).all()
        if not rows:
            break
        for row in rows:
            route = "invite" if row.kind == "invitation" else "reset-password"
            tokens = set(
                re.findall(
                    rf"/#/{route}/([A-Za-z0-9_-]{{43}})(?![A-Za-z0-9_-])",
                    f"{row.body_text or ''}\n{row.body_html or ''}",
                )
            )
            if len(tokens) == 1:
                digest = hashlib.sha256(tokens.pop().encode()).hexdigest()
                bind.execute(
                    sa.text("UPDATE email_outbox SET token_hash = :digest WHERE id = :id"),
                    {"id": row.id, "digest": digest},
                )
            else:
                bind.execute(
                    sa.text(
                        "UPDATE email_outbox SET status = 'failed', body_text = NULL, body_html = NULL, "
                        "last_error = 'Cannot identify the original link' WHERE id = :id"
                    ),
                    {"id": row.id},
                )
        last_id = rows[-1].id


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
    op.drop_column("email_outbox", "token_hash")
