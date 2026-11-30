"""consolidation: investment cost, account roles, entity-scoped access

Revision ID: e6b2f9a4c1d7
Revises: d1a7c3e9f2b4
Create Date: 2026-11-25 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e6b2f9a4c1d7'
down_revision: Union[str, Sequence[str], None] = 'd1a7c3e9f2b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('group_entities') as b:
        b.add_column(sa.Column('investment_cost', sa.Float(), nullable=True))
    with op.batch_alter_table('group_accounts') as b:
        b.add_column(sa.Column('role', sa.String(), nullable=True))
    op.create_table(
        'entity_access',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('org_id', sa.Integer(), sa.ForeignKey('organizations.id'), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('entity_code', sa.String(), nullable=False),
        sa.Column('source', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime()),
        sa.UniqueConstraint('user_id', 'entity_code', name='uq_entity_access'),
    )
    for col in ('id', 'org_id', 'user_id'):
        op.create_index(op.f(f'ix_entity_access_{col}'), 'entity_access', [col])


def downgrade() -> None:
    for col in ('user_id', 'org_id', 'id'):
        op.drop_index(op.f(f'ix_entity_access_{col}'), table_name='entity_access')
    op.drop_table('entity_access')
    with op.batch_alter_table('group_accounts') as b:
        b.drop_column('role')
    with op.batch_alter_table('group_entities') as b:
        b.drop_column('investment_cost')
