"""add videos.frame_count for frame-accurate review

Nullable: set only for frame-accurate videos (see app/services/frame_index.py).  Existing
rows stay NULL (seconds-based review) until `python -m app.reprobe_frames` indexes them.

Revision ID: a1c5e9b7d3f4
Revises: f2a7b3c9d1e4
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1c5e9b7d3f4"
down_revision: str | Sequence[str] | None = "f2a7b3c9d1e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("videos") as batch:
        batch.add_column(sa.Column("frame_count", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("videos") as batch:
        batch.drop_column("frame_count")
