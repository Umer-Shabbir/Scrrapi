"""add marketing module tables

Revision ID: e1a2b3c4d5f6
Revises: 9c4f1a2b7e8d
Create Date: 2026-12-29 03:40:00.000000

Adds `email_accounts`, `email_templates`, `automations`,
`automation_enrollments`, `automation_messages`, and `automation_step_logs`
for the Marketing module (email outreach automations, n8n-style workflow
canvas, Gmail OAuth2 / App Password / SMTP+IMAP accounts, reply/bounce
tracking, and continuous Lead Set auto-enrollment).

Run against the app DB only: `alembic -x target=app upgrade app@head`.
"""

import sqlalchemy as sa
from alembic import op

revision = "e1a2b3c4d5f6"
down_revision = "9c4f1a2b7e8d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "email_accounts",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("label", sa.String(255), nullable=False),
        sa.Column("provider", sa.String(30), nullable=False),
        sa.Column("email_address", sa.String(255), nullable=False),
        sa.Column("sender_name", sa.String(255), nullable=True),
        sa.Column("signature_text", sa.Text(), nullable=True),
        sa.Column("signature_html", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="connected"),
        sa.Column("credentials_encrypted", sa.Text(), nullable=False),
        sa.Column("daily_send_limit", sa.Integer(), nullable=False, server_default="50"),
        sa.Column("min_send_interval_s", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("sent_today_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sent_today_date", sa.Date(), nullable=True),
        sa.Column("last_sent_at", sa.DateTime(), nullable=True),
        sa.Column("last_verified_at", sa.DateTime(), nullable=True),
        sa.Column("last_reply_sync_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_email_accounts_owner_id", "email_accounts", ["owner_id"])
    op.create_index("ix_email_accounts_email_address", "email_accounts", ["email_address"])

    op.create_table(
        "email_templates",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.String(1000), nullable=True),
        sa.Column("subject", sa.String(500), nullable=False),
        sa.Column("body_text", sa.Text(), nullable=False),
        sa.Column("body_html", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_email_templates_owner_id", "email_templates", ["owner_id"])

    op.create_table(
        "automations",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.String(1000), nullable=True),
        sa.Column(
            "lead_set_id",
            sa.Uuid(),
            sa.ForeignKey("lead_sets.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("graph_json", sa.JSON(), nullable=False),
        sa.Column(
            "auto_enroll_new_leads", sa.Boolean(), nullable=False, server_default="true"
        ),
        sa.Column("schedule_cron", sa.String(100), nullable=True),
        sa.Column("timezone", sa.String(64), nullable=False, server_default="UTC"),
        sa.Column("send_window_json", sa.JSON(), nullable=False),
        sa.Column("stop_on_reply", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("stop_on_bounce", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("respect_suppression", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("next_run_at", sa.DateTime(), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("paused_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_automations_owner_id", "automations", ["owner_id"])
    op.create_index("ix_automations_lead_set_id", "automations", ["lead_set_id"])
    op.create_index("ix_automations_status", "automations", ["status"])
    op.create_index("ix_automations_next_run_at", "automations", ["next_run_at"])

    op.create_table(
        "automation_enrollments",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "automation_id",
            sa.Uuid(),
            sa.ForeignKey("automations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "result_id",
            sa.Uuid(),
            sa.ForeignKey("results.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("dedupe_key", sa.String(128), nullable=False),
        sa.Column("recipient_email", sa.String(255), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("current_node_id", sa.String(128), nullable=True),
        sa.Column("node_state_json", sa.JSON(), nullable=False),
        sa.Column("next_execute_at", sa.DateTime(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("replied_at", sa.DateTime(), nullable=True),
        sa.Column("bounced_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("enrolled_at", sa.DateTime(), nullable=False),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint(
            "automation_id", "dedupe_key", name="uq_automation_enrollments_auto_dedupe"
        ),
    )
    op.create_index(
        "ix_automation_enrollments_automation_id", "automation_enrollments", ["automation_id"]
    )
    op.create_index(
        "ix_automation_enrollments_result_id", "automation_enrollments", ["result_id"]
    )
    op.create_index(
        "ix_automation_enrollments_due", "automation_enrollments", ["status", "next_execute_at"]
    )

    op.create_table(
        "automation_messages",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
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
        sa.Column("node_id", sa.String(128), nullable=False),
        sa.Column(
            "email_account_id",
            sa.Uuid(),
            sa.ForeignKey("email_accounts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("direction", sa.String(20), nullable=False, server_default="outbound"),
        sa.Column("recipient_email", sa.String(255), nullable=False),
        sa.Column("sender_email", sa.String(255), nullable=True),
        sa.Column("subject", sa.String(500), nullable=False),
        sa.Column("body_text", sa.Text(), nullable=False),
        sa.Column("body_html", sa.Text(), nullable=True),
        sa.Column("rfc_message_id", sa.String(500), nullable=True),
        sa.Column("in_reply_to", sa.String(500), nullable=True),
        sa.Column("provider_message_id", sa.String(500), nullable=True),
        sa.Column("provider_thread_id", sa.String(500), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="sent"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(), nullable=False),
    )
    op.create_index(
        "ix_automation_messages_automation_id", "automation_messages", ["automation_id"]
    )
    op.create_index(
        "ix_automation_messages_enrollment_id", "automation_messages", ["enrollment_id"]
    )
    op.create_index(
        "ix_automation_messages_email_account_id", "automation_messages", ["email_account_id"]
    )
    op.create_index(
        "ix_automation_messages_rfc_message_id", "automation_messages", ["rfc_message_id"]
    )
    op.create_index(
        "ix_automation_messages_provider_thread_id",
        "automation_messages",
        ["provider_thread_id"],
    )

    op.create_table(
        "automation_step_logs",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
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
        sa.Column("node_id", sa.String(128), nullable=False),
        sa.Column("node_type", sa.String(40), nullable=False),
        sa.Column("outcome", sa.String(40), nullable=False),
        sa.Column("summary", sa.String(500), nullable=False),
        sa.Column("details_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index(
        "ix_automation_step_logs_automation_id", "automation_step_logs", ["automation_id"]
    )
    op.create_index(
        "ix_automation_step_logs_enrollment_id", "automation_step_logs", ["enrollment_id"]
    )
    op.create_index(
        "ix_automation_step_logs_created_at", "automation_step_logs", ["created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_automation_step_logs_created_at", table_name="automation_step_logs")
    op.drop_index("ix_automation_step_logs_enrollment_id", table_name="automation_step_logs")
    op.drop_index("ix_automation_step_logs_automation_id", table_name="automation_step_logs")
    op.drop_table("automation_step_logs")

    op.drop_index("ix_automation_messages_provider_thread_id", table_name="automation_messages")
    op.drop_index("ix_automation_messages_rfc_message_id", table_name="automation_messages")
    op.drop_index("ix_automation_messages_email_account_id", table_name="automation_messages")
    op.drop_index("ix_automation_messages_enrollment_id", table_name="automation_messages")
    op.drop_index("ix_automation_messages_automation_id", table_name="automation_messages")
    op.drop_table("automation_messages")

    op.drop_index("ix_automation_enrollments_due", table_name="automation_enrollments")
    op.drop_index("ix_automation_enrollments_result_id", table_name="automation_enrollments")
    op.drop_index("ix_automation_enrollments_automation_id", table_name="automation_enrollments")
    op.drop_table("automation_enrollments")

    op.drop_index("ix_automations_next_run_at", table_name="automations")
    op.drop_index("ix_automations_status", table_name="automations")
    op.drop_index("ix_automations_lead_set_id", table_name="automations")
    op.drop_index("ix_automations_owner_id", table_name="automations")
    op.drop_table("automations")

    op.drop_index("ix_email_templates_owner_id", table_name="email_templates")
    op.drop_table("email_templates")

    op.drop_index("ix_email_accounts_email_address", table_name="email_accounts")
    op.drop_index("ix_email_accounts_owner_id", table_name="email_accounts")
    op.drop_table("email_accounts")
