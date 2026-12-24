"""Preserve the producer of a prediction across job retries and reassignment."""

import sqlalchemy as sa
from alembic import op

revision = "d7b1a5c9e342"
down_revision = "a6d9c3e71b42"
branch_labels = None
depends_on = None


def _begin_sqlite_transaction() -> None:
    # sqlite3 does not start a transaction for DDL. Keep the backfill atomic
    # with both the schema change and Alembic's version update.
    if op.get_context().as_sql:
        return
    bind = op.get_bind()
    if bind.dialect.name == "sqlite" and not bind.connection.driver_connection.in_transaction:
        bind.exec_driver_sql("BEGIN IMMEDIATE")


def upgrade() -> None:
    _begin_sqlite_transaction()
    op.add_column("candidates", sa.Column("proposal_job_id", sa.Integer()))
    op.add_column("candidates", sa.Column("proposal_adapter_name", sa.String(100)))
    op.add_column("candidates", sa.Column("proposal_adapter_version", sa.String(50)))
    # Before #151 the candidate's owner was also its producer. Snapshot it
    # before the worker can move a reviewed candidate to a replacement job.
    op.execute(
        "UPDATE candidates SET (proposal_job_id, proposal_adapter_name, proposal_adapter_version) "
        "= (SELECT id, adapter_name, adapter_version FROM processing_jobs "
        "WHERE processing_jobs.id = candidates.job_id)"
    )


def downgrade() -> None:
    _begin_sqlite_transaction()
    op.drop_column("candidates", "proposal_adapter_version")
    op.drop_column("candidates", "proposal_adapter_name")
    op.drop_column("candidates", "proposal_job_id")
