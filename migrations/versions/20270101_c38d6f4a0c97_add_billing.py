"""add quotes and invoices

Revision ID: c38d6f4a0c97
Revises: b27c5e3f9b86
Create Date: 2027-01-01
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "c38d6f4a0c97"
down_revision = "b27c5e3f9b86"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "billing_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("deal_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("issued_on", sa.Date(), nullable=False),
        sa.Column("due_on", sa.Date()),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("items", JSONB(), nullable=False),
        sa.Column("tax_percent", sa.Numeric(5, 2), nullable=False),
        sa.Column("notes", sa.Text()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["deal_id"],
            ["deals.id"],
            name=op.f("fk_billing_documents_deal_id_deals"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_billing_documents")),
        sa.UniqueConstraint("kind", "year", "sequence", name=op.f("uq_billing_documents_kind")),
    )
    op.create_index(op.f("ix_billing_documents_deal_id"), "billing_documents", ["deal_id"])


def downgrade() -> None:
    op.drop_table("billing_documents")
