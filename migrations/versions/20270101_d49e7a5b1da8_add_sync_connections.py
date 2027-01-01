"""add scheduled sync connections

Revision ID: d49e7a5b1da8
Revises: c38d6f4a0c97
Create Date: 2027-01-01
"""

import sqlalchemy as sa
from alembic import op

revision = "d49e7a5b1da8"
down_revision = "c38d6f4a0c97"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sync_connections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(10), nullable=False),
        sa.Column("refresh_token", sa.Text(), nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True)),
        sa.Column("failed", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_sync_connections_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sync_connections")),
        sa.UniqueConstraint("owner_id", "provider", name=op.f("uq_sync_connections_owner_id")),
    )


def downgrade() -> None:
    op.drop_table("sync_connections")
