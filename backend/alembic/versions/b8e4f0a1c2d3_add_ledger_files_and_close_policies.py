"""add ledger files (customer trial balance / GL exports) and close policies

Revision ID: b8e4f0a1c2d3
Revises: a7c3d9e1f2b4
Create Date: 2026-11-20 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b8e4f0a1c2d3'
down_revision: Union[str, Sequence[str], None] = 'a7c3d9e1f2b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'ledger_files',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('org_id', sa.Integer(), sa.ForeignKey('organizations.id'), nullable=False),
        sa.Column('data_source_id', sa.Integer(), sa.ForeignKey('data_sources.id'), nullable=False),
        sa.Column('kind', sa.String(), nullable=False),
        sa.Column('month', sa.String(), nullable=False),
        sa.Column('filename', sa.String(), nullable=False),
        sa.Column('sha256', sa.String(), nullable=False),
        sa.Column('row_count', sa.Integer(), nullable=False),
        sa.Column('rows_json', sa.JSON(), nullable=False),
        sa.Column('uploaded_by_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('data_source_id', 'kind', 'month', name='uq_ledger_file_month'),
    )
    for col in ('id', 'org_id', 'data_source_id'):
        op.create_index(op.f(f'ix_ledger_files_{col}'), 'ledger_files', [col])

    op.create_table(
        'close_policies',
        sa.Column('org_id', sa.Integer(), sa.ForeignKey('organizations.id'), nullable=False),
        sa.Column('require_separate_approver', sa.Boolean(), nullable=False),
        sa.Column('reason', sa.Text(), nullable=True),
        sa.Column('updated_by_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('org_id'),
    )


def downgrade() -> None:
    op.drop_table('close_policies')
    for col in ('data_source_id', 'org_id', 'id'):
        op.drop_index(op.f(f'ix_ledger_files_{col}'), table_name='ledger_files')
    op.drop_table('ledger_files')
