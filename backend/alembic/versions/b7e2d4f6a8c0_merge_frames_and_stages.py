"""Merge the frame-index and job-stages heads (demo deploy branch only).

Revision ID: b7e2d4f6a8c0
Revises: a1c5e9b7d3f4, a3d5c7e9b1f2
"""

from collections.abc import Sequence

revision: str = "b7e2d4f6a8c0"
down_revision: str | Sequence[str] | None = ("a1c5e9b7d3f4", "a3d5c7e9b1f2")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
