"""add schema for 5 new automation nodes: score delta, whatsapp messages, follow_up_tasks

Revision ID: c3d4e5f6a7b8
Revises: b1c2d3e4f5a6
Create Date: 2026-12-30 18:20:00.000000

Run against the app DB only: `alembic -x target=app upgrade app@head`.
"""

import sqlalchemy as sa
from alembic import op

revision = "c3d4e5f6a7b8"
down_revision = "b1c2d3e4f5a6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Result: persisted cumulative score adjustments from Lead Score / Math Operation nodes
    op.add_column(
        "results",
        sa.Column("score_delta", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "results",
        sa.Column("score_adjustment_reasons", sa.JSON(), nullable=False, server_default="[]"),
    )

    # AutomationMessage: multi-channel support (email | whatsapp)
    op.add_column(
        "automation_messages",
        sa.Column("channel", sa.String(20), nullable=False, server_default="email"),
    )
    op.add_column(
        "automation_messages",
        sa.Column("provider", sa.String(40), nullable=True),
    )
    op.add_column(
        "automation_messages",
        sa.Column("recipient_phone", sa.String(64), nullable=True),
    )
    op.alter_column(
        "automation_messages",
        "recipient_email",
        existing_type=sa.String(255),
        nullable=True,
    )
    op.create_index("ix_automation_messages_channel", "automation_messages", ["channel"])
    op.create_index(
        "ix_automation_messages_recipient_phone", "automation_messages", ["recipient_phone"]
    )

    # FollowUpTask: manual social DM / follow-up task queue
    op.create_table(
        "follow_up_tasks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "automation_id",
            sa.Uuid(),
            sa.ForeignKey("automations.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "enrollment_id",
            sa.Uuid(),
            sa.ForeignKey("automation_enrollments.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "result_id",
            sa.Uuid(),
            sa.ForeignKey("results.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("node_id", sa.String(128), nullable=True),
        sa.Column(
            "assigned_to_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("platform", sa.String(32), nullable=False, server_default="linkedin"),
        sa.Column("target_url", sa.String(500), nullable=True),
        sa.Column("title", sa.String(255), nullable=False, server_default="Social Follow-Up"),
        sa.Column("message_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("api_provider", sa.String(32), nullable=True),
        sa.Column("api_status", sa.String(32), nullable=True),
        sa.Column("api_error", sa.Text(), nullable=True),
        sa.Column("due_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column(
            "completed_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_follow_up_tasks_owner_id", "follow_up_tasks", ["owner_id"])
    op.create_index("ix_follow_up_tasks_automation_id", "follow_up_tasks", ["automation_id"])
    op.create_index("ix_follow_up_tasks_enrollment_id", "follow_up_tasks", ["enrollment_id"])
    op.create_index("ix_follow_up_tasks_result_id", "follow_up_tasks", ["result_id"])
    op.create_index(
        "ix_follow_up_tasks_assigned_to_user_id", "follow_up_tasks", ["assigned_to_user_id"]
    )
    op.create_index("ix_follow_up_tasks_status", "follow_up_tasks", ["status"])
    op.create_index("ix_follow_up_tasks_due_at", "follow_up_tasks", ["due_at"])
    op.create_index("ix_follow_up_tasks_created_at", "follow_up_tasks", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_follow_up_tasks_created_at", table_name="follow_up_tasks")
    op.drop_index("ix_follow_up_tasks_due_at", table_name="follow_up_tasks")
    op.drop_index("ix_follow_up_tasks_status", table_name="follow_up_tasks")
    op.drop_index("ix_follow_up_tasks_assigned_to_user_id", table_name="follow_up_tasks")
    op.drop_index("ix_follow_up_tasks_result_id", table_name="follow_up_tasks")
    op.drop_index("ix_follow_up_tasks_enrollment_id", table_name="follow_up_tasks")
    op.drop_index("ix_follow_up_tasks_automation_id", table_name="follow_up_tasks")
    op.drop_index("ix_follow_up_tasks_owner_id", table_name="follow_up_tasks")
    op.drop_table("follow_up_tasks")

    op.drop_index("ix_automation_messages_recipient_phone", table_name="automation_messages")
    op.drop_index("ix_automation_messages_channel", table_name="automation_messages")
    op.alter_column(
        "automation_messages",
        "recipient_email",
        existing_type=sa.String(255),
        nullable=False,
    )
    op.drop_column("automation_messages", "recipient_phone")
    op.drop_column("automation_messages", "provider")
    op.drop_column("automation_messages", "channel")

    op.drop_column("results", "score_adjustment_reasons")
    op.drop_column("results", "score_delta")
