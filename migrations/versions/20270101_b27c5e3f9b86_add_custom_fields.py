"""add custom fields

Revision ID: b27c5e3f9b86
Revises: a16b4d2e8a75
Create Date: 2027-01-01
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "b27c5e3f9b86"
down_revision = "a16b4d2e8a75"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "custom_fields",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("entity", sa.String(20), nullable=False),
        sa.Column("label", sa.String(50), nullable=False),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column("options", JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_custom_fields")),
    )
    op.create_index(op.f("ix_custom_fields_entity"), "custom_fields", ["entity"])
    for table in ("contacts", "companies", "deals"):
        op.add_column(
            table, sa.Column("custom", JSONB(), server_default=sa.text("'{}'"), nullable=False)
        )


def downgrade() -> None:
    for table in ("contacts", "companies", "deals"):
        op.drop_column(table, "custom")
    op.drop_table("custom_fields")
