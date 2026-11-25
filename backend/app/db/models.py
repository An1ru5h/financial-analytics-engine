from datetime import datetime

from sqlalchemy import (
    Column,
    Integer,
    String,
    Float,
    Date,
    DateTime,
    Text,
    JSON,
    Boolean,
    ForeignKey,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.db.base import Base


# ---------------------------------------------------------------------------
# Sample financial dataset (the built-in "Sample Data" source).
# Kept for backwards compatibility and as an always-available fallback.
# ---------------------------------------------------------------------------
class Transaction(Base):
    __tablename__ = "transactions"

    id = Column(Integer, primary_key=True, index=True)
    date = Column(Date, nullable=False)
    account = Column(String, index=True, nullable=False)
    department = Column(String, index=True, nullable=False)
    category = Column(String, index=True, nullable=False)
    region = Column(String, index=True, nullable=False)
    vendor = Column(String, index=True, nullable=False)
    amount = Column(Float, nullable=False)
    currency = Column(String, default="USD")


class Budget(Base):
    __tablename__ = "budgets"

    id = Column(Integer, primary_key=True, index=True)
    period_start = Column(Date, nullable=False)
    period_end = Column(Date, nullable=False)
    account = Column(String, index=True, nullable=False)
    department = Column(String, index=True, nullable=False)
    category = Column(String, index=True, nullable=False)
    region = Column(String, index=True, nullable=False)
    budget_amount = Column(Float, nullable=False)
    currency = Column(String, default="USD")


# ---------------------------------------------------------------------------
# Platform metadata: tenancy, data sources, semantic layer, history.
# ---------------------------------------------------------------------------
class Organization(Base):
    __tablename__ = "organizations"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    users = relationship("User", back_populates="organization")
    data_sources = relationship("DataSource", back_populates="organization")


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    firebase_uid = Column(String, unique=True, index=True, nullable=False)
    email = Column(String, index=True)
    name = Column(String)
    role = Column(String, default="owner")
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    organization = relationship("Organization", back_populates="users")


class OrganizationInvite(Base):
    """A pending invitation for a second seat to join an existing Organization."""

    __tablename__ = "organization_invites"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    email = Column(String, index=True, nullable=False)
    token = Column(String, unique=True, index=True, nullable=False)
    role = Column(String, default="member")
    invited_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    expires_at = Column(DateTime, nullable=False)
    accepted_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class EmailOtp(Base):
    """A single-use, short-lived sign-in code emailed to a user.

    The code itself is never stored — only a salted hash — so a database leak
    cannot be replayed into a login. Rows are consumed on success and pruned on
    the next request for the same address.
    """

    __tablename__ = "email_otps"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, index=True, nullable=False)
    code_hash = Column(String, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    attempts = Column(Integer, default=0, nullable=False)
    consumed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class DataSource(Base):
    __tablename__ = "data_sources"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    # postgres | mysql | sample | file
    kind = Column(String, nullable=False)
    # Non-secret connection info: {host, port, database, username, sslmode, ...}
    config_json = Column(JSON, default=dict)
    # Fernet-encrypted secret (password / key). Never serialised to clients.
    secret_ciphertext = Column(Text)
    status = Column(String, default="unverified")  # unverified | connected | error
    status_detail = Column(String)
    last_tested_at = Column(DateTime)
    # Writes (POST /api/datasets/{id}/write) are refused unless this is set --
    # an explicit opt-in, separate from "connected", since a customer source
    # being queryable doesn't imply consent for Sidwell to write into it.
    write_enabled = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    organization = relationship("Organization", back_populates="data_sources")
    datasets = relationship("Dataset", back_populates="data_source", cascade="all, delete-orphan")
    scheduled_pull = relationship(
        "ScheduledPull", back_populates="data_source", uselist=False, cascade="all, delete-orphan"
    )


class Dataset(Base):
    __tablename__ = "datasets"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    data_source_id = Column(Integer, ForeignKey("data_sources.id"), nullable=False, index=True)
    physical_name = Column(String, nullable=False)  # table / view / file identifier
    display_name = Column(String, nullable=False)
    kind = Column(String, default="table")  # table | view | file
    schema_snapshot_json = Column(JSON, default=dict)  # raw introspection result
    created_at = Column(DateTime, default=datetime.utcnow)

    data_source = relationship("DataSource", back_populates="datasets")
    fields = relationship("Field", back_populates="dataset", cascade="all, delete-orphan")


class Field(Base):
    __tablename__ = "fields"
    __table_args__ = (UniqueConstraint("dataset_id", "name", name="uq_field_dataset_name"),)

    id = Column(Integer, primary_key=True, index=True)
    dataset_id = Column(Integer, ForeignKey("datasets.id"), nullable=False, index=True)
    name = Column(String, nullable=False)  # physical column name
    data_type = Column(String)  # normalised: string | number | date | boolean
    # dimension | measure | date | identifier | target | ignore
    semantic_role = Column(String, default="dimension")
    display_name = Column(String)
    description = Column(String)

    dataset = relationship("Dataset", back_populates="fields")


class SavedAnalysis(Base):
    __tablename__ = "saved_analyses"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    dataset_id = Column(Integer, ForeignKey("datasets.id"))
    question = Column(Text, nullable=False)
    plan_json = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.utcnow)


