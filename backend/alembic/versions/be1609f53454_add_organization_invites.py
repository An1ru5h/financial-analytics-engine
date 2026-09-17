"""add organization invites

Revision ID: be1609f53454
Revises: c7bd7603a6df
Create Date: 2026-09-17 11:40:23.911528

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'be1609f53454'
down_revision: Union[str, Sequence[str], None] = 'c7bd7603a6df'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'organization_invites',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('org_id', sa.Integer(), nullable=False),
        sa.Column('email', sa.String(), nullable=False),
        sa.Column('token', sa.String(), nullable=False),
        sa.Column('role', sa.String(), nullable=True),
        sa.Column('invited_by_user_id', sa.Integer(), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('accepted_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], ),
        sa.ForeignKeyConstraint(['invited_by_user_id'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('organization_invites', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_organization_invites_id'), ['id'], unique=False)
        batch_op.create_index(batch_op.f('ix_organization_invites_org_id'), ['org_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_organization_invites_email'), ['email'], unique=False)
        batch_op.create_index(batch_op.f('ix_organization_invites_token'), ['token'], unique=True)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('organization_invites', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_organization_invites_token'))
        batch_op.drop_index(batch_op.f('ix_organization_invites_email'))
        batch_op.drop_index(batch_op.f('ix_organization_invites_org_id'))
        batch_op.drop_index(batch_op.f('ix_organization_invites_id'))

    op.drop_table('organization_invites')
