"""Declarative catalog of every connector type Sidwell knows about.

This is the single source of truth the Connectors tab renders from: what a
connector is, how it authenticates, what it is allowed to do, and which
config fields its connect form needs. The frontend has no per-connector
code beyond a logo -- adding a connector means adding a ConnectorSpec here
(plus, for a genuinely new integration, a SourceConnector and a branch in
app.connectors.factory.get_connector).

`status="planned"` entries are listed so users can see what is on the public
roadmap, but they have no connect flow and are never presented as live.

Also home to the small helpers that turn a ConnectionResult into a persisted
DataSource status, so every code path that tests a connection classifies
"the credentials were rejected" (auth_required) the same way.
"""
import datetime
import re
from dataclasses import asdict, dataclass
from typing import List, Optional, Tuple

from app.core.config import settings

# Auth styles the frontend knows how to drive.
CREDENTIALS, OAUTH2, FILE_UPLOAD, BUILT_IN, WEBHOOK, NONE = (
    "credentials",
    "oauth2",
    "file_upload",
    "built_in",
    "webhook",
    "none",
)
# Ledger ERPs are connected from the Monthly close screen, which tests the
# connection and asks for the company/entity to close.
LEDGER = "ledger"

# What a connection is for. "data" connections hold numbers Sidwell reads;
# "action" connections are places Sidwell can send results (with approval).
ROLE_DATA, ROLE_ACTION = "data", "action"

# Capabilities a connection of this type supports in the UI.
CAP_TEST = "test"          # re-run test_connection()
CAP_TABLES = "tables"      # list tables + register them as datasets
CAP_SCHEDULE = "schedule"  # recurring pull into a staging table (+ manual sync)
CAP_WRITE = "write"        # owner can grant write-back (POST /api/datasets/{id}/write)
CAP_EDIT = "edit"          # update host/credentials in place
CAP_NOTIFY = "notify"      # send a verification/test message (action connectors)

CATEGORIES = [
    {"id": "database", "label": "Databases"},
    {"id": "accounting", "label": "Accounting"},
    {"id": "files", "label": "Files"},
    {"id": "warehouse", "label": "Data warehouses"},
    {"id": "banking", "label": "Banking"},
    {"id": "market_data", "label": "Market data"},
    {"id": "crm", "label": "CRM"},
    {"id": "productivity", "label": "Productivity"},
    {"id": "communication", "label": "Communication"},
    {"id": "sample", "label": "Sample data"},
]


@dataclass(frozen=True)
class ConfigField:
    key: str
    label: str
    type: str = "text"  # text | number | password
    required: bool = False
    placeholder: Optional[str] = None
    default: Optional[object] = None
    help: Optional[str] = None
    max_length: int = 255


@dataclass(frozen=True)
class ConnectorSpec:
    id: str
    name: str
    category: str
    description: str
    auth_type: str
    # DataSource.kind values owned by this spec.
    kinds: Tuple[str, ...] = ()
    status: str = "available"  # available | planned
    # Plain-language list of what Sidwell can and cannot do once connected,
    # shown on the consent step before any credentials are entered.
    permissions: Tuple[str, ...] = ()
    capabilities: Tuple[str, ...] = ()
    fields: Tuple[ConfigField, ...] = ()
    multiple: bool = True  # can an org hold more than one connection of this type
    security_note: Optional[str] = None
    role: str = ROLE_DATA
    # Workflow-engine capability ids (app.workflows.capabilities) a connection
    # of this type makes available. Shown on the connector so users can see
    # what connecting it enables before they do.
    provides: Tuple[str, ...] = ()
    # For planned connectors: what stands between it and "available".
    planned_note: Optional[str] = None

    def availability(self) -> Tuple[bool, Optional[str]]:
        """Whether this connector can be connected on *this* deployment."""
        if self.status != "available":
            return False, "Planned — not yet available."
        if self.id == "quickbooks" and not (
            settings.QBO_CLIENT_ID and settings.QBO_CLIENT_SECRET and settings.QBO_REDIRECT_URI
        ):
            return False, "QuickBooks isn't configured on this Sidwell server yet. Ask your administrator to set the QBO_* settings."
        if self.id == "xero" and not (
            settings.XERO_CLIENT_ID and settings.XERO_CLIENT_SECRET and settings.XERO_REDIRECT_URI
        ):
            return False, "Xero isn't configured on this Sidwell server yet. Ask your administrator to set the XERO_* settings."
        return True, None

    def as_dict(self) -> dict:
        d = asdict(self)
        d["kinds"] = list(self.kinds)
        d["permissions"] = list(self.permissions)
        d["capabilities"] = list(self.capabilities)
        d["provides"] = list(self.provides)
        d["fields"] = [asdict(f) for f in self.fields]
        available, reason = self.availability()
        d["available"] = available
        d["unavailable_reason"] = reason
        return d


