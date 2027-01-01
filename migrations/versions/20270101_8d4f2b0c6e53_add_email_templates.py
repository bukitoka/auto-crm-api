"""add email templates

Revision ID: 8d4f2b0c6e53
Revises: 7c3e1a9b5d42
Create Date: 2027-01-01
"""

import sqlalchemy as sa
from alembic import op

revision = "8d4f2b0c6e53"
down_revision = "7c3e1a9b5d42"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "email_templates",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(op.f("ix_email_templates_owner_id"), "email_templates", ["owner_id"])


def downgrade() -> None:
    op.drop_table("email_templates")
