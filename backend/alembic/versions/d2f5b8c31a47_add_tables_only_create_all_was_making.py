"""add the tables only create_all was making: email OTPs, workflows, activity

Six models had no migration. They existed anyway, because `main.py` runs
SQLAlchemy's `create_all` at startup when CREATE_TABLES_ON_START is true -- the
default in cloud mode -- which quietly created them on first boot. So
`alembic upgrade head` produced 32 of the 39 tables the app needs, and nothing
complained.

That gap is only invisible while create_all runs. It bites in two places:

* A private/on-prem install. CREATE_TABLES_ON_START defaults to false when
  DEPLOYMENT_MODE=private, and private-deployment.md runs `migrate` as a
  release job. Email-OTP sign-in, the activity feed and every workflow table
  would simply not exist, failing at runtime rather than at boot.
* Any database whose role cannot create tables from the app process.

Not included: sample_sales_orders. It looks like the same kind of gap but is
not -- it is written imperatively by app/db/sample_sales.py::seed_sample_sales,
is demo content rather than schema, and is gated by SEED_SAMPLE_DATA (false for
a customer install). A migration that created it would put demo tables in
deployments that deliberately exclude them.

**Each table is created only if absent.** Every database that has booked a
boot with create_all already has all six, so an unconditional create_table
would fail with "table already exists" on Neon, on every dev machine, and on
the test databases. The inspector check makes this a no-op there and the real
thing on a fresh database -- which is the only place it has work to do.

Revision ID: d2f5b8c31a47
Revises: c3a81d6b4f70
Create Date: 2026-11-30 16:05:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd2f5b8c31a47'
down_revision: Union[str, Sequence[str], None] = 'c3a81d6b4f70'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _existing() -> set:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    """Upgrade schema."""
    existing = _existing()

    if 'email_otps' not in existing:
        op.create_table(
            'email_otps',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('email', sa.String(), nullable=False),
            # Only a salted hash of the code, never the code: a database leak
            # must not be replayable into a login.
            sa.Column('code_hash', sa.String(), nullable=False),
            sa.Column('expires_at', sa.DateTime(), nullable=False),
            sa.Column('attempts', sa.Integer(), nullable=False),
            sa.Column('consumed_at', sa.DateTime(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint('id'),
        )
        with op.batch_alter_table('email_otps', schema=None) as b:
            b.create_index(b.f('ix_email_otps_id'), ['id'], unique=False)
            b.create_index(b.f('ix_email_otps_email'), ['email'], unique=False)

    if 'workflows' not in existing:
        op.create_table(
            'workflows',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('org_id', sa.Integer(), nullable=False),
            sa.Column('created_by_user_id', sa.Integer(), nullable=True),
            sa.Column('name', sa.String(), nullable=False),
            sa.Column('description', sa.Text(), nullable=True),
            sa.Column('template_id', sa.String(), nullable=True),
            sa.Column('steps_json', sa.JSON(), nullable=False),
            sa.Column('trigger_json', sa.JSON(), nullable=False),
            sa.Column('settings_json', sa.JSON(), nullable=False),
            # sa.false(), not sa.text('0'): Postgres rejects an integer default
            # on a boolean column. See the note in d4e123456789.
            sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('tested_at', sa.DateTime(), nullable=True),
            sa.Column('tested_definition_hash', sa.String(), nullable=True),
            sa.Column('next_run_at', sa.DateTime(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=True),
            sa.Column('updated_at', sa.DateTime(), nullable=True),
            sa.ForeignKeyConstraint(['org_id'], ['organizations.id']),
            sa.ForeignKeyConstraint(['created_by_user_id'], ['users.id']),
            sa.PrimaryKeyConstraint('id'),
        )
        with op.batch_alter_table('workflows', schema=None) as b:
            b.create_index(b.f('ix_workflows_id'), ['id'], unique=False)
            b.create_index(b.f('ix_workflows_org_id'), ['org_id'], unique=False)

    if 'workflow_runs' not in existing:
        op.create_table(
            'workflow_runs',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('org_id', sa.Integer(), nullable=False),
            sa.Column('workflow_id', sa.Integer(), nullable=False),
            sa.Column('idempotency_key', sa.String(), nullable=False),
            sa.Column('trigger', sa.String(), nullable=False),
            sa.Column('is_test', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('triggered_by_user_id', sa.Integer(), nullable=True),
            sa.Column('status', sa.String(), nullable=False, server_default='queued'),
            sa.Column('status_detail', sa.Text(), nullable=True),
            sa.Column('period_json', sa.JSON(), nullable=True),
            sa.Column('definition_json', sa.JSON(), nullable=False),
            sa.Column('started_at', sa.DateTime(), nullable=True),
            sa.Column('finished_at', sa.DateTime(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=True),
            sa.ForeignKeyConstraint(['org_id'], ['organizations.id']),
            sa.ForeignKeyConstraint(['workflow_id'], ['workflows.id']),
            sa.ForeignKeyConstraint(['triggered_by_user_id'], ['users.id']),
            sa.PrimaryKeyConstraint('id'),
            # The duplicate-execution guard: a double-clicked Run, or a
            # schedule re-firing for a period already run, must resolve to the
            # existing run rather than start a second one.
            sa.UniqueConstraint('workflow_id', 'idempotency_key', name='uq_workflow_run_idempotency'),
        )
        with op.batch_alter_table('workflow_runs', schema=None) as b:
            b.create_index(b.f('ix_workflow_runs_id'), ['id'], unique=False)
            b.create_index(b.f('ix_workflow_runs_org_id'), ['org_id'], unique=False)
            b.create_index(b.f('ix_workflow_runs_workflow_id'), ['workflow_id'], unique=False)
            b.create_index(b.f('ix_workflow_runs_status'), ['status'], unique=False)
            b.create_index(b.f('ix_workflow_runs_created_at'), ['created_at'], unique=False)

    if 'workflow_step_runs' not in existing:
        op.create_table(
            'workflow_step_runs',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('run_id', sa.Integer(), nullable=False),
            sa.Column('step_key', sa.String(), nullable=False),
            sa.Column('position', sa.Integer(), nullable=False),
            sa.Column('name', sa.String(), nullable=False),
            sa.Column('capability', sa.String(), nullable=False),
            sa.Column('status', sa.String(), nullable=False, server_default='pending'),
            sa.Column('message', sa.Text(), nullable=True),
            sa.Column('attempts', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('retryable', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('inputs_json', sa.JSON(), nullable=True),
            sa.Column('outputs_json', sa.JSON(), nullable=True),
            # Provenance for everything the step read, so a figure in a run can
            # be traced back to the source and the moment it was retrieved.
            sa.Column('sources_json', sa.JSON(), nullable=True),
            sa.Column('error', sa.Text(), nullable=True),
            sa.Column('started_at', sa.DateTime(), nullable=True),
            sa.Column('finished_at', sa.DateTime(), nullable=True),
            sa.ForeignKeyConstraint(['run_id'], ['workflow_runs.id']),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('run_id', 'step_key', name='uq_step_run_key'),
        )
        with op.batch_alter_table('workflow_step_runs', schema=None) as b:
            b.create_index(b.f('ix_workflow_step_runs_id'), ['id'], unique=False)
            b.create_index(b.f('ix_workflow_step_runs_run_id'), ['run_id'], unique=False)

    if 'workflow_approvals' not in existing:
        op.create_table(
            'workflow_approvals',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('org_id', sa.Integer(), nullable=False),
            sa.Column('run_id', sa.Integer(), nullable=False),
            sa.Column('step_key', sa.String(), nullable=False),
            sa.Column('risk', sa.String(), nullable=False),
            sa.Column('summary', sa.Text(), nullable=False),
            sa.Column('preview_json', sa.JSON(), nullable=True),
            # The approved payload is hashed, so the action that executes is
            # provably the one the approver was shown.
            sa.Column('payload_hash', sa.String(), nullable=False),
            sa.Column('required_role', sa.String(), nullable=False, server_default='owner'),
            sa.Column('status', sa.String(), nullable=False, server_default='pending'),
            sa.Column('decided_by_user_id', sa.Integer(), nullable=True),
            sa.Column('decision_note', sa.Text(), nullable=True),
            sa.Column('requested_at', sa.DateTime(), nullable=False),
            sa.Column('decided_at', sa.DateTime(), nullable=True),
            sa.ForeignKeyConstraint(['org_id'], ['organizations.id']),
            sa.ForeignKeyConstraint(['run_id'], ['workflow_runs.id']),
            sa.ForeignKeyConstraint(['decided_by_user_id'], ['users.id']),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('run_id', 'step_key', name='uq_approval_step'),
        )
        with op.batch_alter_table('workflow_approvals', schema=None) as b:
            b.create_index(b.f('ix_workflow_approvals_id'), ['id'], unique=False)
            b.create_index(b.f('ix_workflow_approvals_org_id'), ['org_id'], unique=False)
            b.create_index(b.f('ix_workflow_approvals_run_id'), ['run_id'], unique=False)
            b.create_index(b.f('ix_workflow_approvals_status'), ['status'], unique=False)

    if 'activity_events' not in existing:
        op.create_table(
            'activity_events',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('org_id', sa.Integer(), nullable=False),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('event_type', sa.String(), nullable=False),
            sa.Column('actor_type', sa.String(), nullable=False),
            sa.Column('actor_user_id', sa.Integer(), nullable=True),
            # workflow_id, run_id and data_source_id are indexed but carry no
            # foreign key, matching the model: this trail is append-only and
            # must outlive the rows it refers to.
            sa.Column('workflow_id', sa.Integer(), nullable=True),
            sa.Column('run_id', sa.Integer(), nullable=True),
            sa.Column('step_key', sa.String(), nullable=True),
            sa.Column('data_source_id', sa.Integer(), nullable=True),
            sa.Column('connector_id', sa.String(), nullable=True),
            sa.Column('result', sa.String(), nullable=False),
            sa.Column('summary', sa.Text(), nullable=False),
            sa.Column('details_json', sa.JSON(), nullable=True),
            sa.ForeignKeyConstraint(['org_id'], ['organizations.id']),
            sa.ForeignKeyConstraint(['actor_user_id'], ['users.id']),
            sa.PrimaryKeyConstraint('id'),
        )
        with op.batch_alter_table('activity_events', schema=None) as b:
            b.create_index(b.f('ix_activity_events_id'), ['id'], unique=False)
            b.create_index(b.f('ix_activity_events_org_id'), ['org_id'], unique=False)
            b.create_index(b.f('ix_activity_events_created_at'), ['created_at'], unique=False)
            b.create_index(b.f('ix_activity_events_event_type'), ['event_type'], unique=False)
            b.create_index(b.f('ix_activity_events_workflow_id'), ['workflow_id'], unique=False)
            b.create_index(b.f('ix_activity_events_run_id'), ['run_id'], unique=False)
            b.create_index(b.f('ix_activity_events_data_source_id'), ['data_source_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema.

    These tables hold sign-in codes, the activity trail and workflow history,
    so dropping them loses data. Reverse dependency order, and only what is
    there -- on a database where create_all made them, a downgrade removes
    them anyway, which is the honest reading of "undo this revision".
    """
    existing = _existing()
    for table in ('activity_events', 'workflow_approvals', 'workflow_step_runs',
                  'workflow_runs', 'workflows', 'email_otps'):
        if table in existing:
            op.drop_table(table)
