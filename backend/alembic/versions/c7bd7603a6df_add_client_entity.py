"""add client entity

Revision ID: c7bd7603a6df
Revises: f3e770b44aa8
Create Date: 2026-09-17 11:40:23.226502

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c7bd7603a6df'
down_revision: Union[str, Sequence[str], None] = 'f3e770b44aa8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SCOPED_TABLES = ("data_sources", "datasets", "saved_analyses", "chat_messages")


def upgrade() -> None:
    """Upgrade schema."""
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

    # Add client_id nullable first — existing rows have no value yet, and a
    # populated table can't take a NOT NULL column with no default in one step.
    for table in _SCOPED_TABLES:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.add_column(sa.Column('client_id', sa.Integer(), nullable=True))

    bind = op.get_bind()

    # One "Primary Client" per existing Organization, so pre-existing orgs and
    # their data keep working without requiring a manual client selection.
    bind.execute(sa.text(
        "INSERT INTO clients (org_id, name, created_at) "
        "SELECT id, 'Primary Client', created_at FROM organizations"
    ))

    for table in _SCOPED_TABLES:
        bind.execute(sa.text(
            f"UPDATE {table} SET client_id = ("
            f"SELECT c.id FROM clients c WHERE c.org_id = {table}.org_id"
            f") WHERE client_id IS NULL"
        ))

    for table in _SCOPED_TABLES:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.alter_column('client_id', nullable=False)
            batch_op.create_index(batch_op.f(f'ix_{table}_client_id'), ['client_id'], unique=False)
            batch_op.create_foreign_key(
                batch_op.f(f'fk_{table}_client_id_clients'), 'clients', ['client_id'], ['id']
            )


def downgrade() -> None:
    """Downgrade schema."""
    for table in reversed(_SCOPED_TABLES):
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_constraint(batch_op.f(f'fk_{table}_client_id_clients'), type_='foreignkey')
            batch_op.drop_index(batch_op.f(f'ix_{table}_client_id'))
            batch_op.drop_column('client_id')

    with op.batch_alter_table('clients', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_clients_org_id'))
        batch_op.drop_index(batch_op.f('ix_clients_id'))

    op.drop_table('clients')
