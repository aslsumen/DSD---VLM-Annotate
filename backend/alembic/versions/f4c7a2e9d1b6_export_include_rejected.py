"""exports: rejected candidates become optional (EXP-2)

Adds ``dataset_exports.include_rejected``. New exports leave rejected
(false_positive) candidates out unless asked for. Every export built before this
revision contained them, so existing rows are marked ``true`` to stay accurate.

Revision ID: f4c7a2e9d1b6
Revises: b7f3e1a9c5d2
Create Date: 2026-12-22 15:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f4c7a2e9d1b6"
down_revision: str | Sequence[str] | None = "b7f3e1a9c5d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A plain ADD COLUMN: no table rebuild, so AUTOINCREMENT (b7f3e1a9c5d2) is kept.
    op.add_column(
        "dataset_exports",
        sa.Column("include_rejected", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.execute(sa.text("UPDATE dataset_exports SET include_rejected = :yes").bindparams(yes=True))


def downgrade() -> None:
    op.drop_column("dataset_exports", "include_rejected")
