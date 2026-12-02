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
    Index,
    UniqueConstraint,
    text,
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


class Headcount(Base):
    """Monthly headcount snapshot per department and region."""

    __tablename__ = "headcount"

    id = Column(Integer, primary_key=True, index=True)
    period_start = Column(Date, nullable=False, index=True)
    period_end = Column(Date, nullable=False)
    department = Column(String, index=True, nullable=False)
    region = Column(String, index=True, nullable=False)
    headcount = Column(Integer, nullable=False)
    avg_fully_loaded_cost = Column(Float, nullable=False)  # monthly, USD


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

    # An org may hold any number of real sources but exactly one built-in
    # sample source. Enforced here because ensure_sample_source() reads then
    # inserts, and concurrent page loads raced it into creating duplicates.
    __table_args__ = (
        Index("uq_data_sources_one_sample_per_org", "org_id", unique=True,
              sqlite_where=text("kind = 'sample'"),
              postgresql_where=text("kind = 'sample'")),
    )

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

    # One row per physical table within a source: the same table registered
    # twice is a duplicate, not a second dataset.
    __table_args__ = (
        UniqueConstraint("data_source_id", "physical_name",
                         name="uq_datasets_source_physical"),
    )

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    data_source_id = Column(Integer, ForeignKey("data_sources.id"), nullable=False, index=True)
    physical_name = Column(String, nullable=False)  # table / view / file identifier
    display_name = Column(String, nullable=False)
    kind = Column(String, default="table")  # table | view | file
    schema_snapshot_json = Column(JSON, default=dict)  # raw introspection result
    # When a scheduled pull last replaced this dataset's rows, and how many it
    # wrote. Set only for kind == "staging": a live table is read at query
    # time, so its data is as of the query, not as of a pull. Null therefore
    # means "not refreshed on a schedule", never "unknown age".
    last_refreshed_at = Column(DateTime)
    row_count = Column(Integer)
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
    # [{phase, status, started_at, finished_at, detail}] appended as each phase
    # finishes, on its own session, so a poller can watch a run in flight.
    # Only phases that actually ran appear; an unreached phase is absent.
    progress_json = Column(JSON)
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


# ---------------------------------------------------------------------------
# Group consolidation: several legal entities (each closing on its own ledger
# source) rolled up into one group in a presentation currency.
# ---------------------------------------------------------------------------
class ConsolidationGroup(Base):
    """A group of entities consolidated together, e.g. an AU parent with India,
    UAE and NZ subsidiaries."""

    __tablename__ = "consolidation_groups"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    presentation_currency = Column(String, nullable=False)  # ISO code the group reports in
    created_by_user_id = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=datetime.utcnow)

    entities = relationship("GroupEntity", back_populates="group", cascade="all, delete-orphan")
    accounts = relationship("GroupAccount", back_populates="group", cascade="all, delete-orphan")


class GroupEntity(Base):
    """One legal entity in a group, whose books come from a ledger DataSource.
    parent_entity_id is null for the top parent; ownership_pct is the parent's
    direct holding."""

    __tablename__ = "group_entities"
    __table_args__ = (UniqueConstraint("group_id", "code", name="uq_group_entity_code"),)

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    group_id = Column(Integer, ForeignKey("consolidation_groups.id"), nullable=False, index=True)
    code = Column(String, nullable=False)  # short id used in intercompany matching, e.g. "AU01"
    name = Column(String, nullable=False)
    country = Column(String)
    functional_currency = Column(String, nullable=False)
    parent_entity_id = Column(Integer, ForeignKey("group_entities.id"))
    ownership_pct = Column(Float, nullable=False, default=100.0)
    method = Column(String, nullable=False, default="full")  # full | equity | excluded
    data_source_id = Column(Integer, ForeignKey("data_sources.id"), index=True)
    # The parent's cost of investment in this entity, in the presentation currency.
    investment_cost = Column(Float)
    created_at = Column(DateTime, default=datetime.utcnow)

    group = relationship("ConsolidationGroup", back_populates="entities")


class GroupAccount(Base):
    """An account on the group's own chart, which every entity's accounts map to."""

    __tablename__ = "group_accounts"
    __table_args__ = (UniqueConstraint("group_id", "code", name="uq_group_account_code"),)

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    group_id = Column(Integer, ForeignKey("consolidation_groups.id"), nullable=False, index=True)
    code = Column(String, nullable=False)
    name = Column(String, nullable=False)
    account_type = Column(String, nullable=False)  # one of posting_ledger.TYPES
    # Rate used to translate into the presentation currency. Blank means the
    # default for the type: closing for balance sheet, average for P&L,
    # historical for equity.
    fx_method = Column(String)  # closing | average | historical
    is_intercompany = Column(Boolean, nullable=False, default=False)
    # What the consolidation does with it: investment | share_capital. Blank
    # means the name decides ("Investment in subsidiaries", "Share capital").
    role = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)

    group = relationship("ConsolidationGroup", back_populates="accounts")


class EntityAccess(Base):
    """Which entities a user may see in consolidation. A user with no rows sees
    every entity (a CFO or group controller); a user with rows sees only those
    (an India controller sees IN01). In SSO deployments the rows are synced
    from directory groups at each sign-in."""

    __tablename__ = "entity_access"
    __table_args__ = (UniqueConstraint("user_id", "entity_code", name="uq_entity_access"),)

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    entity_code = Column(String, nullable=False)  # matches GroupEntity.code in any group of the org
    source = Column(String, nullable=False, default="manual")  # manual | sso
    created_at = Column(DateTime, default=datetime.utcnow)