def _sql_fields(default_port: int) -> Tuple[ConfigField, ...]:
    return (
        ConfigField("name", "Connection name", placeholder="Production analytics DB", max_length=100),
        ConfigField("host", "Host", required=True, placeholder="db.internal.company.com"),
        ConfigField("port", "Port", type="number", default=default_port),
        ConfigField("database", "Database", required=True),
        ConfigField("schema_name", "Schema", placeholder="public", help="Optional. Limits which tables Sidwell can see."),
        ConfigField("username", "Username", help="Use a read-only role."),
        ConfigField("password", "Password", type="password", max_length=1024),
    )


_SQL_PERMISSIONS = (
    "Read table and view names and their column types",
    "Run read-only aggregate queries — only summarised results leave your database",
    "Preview up to 50 rows of a registered table",
    "Nothing is written back unless an owner explicitly enables write access",
)

_SQL_CAPS = (CAP_TEST, CAP_TABLES, CAP_SCHEDULE, CAP_WRITE, CAP_EDIT)
# Any connection that yields registered datasets can feed every read/analysis
# capability; SQL sources can additionally receive written results.
_DATA_PROVIDES = (
    "dataset.query",
    "analysis.period_compare",
    "analysis.budget_variance",
    "analysis.threshold_check",
    "analysis.reconcile",
)
_SQL_PROVIDES = _DATA_PROVIDES + ("dataset.write_rows",)

