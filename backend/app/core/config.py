import os
from typing import List, Optional
from urllib.parse import urlparse

from dotenv import load_dotenv

load_dotenv()


def secret(name: str, default: str = "") -> str:
    """A setting that may hold a secret: read from the file named by NAME_FILE
    when set (how Docker/Kubernetes secrets and Vault agents hand them over),
    else from NAME, else `default`."""
    path = os.getenv(f"{name}_FILE", "").strip()
    if path:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return os.getenv(name, default)


def _db_url(raw: str) -> str:
    """Normalise a database URL and name its driver explicitly.

    Two separate problems, both of which can take a deploy down:

    * Render/Heroku/Supabase hand out `postgres://`, which SQLAlchemy has not
      accepted since 1.4.
    * A bare `postgresql://` leaves the choice of DBAPI to SQLAlchemy's
      default -- and that default CHANGED in SQLAlchemy 2.1 from psycopg2 to
      psycopg (v3). requirements.txt ships psycopg2-binary, not psycopg, so an
      unpinned install resolved to 2.1 and died on boot with
      `ModuleNotFoundError: No module named 'psycopg'`, inside
      `alembic upgrade head`, before uvicorn ever started.

    So say psycopg2. A URL that already names a driver
    (`postgresql+asyncpg://`) is left alone.
    app/connectors/sqlalchemy_connector.py:29 already does this for customer
    source connections; this is the same rule for our own database.
    """
    url = raw.strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg2://" + url[len("postgresql://"):]
    return url


def _flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    return default if raw is None or raw.strip() == "" else raw.strip().lower() in {"1", "true", "yes", "on"}


def _list(name: str, default: str = "") -> List[str]:
    return [v.strip() for v in os.getenv(name, default).split(",") if v.strip()]