class AccountMapping(Base):
    """Entity account -> group account. A suggestion is never used until a
    person approves it; the approver is recorded for the evidence pack."""

    __tablename__ = "account_mappings"
    __table_args__ = (UniqueConstraint("entity_id", "source_account_id", name="uq_account_mapping"),)

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    entity_id = Column(Integer, ForeignKey("group_entities.id"), nullable=False, index=True)
    source_account_id = Column(String, nullable=False)
    source_account_name = Column(String)
    source_account_type = Column(String)
    group_account_id = Column(Integer, ForeignKey("group_accounts.id"))
    # For an intercompany account: the other entity in the group it's with.
    counterparty_entity_id = Column(Integer, ForeignKey("group_entities.id"))
    status = Column(String, nullable=False, default="suggested")  # suggested | approved | rejected
    suggested_by = Column(String, nullable=False, default="rule")  # rule | ai | user
    confidence = Column(Float)
    reason = Column(Text)
    updated_by_user_id = Column(Integer, ForeignKey("users.id"))
    approved_by_user_id = Column(Integer, ForeignKey("users.id"))
    approved_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class FxRate(Base):
    """Rates for one currency in one month, stated as presentation-currency
    units per 1 unit of `currency` (AUD per INR for an AUD group)."""

    __tablename__ = "fx_rates"
    __table_args__ = (UniqueConstraint("group_id", "month", "currency", name="uq_fx_rate"),)

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    group_id = Column(Integer, ForeignKey("consolidation_groups.id"), nullable=False, index=True)
    month = Column(String, nullable=False)  # YYYY-MM
    currency = Column(String, nullable=False)
    closing_rate = Column(Float, nullable=False)
    average_rate = Column(Float, nullable=False)
    historical_rate = Column(Float)  # for equity; closing is used (and flagged) when missing
    source = Column(String)  # where the rate came from, e.g. "RBA", "manual"
    updated_by_user_id = Column(Integer, ForeignKey("users.id"))
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class ConsolidationRun(Base):
    """One consolidation of a group for a month. result_json holds the
    translated trial balances, intercompany matches and consolidated TB as
    computed; snapshot_hash fingerprints the inputs read."""

    __tablename__ = "consolidation_runs"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    group_id = Column(Integer, ForeignKey("consolidation_groups.id"), nullable=False, index=True)
    month = Column(String, nullable=False)
    status = Column(String, nullable=False, default="draft")  # draft | blocked | approved | superseded
    result_json = Column(JSON, nullable=False, default=dict)
    snapshot_hash = Column(String)
    run_by_user_id = Column(Integer, ForeignKey("users.id"))
    approved_by_user_id = Column(Integer, ForeignKey("users.id"))
    approved_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)


class EliminationEntry(Base):
    """A proposed elimination journal. Only approved entries count in the
    approved consolidated trial balance."""

    __tablename__ = "elimination_entries"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("consolidation_runs.id"), nullable=False, index=True)
    kind = Column(String, nullable=False)  # intercompany
    description = Column(Text, nullable=False)
    lines_json = Column(JSON, nullable=False)  # [{group_account_id, code, name, entity_code, debit, credit}]
    status = Column(String, nullable=False, default="proposed")  # proposed | approved | rejected
    decided_by_user_id = Column(Integer, ForeignKey("users.id"))
    decided_at = Column(DateTime)
    note = Column(Text)


class AuditChainEntry(Base):
    """Append-only, hash-chained record of consolidation decisions. Each row's
    hash covers its content and the previous row's hash, so editing or deleting
    any earlier row breaks every hash after it."""

    __tablename__ = "audit_chain"
    __table_args__ = (UniqueConstraint("org_id", "seq", name="uq_audit_chain_seq"),)

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    seq = Column(Integer, nullable=False)
    event_type = Column(String, nullable=False)
    actor_user_id = Column(Integer, ForeignKey("users.id"))
    payload_json = Column(JSON, nullable=False)
    created_at = Column(String, nullable=False)  # ISO string, hashed exactly as stored
    prev_hash = Column(String, nullable=False)
    hash = Column(String, nullable=False)


# ---------------------------------------------------------------------------
# Document library: Harvey-like RAG over financial documents (board papers,
# audit reports, contracts, GL exports). Each document is chunked and embedded
# so Ask Sidwell can retrieve relevant passages and cite their source.
# ---------------------------------------------------------------------------
class Document(Base):
    """A financial document uploaded to the org's knowledge library."""

    __tablename__ = "documents"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    file_type = Column(String, nullable=False)  # pdf | docx | xlsx | csv | txt
    # board_paper | audit | invoice | contract | chart_of_accounts | policy | other
    source_type = Column(String, nullable=False, default="other")
    chunk_count = Column(Integer, nullable=False, default=0)
    upload_by_user_id = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)

    chunks = relationship("DocumentChunk", back_populates="document", cascade="all, delete-orphan")


class DocumentChunk(Base):
    """One passage from a Document, stored with its embedding for retrieval."""

    __tablename__ = "document_chunks"

    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey("documents.id"), nullable=False, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    chunk_index = Column(Integer, nullable=False)
    text = Column(Text, nullable=False)
    page_or_section = Column(String)   # "p. 4" or "Revenue section"
    # OpenAI text-embedding-3-small produces 1536-dim vectors; stored as JSON
    # for SQLite dev. In Postgres with pgvector this column would be vector(1536).
    embedding_json = Column(Text)      # JSON-encoded list[float]

    document = relationship("Document", back_populates="chunks")
