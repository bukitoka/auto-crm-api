"""add webhook retry time

Revision ID: 6b2d0f8a4c31
Revises: 5a1c9e7d3b20
Create Date: 2027-01-01
"""

import sqlalchemy as sa
from alembic import op

revision = "6b2d0f8a4c31"
down_revision = "5a1c9e7d3b20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("webhook_deliveries", sa.Column("next_attempt_at", sa.DateTime(timezone=True)))
    op.create_index(
        op.f("ix_webhook_deliveries_next_attempt_at"), "webhook_deliveries", ["next_attempt_at"]
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_webhook_deliveries_next_attempt_at"), "webhook_deliveries")
    op.drop_column("webhook_deliveries", "next_attempt_at")
