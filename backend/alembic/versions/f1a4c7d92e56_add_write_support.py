"""add write support: data_sources.write_enabled + write_audit_log table

Revision ID: f1a4c7d92e56
Revises: e5f8a2c91d34
Create Date: 2026-09-30 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f1a4c7d92e56'
down_revision: Union[str, Sequence[str], None] = 'e5f8a2c91d34'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('data_sources', schema=None) as batch_op:
        batch_op.add_column(
            # sa.false(), not sa.text('0') -- Postgres rejects an integer
            # default on a boolean column. See the note in d4e123456789.
            sa.Column('write_enabled', sa.Boolean(), nullable=False, server_default=sa.false())
        )

    op.create_table(
        'write_audit_log',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('org_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('dataset_id', sa.Integer(), nullable=False),
        sa.Column('data_source_id', sa.Integer(), nullable=False),
        sa.Column('table_name', sa.String(), nullable=False),
        sa.Column('mode', sa.String(), nullable=False),
        sa.Column('row_count', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(), nullable=False),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['org_id'], ['organizations.id']),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['dataset_id'], ['datasets.id']),
        sa.ForeignKeyConstraint(['data_source_id'], ['data_sources.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('write_audit_log', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_write_audit_log_id'), ['id'], unique=False)
        batch_op.create_index(batch_op.f('ix_write_audit_log_org_id'), ['org_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_write_audit_log_user_id'), ['user_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_write_audit_log_dataset_id'), ['dataset_id'], unique=False)
        batch_op.create_index(
            batch_op.f('ix_write_audit_log_data_source_id'), ['data_source_id'], unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_write_audit_log_created_at'), ['created_at'], unique=False
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('write_audit_log', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_write_audit_log_created_at'))
        batch_op.drop_index(batch_op.f('ix_write_audit_log_data_source_id'))
        batch_op.drop_index(batch_op.f('ix_write_audit_log_dataset_id'))
        batch_op.drop_index(batch_op.f('ix_write_audit_log_user_id'))
        batch_op.drop_index(batch_op.f('ix_write_audit_log_org_id'))
        batch_op.drop_index(batch_op.f('ix_write_audit_log_id'))
    op.drop_table('write_audit_log')

    with op.batch_alter_table('data_sources', schema=None) as batch_op:
        batch_op.drop_column('write_enabled')
