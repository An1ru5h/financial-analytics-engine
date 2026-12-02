"""add headcount table

Revision ID: a7c3e9b2d410
Revises: d4c8e1f73a02
Create Date: 2026-12-02
"""
import sqlalchemy as sa
from alembic import op

revision = "a7c3e9b2d410"
down_revision = "d4c8e1f73a02"
branch_labels = None
depends_on = None


def upgrade():
    # Deployments that ran create_all on start already have this table.
    if "headcount" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "headcount",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("department", sa.String(), nullable=False),
        sa.Column("region", sa.String(), nullable=False),
        sa.Column("headcount", sa.Integer(), nullable=False),
        sa.Column("avg_fully_loaded_cost", sa.Float(), nullable=False),
    )
    for col in ("id", "period_start", "department", "region"):
        op.create_index(f"ix_headcount_{col}", "headcount", [col])


def downgrade():
    op.drop_table("headcount")
