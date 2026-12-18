"""persist per-stage progress of processing jobs

Adds a nullable JSON text column holding the stage the job is in, its window
counters and the finished stages' durations (see app/job_stages.py). Old rows
stay NULL and the API reports no stages for them.

Revision ID: a3d5c7e9b1f2
Revises: b9e4d2c6a7f1
Create Date: 2026-12-18 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a3d5c7e9b1f2"
down_revision: str | Sequence[str] | None = "b9e4d2c6a7f1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("processing_jobs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("stages_json", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("processing_jobs", schema=None) as batch_op:
        batch_op.drop_column("stages_json")
