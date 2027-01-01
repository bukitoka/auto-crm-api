"""add deal lost reason

Revision ID: 5a1c9e7d3b20
Revises: 3c8d5f2a9b14
Create Date: 2027-01-01
"""

import sqlalchemy as sa
from alembic import op

revision = "5a1c9e7d3b20"
down_revision = "3c8d5f2a9b14"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("deals", sa.Column("lost_reason", sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column("deals", "lost_reason")
