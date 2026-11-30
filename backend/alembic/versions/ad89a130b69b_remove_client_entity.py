"""remove client entity

The per-client multi-tenancy layer (added in c7bd7603a6df, already applied in
production) is being removed — reverting to org-only scoping. This is a new
forward migration rather than an edit to c7bd7603a6df/be1609f53454, since
those are already applied live; rewriting deployed migration history would
desync any environment that already ran them.

Revision ID: ad89a130b69b
Revises: be1609f53454
Create Date: 2026-09-19 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'ad89a130b69b'
down_revision: Union[str, Sequence[str], None] = 'be1609f53454'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SCOPED_TABLES = ("data_sources", "datasets", "saved_analyses", "chat_messages")


def upgrade() -> None:
    """Upgrade schema."""
    for table in reversed(_SCOPED_TABLES):
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_constraint(batch_op.f(f'fk_{table}_client_id_clients'), type_='foreignkey')
            batch_op.drop_index(batch_op.f(f'ix_{table}_client_id'))
            batch_op.drop_column('client_id')

    with op.batch_alter_table('clients', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_clients_org_id'))
        batch_op.drop_index(batch_op.f('ix_clients_id'))

    op.drop_table('clients')


def downgrade() -> None:
    """Downgrade schema."""
    op.create_table(
        'clients',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('org_id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], ),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('clients', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_clients_id'), ['id'], unique=False)
        batch_op.create_index(batch_op.f('ix_clients_org_id'), ['org_id'], unique=False)

    for table in _SCOPED_TABLES:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.add_column(sa.Column('client_id', sa.Integer(), nullable=True))
            batch_op.create_index(batch_op.f(f'ix_{table}_client_id'), ['client_id'], unique=False)
            batch_op.create_foreign_key(
                batch_op.f(f'fk_{table}_client_id_clients'), 'clients', ['client_id'], ['id']
            )
