"""dataset-scoped exports

An export is now scoped either to a legacy project or to a dataset (all of its
searches): ``project_id`` becomes nullable, ``dataset_id`` is added, and a check
constraint enforces that exactly one of them is set.

Downgrade drops dataset-scoped export rows first (they cannot satisfy the
restored NOT NULL ``project_id``); their archive files are not unlinked here.

Revision ID: a7e3d1c5b9f2
Revises: c4f7a1e9b2d5
Create Date: 2026-12-03 22:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7e3d1c5b9f2"
down_revision: str | Sequence[str] | None = "c4f7a1e9b2d5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("dataset_exports", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "dataset_id",
                sa.Integer(),
                sa.ForeignKey(
                    "datasets.id",
                    ondelete="CASCADE",
                    name="fk_dataset_exports_dataset_id_datasets",
                ),
                nullable=True,
            )
        )
        batch_op.alter_column(
            "project_id", existing_type=sa.Integer(), existing_nullable=False, nullable=True
        )
        batch_op.create_index("ix_dataset_exports_dataset_id", ["dataset_id"], unique=False)
        batch_op.create_check_constraint(
            "ck_export_exactly_one_scope", "(project_id IS NULL) != (dataset_id IS NULL)"
        )


def downgrade() -> None:
    """Downgrade schema."""
    # Jobs reference exports with ON DELETE CASCADE; delete them explicitly so
    # SQLite (foreign keys off during migrations) leaves no orphan job rows.
    op.execute(
        "DELETE FROM processing_jobs WHERE export_id IN "
        "(SELECT id FROM dataset_exports WHERE dataset_id IS NOT NULL)"
    )
    op.execute("DELETE FROM dataset_exports WHERE dataset_id IS NOT NULL")
    with op.batch_alter_table("dataset_exports", schema=None) as batch_op:
        batch_op.drop_constraint("ck_export_exactly_one_scope", type_="check")
        batch_op.drop_index("ix_dataset_exports_dataset_id")
        batch_op.drop_column("dataset_id")
        batch_op.alter_column(
            "project_id", existing_type=sa.Integer(), existing_nullable=True, nullable=False
        )
