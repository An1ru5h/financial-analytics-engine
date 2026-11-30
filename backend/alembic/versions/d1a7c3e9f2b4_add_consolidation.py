"""add group consolidation: groups, entities, group chart, account mappings

Revision ID: d1a7c3e9f2b4
Revises: c9d2e7f4a1b6
Create Date: 2026-11-25 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd1a7c3e9f2b4'
down_revision: Union[str, Sequence[str], None] = 'c9d2e7f4a1b6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_FK = sa.ForeignKey

_INDEXES = {
    'consolidation_groups': ('id', 'org_id'),
    'group_entities': ('id', 'org_id', 'group_id', 'data_source_id'),
    'group_accounts': ('id', 'org_id', 'group_id'),
    'account_mappings': ('id', 'org_id', 'entity_id'),
    'fx_rates': ('id', 'org_id', 'group_id'),
    'consolidation_runs': ('id', 'org_id', 'group_id'),
    'elimination_entries': ('id', 'org_id', 'run_id'),
    'audit_chain': ('id', 'org_id'),
}


def upgrade() -> None:
    op.create_table(
        'consolidation_groups',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('org_id', sa.Integer(), _FK('organizations.id'), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('presentation_currency', sa.String(), nullable=False),
        sa.Column('created_by_user_id', sa.Integer(), _FK('users.id')),
        sa.Column('created_at', sa.DateTime()),
    )
    op.create_table(
        'group_entities',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('org_id', sa.Integer(), _FK('organizations.id'), nullable=False),
        sa.Column('group_id', sa.Integer(), _FK('consolidation_groups.id'), nullable=False),
        sa.Column('code', sa.String(), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('country', sa.String()),
        sa.Column('functional_currency', sa.String(), nullable=False),
        sa.Column('parent_entity_id', sa.Integer(), _FK('group_entities.id')),
        sa.Column('ownership_pct', sa.Float(), nullable=False),
        sa.Column('method', sa.String(), nullable=False),
        sa.Column('data_source_id', sa.Integer(), _FK('data_sources.id')),
        sa.Column('created_at', sa.DateTime()),
        sa.UniqueConstraint('group_id', 'code', name='uq_group_entity_code'),
    )
    op.create_table(
        'group_accounts',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('org_id', sa.Integer(), _FK('organizations.id'), nullable=False),
        sa.Column('group_id', sa.Integer(), _FK('consolidation_groups.id'), nullable=False),
        sa.Column('code', sa.String(), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('account_type', sa.String(), nullable=False),
        sa.Column('fx_method', sa.String()),
        sa.Column('is_intercompany', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime()),
        sa.UniqueConstraint('group_id', 'code', name='uq_group_account_code'),
    )
    op.create_table(
        'account_mappings',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('org_id', sa.Integer(), _FK('organizations.id'), nullable=False),
        sa.Column('entity_id', sa.Integer(), _FK('group_entities.id'), nullable=False),
        sa.Column('source_account_id', sa.String(), nullable=False),
        sa.Column('source_account_name', sa.String()),
        sa.Column('source_account_type', sa.String()),
        sa.Column('group_account_id', sa.Integer(), _FK('group_accounts.id')),
        sa.Column('counterparty_entity_id', sa.Integer(), _FK('group_entities.id')),
        sa.Column('status', sa.String(), nullable=False),
        sa.Column('suggested_by', sa.String(), nullable=False),
        sa.Column('confidence', sa.Float()),
        sa.Column('reason', sa.Text()),
        sa.Column('updated_by_user_id', sa.Integer(), _FK('users.id')),
        sa.Column('approved_by_user_id', sa.Integer(), _FK('users.id')),
        sa.Column('approved_at', sa.DateTime()),
        sa.Column('created_at', sa.DateTime()),
        sa.Column('updated_at', sa.DateTime()),
        sa.UniqueConstraint('entity_id', 'source_account_id', name='uq_account_mapping'),
    )
    op.create_table(
        'fx_rates',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('org_id', sa.Integer(), _FK('organizations.id'), nullable=False),
        sa.Column('group_id', sa.Integer(), _FK('consolidation_groups.id'), nullable=False),
        sa.Column('month', sa.String(), nullable=False),
        sa.Column('currency', sa.String(), nullable=False),
        sa.Column('closing_rate', sa.Float(), nullable=False),
        sa.Column('average_rate', sa.Float(), nullable=False),
        sa.Column('historical_rate', sa.Float()),
        sa.Column('source', sa.String()),
        sa.Column('updated_by_user_id', sa.Integer(), _FK('users.id')),
        sa.Column('updated_at', sa.DateTime()),
        sa.UniqueConstraint('group_id', 'month', 'currency', name='uq_fx_rate'),
    )
    op.create_table(
        'consolidation_runs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('org_id', sa.Integer(), _FK('organizations.id'), nullable=False),
        sa.Column('group_id', sa.Integer(), _FK('consolidation_groups.id'), nullable=False),
        sa.Column('month', sa.String(), nullable=False),
        sa.Column('status', sa.String(), nullable=False),
        sa.Column('result_json', sa.JSON(), nullable=False),
        sa.Column('snapshot_hash', sa.String()),
        sa.Column('run_by_user_id', sa.Integer(), _FK('users.id')),
        sa.Column('approved_by_user_id', sa.Integer(), _FK('users.id')),
        sa.Column('approved_at', sa.DateTime()),
        sa.Column('created_at', sa.DateTime()),
    )
    op.create_table(
        'elimination_entries',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('org_id', sa.Integer(), _FK('organizations.id'), nullable=False),
        sa.Column('run_id', sa.Integer(), _FK('consolidation_runs.id'), nullable=False),
        sa.Column('kind', sa.String(), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('lines_json', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(), nullable=False),
        sa.Column('decided_by_user_id', sa.Integer(), _FK('users.id')),
        sa.Column('decided_at', sa.DateTime()),
        sa.Column('note', sa.Text()),
    )
    op.create_table(
        'audit_chain',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('org_id', sa.Integer(), _FK('organizations.id'), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('event_type', sa.String(), nullable=False),
        sa.Column('actor_user_id', sa.Integer(), _FK('users.id')),
        sa.Column('payload_json', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.String(), nullable=False),
        sa.Column('prev_hash', sa.String(), nullable=False),
        sa.Column('hash', sa.String(), nullable=False),
        sa.UniqueConstraint('org_id', 'seq', name='uq_audit_chain_seq'),
    )
    for table, cols in _INDEXES.items():
        for col in cols:
            op.create_index(op.f(f'ix_{table}_{col}'), table, [col])


def downgrade() -> None:
    for table in reversed(list(_INDEXES)):
        for col in reversed(_INDEXES[table]):
            op.drop_index(op.f(f'ix_{table}_{col}'), table_name=table)
        op.drop_table(table)
