"""add scheduled_pulls table

Revision ID: e5f8a2c91d34
Revises: d4e123456789
Create Date: 2026-09-30 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e5f8a2c91d34'
down_revision: Union[str, Sequence[str], None] = 'd4e123456789'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'scheduled_pulls',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('org_id', sa.Integer(), nullable=False),
        sa.Column('data_source_id', sa.Integer(), nullable=False),
        sa.Column('table_name', sa.String(), nullable=False),
        sa.Column('frequency', sa.String(), nullable=False),
        # sa.true(), not sa.text('1') -- Postgres rejects an integer default on
        # a boolean column. See the note in d4e123456789.
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('last_run', sa.DateTime(), nullable=True),
        sa.Column('last_status', sa.String(), nullable=True),
        sa.Column('last_error', sa.Text(), nullable=True),
        sa.Column('next_run', sa.DateTime(), nullable=True),
        sa.Column('consecutive_failures', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('staging_table_name', sa.String(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['org_id'], ['organizations.id']),
        sa.ForeignKeyConstraint(['data_source_id'], ['data_sources.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('scheduled_pulls', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_scheduled_pulls_id'), ['id'], unique=False)
        batch_op.create_index(batch_op.f('ix_scheduled_pulls_org_id'), ['org_id'], unique=False)
        batch_op.create_index(
            batch_op.f('ix_scheduled_pulls_data_source_id'), ['data_source_id'], unique=True
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('scheduled_pulls', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_scheduled_pulls_data_source_id'))
        batch_op.drop_index(batch_op.f('ix_scheduled_pulls_org_id'))
        batch_op.drop_index(batch_op.f('ix_scheduled_pulls_id'))

    op.drop_table('scheduled_pulls')
