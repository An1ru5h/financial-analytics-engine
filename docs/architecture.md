# Sidwell architecture

The technical reference for the code. For what Sidwell does and how to run it, see the [README](../README.md).

- [Design principles](#design-principles)
- [System architecture](#system-architecture)
- [The AI layer](#the-ai-layer)
- [Month-end close pipeline](#month-end-close-pipeline)
- [Quarter review](#quarter-review)
- [Ask Sidwell: question routing](#ask-sidwell-question-routing)
- [Connectors and the ledger contract](#connectors-and-the-ledger-contract)
- [Data model](#data-model)
- [API surface](#api-surface)
- [Security and private deployment](#security-and-private-deployment)

---

## Design principles

| Principle | Where it lives |
| :--- | :--- |
| **Numbers come from code, words come from the model.** Tie-outs, reconciliation and variances are pure functions with no AI and no I/O. | `backend/app/close/checks.py` |
| **Every AI claim is validated against its facts.** Unknown `$` amounts, unknown `%`, uncited or invented transaction IDs reject the answer; a code-written explanation replaces it and the rejection reason is stored. | `backend/app/close/explain.py` → `validate()` |
| **The model sees aggregates, not the ledger.** Close and consolidation Q&A build numbered fact lists from a persisted run; the model sees nothing else. | `backend/app/close/ask.py`, `backend/app/consolidation/ask.py` |
| **LLM is optional.** With `LLM_PROVIDER=disabled` or an outage, every path degrades to deterministic output (heuristic plans, code explanations, keyword-matched facts). | `backend/app/core/llm.py`, `backend/app/engine/planner.py` |
| **Sign-off stays human.** Preparer/approver separation is enforced in the engine; the public API cannot approve. | `close/engine.py` → `approval_conflict()`, `public_api/app.py` |
| **Tamper-evident audit.** Consolidation actions are written to a SHA-256 hash chain that `verify()` can replay. | `backend/app/consolidation/audit.py` |

---

## System architecture

```mermaid
flowchart LR
    subgraph Client
        UI["React 19 SPA<br/>frontend/src/App.js"]
        EXT["API clients<br/>(API key)"]
        AGENT["MCP clients"]
    end

    subgraph API["FastAPI · backend/app/main.py"]
        R["/api/* routers<br/>app/api/*.py"]
        V1["/v1 public API<br/>app/public_api/app.py"]
        MCPR["/api/mcp<br/>app/api/mcp.py"]
    end

    subgraph Core["Domain engines"]
        ORCH["Analysis engine<br/>app/engine/orchestrator.py"]
        CLOSE["Close engine<br/>app/close/engine.py"]
        CONS["Consolidation<br/>app/consolidation/engine.py"]
        WB["Workbench & recipes<br/>app/workbench/"]
        RAG["Document RAG<br/>app/engine/rag.py"]
    end

    subgraph AI["AI boundary"]
        LLM["app/core/llm.py<br/>OpenRouter · OpenAI-compatible ·<br/>Azure OpenAI · Bedrock · disabled"]
        EG["app/core/egress.py<br/>allowlist in private mode"]
    end

    subgraph Data
        DB[("SQLAlchemy 2.0<br/>SQLite dev / Postgres prod<br/>Alembic migrations")]
        CONN["Connectors<br/>app/connectors/"]
        ERP["QuickBooks · Xero · NetSuite ·<br/>TB/GL file exports · SQL DBs"]
    end

    SCHED["APScheduler pulls<br/>app/tasks/scheduler.py"]

    UI --> R
    EXT --> V1
    AGENT --> MCPR
    R --> ORCH & CLOSE & CONS & WB & RAG
    V1 --> CLOSE
    MCPR --> CONN
    ORCH & CLOSE & CONS & RAG --> LLM
    LLM --> EG
    CLOSE & CONS & ORCH --> CONN
    CONN --> ERP
    SCHED --> CONN
    Core --> DB
```

The FastAPI app (`backend/app/main.py`) registers 21 routers under `/api/*` and mounts a separately versioned public app at `/v1`. Long-running closes run on a worker thread (`app/close/jobs.py`) and stream progress through `CloseRun` rows the browser polls. Chat answers stream over SSE from `POST /api/chat/stream`, driven by the `EventSink` abstraction in `app/engine/events.py`, so the same pipeline serves streaming and non-streaming callers unchanged.

---

## The AI layer

All model traffic goes through **one module**, `backend/app/core/llm.py`, which builds an OpenAI-SDK client for the configured `LLM_PROVIDER`:

| Provider | Use |
| :--- | :--- |
| `openrouter` | Hosted default |
| `openai_compatible` | Customer-run vLLM, Ollama, LiteLLM, internal gateway (`LLM_BASE_URL`) |
| `azure_openai` | Azure OpenAI in the customer's tenant |
| `bedrock` | Amazon Bedrock in `LLM_REGION` |
| `disabled` | No model; every feature falls back to code |

Two model roles are configured separately: `LLM_PLANNER_MODEL` (query planning, SQL, JSON drafting) and `LLM_EXPLAINER_MODEL` (narrative). Outbound HTTP passes through `app/core/egress.py`, which in `DEPLOYMENT_MODE=private` only allows hosts in `EGRESS_ALLOWLIST` or obviously internal addresses and raises `EgressBlocked` otherwise.

### AI components

| Component | File | What the model does | Guardrail |
| :--- | :--- | :--- | :--- |
| Variance explainer | `close/explain.py` | 1–2 sentence explanation + `nature` + `cited_txn_ids` as JSON (`temperature=0.1`) | `validate()`: amounts within $1 / 1%, % within 0.6pt of the computed variance, every cited txn must be in the facts, at least one citation. Fails → `code_explanation()` |
| Query planner | `engine/planner.py`, `engine/plan.py` | NL question → `AnalysisPlan` DSL over the dataset's registered schema | Field refs validated against `Field` rows; `_heuristic_plan()` when the model is off |
| Executor | `engine/executor.py` | none (pure code) | Compiles the plan to parameterised SQL pushdown, or a local Polars path |
| Free-form SQL | `engine/freeform.py` | Classifies the question; may write one read-only SQL query | `check_sql()`: single `SELECT`, whitelisted tables, no risky functions, row limit; SQL shown as evidence |
| Close Q&A | `close/ask.py` | Answers from facts built off the latest `CloseRun` | Model sees only derived facts; keyword retrieval fallback |
| Consolidation Q&A | `consolidation/ask.py` | Answers from numbered group-level facts | Aggregate-only boundary; scored by `consolidation/evals.py` |
| Journal-entry drafter | `engine/je_draft.py` | Plain English → balanced debit/credit lines | Draft only; posting goes through `api/journal_entries.py`, which re-checks balance and audits |
| Document RAG | `engine/rag.py` | Cited answers over uploaded PDF/DOCX/XLSX/CSV/TXT | `text-embedding-3-small` chunks in `DocumentChunk`, cosine top-k |
| System prompt | `prompts/sidwell_system_prompt.md`, `engine/sidwell_prompt.py` | Persona and rules for the narrative step | Unknown `{{placeholders}}` sent as "not configured" so the model doesn't guess |

### The number-quoting guardrail

```mermaid
sequenceDiagram
    participant E as close/engine.py
    participant C as close/checks.py
    participant X as close/explain.py
    participant M as core/llm.py (EXPLAINER_MODEL)

    E->>C: compute_variances(ledger rows, budget, materiality)
    C-->>E: variance lines (pure code)
    loop each material variance
        E->>X: driver_facts(line, gl_month, gl_prior)
        Note over X: group postings by counterparty,<br/>rank changes, top 12 postings
        X->>M: system rules + facts JSON
        M-->>X: {explanation, nature, cited_txn_ids}
        X->>X: validate(answer, facts)
        alt passes
            X-->>E: explained_by = "ai"
        else quotes unknown $ / % or txn
            X-->>E: code_explanation(facts)<br/>+ rejection reason stored
        end
    end
    E->>E: persist CloseVarianceLine rows
```

---

## Month-end close pipeline

`run_close()` in `backend/app/close/engine.py` is the core of the product.

```mermaid
flowchart TD
    A["Ledger source<br/>QuickBooks / NetSuite / uploaded TB + GL"] --> B["Standard ledger contract<br/>connectors/ledger.py · posting_ledger.py"]
    I["Bank statement + budget<br/>close/uploads.py · close/inputs.py"] --> P["Pinned on ClosePeriod"]
    B --> C1["auto_mapping()"]
    C1 --> C2["tie_out_checks()<br/>TB vs GL vs prior"]
    P --> C3["reconcile_bank()"]
    B --> C3
    P --> C4["compute_variances()<br/>materiality_threshold()"]
    B --> C4
    C2 & C3 --> EX["CloseException rows"]
    C4 --> XP["explain.py<br/>AI + validate()"]
    XP --> VL["CloseVarianceLine rows"]
    EX & VL --> RUN["CloseRun (results_json, progress)"]
    RUN --> REV["Review: preparer comments,<br/>approver sign-off<br/>approval_conflict() / blockers()"]
    REV --> PACK["Excel evidence pack<br/>close/evidence.py"]
```

Re-running a period carries earlier review decisions forward: exception status and notes by key, line comments always, and line approvals only if the line's numbers are unchanged. `ClosePolicy.require_separate_approver` blocks the person who ran the close from approving it.

Ledger files from any ERP are parsed by `close/ledger_files.py`, which finds header rows, guesses column mappings, accepts user corrections, and reports anything it couldn't read instead of guessing.

---

## Quarter review

`backend/app/sandbox/` runs the guided review behind `/demo` and the app's Quarter review page.

| Step | File |
| :--- | :--- |
| Session store: in memory only, dropped on end or after 2 hours idle | `store.py` |
| Read ledger, bank, budget and reported figures | `ingest.py` |
| Pull a quarter from a connected ledger | `connect.py` |
| Mask names and personal data | `scrub.py`; browser side in `frontend/src/components/sandbox/masking/` |
| Rebuild reported figures from the ledger | `tieout.py` |
| Exception rules with adjustable settings | `rules.py` |
| Find drivers, word them, validate the wording | `explain.py`, `context.py` |
| Hash-chained session log | `audit.py` |

Uploads must arrive already masked: the API refuses a ledger with unmasked counterparties. A ledger pulled from a connected system is masked on the server before it is stored in the session.

---

## Ask Sidwell: question routing

`POST /api/chat/message` and `/api/chat/stream` (`backend/app/api/chat.py`) try specialist answerers in order before the general analysis engine:

```mermaid
flowchart TD
    Q[User question] --> J{"je_draft.is_je_request?"}
    J -- yes --> JD[Draft journal entry]
    J -- no --> CQ{"close.ask.is_close_question?"}
    CQ -- yes --> CA[Answer from latest CloseRun facts]
    CQ -- no --> KQ{"consolidation.ask<br/>.is_consolidation_question?"}
    KQ -- yes --> KA[Answer from ConsolidationRun facts]
    KQ -- no --> O["Orchestrator.execute_and_explain()"]
    O --> PL["planner.generate_plan()"] --> EXE["QueryExecutor<br/>SQL pushdown or Polars"]
    EXE -- plan can't express it --> FF["freeform.py<br/>checked read-only SQL"]
    FF -- no data answer --> RG["rag.py<br/>document answer"]
    EXE & FF & RG --> NAR["Explainer narrative<br/>+ evidence (plan, SQL, audit metadata)"]
    NAR --> RP["report.decorate()<br/>if a document was asked for"]
```

Each stage reports progress through `EventSink.stage(...)` so the UI can show "planning → querying → explaining" live.

---

## Connectors and the ledger contract

Every source implements `SourceConnector` (`connectors/base.py`) and is built by `connectors/factory.py`.

| Connector | File |
| :--- | :--- |
| QuickBooks Online (OAuth) | `quickbooks_connector.py`, `api/quickbooks.py` |
| Xero (OAuth) | `xero_connector.py`, `api/xero.py` |
| NetSuite (tested against a simulated account; see `docs/netsuite-verification.md`) | `netsuite_connector.py`, `scripts/verify_netsuite.py` |
| Sage Intacct | `sage_intacct_connector.py` |
| Dynamics 365 Business Central | `business_central_connector.py` |
| SAP Business One, SAP S/4HANA (built, hidden in the app until verified on a live system) | `sap_business_one_connector.py`, `sap_s4hana_connector.py` |
| ERP file exports (TB, GL detail, COA) | `file_ledger.py`, `close/ledger_files.py` |
| Any SQLAlchemy database | `sqlalchemy_connector.py` |
| Built-in sample data | `sample_connector.py`, `app_table_connector.py` |

Sources that give raw postings rather than finished reports go through `PostingLedger` (`connectors/posting_ledger.py`), which normalises account types and produces the same standard ledger tables, so every source closes the same way.

`connectors/mcp_server.py` wraps one `DataSource` as a read-only MCP server (`test_connection`, `list_tables`, `query`, `read_table`), session-scoped and revocable via `/api/mcp`.

---

## Data model

Defined in `backend/app/db/models.py`, versioned with Alembic (`backend/alembic/versions/`).

```mermaid
erDiagram
    Organization ||--o{ User : has
    Organization ||--o{ DataSource : owns
    DataSource ||--o{ Dataset : exposes
    Dataset ||--o{ Field : "semantic schema"
    DataSource ||--o{ LedgerFile : uploads
    Organization ||--o{ ClosePeriod : closes
    ClosePeriod ||--o{ CloseRun : runs
    CloseRun ||--o{ CloseException : finds
    CloseRun ||--o{ CloseVarianceLine : explains
    Organization ||--|| ClosePolicy : sets
    Organization ||--o{ ConsolidationGroup : has
    ConsolidationGroup ||--o{ GroupEntity : contains
    ConsolidationGroup ||--o{ ConsolidationRun : runs
    ConsolidationRun ||--o{ EliminationEntry : posts
    GroupEntity ||--o{ AccountMapping : maps
    Organization ||--o{ AuditChainEntry : "hash chain"
    Organization ||--o{ Document : stores
    Document ||--o{ DocumentChunk : "embedded chunks"
    Organization ||--o{ ApiKey : issues
```

Other tables: `Conversation`, `ChatMessageRow`, `SavedAnalysis`, `ScheduledPull`, `WriteAuditLog`, `Workflow` / `WorkflowRun` / `WorkflowStepRun` / `WorkflowApproval`, `ActivityEvent`, `GroupAccount`, `EntityAccess`, `FxRate`, `OrganizationInvite`, `EmailOtp`, plus the sample `Transaction` and `Budget` tables.

---

## API surface

| Prefix | Router | Purpose |
| :--- | :--- | :--- |
| `/api/close` | `api/close.py` | Periods, sync and async runs, inputs, ledger files, policy, exception/variance review, approve/reopen, evidence pack |
| `/api/chat` | `api/chat.py` | `message`, `stream` (SSE), conversations, history |
| `/api/consolidation` | `api/consolidation.py` | Groups, mappings, FX rates, runs, drill-down |
| `/api/sources`, `/api/connectors`, `/api/datasets` | | Connect sources, register datasets and fields |
| `/api/journal-entries`, writes under `/api/datasets` | `api/journal_entries.py`, `api/writes.py` | Audited write-back |
| `/api/workbench`, `/api/workflows`, `/api/activity` | | Combine files, recipes, activity log |
| `/api/documents` | `api/documents.py` | Upload and query documents (RAG) |
| `/api/mcp` | `api/mcp.py` | Spawn and revoke per-source MCP sessions |
| `/api/auth`, `/api/me`, `/api/invites`, `/api/api-keys` | | Email OTP, OIDC SSO, invites, keys |
| `/v1/*` | `public_api/app.py` | Versioned public API (ledgers, periods, run close, variances, evidence). Docs at `/v1/docs`. No approval endpoint by design. |

See `docs/api/quickstart.md`.

---

## Security and private deployment

- **Private mode** (`DEPLOYMENT_MODE=private`): egress allowlist, no sample seeding, no `create_all`, migrations run as a separate step. Layout in `deploy/private/docker-compose.yml`: read-only containers, `cap_drop: ALL`, `no-new-privileges`, secrets mounted as files (`*_FILE` env vars). Guide: `docs/deployment/private-deployment.md`.
- **Credentials at rest**: Fernet encryption keyed from `APP_SECRET_KEY` (`core/crypto.py`).
- **Auth**: email OTP, OIDC SSO (`core/oidc.py`), hashed API keys (`core/api_keys.py`), rate limiting (`core/rate_limit.py`).
- **Entity-scoped access** for consolidation (`consolidation/access.py`).
- **Audit**: `WriteAuditLog` for write-back, `ActivityEvent` for workflow activity, hash-chained `AuditChainEntry` for consolidation.
