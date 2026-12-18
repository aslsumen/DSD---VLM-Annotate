"""independent annotations per reviewer + session last activity

`annotations` previously held at most one row per candidate (UNIQUE candidate_id).
Multi-annotator review needs one decision per (candidate, reviewer account):

* keep every existing row unchanged (legacy project rows with NULL reviewer_user_id
  remain; no data is dropped);
* replace UNIQUE(candidate_id) with UNIQUE(candidate_id, reviewer_user_id);
* add annotations.review_version and seed it from the old per-candidate counter,
  so an in-flight ETag from the one-annotator build is still coherent;
* add user_sessions.last_activity_at (backfilled from last_seen_at) for the
  sliding inactivity timeout.

Revision ID: b9e4d2c6a7f1
Revises: a1c5e9b7d3f4
Create Date: 2026-12-18 16:45:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b9e4d2c6a7f1"
down_revision: str | Sequence[str] | None = "a1c5e9b7d3f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _annotations_table(
    *, with_review_version: bool, unique: str | None
) -> sa.Table:
    """Explicit annotations schema for SQLite batch rebuilds (checks preserved)."""
    columns: list[sa.Column[sa.types.TypeEngine[object]] | sa.Constraint] = [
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
        sa.Column("reviewer", sa.String(length=200), nullable=False),
        sa.Column("reviewer_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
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
        sa.ForeignKeyConstraint(
            ["candidate_id"], ["candidates.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["reviewer_user_id"],
            ["users.id"],
            name="fk_annotations_reviewer_user",
            ondelete="SET NULL",
        ),
    ]
    if with_review_version:
        columns.append(
            sa.Column(
                "review_version",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )
    if unique == "composite":
        columns.append(
            sa.UniqueConstraint(
                "candidate_id",
                "reviewer_user_id",
                name="uq_annotation_candidate_reviewer",
            )
        )
    elif unique == "candidate":
        columns.append(sa.UniqueConstraint("candidate_id"))
    return sa.Table("annotations", sa.MetaData(), *columns)


def upgrade() -> None:
    # SQLite cannot drop an unnamed table constraint in place; rebuild from the
    # explicit old definition without its per-candidate unique constraint, add
    # the per-reviewer version column and install the composite unique key.
    op.drop_index("ix_annotations_reviewer_user_id", table_name="annotations")
    old = _annotations_table(with_review_version=False, unique=None)
    with op.batch_alter_table("annotations", copy_from=old, recreate="always") as batch:
        batch.add_column(
            sa.Column(
                "review_version",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )
        batch.create_unique_constraint(
            "uq_annotation_candidate_reviewer",
            ["candidate_id", "reviewer_user_id"],
        )
    op.create_index(
        "ix_annotations_reviewer_user_id", "annotations", ["reviewer_user_id"]
    )
    # Preserve the ETag a tab may already hold: the old counter lives on the
    # candidate; each preserved row becomes that reviewer's starting version.
    op.execute(
        sa.text(
            "UPDATE annotations SET review_version = COALESCE("
            "(SELECT review_version FROM candidates "
            "WHERE candidates.id = annotations.candidate_id), 0)"
        )
    )
    op.create_table(
        "annotation_clocks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("candidate_id", sa.Integer(), nullable=False),
        sa.Column("reviewer_user_id", sa.Integer(), nullable=True),
        sa.Column("review_version", sa.Integer(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "candidate_id", "reviewer_user_id", name="uq_annotation_clock_pair"
        ),
        sa.ForeignKeyConstraint(
            ["candidate_id"], ["candidates.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["reviewer_user_id"],
            ["users.id"],
            name="fk_annotation_clocks_reviewer_user",
            ondelete="SET NULL",
        ),
    )
    op.create_index(
        "ix_annotation_clocks_candidate_id", "annotation_clocks", ["candidate_id"]
    )
    op.create_index(
        "ix_annotation_clocks_reviewer_user_id",
        "annotation_clocks",
        ["reviewer_user_id"],
    )
    # Every preserved row seeds its (candidate, reviewer) clock at its copied
    # version, so the next save/clear continues monotonically instead of
    # restarting at 1 (which could let an old ETag alias a recreated decision).
    op.execute(
        sa.text(
            "INSERT INTO annotation_clocks "
            "(candidate_id, reviewer_user_id, review_version) "
            "SELECT candidate_id, reviewer_user_id, review_version FROM annotations"
        )
    )

    with op.batch_alter_table("user_sessions") as batch:
        batch.add_column(
            sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=True)
        )
    op.execute(
        sa.text(
            "UPDATE user_sessions SET last_activity_at = "
            "COALESCE(last_seen_at, created_at, CURRENT_TIMESTAMP)"
        )
    )
    with op.batch_alter_table("user_sessions") as batch:
        batch.alter_column(
            "last_activity_at",
            existing_type=sa.DateTime(timezone=True),
            nullable=False,
        )


def downgrade() -> None:
    # The old schema cannot hold two reviews of one candidate.  Collapse to the
    # latest decision per candidate before restoring UNIQUE(candidate_id).
    op.execute(
        sa.text(
            "DELETE FROM annotations WHERE id NOT IN ("
            "SELECT id FROM (SELECT id, ROW_NUMBER() OVER ("
            "PARTITION BY candidate_id ORDER BY updated_at DESC, id DESC"
            ") AS rn FROM annotations) WHERE rn = 1)"
        )
    )
    op.drop_index(
        "ix_annotation_clocks_reviewer_user_id", table_name="annotation_clocks"
    )
    op.drop_index("ix_annotation_clocks_candidate_id", table_name="annotation_clocks")
    op.drop_table("annotation_clocks")
    op.drop_index("ix_annotations_reviewer_user_id", table_name="annotations")
    current = _annotations_table(with_review_version=True, unique="composite")
    with op.batch_alter_table("annotations", copy_from=current, recreate="always") as batch:
        batch.drop_constraint("uq_annotation_candidate_reviewer", type_="unique")
        batch.drop_column("review_version")
        batch.create_unique_constraint("uq_annotations_candidate_id", ["candidate_id"])
    op.create_index(
        "ix_annotations_reviewer_user_id", "annotations", ["reviewer_user_id"]
    )

    with op.batch_alter_table("user_sessions") as batch:
        batch.drop_column("last_activity_at")