CATALOG: Tuple[ConnectorSpec, ...] = (
    ConnectorSpec(
        id="postgres",
        name="PostgreSQL",
        category="database",
        description="Query a PostgreSQL general ledger or analytics database in place, with aggregation pushed down to the source.",
        auth_type=CREDENTIALS,
        kinds=("postgres", "postgresql"),
        permissions=_SQL_PERMISSIONS,
        capabilities=_SQL_CAPS,
        fields=_sql_fields(5432),
        provides=_SQL_PROVIDES,
        security_note="Your password is encrypted at rest and never sent back to the browser. Sessions are opened read-only.",
    ),
    ConnectorSpec(
        id="mysql",
        name="MySQL",
        category="database",
        description="Connect a MySQL database and ask questions of its tables without exporting them.",
        auth_type=CREDENTIALS,
        kinds=("mysql",),
        permissions=_SQL_PERMISSIONS,
        capabilities=_SQL_CAPS,
        fields=_sql_fields(3306),
        provides=_SQL_PROVIDES,
        security_note="Your password is encrypted at rest and never sent back to the browser. Use a user with SELECT-only grants.",
    ),
    ConnectorSpec(
        id="quickbooks",
        name="QuickBooks Online",
        category="accounting",
        description="Bring in your chart of accounts, journal entries and trial balance from QuickBooks Online.",
        auth_type=OAUTH2,
        kinds=("quickbooks",),
        permissions=(
            "Read your chart of accounts",
            "Read journal entries, one row per line",
            "Read the trial balance report",
            "Read the profit and loss and general ledger reports for a chosen period",
            "Read-only — Sidwell cannot create, edit or delete anything in QuickBooks",
        ),
        capabilities=(CAP_TEST, CAP_TABLES, CAP_SCHEDULE),
        provides=_DATA_PROVIDES + ("analysis.trial_balance_check",),
        security_note="You sign in on Intuit's own page; Sidwell never sees your QuickBooks password. Access tokens are encrypted at rest and revoked when you disconnect.",
    ),
    ConnectorSpec(
        id="file",
        name="Spreadsheet upload",
        category="files",
        description="Upload a CSV or Excel file and query it straight away. Dates, amounts and categories are detected on upload.",
        auth_type=FILE_UPLOAD,
        kinds=("file",),
        permissions=(
            "Store a copy of the uploaded rows in your organisation's private workspace",
            "Removing the connection removes the dataset",
        ),
        capabilities=(),
        provides=_DATA_PROVIDES,
        security_note="Files are limited to .csv, .xlsx and .xls, and stored only for your organisation.",
    ),
    ConnectorSpec(
        id="sample",
        name="Sample data",
        category="sample",
        description="A built-in demo finance dataset (transactions, budgets and sales) so you can try Sidwell before connecting anything.",
        auth_type=BUILT_IN,
        kinds=("sample",),
        permissions=("Read-only demo data shared by every workspace",),
        capabilities=(),
        multiple=False,
        provides=_DATA_PROVIDES,
    ),
    ConnectorSpec(
        id="slack",
        name="Slack",
        category="communication",
        description="Post approved workflow results (close summaries, variance alerts, report-ready notices) to a Slack channel.",
        auth_type=WEBHOOK,
        kinds=("slack",),
        role=ROLE_ACTION,
        permissions=(
            "Post messages to the one channel chosen when the webhook was created",
            "Cannot read messages, list channels or see members",
            "Every post from a workflow waits for approval unless an owner changes that policy",
        ),
        capabilities=(CAP_NOTIFY,),
        provides=("slack.post_message",),
        fields=(
            ConfigField("name", "Connection name", placeholder="#finance-close", max_length=100),
            ConfigField(
                "webhook_url",
                "Incoming webhook URL",
                type="password",
                required=True,
                placeholder="https://hooks.slack.com/services/...",
                help="In Slack: Apps > Incoming Webhooks > Add to Slack > pick a channel > copy the URL.",
                max_length=500,
            ),
        ),
        security_note="The webhook URL is the credential: it is encrypted at rest and never shown again. Delete the webhook in Slack to revoke it instantly.",
    ),
    # --- Planned (public roadmap; no connect flow) --------------------------
    ConnectorSpec(
        id="xero",
        name="Xero",
        category="accounting",
        description="Chart of accounts, trial balance and journals from Xero, for the close and consolidation.",
        auth_type=OAUTH2,
        kinds=("xero",),
        permissions=(
            "Read your chart of accounts and organisation details",
            "Read the trial balance report",
            "Read journals, one row per line",
            "Read-only: Sidwell cannot create, edit or delete anything in Xero",
        ),
        capabilities=(CAP_TEST, CAP_TABLES),
        provides=_DATA_PROVIDES + ("analysis.trial_balance_check",),
        security_note="You sign in on Xero's own page; Sidwell never sees your Xero password. Tokens are encrypted at rest.",
    ),
    ConnectorSpec(
        id="netsuite",
        name="NetSuite",
        category="accounting",
        description="Chart of accounts and posted GL lines from Oracle NetSuite (SuiteQL), per subsidiary, for the "
                    "month-end close and the quarter review.",
        auth_type=LEDGER,
        kinds=("netsuite",),
        permissions=(
            "Read the chart of accounts",
            "Read posted transaction lines and accounting periods (SuiteQL)",
            "Read-only: Sidwell cannot create, edit or delete anything in NetSuite",
        ),
        capabilities=(CAP_TABLES,),
        provides=_DATA_PROVIDES + ("analysis.trial_balance_check",),
        security_note="Uses token-based authentication (a read-only role). Tokens are encrypted at rest and never "
                      "shown again. Not yet verified against a live NetSuite account: run "
                      "scripts/verify_netsuite.py on first connection.",
    ),
    ConnectorSpec(
        id="sage_intacct",
        name="Sage Intacct",
        category="accounting",
        description="Chart of accounts and posted GL detail from Sage Intacct, per entity, for the month-end close.",
        auth_type=LEDGER,
        kinds=("sage_intacct",),
        permissions=(
            "Read the chart of accounts (GLACCOUNT)",
            "Read posted general ledger detail (GLDETAIL) for the periods you close",
            "Read-only: Sidwell cannot create, edit or delete anything in Intacct",
        ),
        capabilities=(CAP_TABLES,),
        provides=_DATA_PROVIDES + ("analysis.trial_balance_check",),
        security_note="Uses a Web Services user with read-only GL permissions. Passwords are encrypted at rest and never shown again.",
    ),
    ConnectorSpec(
        id="business_central",
        name="Dynamics 365 Business Central",
        category="accounting",
        description="Chart of accounts and general ledger entries from Business Central online, per company.",
        auth_type=LEDGER,
        kinds=("business_central",),
        permissions=(
            "Read the chart of accounts",
            "Read general ledger entries for the periods you close",
            "Sidwell only sends read requests; give the app the D365 READ permission set in Business Central",
        ),
        capabilities=(CAP_TABLES,),
        provides=_DATA_PROVIDES + ("analysis.trial_balance_check",),
        security_note="Signs in as a Microsoft Entra app you register; the client secret is encrypted at rest. Remove the app in Business Central to revoke access.",
    ),
    ConnectorSpec(
        id="sap_business_one",
        name="SAP Business One",
        category="accounting",
        description="Chart of accounts and journal entries from SAP Business One through its Service Layer.",
        auth_type=LEDGER,
        kinds=("sap_business_one",),
        status="planned",
        planned_note="Built but hidden until it is verified against a live SAP system.",
        permissions=(
            "Read the chart of accounts and current account balances",
            "Read journal entries for the periods you close",
            "Read-only: give the B1 user read-only authorisations",
        ),
        capabilities=(CAP_TABLES,),
        provides=_DATA_PROVIDES + ("analysis.trial_balance_check",),
        security_note="HTTPS only, with a valid certificate. The password is encrypted at rest.",
    ),
    ConnectorSpec(
        id="sap_s4hana",
        name="SAP S/4HANA",
        category="accounting",
        description="GL accounts and universal-journal line items for one company code from SAP S/4HANA.",
        auth_type=LEDGER,
        kinds=("sap_s4hana",),
        status="planned",
        planned_note="Built but hidden until it is verified against a live SAP system.",
        permissions=(
            "Read GL accounts and their names",
            "Read journal entry line items for one company code and ledger",
            "Read-only: uses SAP's released read APIs through a communication user",
        ),
        capabilities=(CAP_TABLES,),
        provides=_DATA_PROVIDES + ("analysis.trial_balance_check",),
        security_note="HTTPS only. The communication user's password is encrypted at rest.",
    ),
    ConnectorSpec(
        id="plaid",
        name="Plaid",
        category="banking",
        description="Bank balances and transactions for cash-flow monitoring.",
        auth_type=NONE,
        status="planned",
        planned_note="Needs Plaid production access and a Link-based connect flow. Until then, upload a bank export (CSV) to monitor cash.",
    ),
    ConnectorSpec(
        id="snowflake",
        name="Snowflake",
        category="warehouse",
        description="Calculations run inside your Snowflake warehouse, matching today's Postgres and MySQL support.",
        auth_type=NONE,
        status="planned",
        planned_note="Needs the Snowflake SQLAlchemy dialect and key-pair authentication support.",
    ),
    ConnectorSpec(
        id="bloomberg",
        name="Bloomberg",
        category="market_data",
        description="Reference prices and market data for portfolio valuation.",
        auth_type=NONE,
        status="planned",
        planned_note="Requires your firm's Bloomberg Data License or B-PIPE entitlement; Bloomberg has no self-serve API.",
    ),
    ConnectorSpec(
        id="salesforce",
        name="Salesforce",
        category="crm",
        description="Bookings and pipeline to reconcile against recognised revenue.",
        auth_type=NONE,
        status="planned",
        planned_note="Needs a Salesforce connected app (OAuth2) and a mapping for Opportunities.",
    ),
    ConnectorSpec(
        id="google_sheets",
        name="Google Sheets",
        category="productivity",
        description="Write approved report tables into a shared spreadsheet.",
        auth_type=NONE,
        status="planned",
        planned_note="Needs a verified Google OAuth app with the Sheets scope. Today, reports can be written to a write-enabled database table.",
    ),
    ConnectorSpec(
        id="microsoft_365",
        name="Microsoft 365",
        category="productivity",
        description="Excel workbooks in OneDrive/SharePoint and Outlook notifications.",
        auth_type=NONE,
        status="planned",
        planned_note="Needs a Microsoft Entra ID app registration with Microsoft Graph permissions.",
    ),
)

