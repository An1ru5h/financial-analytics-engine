"""add api keys for the public API

Revision ID: c9d2e7f4a1b6
Revises: b8e4f0a1c2d3
Create Date: 2026-11-22 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c9d2e7f4a1b6'
down_revision: Union[str, Sequence[str], None] = 'b8e4f0a1c2d3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'api_keys',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('org_id', sa.Integer(), sa.ForeignKey('organizations.id'), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('prefix', sa.String(), nullable=False),
        sa.Column('secret_hash', sa.String(), nullable=False),
        sa.Column('scopes', sa.JSON(), nullable=False),
        sa.Column('created_by_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('expires_at', sa.DateTime(), nullable=True),
        sa.Column('last_used_at', sa.DateTime(), nullable=True),
        sa.Column('revoked_at', sa.DateTime(), nullable=True),
        sa.Column('revoked_by_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('secret_hash', name='uq_api_keys_secret_hash'),
    )
    for col in ('id', 'org_id', 'prefix'):
        op.create_index(op.f(f'ix_api_keys_{col}'), 'api_keys', [col])


def downgrade() -> None:
    for col in ('prefix', 'org_id', 'id'):
        op.drop_index(op.f(f'ix_api_keys_{col}'), table_name='api_keys')
    op.drop_table('api_keys')
