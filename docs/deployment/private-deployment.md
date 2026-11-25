# Running Sidwell inside a firm's own environment

For: the firm's infrastructure, security and risk reviewers, and the engineers
deploying Sidwell. Status: groundwork in progress (see "Build order" at the end).

## The promise

The firm's financial data stays inside the firm's network. Sidwell runs as
containers the firm operates, stores its state in the firm's database, signs
people in through the firm's identity provider, and makes no outbound call the
firm hasn't allowed by name.

## What runs where

```
   Firm network (private cloud VPC or on-premises)
  ┌──────────────────────────────────────────────────────────────────────────┐
  │                                                                          │
  │  Users ──HTTPS──► Firm load balancer / ingress (TLS terminates here)     │
  │                      │                     │                             │
  │                      ▼                     ▼                             │
  │               Sidwell web app       Sidwell API (FastAPI, stateless,     │
  │               (static files)        N replicas)                          │
  │                                        │   │    │        │               │
  │                         ┌──────────────┘   │    │        └─────────┐     │
  │                         ▼                  ▼    ▼                  ▼     │
  │                   Sidwell database   Firm ledger / ERP /    AI model the │
  │                   (firm's Postgres)  data warehouse         firm hosts or│
  │                                      (read-only accounts)   approves     │
  │                                                                          │
  │   Sidwell worker (1 replica): scheduled pulls ─► same database           │
  │   Firm secrets vault ─► mounted as files into the API and worker          │
  │   Firm identity provider (Entra ID, Okta, Ping…) ◄─ OIDC sign-in          │
  │   Firm log platform (Splunk, Elastic, Datadog…) ◄─ JSON logs on stdout     │
  └──────────────────────────────────────────────────────────────────────────┘
        Outbound to the internet: none by default. Each exception is named in
        EGRESS_ALLOWLIST (for example QuickBooks, if the firm uses it).
```

- **API**: stateless, so it scales horizontally behind the firm's load
  balancer. All state is in the database.
- **Worker**: the same image started with `SCHEDULER_ENABLED=true`, run as a
  single replica so scheduled pulls don't run twice. API replicas run with it
  off.
- **Database**: PostgreSQL 14+ the firm provides (managed or self-hosted).
  Schema changes ship as Alembic migrations, run as a one-off job before a new
  version starts, never implicitly by every replica.

## What Sidwell talks to today, and what replaces it

| Today (Sidwell's hosted service) | Purpose | In a private install |
|---|---|---|
| OpenRouter (`openrouter.ai`) | AI model for chat, planning and variance explanations | `LLM_PROVIDER=openai_compatible` pointing at a model the firm hosts (vLLM, Ollama, an internal gateway), `azure_openai` on the firm's Azure tenant, or `disabled`. With AI off, numbers and checks still work; explanations are written by code. |
| Firebase Authentication (Google) | Sign-in, ID tokens | Firm identity provider over OIDC. **Next slice.** |
| Google public certs (`googleapis.com`) | Verifying Firebase tokens | Replaced by the identity provider's JWKS endpoint (inside the firm). |
| Resend (`api.resend.com`) | Emailing sign-in codes | Not needed with SSO. Invites by link, or the firm's SMTP relay. |
| Intuit QuickBooks APIs | Ledger connector | Only if the firm uses QuickBooks Online, allowed by name. Otherwise the firm's ERP or warehouse over a private connection. |
| Render (hosting), Render Postgres | Running the API, storing state | The firm's container platform and Postgres. |
| Slack webhooks (optional connector) | Notifications | Off unless allowed. |

## Controls

| Area | How Sidwell meets it |
|---|---|
| Data residency | All state in the firm's Postgres; files uploaded for a close are stored there too. No telemetry is sent anywhere. |
| Outbound traffic | `DEPLOYMENT_MODE=private` refuses any HTTP call to a host not in `EGRESS_ALLOWLIST`, and the failure is logged. The firm's network policy should enforce the same list. |
| Secrets | Every secret can be supplied as a file (`APP_SECRET_KEY_FILE`, `LLM_API_KEY_FILE`, `APP_DATABASE_URL_FILE`, …) mounted from the firm's vault, so nothing sensitive sits in environment listings or images. |
| Encryption | TLS at the firm's ingress and to the database (`sslmode=require` in the URL). Connector credentials are encrypted in the database with `APP_SECRET_KEY`. |
| Access | SSO via OIDC; roles mapped from the firm's directory groups (next slice). A preparer can't approve their own close (planned). |
| Audit | Every close action is recorded in `activity_events` with who and when. Planned: hash-chained rows so tampering is detectable, and export to the firm's log platform. |
| Startup safety | In production or private mode the API refuses to start with unsafe settings: open (no sign-in) access, SQLite, a missing encryption key, sample data seeding, or an AI endpoint outside the allowlist. |
| Operations | `/api/health/live` (process up) and `/api/health/ready` (database reachable and migrated) for the orchestrator's probes. JSON logs with a request ID on every line. |

## Settings for a private install

| Setting | Value |
|---|---|
| `DEPLOYMENT_MODE` | `private` |
| `ENVIRONMENT` | `production` |
| `APP_DATABASE_URL` / `_FILE` | `postgresql://…?sslmode=require` |
| `APP_SECRET_KEY` / `_FILE` | 32+ random bytes, from the vault |
| `LLM_PROVIDER` | `openai_compatible`, `azure_openai` or `disabled` |
| `LLM_BASE_URL`, `LLM_API_KEY` / `_FILE` | the firm's model endpoint and key |
| `LLM_PLANNER_MODEL`, `LLM_EXPLAINER_MODEL` | model (or Azure deployment) names |
| `EGRESS_ALLOWLIST` | comma-separated host names, empty for none |
| `SCHEDULER_ENABLED` | `false` on API replicas, `true` on the one worker |
| `RUN_MIGRATIONS_ON_START` | `false`; run `alembic upgrade head` as a release job |
| `LOG_FORMAT` | `json` |
| `CORS_ORIGINS` | the firm's Sidwell web address |

`deploy/private/` has a Docker Compose file and an example settings file that
start this layout against a local Postgres for a pilot.

## Build order

1. **Done in this slice:** deployment mode and startup checks, secrets from
   files, outbound allowlist, switchable AI gateway, health probes, JSON
   logs, hardened image, Compose pilot.
2. **Firm sign-in:** OIDC login in the web app and token verification against
   the identity provider's JWKS in the API, roles from directory groups, no
   Firebase in private mode.
3. **Tamper-evident audit:** hash-chained `activity_events`, export to the
   firm's log platform, preparer ≠ approver.
4. **Data connections inside the firm:** ERP and warehouse connectors on the
   ledger contract (`app/connectors/ledger.py`), read-only service accounts,
   private networking.
5. **Packaging for the firm's platform:** Helm chart for Kubernetes, image
   signing and a software bill of materials, backup and restore runbook.
