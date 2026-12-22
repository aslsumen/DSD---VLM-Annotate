"""Identify the single-use link attached to each queued email."""

import hashlib
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d81f4b52a7ce"
down_revision: str | Sequence[str] | None = "c6e2a8f4b1d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("email_outbox", sa.Column("token_hash", sa.String(64), nullable=True))
    # Older custom subjects could contain a link, even on failed rows.
    op.execute(
        "UPDATE email_outbox SET subject = 'Account notification' "
        "WHERE subject LIKE '%/#/invite/%' OR subject LIKE '%/#/reset-password/%'"
    )
    # Both original routes used token_urlsafe(32). Recover unambiguous links
    # only. The worker checks the hash, recipient and validity before sending.
    conn = op.get_bind()
    last_id = 0
    while True:
        rows = conn.execute(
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
                conn.execute(
                    sa.text("UPDATE email_outbox SET token_hash = :digest WHERE id = :id"),
                    {"id": row.id, "digest": digest},
                )
            else:
                conn.execute(
                    sa.text(
                        "UPDATE email_outbox SET status = 'failed', body_text = NULL, body_html = NULL, "
                        "last_error = 'Cannot identify the original link' WHERE id = :id"
                    ),
                    {"id": row.id},
                )
        last_id = rows[-1].id


def downgrade() -> None:
    op.drop_column("email_outbox", "token_hash")
