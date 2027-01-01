"""add monthly sales target

Revision ID: 7c3e1a9b5d42
Revises: 6b2d0f8a4c31
Create Date: 2027-01-01
"""

import sqlalchemy as sa
from alembic import op

revision = "7c3e1a9b5d42"
down_revision = "6b2d0f8a4c31"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("monthly_target", sa.Numeric(14, 2)))


def downgrade() -> None:
    op.drop_column("users", "monthly_target")
