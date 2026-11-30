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
| Access | SSO via OIDC (`AUTH_PROVIDER=oidc`): the web app signs in with the firm's identity provider (authorization code + PKCE) and the API verifies the ID token against the provider's published keys. Owners come from `OIDC_ADMIN_GROUPS`; a directory group `sidwell-entity-<CODE>` limits a person to that consolidation entity, re-read at every sign-in. Whoever prepares a close, a mapping or a consolidation can't approve it. |
| Audit | Every close action is recorded in `activity_events`. Consolidation decisions (rates, mappings, eliminations, approvals, access changes) also go to the hash-chained `audit_chain`; `GET /api/consolidation/audit/verify` recomputes it and names the first altered entry. Planned: export to the firm's log platform. |
| Startup safety | In production or private mode the API refuses to start with unsafe settings: open (no sign-in) access, SQLite, a missing encryption key, sample data seeding, or an AI endpoint outside the allowlist. |
| Operations | `/api/health/live` (process up) and `/api/health/ready` (database reachable and migrated) for the orchestrator's probes. JSON logs with a request ID on every line. |

## Settings for a private install

| Setting | Value |
|---|---|
| `DEPLOYMENT_MODE` | `private` |
| `ENVIRONMENT` | `production` |
| `APP_DATABASE_URL` / `_FILE` | `postgresql://…?sslmode=require` |
| `APP_SECRET_KEY` / `_FILE` | 32+ random bytes, from the vault |
| `LLM_PROVIDER` | `openai_compatible`, `azure_openai`, `bedrock` or `disabled` |
| `LLM_REGION`, `DATA_REGIONS` | where the model runs, and the regions the data may be processed in; startup refuses a model outside them |
| `AUTH_PROVIDER`, `OIDC_ISSUER`, `OIDC_CLIENT_ID` | `oidc`, the identity provider's issuer URL, the app registration's client id |
| `OIDC_ADMIN_GROUPS`, `OIDC_ENTITY_GROUP_PREFIX`, `OIDC_GROUPS_CLAIM` | directory groups that make owners; the prefix for entity-scoped groups; `groups` or `roles` |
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
2. **Done: firm sign-in.** OIDC login in the web app, token verification
   against the identity provider's JWKS, owner role and consolidation entity
   scope from directory groups, no Firebase in private mode.
3. **Partly done: tamper-evident audit.** Consolidation decisions are
   hash-chained and verifiable, with preparer ≠ approver. Still to do: the
   rest of `activity_events`, and export to the firm's log platform.
4. **Data connections inside the firm:** ERP and warehouse connectors on the
   ledger contract (`app/connectors/ledger.py`), read-only service accounts,
   private networking. QuickBooks, NetSuite, Xero and uploaded exports are done.
5. **Packaging for the firm's platform:** Helm chart for Kubernetes, image
   signing and a software bill of materials, backup and restore runbook.
