"""marketing v2: warmup, bounce circuit breaker, mx verify, unsubscribe, ab split, inbox

Revision ID: f2b3c4d5e6a7
Revises: e1a2b3c4d5f6
Create Date: 2026-12-29 04:26:00.000000

Adds columns supporting:
- Account warmup ramp-up & bounce-rate circuit breaker
- Automation MX verification, unsubscribe footer, bounce threshold, rotation/AB counters
- Enrollment variant & last_account_id tracking (keeps replies threaded to same sender)
- Message variant & read_at (Unified Replies Inbox)

Run against the app DB only: `alembic -x target=app upgrade app@head`.
"""

import sqlalchemy as sa
from alembic import op

revision = "f2b3c4d5e6a7"
down_revision = "e1a2b3c4d5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "email_accounts",
        sa.Column("warmup_enabled", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column(
        "email_accounts",
        sa.Column("warmup_start_limit", sa.Integer(), nullable=False, server_default="10"),
    )
    op.add_column(
        "email_accounts",
        sa.Column("warmup_daily_increment", sa.Integer(), nullable=False, server_default="5"),
    )
    op.add_column("email_accounts", sa.Column("warmup_started_at", sa.DateTime(), nullable=True))
    op.add_column(
        "email_accounts",
        sa.Column("bounce_pause_threshold_pct", sa.Integer(), nullable=False, server_default="5"),
    )
    op.add_column("email_accounts", sa.Column("paused_reason", sa.Text(), nullable=True))

    op.add_column(
        "automations",
        sa.Column("verify_mx_before_send", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column(
        "automations",
        sa.Column(
            "include_unsubscribe_footer", sa.Boolean(), nullable=False, server_default="false"
        ),
    )
    op.add_column(
        "automations",
        sa.Column("bounce_pause_threshold_pct", sa.Integer(), nullable=False, server_default="8"),
    )
    op.add_column("automations", sa.Column("paused_reason", sa.Text(), nullable=True))
    op.add_column(
        "automations",
        sa.Column("rotation_index", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "automations",
        sa.Column("ab_counter", sa.Integer(), nullable=False, server_default="0"),
    )

    op.add_column("automation_enrollments", sa.Column("variant", sa.String(20), nullable=True))
    op.add_column(
        "automation_enrollments",
        sa.Column(
            "last_account_id",
            sa.Uuid(),
            sa.ForeignKey("email_accounts.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )

    op.add_column("automation_messages", sa.Column("variant", sa.String(20), nullable=True))
    op.add_column("automation_messages", sa.Column("read_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("automation_messages", "read_at")
    op.drop_column("automation_messages", "variant")
    op.drop_column("automation_enrollments", "last_account_id")
    op.drop_column("automation_enrollments", "variant")
    op.drop_column("automations", "ab_counter")
    op.drop_column("automations", "rotation_index")
    op.drop_column("automations", "paused_reason")
    op.drop_column("automations", "bounce_pause_threshold_pct")
    op.drop_column("automations", "include_unsubscribe_footer")
    op.drop_column("automations", "verify_mx_before_send")
    op.drop_column("email_accounts", "paused_reason")
    op.drop_column("email_accounts", "bounce_pause_threshold_pct")
    op.drop_column("email_accounts", "warmup_started_at")
    op.drop_column("email_accounts", "warmup_daily_increment")
    op.drop_column("email_accounts", "warmup_start_limit")
    op.drop_column("email_accounts", "warmup_enabled")