class ChatMessageRow(Base):
    __tablename__ = "chat_messages"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    session_id = Column(String, index=True, default="default")
    role = Column(String, nullable=False)  # user | assistant
    content = Column(Text)
    payload_json = Column(JSON)  # data / plan / audit_metadata for assistant turns
    created_at = Column(DateTime, default=datetime.utcnow)


class ScheduledPull(Base):
    """A recurring read-only sync of one table from a customer DataSource into
    a staging table in the app-state DB. See app/tasks/scheduler.py (the
    APScheduler wiring) and app/tasks/pull.py (the actual pull logic).

    One row per DataSource -- scheduling a second table on the same source
    replaces which table this row pulls rather than adding a second row.
    """

    __tablename__ = "scheduled_pulls"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    data_source_id = Column(
        Integer, ForeignKey("data_sources.id"), nullable=False, unique=True, index=True
    )
    table_name = Column(String, nullable=False)  # table/view on the source to pull
    frequency = Column(String, nullable=False)  # hourly | daily | weekly
    is_active = Column(Boolean, default=True, nullable=False)

    last_run = Column(DateTime)
    last_status = Column(String)  # success | error
    last_error = Column(Text)
    next_run = Column(DateTime)
    # Consecutive failed runs; reset to 0 on success or when the schedule is
    # edited. The job auto-pauses (is_active=False) past a threshold rather
    # than retrying a permanently broken source forever -- see run_pull().
    consecutive_failures = Column(Integer, default=0, nullable=False)

    # Physical staging table this schedule writes into, once it has run
    # successfully at least once (app.ingestion.loader.sanitize_identifier'd).
    staging_table_name = Column(String)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    data_source = relationship("DataSource", back_populates="scheduled_pull")


class WriteAuditLog(Base):
    """One row per write attempt through POST /api/datasets/{id}/write --
    success or failure, so this is a record of what was attempted, not just
    what landed. See app/api/writes.py."""

    __tablename__ = "write_audit_log"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    dataset_id = Column(Integer, ForeignKey("datasets.id"), nullable=False, index=True)
    data_source_id = Column(Integer, ForeignKey("data_sources.id"), nullable=False, index=True)
    table_name = Column(String, nullable=False)
    mode = Column(String, nullable=False)  # append | upsert | replace
    row_count = Column(Integer, nullable=False)
    status = Column(String, nullable=False)  # success | error
    error_message = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class Conversation(Base):
    """Chat conversation session metadata supporting rename, archive, and deletion."""
    __tablename__ = "conversations"

    id = Column(String, primary_key=True, index=True)  # session_id UUID string
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    title = Column(String, nullable=False, default="New Analysis")
    is_archived = Column(Boolean, default=False, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, index=True)


