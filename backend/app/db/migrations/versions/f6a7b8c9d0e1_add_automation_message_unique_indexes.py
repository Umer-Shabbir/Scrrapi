"""add partial unique indexes on automation_messages for idempotent reply/bounce ingest

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-12-31 11:00:00.000000

Run against the app DB only: `alembic -x target=app upgrade app@head`.
"""

import sqlalchemy as sa
from alembic import op

revision = "f6a7b8c9d0e1"
down_revision = "e5f6a7b8c9d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_auto_msg_enrollment_dir_provider_id",
        "automation_messages",
        ["enrollment_id", "direction", "provider_message_id"],
        unique=True,
        postgresql_where=sa.text("provider_message_id IS NOT NULL"),
        sqlite_where=sa.text("provider_message_id IS NOT NULL"),
    )
    op.create_index(
        "uq_auto_msg_enrollment_dir_rfc_id",
        "automation_messages",
        ["enrollment_id", "direction", "rfc_message_id"],
        unique=True,
        postgresql_where=sa.text("rfc_message_id IS NOT NULL"),
        sqlite_where=sa.text("rfc_message_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_auto_msg_enrollment_dir_rfc_id", table_name="automation_messages")
    op.drop_index("uq_auto_msg_enrollment_dir_provider_id", table_name="automation_messages")
