"""complete the review owner: foreign key, wider name and a per-candidate version

Follow-up to ``e7c1a4d9b2f6``, which added ``annotations.reviewer_user_id`` as a
plain indexed integer.  It is deliberately a separate revision: the earlier one
may already have been applied to a database, and rewriting a revision alembic
has recorded would make it silently skip the new work.

- attach the ``users.id`` foreign key with ``ON DELETE SET NULL``.  SQLite
  cannot add a constraint in place, and reflection would drop the table's CHECK
  constraints, so the table is rebuilt from an explicit definition;
- widen ``annotations.reviewer`` to 200 characters, the limit of
  ``users.full_name``;
- add ``candidates.review_version``, the per-candidate validator the review API
  returns as an ETag.  A timestamp cannot distinguish two lifetimes of the same
  decision (save, clear, recreate), and a clock can repeat or move backwards;
  an integer counter can.

Revision ID: f3c8b1a6d4e2
Revises: e7c1a4d9b2f6
Create Date: 2026-12-09 17:50:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f3c8b1a6d4e2"
down_revision: str | Sequence[str] | None = "e7c1a4d9b2f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _annotations_table(*, owner_fk: bool, reviewer_length: int) -> sa.Table:
    """The definition for a rebuild: current state going in, target state out.

    Keep in sync with ``Annotation`` in ``app/models.py`` and with the CREATE in
    ``0001_initial_schema.py``.  The CHECK constraints are spelled out because
    SQLite reflection does not carry them.
    """
    columns = [
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("candidate_id", sa.Integer(), nullable=False),
        sa.Column(
            "verdict",
            sa.Enum(
                "true_positive",
                "false_positive",
                name="verdict",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("corrected_start_seconds", sa.Float(), nullable=True),
        sa.Column("corrected_end_seconds", sa.Float(), nullable=True),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("reviewer", sa.String(length=reviewer_length), nullable=False),
        sa.Column("reviewer_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "verdict in ('true_positive', 'false_positive')",
            name="ck_verdict_allowed",
        ),
        sa.CheckConstraint(
            "corrected_start_seconds is null or corrected_start_seconds >= 0",
            name="ck_annotation_corrected_start",
        ),
        sa.CheckConstraint(
            "corrected_end_seconds is null or corrected_start_seconds is null "
            "or corrected_end_seconds > corrected_start_seconds",
            name="ck_annotation_corrected_end",
        ),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("candidate_id"),
    ]
    if owner_fk:
        columns.append(
            sa.ForeignKeyConstraint(
                ["reviewer_user_id"],
                ["users.id"],
                name="fk_annotations_reviewer_user",
                ondelete="SET NULL",
            )
        )
    return sa.Table("annotations", sa.MetaData(), *columns)


def upgrade() -> None:
    # The predecessor allowed an account to disappear while its reviews remained.
    op.execute(
        "UPDATE annotations SET reviewer_user_id = NULL "
        "WHERE reviewer_user_id IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM users WHERE users.id = annotations.reviewer_user_id)"
    )
    op.drop_index("ix_annotations_reviewer_user_id", table_name="annotations")
    with op.batch_alter_table(
        "annotations", copy_from=_annotations_table(owner_fk=False, reviewer_length=100)
    ) as batch_op:
        batch_op.create_foreign_key(
            "fk_annotations_reviewer_user",
            "users",
            ["reviewer_user_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.alter_column(
            "reviewer",
            type_=sa.String(length=200),
            existing_type=sa.String(length=100),
            existing_nullable=False,
        )
    op.create_index(
        "ix_annotations_reviewer_user_id", "annotations", ["reviewer_user_id"]
    )
    op.add_column(
        "candidates",
        sa.Column(
            "review_version", sa.Integer(), nullable=False, server_default="0"
        ),
    )


def downgrade() -> None:
    op.drop_column("candidates", "review_version")
    op.drop_index("ix_annotations_reviewer_user_id", table_name="annotations")
    with op.batch_alter_table(
        "annotations", copy_from=_annotations_table(owner_fk=True, reviewer_length=200)
    ) as batch_op:
        batch_op.drop_constraint("fk_annotations_reviewer_user", type_="foreignkey")
        batch_op.alter_column(
            "reviewer",
            type_=sa.String(length=100),
            existing_type=sa.String(length=200),
            existing_nullable=False,
        )
    op.create_index(
        "ix_annotations_reviewer_user_id", "annotations", ["reviewer_user_id"]
    )