class Settings:
    PROJECT_NAME: str = "Sidwell Financial Engine"
    VERSION: str = "1.0.0"
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "development")

    # cloud: Sidwell's hosted service. private: inside a customer's own
    # environment, where outbound calls are limited to EGRESS_ALLOWLIST and
    # unsafe settings stop the app from starting (docs/deployment/).
    DEPLOYMENT_MODE: str = os.getenv("DEPLOYMENT_MODE", "cloud").strip().lower()

    # App-state database (organizations, users, data sources, datasets, history).
    # Falls back to the legacy DATABASE_URL, then to local SQLite for dev.
    APP_DATABASE_URL: str = _db_url(secret(
        "APP_DATABASE_URL",
        secret("DATABASE_URL", "sqlite:///./sidwell.db"),
    ))
    # Kept for backwards compatibility / the auto-seed path.
    DATABASE_URL: str = _db_url(secret("DATABASE_URL", "sqlite:///./sidwell.db"))

    # Database connection pool settings (for PostgreSQL/MySQL)
    DB_POOL_SIZE: int = int(os.getenv("DB_POOL_SIZE", "10"))
    DB_MAX_OVERFLOW: int = int(os.getenv("DB_MAX_OVERFLOW", "20"))
    DB_POOL_TIMEOUT: int = int(os.getenv("DB_POOL_TIMEOUT", "30"))
    DB_POOL_RECYCLE: int = int(os.getenv("DB_POOL_RECYCLE", "300"))

    # Symmetric key (Fernet) used to encrypt data-source credentials at rest.
    # Generate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    APP_SECRET_KEY: str = secret("APP_SECRET_KEY", "")

    # --- AI model gateway (app/core/llm.py) ----------------------------------
    # openrouter (hosted default) | openai_compatible (vLLM, Ollama, an internal
    # gateway) | azure_openai | disabled (numbers and checks still work; text
    # is written by code).
    OPENROUTER_API_KEY: str = secret("OPENROUTER_API_KEY", "")
    LLM_PROVIDER: str = os.getenv("LLM_PROVIDER", "openrouter").strip().lower()
    LLM_BASE_URL: str = os.getenv("LLM_BASE_URL", "").strip()
    LLM_API_KEY: str = secret("LLM_API_KEY", "")
    LLM_PLANNER_MODEL: str = os.getenv(
        "LLM_PLANNER_MODEL", os.getenv("SIDWELL_PLANNER_MODEL", "meta-llama/llama-3.1-8b-instruct"))
    LLM_EXPLAINER_MODEL: str = os.getenv(
        "LLM_EXPLAINER_MODEL", os.getenv("SIDWELL_EXPLAINER_MODEL", "openai/gpt-4o-mini"))

    # An explicit output ceiling on every model call. Without one, OpenRouter
    # reserves the model's entire output budget and prices the request against
    # it, so a planner call that returns a few hundred tokens was being gated
    # on ~117k and failing with 402 Payment Required. These are ceilings, not
    # targets: the model stops when it is done.
    LLM_PLANNER_MAX_TOKENS: int = int(os.getenv("LLM_PLANNER_MAX_TOKENS", "1024"))
    LLM_EXPLAINER_MAX_TOKENS: int = int(os.getenv("LLM_EXPLAINER_MAX_TOKENS", "2048"))
    LLM_TIMEOUT_SECONDS: float = float(os.getenv("LLM_TIMEOUT_SECONDS", "30"))
    # A whole-stream budget, not a per-read timeout. LLM_TIMEOUT_SECONDS is
    # right for establishing the connection and for a single blocking call,
    # but too tight for the time a long narrative takes to finish arriving
    # token by token.
    LLM_STREAM_TIMEOUT_SECONDS: float = float(
        os.getenv("LLM_STREAM_TIMEOUT_SECONDS", "120"))
    # The health endpoint's model check. A key that is merely *present* reads
    # as healthy right up until someone asks a question, so the check makes one
    # real, tiny call. /api/health is unauthenticated, so the result is cached
    # and at most one call is made per TTL however often it is polled.
    LLM_VERIFY_TIMEOUT_SECONDS: float = float(
        os.getenv("LLM_VERIFY_TIMEOUT_SECONDS", "8"))
    LLM_VERIFY_TTL_SECONDS: float = float(
        os.getenv("LLM_VERIFY_TTL_SECONDS", "300"))
    AZURE_OPENAI_API_VERSION: str = os.getenv("AZURE_OPENAI_API_VERSION", "2024-10-21")
    # Where the model runs (e.g. ap-southeast-2, australiaeast, centralindia, me-central-1) and the
    # regions the customer's data may be processed in. In private mode, when DATA_REGIONS is set the
    # model's region must be one of them: prompts never leave the region the data lives in.
    LLM_REGION: str = os.getenv("LLM_REGION", "").strip().lower()
    DATA_REGIONS: List[str] = [r.lower() for r in _list("DATA_REGIONS")]
    # Ask the AI model to place accounts the mapping rules can't (names and types only, never balances).
    CONSOLIDATION_AI_MAPPING: bool = _flag("CONSOLIDATION_AI_MAPPING", True)

    # --- Running in a customer's environment ---------------------------------
    # Hosts outbound HTTP may reach when DEPLOYMENT_MODE=private (app/core/egress.py).
    EGRESS_ALLOWLIST: List[str] = _list("EGRESS_ALLOWLIST")
    # One worker runs scheduled pulls; API replicas leave this off.
    SCHEDULER_ENABLED: bool = _flag("SCHEDULER_ENABLED", True)
    # Whether this deployment may offer 5- and 15-minute syncs.
    #
    # Off by default, because the default host does not keep that promise: a
    # free Render web service sleeps after ~15 minutes idle and the scheduler
    # runs inside that process, so a sub-hourly pull does not happen late -- it
    # does not happen at all until someone next opens the app. An always-on
    # install (deploy/private/docker-compose.yml runs a dedicated worker) sets
    # this to true. Code cannot detect whether its host sleeps, so this is
    # configuration rather than a guess.
    SUB_HOURLY_SYNC_ENABLED: bool = _flag("SUB_HOURLY_SYNC_ENABLED", False)
    # Demo datasets and create_all() are conveniences for the hosted demo and
    # local dev; a customer install runs migrations and starts empty.
    SEED_SAMPLE_DATA: bool = _flag("SEED_SAMPLE_DATA", DEPLOYMENT_MODE != "private")
    CREATE_TABLES_ON_START: bool = _flag("CREATE_TABLES_ON_START", DEPLOYMENT_MODE != "private")
    LOG_FORMAT: str = os.getenv("LOG_FORMAT", "text").strip().lower()  # text | json

    # Firebase project ID for ID-token verification (no default — must be set in prod).
    FIREBASE_PROJECT_ID: str = os.getenv("FIREBASE_PROJECT_ID", "")

    # When true, endpoints that require auth will accept unauthenticated requests
    # and fall back to a shared "local" org. Intended for local development only.
    AUTH_OPTIONAL: bool = os.getenv("AUTH_OPTIONAL", "true").lower() == "true"

    # --- Sign-in --------------------------------------------------------------
    # firebase: Sidwell's hosted sign-in. oidc: the firm's own identity provider
    # (Entra ID, Okta ...) over OpenID Connect; see app/core/oidc.py.
    AUTH_PROVIDER: str = os.getenv("AUTH_PROVIDER", "firebase").strip().lower()
    OIDC_ISSUER: str = os.getenv("OIDC_ISSUER", "").strip()
    OIDC_CLIENT_ID: str = os.getenv("OIDC_CLIENT_ID", "").strip()
    OIDC_JWKS_URL: str = os.getenv("OIDC_JWKS_URL", "").strip()  # blank: from the issuer's discovery document
    OIDC_SCOPES: str = os.getenv("OIDC_SCOPES", "openid profile email")
    OIDC_LABEL: str = os.getenv("OIDC_LABEL", "Sign in with your company account")
    OIDC_GROUPS_CLAIM: str = os.getenv("OIDC_GROUPS_CLAIM", "groups")  # Entra app roles: "roles"
    OIDC_ADMIN_GROUPS: List[str] = _list("OIDC_ADMIN_GROUPS")
    OIDC_ENTITY_GROUP_PREFIX: str = os.getenv("OIDC_ENTITY_GROUP_PREFIX", "sidwell-entity-")
    OIDC_ORG_NAME: str = os.getenv("OIDC_ORG_NAME", "Sidwell")

    # --- Email sign-in codes (OTP) -----------------------------------------
    # Resend API key (https://resend.com). Without it, codes are logged rather
    # than emailed — allowed in dev, refused in production.
    RESEND_API_KEY: str = secret("RESEND_API_KEY", "")
    OTP_FROM_EMAIL: str = os.getenv("OTP_FROM_EMAIL", "Sidwell <login@sidwell.ai>")
    OTP_TTL_SECONDS: int = int(os.getenv("OTP_TTL_SECONDS", "600"))  # 10 minutes
    OTP_MAX_ATTEMPTS: int = int(os.getenv("OTP_MAX_ATTEMPTS", "5"))
    OTP_RESEND_COOLDOWN_SECONDS: int = int(os.getenv("OTP_RESEND_COOLDOWN_SECONDS", "60"))

    # Canonical frontend origin used to build links sent in emails (e.g. an
    # invite link). Distinct from CORS_ORIGINS, which is a list of *allowed*
    # origins, not a single canonical one to build URLs against.
    FRONTEND_BASE_URL: str = os.getenv("FRONTEND_BASE_URL", "http://localhost:3000")

    # --- QuickBooks Online (OAuth2 accounting connector) --------------------
    # Sidwell's own Intuit Developer app credentials (shared across every
    # org's connection) -- distinct from the per-DataSource access/refresh
    # tokens each org's OAuth consent produces. Register an app at
    # https://developer.intuit.com to get these.
    QBO_CLIENT_ID: str = os.getenv("QBO_CLIENT_ID", "")
    QBO_CLIENT_SECRET: str = secret("QBO_CLIENT_SECRET", "")
    # Must exactly match a redirect URI registered on the Intuit app, and
    # point at GET /api/sources/quickbooks/callback on this backend.
    QBO_REDIRECT_URI: str = os.getenv("QBO_REDIRECT_URI", "")
    QBO_ENVIRONMENT: str = os.getenv("QBO_ENVIRONMENT", "sandbox")  # sandbox | production

    # --- Xero (OAuth2 app from https://developer.xero.com/app/manage) ---------
    # XERO_REDIRECT_URI must point at GET /api/sources/xero/callback on this backend.
    XERO_CLIENT_ID: str = os.getenv("XERO_CLIENT_ID", "")
    XERO_CLIENT_SECRET: str = secret("XERO_CLIENT_SECRET", "")
    XERO_REDIRECT_URI: str = os.getenv("XERO_REDIRECT_URI", "")
    # Apps created after Xero's granular-scope change may need e.g.
    # accounting.reports.trialbalance.read instead of accounting.reports.read.
    XERO_SCOPES: str = os.getenv("XERO_SCOPES", "")

    # --- Operational limits -------------------------------------------------
    # Per-user request cap on the LLM-backed chat endpoints (sliding 60s window).
    CHAT_RATE_LIMIT_PER_MINUTE: int = int(os.getenv("CHAT_RATE_LIMIT_PER_MINUTE", "20"))

    # Streaming chat answers (POST /api/chat/stream).
    #
    # A stream holds a worker thread for as long as the answer takes, so
    # the number of them is capped and the cap is refused honestly with a
    # 503 rather than queued behind a reassuring-looking progress message.
    # Deployments run a single uvicorn worker (the in-process scheduler is
    # why), so this is the real limit, not a formality.
    CHAT_STREAMING_ENABLED: bool = os.getenv(
        "CHAT_STREAMING_ENABLED", "true").lower() == "true"
    CHAT_STREAM_MAX_CONCURRENT: int = int(
        os.getenv("CHAT_STREAM_MAX_CONCURRENT", "8"))
    # Whole-request budget. On expiry the client is told, and sent whatever
    # text exists, rather than being left holding an open connection.
    CHAT_STREAM_BUDGET_SECONDS: float = float(
        os.getenv("CHAT_STREAM_BUDGET_SECONDS", "150"))
    # A comment frame this often, so a proxy does not close the connection
    # during a long silent step such as reading a ledger.
    CHAT_STREAM_PING_SECONDS: float = float(
        os.getenv("CHAT_STREAM_PING_SECONDS", "15"))
    # A background close run whose row still says "running" after this long is
    # reported as "abandoned": the worker thread lives in the web process, so a
    # deploy mid-run leaves a row nothing will ever finish. Reported, not
    # rewritten -- see app/close/jobs.py.
    CLOSE_RUN_STALE_SECONDS: int = int(os.getenv("CLOSE_RUN_STALE_SECONDS", "600"))
    # Per-key request cap on the public API (/v1), sliding 60s window.
    API_RATE_LIMIT_PER_MINUTE: int = int(os.getenv("API_RATE_LIMIT_PER_MINUTE", "120"))
    # Max upload size (bytes) accepted by the dataset ingestion endpoints.
    MAX_UPLOAD_BYTES: int = int(os.getenv("MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))

    # CORS Configuration
    CORS_ORIGINS: List[str] = [
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS",
            "http://localhost:3000,http://127.0.0.1:3000,http://localhost:3001,"
            "https://sidwell.web.app,https://sidwell.firebaseapp.com,"
            "https://thesidwell.web.app,https://thesidwell.firebaseapp.com,"
            "https://sidwell.ai,https://www.sidwell.ai",
        ).split(",")
        if origin.strip()
    ]

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.lower() in {"production", "prod"}

    @property
    def is_private(self) -> bool:
        return self.DEPLOYMENT_MODE == "private"


LLM_PROVIDERS = ("openrouter", "openai_compatible", "azure_openai", "bedrock", "disabled")


def bedrock_base_url(s: "Settings") -> str:
    """Amazon Bedrock's OpenAI-compatible endpoint in the configured region."""
    return s.LLM_BASE_URL or f"https://bedrock-runtime.{s.LLM_REGION}.amazonaws.com/openai/v1"


def llm_endpoint(s: "Settings") -> Optional[str]:
    if s.LLM_PROVIDER == "bedrock":
        return bedrock_base_url(s) if (s.LLM_BASE_URL or s.LLM_REGION) else None
    return s.LLM_BASE_URL or None


def _host(url: str) -> Optional[str]:
    try:
        return (urlparse(url).hostname or "").lower() or None
    except ValueError:
        return None


def check_settings(s: "Settings") -> List[str]:
    """Problems that make a deployment unsafe or broken. The app refuses to
    start on any of them in production or private mode (see main.py); in local
    development they are only logged."""
    problems: List[str] = []
    strict = s.is_production or s.is_private
    if s.DEPLOYMENT_MODE not in ("cloud", "private"):
        problems.append(f"DEPLOYMENT_MODE must be cloud or private, not {s.DEPLOYMENT_MODE!r}.")
    if s.LLM_PROVIDER not in LLM_PROVIDERS:
        problems.append(f"LLM_PROVIDER must be one of {', '.join(LLM_PROVIDERS)}, not {s.LLM_PROVIDER!r}.")
    if s.LLM_PROVIDER in ("openai_compatible", "azure_openai") and not s.LLM_BASE_URL:
        problems.append(f"LLM_PROVIDER={s.LLM_PROVIDER} needs LLM_BASE_URL.")
    if s.LLM_PROVIDER == "bedrock" and not s.LLM_REGION:
        problems.append("LLM_PROVIDER=bedrock needs LLM_REGION (the AWS region the model runs in).")
    if s.AUTH_PROVIDER not in ("firebase", "oidc"):
        problems.append(f"AUTH_PROVIDER must be firebase or oidc, not {s.AUTH_PROVIDER!r}.")
    if s.AUTH_PROVIDER == "oidc" and not (s.OIDC_ISSUER and s.OIDC_CLIENT_ID):
        problems.append("AUTH_PROVIDER=oidc needs OIDC_ISSUER and OIDC_CLIENT_ID.")
    if s.LOG_FORMAT not in ("text", "json"):
        problems.append(f"LOG_FORMAT must be text or json, not {s.LOG_FORMAT!r}.")
    if strict:
        if s.AUTH_OPTIONAL:
            problems.append("AUTH_OPTIONAL must be false: it lets anyone in without signing in.")
        if s.APP_DATABASE_URL.startswith("sqlite"):
            problems.append("APP_DATABASE_URL points at SQLite; use PostgreSQL.")
        if not s.APP_SECRET_KEY:
            problems.append("APP_SECRET_KEY is not set, so stored connector credentials can't be decrypted after a restart.")
    if s.is_private:
        if s.LLM_PROVIDER == "openrouter":
            problems.append("LLM_PROVIDER=openrouter sends prompts to a public service. Use openai_compatible, "
                            "azure_openai or disabled.")
        endpoint = llm_endpoint(s)
        llm_host = _host(endpoint) if endpoint else None
        if s.DATA_REGIONS and s.LLM_PROVIDER != "disabled":
            if not s.LLM_REGION:
                problems.append("DATA_REGIONS is set, so LLM_REGION must say where the AI model runs.")
            elif s.LLM_REGION not in s.DATA_REGIONS:
                problems.append(f"The AI model runs in {s.LLM_REGION}, outside DATA_REGIONS "
                                f"({', '.join(s.DATA_REGIONS)}): prompts would leave the data's region.")
        if s.LLM_PROVIDER in ("openai_compatible", "azure_openai", "bedrock") and llm_host and llm_host not in s.EGRESS_ALLOWLIST \
                and not _is_internal(llm_host):
            problems.append(f"The AI endpoint {llm_host} isn't in EGRESS_ALLOWLIST.")
        if s.AUTH_PROVIDER != "oidc":
            problems.append("AUTH_PROVIDER must be oidc: Firebase sign-in depends on Google's servers. "
                            "Point OIDC_ISSUER at the firm's identity provider.")
        elif _host(s.OIDC_ISSUER) and _host(s.OIDC_ISSUER) not in s.EGRESS_ALLOWLIST and not _is_internal(_host(s.OIDC_ISSUER)):
            problems.append(f"The sign-in provider {_host(s.OIDC_ISSUER)} isn't in EGRESS_ALLOWLIST.")
        if s.SEED_SAMPLE_DATA:
            problems.append("SEED_SAMPLE_DATA must be false: a customer install starts without demo data.")
    return problems


def _is_internal(host: str) -> bool:
    """A host that is plainly inside the customer's network: a bare service
    name, a private IP, or an internal DNS suffix."""
    import ipaddress

    if "." not in host or host.endswith((".internal", ".local", ".lan", ".corp", ".svc", ".cluster.local")):
        return True
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False


settings = Settings()