_BY_ID = {s.id: s for s in CATALOG}
_BY_KIND = {k: s for s in CATALOG for k in s.kinds}


def get_spec(connector_id: str) -> Optional[ConnectorSpec]:
    return _BY_ID.get(connector_id)


def spec_for_kind(kind: Optional[str]) -> Optional[ConnectorSpec]:
    return _BY_KIND.get((kind or "").lower())


# ---------------------------------------------------------------------------
# Status classification + secret redaction
# ---------------------------------------------------------------------------
# Persisted DataSource.status values.
STATUS_CONNECTED = "connected"
STATUS_ERROR = "error"
STATUS_AUTH_REQUIRED = "auth_required"
STATUS_UNVERIFIED = "unverified"

# Messages that mean "the credentials/grant were rejected" rather than "the
# host is unreachable" -- the fix for these is re-authenticating, not retrying.
_AUTH_FAILURE_PATTERNS = re.compile(
    r"password authentication failed"
    r"|access denied for user"
    r"|authentication failed"
    r"|invalid_grant"
    r"|invalid_client"
    r"|token request failed \(40[01]\)"
    r"|api error \(401\)"
    r"|needs to be reconnected"
    r"|no password supplied",
    re.IGNORECASE,
)

_URL_CREDENTIALS = re.compile(r"(\w+://[^:/\s@]+):[^@\s]+@")
_KEY_VALUE_SECRET = re.compile(
    r"(?i)\b(password|passwd|pwd|access_token|refresh_token|client_secret)\b(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&]+)"
)
_BEARER = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\-._~+/]+=*")