# ---------------------------------------------------------------------------
# Workflows: multi-step financial automations over connected systems.
# See app/workflows/ for the engine; these rows are its durable state, so a
# run survives a restart and every step's inputs/outputs stay inspectable.
# ---------------------------------------------------------------------------
class Workflow(Base):
    """A saved, configurable automation (usually instantiated from a template)."""

    __tablename__ = "workflows"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    created_by_user_id = Column(Integer, ForeignKey("users.id"))
    name = Column(String, nullable=False)
    description = Column(Text)
    template_id = Column(String)  # app.workflows.templates id it was built from, if any
    # Ordered step definitions: [{key, capability, name, params, depends_on, when, ...}]
    steps_json = Column(JSON, nullable=False, default=list)
    # {"type": "manual"} | {"type": "schedule", "frequency": "monthly", "day": 3, "hour": 6}
    # | {"type": "source_synced", "data_source_id": 12}
    trigger_json = Column(JSON, nullable=False, default=dict)
    # {"period": "previous_month", "timezone": "UTC", "approver_role": "owner", ...}
    settings_json = Column(JSON, nullable=False, default=dict)
    # Disabled workflows can be tested and run by hand but never fire on their own.
    enabled = Column(Boolean, default=False, nullable=False)
    # Set by the last successful dry run (POST /test) against the current definition;
    # cleared whenever the definition changes. Enabling requires it.
    tested_at = Column(DateTime)
    tested_definition_hash = Column(String)
    next_run_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    runs = relationship("WorkflowRun", back_populates="workflow", cascade="all, delete-orphan")


class WorkflowRun(Base):
    """One execution of a Workflow. The definition is snapshotted so editing a
    workflow never changes what an in-flight or historical run did."""

    __tablename__ = "workflow_runs"
    __table_args__ = (
        # The duplicate-execution guard: a second request for the same
        # (workflow, key) -- a double-clicked Run, a re-fired schedule for a
        # period already run -- resolves to the existing run, not a new one.
        UniqueConstraint("workflow_id", "idempotency_key", name="uq_workflow_run_idempotency"),
    )

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    workflow_id = Column(Integer, ForeignKey("workflows.id"), nullable=False, index=True)
    idempotency_key = Column(String, nullable=False)
    trigger = Column(String, nullable=False)  # manual | schedule | source_synced | test
    is_test = Column(Boolean, default=False, nullable=False)  # dry run: actions never execute
    triggered_by_user_id = Column(Integer, ForeignKey("users.id"))
    # queued | running | awaiting_approval | succeeded | failed | cancelled
    status = Column(String, nullable=False, default="queued", index=True)
    status_detail = Column(Text)
    period_json = Column(JSON)  # {"label": "2026-09", "start": "...", "end": "...", "timezone": "..."}
    definition_json = Column(JSON, nullable=False)  # snapshot of steps + settings
    started_at = Column(DateTime)
    finished_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    workflow = relationship("Workflow", back_populates="runs")
    steps = relationship(
        "WorkflowStepRun", back_populates="run", cascade="all, delete-orphan",
        order_by="WorkflowStepRun.position",
    )


class WorkflowStepRun(Base):
    __tablename__ = "workflow_step_runs"
    __table_args__ = (UniqueConstraint("run_id", "step_key", name="uq_step_run_key"),)

    id = Column(Integer, primary_key=True, index=True)
    run_id = Column(Integer, ForeignKey("workflow_runs.id"), nullable=False, index=True)
    step_key = Column(String, nullable=False)
    position = Column(Integer, nullable=False)
    name = Column(String, nullable=False)
    capability = Column(String, nullable=False)
    # pending | running | succeeded | failed | awaiting_approval | approved
    # | rejected | skipped | outcome_unknown
    status = Column(String, nullable=False, default="pending")
    message = Column(Text)  # one human-readable line for the UI
    attempts = Column(Integer, default=0, nullable=False)
    retryable = Column(Boolean, default=False, nullable=False)
    inputs_json = Column(JSON)
    outputs_json = Column(JSON)
    # Provenance for every piece of data the step read:
    # [{data_source_id, connector, source_name, dataset, retrieved_at, execution_mode, trace_id}]
    sources_json = Column(JSON)
    error = Column(Text)
    started_at = Column(DateTime)
    finished_at = Column(DateTime)

    run = relationship("WorkflowRun", back_populates="steps")


