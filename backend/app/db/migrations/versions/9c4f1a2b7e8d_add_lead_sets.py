"""add lead_sets and lead_set_members tables

Revision ID: 9c4f1a2b7e8d
Revises: 3d2ac650b29c
Create Date: 2026-12-28 23:55:00.000000

Adds `lead_sets` and `lead_set_members` tables for organizing leads from
different scraping jobs into deduplicated custom Lead Lists.

Run against the app DB only: `alembic -x target=app upgrade app@head`.
"""

import sqlalchemy as sa
from alembic import op

revision = "9c4f1a2b7e8d"
down_revision = "3d2ac650b29c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "lead_sets",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.String(1000), nullable=True),
        sa.Column("color", sa.String(20), nullable=False, server_default="yellow"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_lead_sets_owner_id", "lead_sets", ["owner_id"])

    op.create_table(
        "lead_set_members",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("lead_set_id", sa.Uuid(), sa.ForeignKey("lead_sets.id"), nullable=False),
        sa.Column("result_id", sa.Uuid(), sa.ForeignKey("results.id"), nullable=False),
        sa.Column("dedupe_key", sa.String(128), nullable=False),
        sa.Column("added_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("lead_set_id", "result_id", name="uq_lead_set_members_set_result"),
        sa.UniqueConstraint("lead_set_id", "dedupe_key", name="uq_lead_set_members_set_dedupe"),
    )
    op.create_index("ix_lead_set_members_lead_set_id", "lead_set_members", ["lead_set_id"])
    op.create_index("ix_lead_set_members_result_id", "lead_set_members", ["result_id"])
    op.create_index("ix_lead_set_members_dedupe_key", "lead_set_members", ["dedupe_key"])


def downgrade() -> None:
    op.drop_index("ix_lead_set_members_dedupe_key", table_name="lead_set_members")
    op.drop_index("ix_lead_set_members_result_id", table_name="lead_set_members")
    op.drop_index("ix_lead_set_members_lead_set_id", table_name="lead_set_members")
    op.drop_table("lead_set_members")
    op.drop_index("ix_lead_sets_owner_id", table_name="lead_sets")
    op.drop_table("lead_sets")
