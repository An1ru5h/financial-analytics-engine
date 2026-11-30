"""close runs: progress_json so a run can be watched while it runs

Revision ID: b7c4e1f08a92
Revises: f2b1a9d7e3c4
Create Date: 2026-11-30 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b7c4e1f08a92'
down_revision: Union[str, Sequence[str], None] = 'f2b1a9d7e3c4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Nullable with no default: a run from before this migration simply has no
    # progress, which the API reports as an empty list rather than inventing
    # phases that were never recorded.
    op.add_column('close_runs', sa.Column('progress_json', sa.JSON()))


def downgrade() -> None:
    op.drop_column('close_runs', 'progress_json')
