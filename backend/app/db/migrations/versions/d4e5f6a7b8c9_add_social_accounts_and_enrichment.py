"""add social_accounts table and results.social_enrichment_json column

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-12-31 09:30:00.000000

Run against the app DB only: `alembic -x target=app upgrade app@head`.
"""

import sqlalchemy as sa
from alembic import op

revision = "d4e5f6a7b8c9"
down_revision = "c3d4e5f6a7b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "social_accounts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("platform", sa.String(20), nullable=False),
        sa.Column("label", sa.String(255), nullable=False),
        sa.Column("account_handle", sa.String(255), nullable=True),
        sa.Column("profile_url", sa.String(500), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="connected"),
        sa.Column("session_encrypted", sa.Text(), nullable=False),
        sa.Column("daily_scrape_limit", sa.Integer(), nullable=False, server_default="25"),
        sa.Column("min_interval_s", sa.Integer(), nullable=False, server_default="90"),
        sa.Column("scraped_today_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("scraped_today_date", sa.Date(), nullable=True),
        sa.Column("cooldown_until", sa.DateTime(), nullable=True),
        sa.Column("last_scraped_at", sa.DateTime(), nullable=True),
        sa.Column("last_verified_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_social_accounts_owner_id", "social_accounts", ["owner_id"])
    op.create_index("ix_social_accounts_platform", "social_accounts", ["platform"])
    op.create_index("ix_social_accounts_status", "social_accounts", ["status"])

    op.add_column(
        "results",
        sa.Column("social_enrichment_json", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("results", "social_enrichment_json")

    op.drop_index("ix_social_accounts_status", table_name="social_accounts")
    op.drop_index("ix_social_accounts_platform", table_name="social_accounts")
    op.drop_index("ix_social_accounts_owner_id", table_name="social_accounts")
    op.drop_table("social_accounts")