def redact_secrets(message: Optional[str]) -> Optional[str]:
    """Strip anything credential-shaped from a message before it is
    persisted, logged, or returned to a browser."""
    if not message:
        return message
    out = _URL_CREDENTIALS.sub(r"\1:***@", message)
    out = _KEY_VALUE_SECRET.sub(r"\1\2***", out)
    out = _BEARER.sub(r"\1***", out)
    return out


def classify_failure(message: Optional[str]) -> str:
    return STATUS_AUTH_REQUIRED if message and _AUTH_FAILURE_PATTERNS.search(message) else STATUS_ERROR


def apply_test_result(src, result) -> None:
    """Persist a ConnectionResult onto a DataSource row (caller commits)."""
    message = redact_secrets(result.message)
    result.message = message
    if result.ok:
        src.status = STATUS_CONNECTED
    elif (result.diagnostics or {}).get("verified") is False:
        # Saved but never exercised (e.g. a Slack webhook before its first
        # test message) -- not a failure, just not proven yet.
        src.status = STATUS_UNVERIFIED
    else:
        src.status = classify_failure(message)
    src.status_detail = (message or "")[:1000] or None
    src.last_tested_at = datetime.datetime.utcnow()


def catalog_as_dicts() -> List[dict]:
    return [s.as_dict() for s in CATALOG]
