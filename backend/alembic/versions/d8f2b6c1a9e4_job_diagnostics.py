"""persist candidate proposal boundary diagnostics

Adds an internal, non-secret JSON trace to jobs so an omitted candidate can be
attributed to the provider, the adapter validation layer or worker ranking
(with token accounting). The public job response exposes it as an optional
field; old rows get an empty object.

Revision ID: d8f2b6c1a9e4
Revises: a7e3d1c5b9f2
Create Date: 2026-12-08 16:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d8f2b6c1a9e4"
down_revision: str | Sequence[str] | None = "a7e3d1c5b9f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("processing_jobs", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "diagnostics_json",
                sa.Text(),
                nullable=False,
                server_default=sa.text("'{}'"),
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("processing_jobs", schema=None) as batch_op:
        batch_op.drop_column("diagnostics_json")
