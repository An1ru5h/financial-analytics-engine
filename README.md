# 📊 Sidwell — Financial Analytics & Budget Variance Platform

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-009688.svg?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/React-19.0+-61DAFB.svg?logo=react&logoColor=black)](https://react.dev/)
[![SQLite](https://img.shields.io/badge/Database-SQLite%20%2F%20SQLAlchemy-003B57.svg?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Firebase](https://img.shields.io/badge/Hosting-Firebase-FFCA28.svg?logo=firebase&logoColor=black)](https://firebase.google.com/)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-sidwell.web.app-4285F4.svg?logo=google-chrome&logoColor=white)](https://sidwell.web.app)

> **Live Application**: 🌐 [https://sidwell.web.app](https://sidwell.web.app)

> An end-to-end financial data analytics and intelligence platform designed to automate financial data ingestion, perform multi-dimensional Budget vs. Actual variance analysis, and provide interactive insights via analytical dashboards and natural language querying.

---

## 📌 Project Overview

Organizations often face significant friction reconciling financial transactions against planned budgets across distributed business units. **Sidwell** solves this by establishing a centralized data pipeline, structured relational schema, and interactive analytical interface for financial decision-making.

### 🎯 Key Analytical Capabilities
* **Budget vs. Actual Variance Analysis**: Computes financial variance, burn rate, and revenue tracking across departments, categories, and periods.
* **Multi-Dimensional Financial Modeling**: Tracks revenue and operational expenses categorized across 5 departments (`Sales`, `Engineering`, `Marketing`, `HR`, `Finance`), 9 expense/revenue streams, 3 global regions (`US`, `EMEA`, `APAC`), and vendor allocations.
* **Automated Data ETL & Connectors**: Automated ingestion pipeline for parsing, validating, and normalizing raw financial logs into clean relational SQL tables.
* **Interactive Business Intelligence Interface**: Real-time visual data explorer with filtering, trend discovery, and natural language query assistance.

---

## 🏗️ System Architecture

```mermaid
graph TD
    A[Raw Financial Data / CSV / APIs] -->|ETL & Ingestion Pipeline| B(FastAPI Backend)
    B -->|Schema Validation & ORM| C[(SQLite / SQLAlchemy DB)]
    C -->|Aggregations & Variance Engine| B
    B -->|RESTful Endpoints| D[React Frontend Dashboard]
    D -->|Hosting| E[Firebase Hosting]
```

---

## 🛠️ Technology Stack

| Layer | Technologies |
| :--- | :--- |
| **Data & Backend** | Python, FastAPI, SQLAlchemy, SQLite, Pydantic |
| **Analytics & Processing** | Pandas, Data Aggregations, Statistical Variance Modeling |
| **Frontend & UI** | React, Modern CSS / Tailwind, React Markdown |
| **Deployment & DevOps** | Firebase Hosting, Uvicorn, Docker-ready |

---

## 📊 Data Model & Schema

The relational database architecture is modeled around two core entities:

* `Transaction`: Captures granular transactional logs including date, account type (`Revenue`/`Expenses`), department, category, global region, vendor, currency, and actual amount.
* `Budget`: Defines periodic financial allocations across identical dimensional slices to enable direct variance benchmarking (`Budget vs. Actual`).

---

## 🚀 Getting Started

### Prerequisites
* Python 3.10+
* Node.js 18+ and npm
* Git

### 1. Clone the Repository
```bash
[git clone https://github.com/<your-username>/financial-analytics-engine.git](https://github.com/An1ru5h/financial-analytics-engine/tree/main)
cd financial-analytics-engine
```

### 2. Backend Setup
```bash
cd backend
python -m venv venv

# Windows:
.\venv\Scripts\activate
# macOS/Linux:
# source venv/bin/activate

pip install -r requirements.txt

# Seed synthetic financial dataset (Jan - Jun 2026)
python seed.py

# Start FastAPI server
uvicorn app.main:app --reload
```
*Backend runs on: `http://localhost:8000` (API Docs: `http://localhost:8000/docs`)*

### 3. Frontend Setup
```bash
cd ../frontend
npm install
npm start
```
*Frontend runs on: `http://localhost:3000`*

---

## 📈 Sample Business Insights & Queries

* **Departmental Variance:** Identify cost overruns in Engineering Cloud/Software spend vs. assigned Q1/Q2 budgets.
* **Regional Performance:** Compare revenue attainment across APAC, EMEA, and US markets.
* **Vendor Consolidation:** Analyze top 5 vendor expenditures across software and cloud infrastructure to uncover cost-saving opportunities.

---

## 📜 License
Distributed under the MIT License. See `LICENSE` for more information.