class WorkflowApproval(Base):
    """A human decision gate in front of one consequential step. The approved
    payload is hashed so the action that executes is provably the one shown."""

    __tablename__ = "workflow_approvals"
    __table_args__ = (UniqueConstraint("run_id", "step_key", name="uq_approval_step"),)

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("workflow_runs.id"), nullable=False, index=True)
    step_key = Column(String, nullable=False)
    risk = Column(String, nullable=False)  # low | medium | high
    summary = Column(Text, nullable=False)
    preview_json = Column(JSON)  # exactly what will be sent / written
    payload_hash = Column(String, nullable=False)
    required_role = Column(String, nullable=False, default="owner")  # owner | member
    status = Column(String, nullable=False, default="pending", index=True)  # pending | approved | rejected
    decided_by_user_id = Column(Integer, ForeignKey("users.id"))
    decision_note = Column(Text)
    requested_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    decided_at = Column(DateTime)


class ActivityEvent(Base):
    """Append-only audit trail across connectors and workflows. `actor` says
    who did it: Sidwell itself, a named user, or the system scheduler."""

    __tablename__ = "activity_events"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    # data_retrieved | analysis_completed | report_generated | sync_completed | sync_failed
    # | approval_requested | approval_granted | approval_rejected | action_executed
    # | step_failed | step_retried | run_started | run_completed | run_failed
    # | connector_connected | connector_disconnected | connector_auth_required
    event_type = Column(String, nullable=False, index=True)
    actor_type = Column(String, nullable=False)  # sidwell | user | system
    actor_user_id = Column(Integer, ForeignKey("users.id"))
    workflow_id = Column(Integer, index=True)
    run_id = Column(Integer, index=True)
    step_key = Column(String)
    data_source_id = Column(Integer, index=True)
    connector_id = Column(String)
    result = Column(String, nullable=False)  # success | failure | pending | info
    summary = Column(Text, nullable=False)
    details_json = Column(JSON)


# ---------------------------------------------------------------------------
# Month-end close (the PoC in v1/PROBLEM.md): collect -> match -> prove ->
# explain -> approve, for one month of one ledger source. See app/close/.
# ---------------------------------------------------------------------------
class ClosePeriod(Base):
    """One month being closed on one ledger source."""

    __tablename__ = "close_periods"
    __table_args__ = (UniqueConstraint("org_id", "data_source_id", "month", name="uq_close_period"),)

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    data_source_id = Column(Integer, ForeignKey("data_sources.id"), nullable=False, index=True)
    month = Column(String, nullable=False)  # YYYY-MM
    status = Column(String, nullable=False, default="open")  # open | approved
    # A variance or break is material at max(materiality_abs, materiality_pct * |budget|).
    materiality_abs = Column(Float, nullable=False, default=500.0)
    materiality_pct = Column(Float, nullable=False, default=0.10)
    # Inputs that don't come from the ledger (bank statement, budget), pinned so
    # every re-run of the period compares against the same file.
    inputs_json = Column(JSON, nullable=False, default=dict)
    approved_by_user_id = Column(Integer, ForeignKey("users.id"))
    approved_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class CloseRun(Base):
    """One execution of the close for a period: the data it read (snapshot)
    and everything computed from it (checks, reconciliation)."""

    __tablename__ = "close_runs"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    period_id = Column(Integer, ForeignKey("close_periods.id"), nullable=False, index=True)
    created_by_user_id = Column(Integer, ForeignKey("users.id"))
    status = Column(String, nullable=False, default="running")  # running | succeeded | failed
    error = Column(Text)
    snapshot_json = Column(JSON)  # exactly what was read from each source
    snapshot_hash = Column(String)  # sha256 of snapshot_json, for the evidence pack
    results_json = Column(JSON)  # tie-out checks, bank reconciliation, summary
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    finished_at = Column(DateTime)


