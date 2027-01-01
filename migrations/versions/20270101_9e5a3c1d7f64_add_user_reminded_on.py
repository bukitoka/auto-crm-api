"""add last reminder date

Revision ID: 9e5a3c1d7f64
Revises: 8d4f2b0c6e53
Create Date: 2027-01-01
"""

import sqlalchemy as sa
from alembic import op

revision = "9e5a3c1d7f64"
down_revision = "8d4f2b0c6e53"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("reminded_on", sa.Date()))


def downgrade() -> None:
    op.drop_column("users", "reminded_on")
