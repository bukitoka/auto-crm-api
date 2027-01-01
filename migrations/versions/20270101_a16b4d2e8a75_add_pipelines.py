"""add pipelines

Revision ID: a16b4d2e8a75
Revises: 9e5a3c1d7f64
Create Date: 2027-01-01
"""

import uuid

import sqlalchemy as sa
from alembic import op

revision = "a16b4d2e8a75"
down_revision = "9e5a3c1d7f64"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pipelines = op.create_table(
        "pipelines",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pipelines")),
        sa.UniqueConstraint("name", name=op.f("uq_pipelines_name")),
    )
    first = uuid.uuid7()
    op.bulk_insert(pipelines, [{"id": first, "name": "Sales", "position": 1}])
    op.add_column("pipeline_stages", sa.Column("pipeline_id", sa.Uuid()))
    stages = sa.table("pipeline_stages", sa.column("pipeline_id", sa.Uuid()))
    op.execute(stages.update().values(pipeline_id=first))
    op.alter_column("pipeline_stages", "pipeline_id", nullable=False)
    op.create_foreign_key(
        op.f("fk_pipeline_stages_pipeline_id_pipelines"),
        "pipeline_stages",
        "pipelines",
        ["pipeline_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(op.f("ix_pipeline_stages_pipeline_id"), "pipeline_stages", ["pipeline_id"])
    op.drop_constraint("uq_pipeline_stages_name", "pipeline_stages")
    op.create_unique_constraint(
        op.f("uq_pipeline_stages_pipeline_id"), "pipeline_stages", ["pipeline_id", "name"]
    )


def downgrade() -> None:
    # Fails if two pipelines share a stage name: rename or delete those first.
    op.drop_constraint("uq_pipeline_stages_pipeline_id", "pipeline_stages")
    op.create_unique_constraint("uq_pipeline_stages_name", "pipeline_stages", ["name"])
    op.drop_column("pipeline_stages", "pipeline_id")
    op.drop_table("pipelines")
