"""add node_runtime_json to automations for per-node batching & FIFO outbox

Revision ID: a9b8c7d6e5f4
Revises: p0a1b2c3d4e5
Create Date: 2026-12-29 07:45:00.000000

Adds `automations.node_runtime_json` to persist per-node batch lifecycle state:
- active batch tracking (one batch at a time per node)
- post-batch cooldown timestamps (`cooldownUntil`)
- monotonic FIFO sequence counter for parent-to-child outbox buffers
- per-node processed batch/item counters

Run against the app DB only: `alembic -x target=app upgrade app@head`.
"""

import sqlalchemy as sa
from alembic import op

revision = "a9b8c7d6e5f4"
down_revision = "p0a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "automations",
        sa.Column("node_runtime_json", sa.JSON(), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("automations", "node_runtime_json")