class CloseException(Base):
    """Something that doesn't tie or doesn't match, sized against materiality.
    `key` identifies the same item across runs so a decision carries forward."""

    __tablename__ = "close_exceptions"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    period_id = Column(Integer, ForeignKey("close_periods.id"), nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("close_runs.id"), nullable=False, index=True)
    key = Column(String, nullable=False)
    # tie_out | not_in_books | outstanding | unmapped
    kind = Column(String, nullable=False)
    title = Column(String, nullable=False)
    detail = Column(Text)
    amount = Column(Float)
    material = Column(Boolean, nullable=False, default=False)
    status = Column(String, nullable=False, default="open")  # open | known_item | resolved
    note = Column(Text)
    source_json = Column(JSON)
    decided_by_user_id = Column(Integer, ForeignKey("users.id"))
    decided_at = Column(DateTime)


class CloseVarianceLine(Base):
    """One P&L account's actual vs budget and prior month, with its
    explanation, the postings it was based on, and its review state."""

    __tablename__ = "close_variance_lines"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    period_id = Column(Integer, ForeignKey("close_periods.id"), nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("close_runs.id"), nullable=False, index=True)
    account_id = Column(String, nullable=False)
    account_name = Column(String)
    reporting_line = Column(String)
    section = Column(String)
    actual = Column(Float, nullable=False, default=0.0)
    budget = Column(Float, nullable=False, default=0.0)
    prior = Column(Float, nullable=False, default=0.0)
    variance = Column(Float, nullable=False, default=0.0)
    variance_pct = Column(Float)
    favourable = Column(Boolean)
    material = Column(Boolean, nullable=False, default=False)
    explanation = Column(Text)
    nature = Column(String)  # one-off | recurring | timing | unclear
    explained_by = Column(String)  # ai | code | none
    evidence_json = Column(JSON)  # postings, counterparty drivers, cited txn ids
    owner_comment = Column(Text)
    status = Column(String, nullable=False, default="draft")  # draft | approved
    approved_by_user_id = Column(Integer, ForeignKey("users.id"))
    approved_at = Column(DateTime)


class LedgerFile(Base):
    """A customer's own ledger export, for closing on an ERP Sidwell has no
    connector for yet (DataSource.kind == "ledger_file"). One row per trial
    balance month end, and one per month of GL detail; a new upload for the
    same month replaces the old one."""

    __tablename__ = "ledger_files"
    __table_args__ = (UniqueConstraint("data_source_id", "kind", "month", name="uq_ledger_file_month"),)

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    data_source_id = Column(Integer, ForeignKey("data_sources.id"), nullable=False, index=True)
    kind = Column(String, nullable=False)  # trial_balance | gl_detail
    month = Column(String, nullable=False)  # YYYY-MM: the TB's month end, or the GL lines' month
    filename = Column(String, nullable=False)
    sha256 = Column(String, nullable=False)
    row_count = Column(Integer, nullable=False, default=0)
    rows_json = Column(JSON, nullable=False)  # TB: accounts with balances; GL: posting lines
    uploaded_by_user_id = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=datetime.utcnow)


class ClosePolicy(Base):
    """An organisation's close controls. Kept in its own table (one row per
    org, created on first change) rather than as columns on Organization."""

    __tablename__ = "close_policies"

    org_id = Column(Integer, ForeignKey("organizations.id"), primary_key=True)
    # The person who ran the close can't approve it or its variance lines.
    require_separate_approver = Column(Boolean, nullable=False, default=True)
    reason = Column(Text)  # why it was turned off, shown in the evidence pack
    updated_by_user_id = Column(Integer, ForeignKey("users.id"))
    updated_at = Column(DateTime, default=datetime.utcnow)


class ApiKey(Base):
    """A key for Sidwell's public API (/v1), owned by an organisation.

    Only a SHA-256 hash of the secret is stored; the secret is shown once, when
    the key is created. `prefix` (the first characters) identifies a key in
    lists and logs without revealing it. A key acts with the permissions of the
    person who created it, limited to its scopes, and stops working when that
    person leaves the organisation or the key is revoked or expires."""

    __tablename__ = "api_keys"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    prefix = Column(String, nullable=False, index=True)
    secret_hash = Column(String, nullable=False, unique=True)
    scopes = Column(JSON, nullable=False)
    created_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime)
    last_used_at = Column(DateTime)
    revoked_at = Column(DateTime)
    revoked_by_user_id = Column(Integer, ForeignKey("users.id"))

