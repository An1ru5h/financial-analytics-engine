"""datasets: last_refreshed_at + row_count, so an answer can say how old its data is

Revision ID: c3a81d6b4f70
Revises: b7c4e1f08a92
Create Date: 2026-11-30 11:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c3a81d6b4f70'
down_revision: Union[str, Sequence[str], None] = 'b7c4e1f08a92'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Both nullable with no backfill. A dataset that has never been pulled on a
    # schedule has no refresh time, and inventing one (created_at, say) would
    # put a figure in the audit trail that nothing measured.
    op.add_column('datasets', sa.Column('last_refreshed_at', sa.DateTime()))
    op.add_column('datasets', sa.Column('row_count', sa.Integer()))


def downgrade() -> None:
    op.drop_column('datasets', 'row_count')
    op.drop_column('datasets', 'last_refreshed_at')
