"""add month-end close tables (periods, runs, exceptions, variance lines)

Revision ID: a7c3d9e1f2b4
Revises: f1a4c7d92e56
Create Date: 2026-11-18 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a7c3d9e1f2b4'
down_revision: Union[str, Sequence[str], None] = 'f1a4c7d92e56'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'close_periods',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('org_id', sa.Integer(), sa.ForeignKey('organizations.id'), nullable=False),
        sa.Column('data_source_id', sa.Integer(), sa.ForeignKey('data_sources.id'), nullable=False),
        sa.Column('month', sa.String(), nullable=False),
        sa.Column('status', sa.String(), nullable=False),
        sa.Column('materiality_abs', sa.Float(), nullable=False),
        sa.Column('materiality_pct', sa.Float(), nullable=False),
        sa.Column('inputs_json', sa.JSON(), nullable=False),
        sa.Column('approved_by_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('approved_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('org_id', 'data_source_id', 'month', name='uq_close_period'),
    )
    for col in ('id', 'org_id', 'data_source_id'):
        op.create_index(op.f(f'ix_close_periods_{col}'), 'close_periods', [col])

    op.create_table(
        'close_runs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('org_id', sa.Integer(), sa.ForeignKey('organizations.id'), nullable=False),
        sa.Column('period_id', sa.Integer(), sa.ForeignKey('close_periods.id'), nullable=False),
        sa.Column('created_by_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('status', sa.String(), nullable=False),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('snapshot_json', sa.JSON(), nullable=True),
        sa.Column('snapshot_hash', sa.String(), nullable=True),
        sa.Column('results_json', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('finished_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    for col in ('id', 'org_id', 'period_id', 'created_at'):
        op.create_index(op.f(f'ix_close_runs_{col}'), 'close_runs', [col])

    op.create_table(
        'close_exceptions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('org_id', sa.Integer(), sa.ForeignKey('organizations.id'), nullable=False),
        sa.Column('period_id', sa.Integer(), sa.ForeignKey('close_periods.id'), nullable=False),
        sa.Column('run_id', sa.Integer(), sa.ForeignKey('close_runs.id'), nullable=False),
        sa.Column('key', sa.String(), nullable=False),
        sa.Column('kind', sa.String(), nullable=False),
        sa.Column('title', sa.String(), nullable=False),
        sa.Column('detail', sa.Text(), nullable=True),
        sa.Column('amount', sa.Float(), nullable=True),
        sa.Column('material', sa.Boolean(), nullable=False),
        sa.Column('status', sa.String(), nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('source_json', sa.JSON(), nullable=True),
        sa.Column('decided_by_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('decided_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    for col in ('id', 'org_id', 'period_id', 'run_id'):
        op.create_index(op.f(f'ix_close_exceptions_{col}'), 'close_exceptions', [col])

    op.create_table(
        'close_variance_lines',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('org_id', sa.Integer(), sa.ForeignKey('organizations.id'), nullable=False),
        sa.Column('period_id', sa.Integer(), sa.ForeignKey('close_periods.id'), nullable=False),
        sa.Column('run_id', sa.Integer(), sa.ForeignKey('close_runs.id'), nullable=False),
        sa.Column('account_id', sa.String(), nullable=False),
        sa.Column('account_name', sa.String(), nullable=True),
        sa.Column('reporting_line', sa.String(), nullable=True),
        sa.Column('section', sa.String(), nullable=True),
        sa.Column('actual', sa.Float(), nullable=False),
        sa.Column('budget', sa.Float(), nullable=False),
        sa.Column('prior', sa.Float(), nullable=False),
        sa.Column('variance', sa.Float(), nullable=False),
        sa.Column('variance_pct', sa.Float(), nullable=True),
        sa.Column('favourable', sa.Boolean(), nullable=True),
        sa.Column('material', sa.Boolean(), nullable=False),
        sa.Column('explanation', sa.Text(), nullable=True),
        sa.Column('nature', sa.String(), nullable=True),
        sa.Column('explained_by', sa.String(), nullable=True),
        sa.Column('evidence_json', sa.JSON(), nullable=True),
        sa.Column('owner_comment', sa.Text(), nullable=True),
        sa.Column('status', sa.String(), nullable=False),
        sa.Column('approved_by_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('approved_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    for col in ('id', 'org_id', 'period_id', 'run_id'):
        op.create_index(op.f(f'ix_close_variance_lines_{col}'), 'close_variance_lines', [col])


def downgrade() -> None:
    for table, cols in (
        ('close_variance_lines', ('id', 'org_id', 'period_id', 'run_id')),
        ('close_exceptions', ('id', 'org_id', 'period_id', 'run_id')),
        ('close_runs', ('id', 'org_id', 'period_id', 'created_at')),
        ('close_periods', ('id', 'org_id', 'data_source_id')),
    ):
        for col in cols:
            op.drop_index(op.f(f'ix_{table}_{col}'), table_name=table)
        op.drop_table(table)
