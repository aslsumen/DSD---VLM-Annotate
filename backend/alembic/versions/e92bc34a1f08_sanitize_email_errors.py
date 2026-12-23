"""Remove legacy transport diagnostics that may contain live links or credentials."""

from alembic import op

revision = "e92bc34a1f08"
down_revision = "d81f4b52a7ce"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Old exceptions have no trustworthy structure. Preserve queue state and
    # retry dates, including updated_at (the worker's reservation timestamp).
    op.execute(
        "UPDATE email_outbox SET last_error = 'Email delivery failed' "
        "WHERE last_error IS NOT NULL AND last_error NOT IN "
        "('its link expired before delivery', 'its link is no longer valid', "
        "'Cannot identify the original link')"
    )


def downgrade() -> None:
    # Raw diagnostics cannot be recovered.
    pass
