"""Phase 0 P0: FK cascades on lead_set_members/result_history/jobs and core indexes.

Revision ID: p0a1b2c3d4e5
Revises: f2b3c4d5e6a7
Create Date: 2026-12-29 07:20:00.000000

Fixes ForeignKeyViolation crashes when deleting suppressed/expired results that
belong to Lead Sets or have history rows, sets jobs.schedule_id ON DELETE SET NULL,
and adds missing btree indexes on jobs.created_by, job_targets.job_id,
results.job_id, and results.scraped_at.

Run against the app DB only: `alembic -x target=app upgrade app@head`.
"""

import sqlalchemy as sa
from alembic import op

revision = "p0a1b2c3d4e5"
down_revision = "f2b3c4d5e6a7"
branch_labels = None
depends_on = None


def _replace_fk(
    table: str,
    column: str,
    ref_table: str,
    ref_column: str,
    new_name: str,
    ondelete: str | None,
) -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for fk in insp.get_foreign_keys(table):
        if fk.get("constrained_columns") == [column] and fk.get("referred_table") == ref_table:
            if fk.get("name"):
                op.drop_constraint(fk["name"], table, type_="foreignkey")
    op.create_foreign_key(
        new_name,
        table,
        ref_table,
        [column],
        [ref_column],
        ondelete=ondelete,
    )


def upgrade() -> None:
    _replace_fk(
        "lead_set_members",
        "result_id",
        "results",
        "id",
        "fk_lead_set_members_result_id_results",
        "CASCADE",
    )
    _replace_fk(
        "result_history",
        "result_id",
        "results",
        "id",
        "fk_result_history_result_id_results",
        "CASCADE",
    )
    _replace_fk(
        "jobs",
        "schedule_id",
        "schedules",
        "id",
        "fk_jobs_schedule_id_schedules",
        "SET NULL",
    )

    op.create_index("ix_jobs_created_by", "jobs", ["created_by"], if_not_exists=True)
    op.create_index("ix_job_targets_job_id", "job_targets", ["job_id"], if_not_exists=True)
    op.create_index("ix_results_job_id", "results", ["job_id"], if_not_exists=True)
    op.create_index("ix_results_scraped_at", "results", ["scraped_at"], if_not_exists=True)


def downgrade() -> None:
    op.drop_index("ix_results_scraped_at", table_name="results", if_exists=True)
    op.drop_index("ix_results_job_id", table_name="results", if_exists=True)
    op.drop_index("ix_job_targets_job_id", table_name="job_targets", if_exists=True)
    op.drop_index("ix_jobs_created_by", table_name="jobs", if_exists=True)

    _replace_fk(
        "jobs",
        "schedule_id",
        "schedules",
        "id",
        "fk_jobs_schedule_id_schedules",
        None,
    )
    _replace_fk(
        "result_history",
        "result_id",
        "results",
        "id",
        "fk_result_history_result_id_results",
        None,
    )
    _replace_fk(
        "lead_set_members",
        "result_id",
        "results",
        "id",
        "fk_lead_set_members_result_id_results",
        None,
    )
