"""attribute a review decision to the user who saved it

Adds a nullable owner to ``annotations`` so the API can tell whose decision a
candidate carries, and so a reviewer cannot silently overwrite someone else's
work (docs/REVIEW_API_CONTRACT.md §2–§4).

Existing rows keep ``NULL``: they predate accounts and are treated as
"unowned" by the authorization matrix (only administrators and the owning
dataset's administrators may change them).

The column is an indexed integer, not a foreign key.  SQLite cannot add a
constraint to an existing table without rebuilding it, and the rebuild would
drop the table's CHECK constraints (verdict vocabulary and corrected-interval
bounds).  The model declares it the same way, so ``metadata.create_all`` and
this migration produce the same schema.  An id that no longer matches a user
is treated as "unowned" by the API, which is the safe fallback.

Revision ID: e7c1a4d9b2f6
Revises: d8f2b6c1a9e4
Create Date: 2026-12-09 16:10:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e7c1a4d9b2f6"
down_revision: str | Sequence[str] | None = "d8f2b6c1a9e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "annotations", sa.Column("reviewer_user_id", sa.Integer(), nullable=True)
    )
    op.create_index(
        "ix_annotations_reviewer_user_id", "annotations", ["reviewer_user_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_annotations_reviewer_user_id", table_name="annotations")
    op.drop_column("annotations", "reviewer_user_id")
