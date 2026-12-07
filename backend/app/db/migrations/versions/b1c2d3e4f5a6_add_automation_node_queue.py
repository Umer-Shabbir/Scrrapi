"""add automation_node_queue table for indexed FIFO batching and outbox buffers

Revision ID: b1c2d3e4f5a6
Revises: a9b8c7d6e5f4
Create Date: 2026-12-29 07:53:00.000000

Creates `automation_node_queue` with composite FIFO and outbox indexes so
automation ticks scale O(batchSize) per node instead of scanning enrollment JSON.

Run against the app DB only: `alembic -x target=app upgrade app@head`.
"""

import sqlalchemy as sa
from alembic import op

revision = "b1c2d3e4f5a6"
down_revision = "a9b8c7d6e5f4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "automation_node_queue",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "automation_id",
            sa.Uuid(),
            sa.ForeignKey("automations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "enrollment_id",
            sa.Uuid(),
            sa.ForeignKey("automation_enrollments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("parent_node_id", sa.String(128), nullable=True),
        sa.Column("target_node_id", sa.String(128), nullable=False),
        sa.Column("source_handle", sa.String(64), nullable=False, server_default="default"),
        sa.Column("state", sa.String(20), nullable=False, server_default="inbox"),
        sa.Column("batch_id", sa.String(64), nullable=True),
        sa.Column("batch_seq", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("item_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_execute_at", sa.DateTime(), nullable=True),
        sa.Column("accepted_at", sa.DateTime(), nullable=True),
        sa.Column("enqueued_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("enrollment_id", name="uq_automation_node_queue_enrollment"),
    )
    op.create_index(
        "ix_automation_node_queue_automation_id",
        "automation_node_queue",
        ["automation_id"],
    )
    op.create_index(
        "ix_automation_node_queue_enrollment_id",
        "automation_node_queue",
        ["enrollment_id"],
    )
    op.create_index(
        "ix_node_queue_target_fifo",
        "automation_node_queue",
        ["automation_id", "target_node_id", "state", "batch_seq", "item_index"],
    )
    op.create_index(
        "ix_node_queue_parent_outbox",
        "automation_node_queue",
        ["automation_id", "parent_node_id", "state", "batch_seq"],
    )
    op.create_index(
        "ix_node_queue_due",
        "automation_node_queue",
        ["automation_id", "state", "next_execute_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_node_queue_due", table_name="automation_node_queue")
    op.drop_index("ix_node_queue_parent_outbox", table_name="automation_node_queue")
    op.drop_index("ix_node_queue_target_fifo", table_name="automation_node_queue")
    op.drop_index("ix_automation_node_queue_enrollment_id", table_name="automation_node_queue")
    op.drop_index("ix_automation_node_queue_automation_id", table_name="automation_node_queue")
    op.drop_table("automation_node_queue")
