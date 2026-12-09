"""attribute a review decision to the user who saved it

Adds an owner to ``annotations`` so the API can tell whose decision a candidate
carries, and so a reviewer cannot silently overwrite someone else's work
(docs/REVIEW_API_CONTRACT.md §2–§4).

The column is added, then the table is rebuilt once to attach the
``users.id`` foreign key (``ON DELETE SET NULL``) and to widen ``reviewer`` to
the 200 characters an account name can have.  SQLite cannot attach a constraint
in place, and a naive rebuild would silently drop the table's CHECK
constraints, so the rebuild is given the complete target definition.

Existing rows keep ``NULL``: they predate accounts and are treated as
"unowned" by the authorization matrix (only administrators and the owning
dataset's administrators may change them).  A missing or deleted user leaves
the decision in place, unattributed, instead of deleting reviewed work.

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


def _annotations_table(*, owner: bool) -> sa.Table:
    """The target definition, used by the batch rebuild.

    Keep in sync with ``Annotation`` in ``app/models.py`` and with the CREATE in
    ``0001_initial_schema.py``.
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
        sa.Column("reviewer", sa.String(length=200 if owner else 100), nullable=False),
    ]
    if owner:
        columns.append(sa.Column("reviewer_user_id", sa.Integer(), nullable=True))
    columns += [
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
    ]
    if owner:
        columns.append(
            sa.ForeignKeyConstraint(
                ["reviewer_user_id"],
                ["users.id"],
                name="fk_annotations_reviewer_user",
                ondelete="SET NULL",
            )
        )
    columns += [
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("candidate_id"),
    ]
    return sa.Table("annotations", sa.MetaData(), *columns)


def upgrade() -> None:
    # One rebuild that adds the column, attaches the foreign key and widens the
    # display name.  ``copy_from`` supplies the full definition, so the rebuild
    # cannot drop the CHECK constraints the way reflection would.
    with op.batch_alter_table(
        "annotations", copy_from=_annotations_table(owner=False)
    ) as batch_op:
        batch_op.add_column(
            sa.Column("reviewer_user_id", sa.Integer(), nullable=True)
        )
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


def downgrade() -> None:
    op.drop_index("ix_annotations_reviewer_user_id", table_name="annotations")
    with op.batch_alter_table(
        "annotations", copy_from=_annotations_table(owner=True)
    ) as batch_op:
        batch_op.drop_constraint(
            "fk_annotations_reviewer_user", type_="foreignkey"
        )
        batch_op.alter_column(
            "reviewer",
            type_=sa.String(length=100),
            existing_type=sa.String(length=200),
            existing_nullable=False,
        )
        batch_op.drop_column("reviewer_user_id")
