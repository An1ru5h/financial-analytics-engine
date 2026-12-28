<!-- readme-gen:start:hero -->
<div align="center">

<img src="frontend/public/sidwell-logo.png" alt="Sidwell logo" width="96">

# Sidwell

**Prove last quarter's numbers, find what didn't match, and explain why.**

[Try the demo](https://sidwell.web.app/demo) (no sign-in) · [Open the app](https://sidwell.web.app) · [Architecture](docs/architecture.md)

</div>
<!-- readme-gen:end:hero -->

<!-- readme-gen:start:badges -->
<div align="center">

[![CI](https://github.com/An1ru5h/financial-analytics-engine/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/An1ru5h/financial-analytics-engine/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-0D2440?style=flat-square)](LICENSE)
![Python 3.11](https://img.shields.io/badge/Python-3.11-0D2440?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0D2440?style=flat-square&logo=fastapi&logoColor=white)
![React 19](https://img.shields.io/badge/React-19-0D2440?style=flat-square&logo=react&logoColor=white)

</div>
<!-- readme-gen:end:badges -->

<!-- readme-gen:start:hook -->
A board member questions a figure after the pack has gone out. The answer is spread across a ledger, a bank export and a budget spreadsheet.

Sidwell is for the controller who has to answer. It rebuilds the reported figures from the ledger, flags what doesn't tie, and links every explanation to the transactions behind it. **Code computes every number. AI only words the explanations, and a person signs them off.**
<!-- readme-gen:end:hook -->

![Quarter review explaining a fuel variance: actual, budget and prior month, a written explanation, and the confirmed and likely drivers with linked transactions](docs/images/quarter-review-explanations.png)

<sub>Quarter review on the built-in sample company.</sub>

<!-- readme-gen:start:features -->
## What it does

| | |
|---|---|
| **Quarter review** | Recalculates reported figures from the ledger, runs exception rules, and explains material variances. |
| **Monthly close** | Ties out the ledger, reconciles the bank, compares against budget, and exports an Excel evidence pack. |
| **Ask Sidwell** | Answers plain-English questions about your numbers and shows the plan or SQL behind the answer. |
| **Documents** | Answers questions over uploaded PDF, Word, Excel, CSV and text files, with citations. |
| **API and MCP** | A versioned public API at `/v1`, and read-only MCP access to a connected source. |

### See what didn't tie

Four rules look for stock received with no bill, duplicate invoices, bank and ledger mismatches, and invoices in the wrong period. Each flag links to its transactions, and you can change each rule's settings.

![Exceptions step showing one flag for each of the four rules, with amounts and linked transactions](docs/images/quarter-review-exceptions.png)
<!-- readme-gen:end:features -->

## Why you can trust the numbers

- **AI can't introduce a dollar amount.** If a variance explanation quotes an amount or transaction that isn't in its facts, Sidwell rejects it and uses wording written by code.
- **Confirmed and likely are kept apart.** A driver read from the ledger is marked Confirmed. A driver inferred from your notes is marked Likely.
- **Nothing is final without a person.** Explanations stay drafts until signed off. A close can require a separate approver.
- **AI is optional.** Set `LLM_PROVIDER=disabled` and the checks, variances and explanations still run.

## Where your data goes

| Setup | What happens |
|---|---|
| **Quarter review, uploaded files** | Names are masked in your browser before upload. The session lives in server memory and is dropped when you end it or after 2 hours idle. |
| **Quarter review, connected ledger** | Sidwell's server reads the ledger and masks names before storing anything in the session. |
| **Hosted app** | Data is stored on Sidwell's hosted service. AI features send the facts they need to the configured model provider. |
| **Private install** | Sidwell runs in your network, on your database, with your choice of model. Outbound calls are blocked unless you allow the host by name. |

The private install has a Docker Compose setup for pilots. Kubernetes packaging is not built yet. See the [private deployment guide](docs/deployment/private-deployment.md).

## Connectors

| Source | Status |
|---|---|
| QuickBooks Online, Xero | Available. Needs OAuth app keys on the server. |
| NetSuite | Available. Tested against a simulated account, [not yet a live one](docs/netsuite-verification.md). |
| Sage Intacct, Dynamics 365 Business Central | Available |
| CSV and Excel exports | Available |
| PostgreSQL, MySQL | Available |
| SAP Business One, SAP S/4HANA | Built, but hidden until verified on a live SAP system |

Accounting connections are read-only.

<!-- readme-gen:start:quick-start -->
## Quick start

You need Python 3.11 and Node.js 20 or later. No AI key is needed to try it.

**1. Start the backend**

```bash
git clone https://github.com/An1ru5h/financial-analytics-engine.git
cd financial-analytics-engine/backend
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt -c constraints.txt
cp .env.example .env              # Windows: copy .env.example .env
```

In `.env`, set `LLM_PROVIDER=disabled`, and set `APP_SECRET_KEY` to the output of:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Then create the database and run the API:

```bash
alembic upgrade head
uvicorn app.main:app --reload     # API docs: http://localhost:8000/docs
```

**2. Start the frontend** in a second terminal, from the repository root

```bash
cd frontend
npm ci
npm start
```

**3. Open <http://localhost:3000/demo>** and choose **Load sample company**.

To turn AI on, set `LLM_PROVIDER` and its key in `.env`. OpenRouter, Azure OpenAI, Amazon Bedrock and any OpenAI-compatible server are supported.
<!-- readme-gen:end:quick-start -->

<!-- readme-gen:start:architecture -->
## How it works

```mermaid
flowchart LR
    SRC["Ledger, bank, budget<br/>and reported figures"] --> CHK["Checks in code<br/>tie-out, reconciliation, variances"]
    CHK --> FACTS["Facts with<br/>transaction links"]
    FACTS --> AI["AI wording<br/>(optional)"]
    AI --> VAL{"Every amount<br/>in the facts?"}
    VAL -- yes --> REV["Person reviews<br/>and signs off"]
    VAL -- no --> CODE["Wording by code"]
    CODE --> REV
    REV --> OUT["Evidence and<br/>audit log"]
```

The [architecture reference](docs/architecture.md) covers the AI layer, close pipeline, data model, API and security.
<!-- readme-gen:end:architecture -->

<!-- readme-gen:start:tree -->
## Project layout

```
backend/
  app/sandbox/         Quarter review
  app/close/           Monthly close
  app/engine/          Ask Sidwell
  app/connectors/      Ledger, database and MCP connectors
  app/consolidation/   Multi-entity consolidation (hidden in the app by default)
  app/core/            Settings, model client, egress control, sign-in
  app/public_api/      Public API at /v1
  tests/               Backend tests
frontend/              React app
deploy/private/        Docker Compose for a private install
docs/                  Architecture, API and deployment guides
```
<!-- readme-gen:end:tree -->

## Tests

```bash
cd backend && pytest
```

CI runs the backend tests and a frontend build on every push and pull request to `main`.

## More docs

- [The problem Sidwell solves](PROBLEM.md)
- [Architecture](docs/architecture.md)
- [API quickstart](docs/api/quickstart.md)
- [Private deployment](docs/deployment/private-deployment.md)

## License

[MIT](LICENSE)
