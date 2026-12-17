# Oota CFO

### AI-Powered Financial Intelligence for Restaurant Businesses

Oota CFO is a multi-outlet restaurant financial intelligence platform that combines a structured data-ingestion web console with a conversational Telegram financial assistant.

Restaurant administrators upload `.csv` and `.xlsx` / `.xls` operational spreadsheets through a React dashboard, validate and normalize records deterministically, store original files in private Supabase Storage, commit verified data to Supabase PostgreSQL after explicit confirmation, and review KPIs, outlet/channel charts, and ambiguous vendor payment allocations in the built-in CFO Overview dashboard. Restaurant owners and finance leads then ask natural-language questions via Telegram text or voice notes—covering POS sales, outlet rankings, average order value (AOV), aggregator settlements, vendor payables and overdue aging, bank liquidity, cash-UPI reconciliation, smart payment budget plans, proactive `/digest` briefings, `/proof` audit trails, `/report` PDF board packs, and PostgreSQL-persisted multi-step hypothetical scenarios—receiving answers computed strictly from committed PostgreSQL records.

Both interfaces are powered by a **single FastAPI backend** and a **single Supabase PostgreSQL source of truth**.

---

## Live Demo & Evaluator Quick-Start

> **Note:** Both services are hosted on Render's Free tier against the pre-loaded dummy restaurant dataset (`Namma Oota Kitchens Pvt Ltd`, Sep–Nov 2026). If the services have been idle for 15+ minutes, the very first request may take **30–50 seconds** to cold-start.

| Resource | Live Link / Value |
|---|---|
| **Web Dashboard (Upload, CFO Overview & Reconciliation)** | [https://oota-cfo-frontend.onrender.com/](https://oota-cfo-frontend.onrender.com/) |
| **Backend API Health Probe** | [https://oota-cfo-backend.onrender.com/health/ready](https://oota-cfo-backend.onrender.com/health/ready) |
| **Telegram Bot (`@OotaCFOAssistantBot`)** | [https://t.me/OotaCFOAssistantBot](https://t.me/OotaCFOAssistantBot) |
| **Demo Admin Access Key** *(sandbox dummy dataset only)* | `Kg7dAjUeqy4Hyj1F-nqho25zshTOtra_9RV0pHPq_MhNJ2pLSnLTIttyxsnefc1W` |

*(Security note: Never expose a real production `ADMIN_API_KEY` publicly; rotate it and keep it secret for live business deployments.)*

### Quick Guide — Web Dashboard
1. Open [https://oota-cfo-frontend.onrender.com/](https://oota-cfo-frontend.onrender.com/).
2. Paste the **Demo Admin Access Key** above into the **Admin Access Key** input box (stored in session memory only).
3. **Check Uploaded Data & Upload Files (`Data Import` tab):**
   - Click **Load history** to see previously committed batches, row counts, and timestamps.
   - Or drag and drop `.csv` / `.xlsx` / `.xls` files → click **Upload and Validate Data** (Step A dry-run preview) → review validation tables/warnings and click **Confirm Import** (Step B commit).
4. **Inspect KPIs & Reconciliation (`CFO Overview` tab):**
   - Click **CFO Overview** in the top navigation bar → click **Load overview** (optionally filter by **From** / **To** dates).
   - View POS Net Sales, AOV (excl. Catering), Closing Bank Balance, Overdue Payables, Recharts Outlet/Channel bar charts, Top Overdue Vendors, and Aggregator Settlement Gaps.
   - Scroll to **Payment Allocation Review** to inspect lump-sum bank transfers matched to multiple bills (`Needs Review`) and click **Confirm Match** or **Reject**.

### Quick Guide — Telegram Bot (`@OotaCFOAssistantBot`)
1. Open [https://t.me/OotaCFOAssistantBot](https://t.me/OotaCFOAssistantBot) in Telegram and tap **Start** (or message `"Hi"`). *(Open to any private 1-on-1 Telegram chat; group chats are blocked.)*
2. **Ask by Text or Voice Note:**
   - *"What were total net sales in November 2026?"*
   - *"Compare Zomato payouts against POS sales for each outlet in October 2026."*
   - *"Show my top 5 overdue vendors as of November 30, 2026."* → Follow up with *"For the second vendor, what if I pay their overdue balance today?"*
   - *"I have ₹5,00,000 today — which vendors should I pay first?"*
   - Send a **voice note** asking any question — the bot replies with `_Heard: "..."_` followed by verified numbers.
3. **Try Built-In CFO Commands:**
   - `/digest` — Instant morning CFO health briefing
   - `/proof` (or *"Show proof"*) — Calculation formula, row counts, and Excel sheet/row lineage for your last answer
   - `/report 2026-10` — Generates and sends an A4 PDF board pack directly in Telegram
   - `/status` — Row counts across committed Supabase tables
   - `/reset` — Clears your DB-persisted conversation context for a fresh topic

---

## Problem Statement

Multi-outlet restaurant chains typically operate across fragmented exports and spreadsheets: daily POS channel reports, vendor purchase bills, weekly Swiggy and Zomato settlement sheets, corporate catering invoices, petty cash logs, cashier EOD cash/UPI reconciliations, and bank statements.

Manual consolidation across these sheets causes recurring operational bottlenecks:
- **Fragmented financial records** across separate spreadsheets with inconsistent date formats, naming variants, and missing fields.
- **Slow, repetitive reconciliation** between aggregator expected payouts, short payments, overdue cycles, and bank credits.
- **Delayed visibility into vendor payables**, credit terms, and true invoice overdue aging.
- **Error-prone ad-hoc spreadsheet analysis** instead of conversational, auditable access to verified financial figures.

Oota CFO solves this by centralizing ingestion behind deterministic Pandera and Decimal business rules, preserving full source-file and row-level lineage in PostgreSQL, and separating **LLM language understanding** from **deterministic financial computation**.

---

## Core Capabilities

### A. Financial Data Management, CFO Overview & Reconciliation (`frontend/` + `backend/`)
- **Multi-file Drag-and-Drop Web Upload:** React + TypeScript upload console accepting `.csv`, `.xlsx`, and `.xls` files with client-side extension and mode detection (`Auto-detect` or explicit dataset selection).
- **File Security & Integrity:** Extension allowlist, size limits, magic-byte inspection, archive zip-bomb / macro checks, CSV encoding validation, and SHA-256 deduplication.
- **Two-Step Dry-Run vs. Explicit Commit:**
  - **Step A (Dry-Run):** Validates, parses, normalizes dates/currencies/identities, uploads raw files to the private `financial-imports` Supabase Storage bucket, computes row-level errors, warnings, and normalized table previews without writing canonical financial rows.
  - **Step B (Commit):** Writes canonical records to PostgreSQL inside an atomic tenant-scoped transaction only after explicit administrator confirmation (with optional NDJSON streaming progress updates and mandatory warning acknowledgment when warnings are present).
- **CFO Financial Overview Dashboard:** Interactive **CFO Overview** tab displaying live KPI cards (POS Net Sales, AOV excl. Catering, Closing Bank Balance, Overdue Payables & Aggregator Gap), date-range filtering, Recharts outlet/channel revenue visualizations, top overdue vendors, and aggregator shortfall tables.
- **Payment Allocation Review Workflow:** Dedicated administrator review UI for ambiguous bank-debit-to-purchase-invoice matches (`proposed_needs_review`), supporting explicit **Confirm Match** and **Reject** audit sign-offs without issuing destructive `DELETE` operations.

### B. Conversational Financial Assistant (`backend/app/telegram/` + `backend/app/analytics/`)
- **Telegram Text & Voice Interface:** Supports natural-language text questions and Telegram voice/audio notes (`.oga`/`.ogg`/`.mp3`/`.wav`/`.m4a`, downloaded via `getFile`, normalized to `audio/*` MIME types, transcribed via Gemini, and echoed as `_Heard: "..."_`) over `getUpdates` dev polling or authenticated HTTPS webhooks.
- **Flexible Private-Chat Access Control:** Supports strict numeric user allowlists (`TELEGRAM_ALLOWED_USER_IDS`) or open private-chat access (`TELEGRAM_ALLOW_ALL_USERS=true`), while always blocking non-private/group chats (`denied_non_private`).
- **Warm, Natural Conversation Flow:** Handles casual greetings (*"Hi"*), thank-yous (*"Thanks!"*), and goodbyes (*"Bye"*) politely without dumping command walls or overwriting active financial context, and appends varied, topic-relevant follow-up nudges while keeping strict numeric accuracy guards intact.
- **Structured Query Planning & Audit Proof:** Google Gemini (`google-genai`) maps questions to a strict Pydantic `FinancialQueryPlan`. Users can type `/proof` or ask *"Show proof"* after any answer to inspect the exact `metric_id`, formula, filtered date column, matched DB row count, and sample Excel `raw_import_rows` sheet/row lineage.
- **Proactive `/digest`, Smart Treasury Planner & Executive PDF Reports:**
  - `/digest`: Proactive CFO briefing summarizing POS revenue pulse, closing bank balance vs. overdue payables buffer, top 3 overdue vendors, aggregator gaps, petty cash missing-bill alerts, and Cash-UPI variances.
  - **Smart Payment Budget Planner (`payment_budget_plan`):** Actionable treasury planning (*"I have ₹5,00,000 today—who should I pay?"*) using exact `Decimal` greedy prioritization (oldest overdue first) while verifying post-payment bank liquidity as a read-only hypothetical plan.
  - `/report [YYYY-MM]`: Generates a multi-section ReportLab A4 executive PDF board pack directly from committed PostgreSQL metrics and delivers it in Telegram via `sendDocument`.
- **PostgreSQL-Persisted Multi-Turn Memory:** Isolated per `(tenant_id, chat_id, sender_id)` sessions stored in `conversation_sessions` survive backend/polling restarts, retain validated `prior_context_json` (`schema_version = 1`), bound chat history turns, prune stale cross-domain turns, and reset cleanly via `/reset` or `/clear`.

### C. Financial Analytics (`backend/app/analytics/metrics_registry.py`)

#### Implemented Metrics (23 Approved Definitions)

| Category | Metric ID | Description |
|---|---|---|
| **Sales Performance** | `net_sales` | POS net sales after discounts and loyalty redemptions, excluding GST (`daily_sales`) |
| | `gross_sales` | Gross POS sales before discounts and loyalty redemptions |
| | `total_billed` | Customer billed POS total including GST |
| | `orders_count` | Total POS order count across channels |
| | `monthly_sales_growth` | Month-over-month net sales change amount and percentage (`YYYY-MM`) |
| **Outlet & Channel Analysis** | `sales_by_outlet` | Outlet ranking by net sales, orders, and total billed |
| | `sales_by_channel` | Revenue and order share across Dine-in, Takeaway, Swiggy, Zomato, and Catering |
| **Average Order Value** | `average_order_value` | Default AOV excluding Catering from both net sales numerator and orders denominator |
| | `average_order_value_including_catering` | Explicit all-channel AOV including Catering high-ticket orders |
| **Aggregator Payouts** | `aggregator_payout_received` | Actual payouts received from Swiggy or Zomato by payout date or outlet |
| | `aggregator_payout_expected` | Expected payouts, deductions, received payouts, and POS aggregator net sales comparison (`period_to` default) |
| | `aggregator_short_and_unreceived` | Breakdown separating `Short received` shortfalls from overdue `Not received` and `Pending - not yet due` settlements |
| **Vendor Payables & Aging** | `vendor_purchases_total` | Total billed purchases (`invoice_total` and `taxable_value`) by vendor, category, or cost center |
| | `vendor_outstanding_balance` | Unpaid vendor balances with full-dataset distinct vendor counts before display truncation |
| | `vendor_overdue_balance` | Past-due unpaid invoices ranked by overdue amount or oldest overdue duration |
| | `vendor_aging` | Aging buckets (`not_yet_due`, `1-30`, `31-60`, `61-90`, `90+` days) keeping contractual `credit_days` separate from actual overdue days |
| **Catering Receivables** | `catering_receivables` | Corporate/event catering billing, receipts, and unpaid receivables (tracked separately from POS `daily_sales`) |
| **Bank & Cash Operations** | `bank_closing_balance` | Latest closing bank balance alongside opening balance snapshot and debits/credits |
| | `bank_operating_outflows` | Categorized bank withdrawals (rent, salaries, BESCOM utilities, GST challans, vendor NEFT/IMPS, bank charges) |
| | `cash_upi_variance` | Physical cash and UPI variances vs. POS reports by outlet |
| | `petty_cash_spend` | Outlet-level petty cash disbursements and bill availability |
| | `cash_reconciliation` | Reconciles `POS cash + cash variance - petty cash - bank cash deposits` |
| | `overdue_payables_cash_impact` | Point-in-time bank balance buffer after paying overdue vendor payables |

#### Explicitly Unsupported Financial Calculations
Where required source ledgers are unavailable in the uploaded datasets, the planner and deterministic guardrails **explicitly refuse to fabricate estimates** and state what additional data is needed:
- **EBITDA, Net Profit, and Net Profit Margin** (missing full operating expense accruals, outlet-level payroll splits, depreciation, interest, and tax provisions)
- **Outlet-Level Profitability / Most Profitable Outlet** (salaries are bulk bank debits with no outlet breakdown; Central Kitchen & Staff Canteen bills are not transferred across outlets)
- **Food Cost Percentage & Gross Margin / COGS** (purchase invoices capture summary billed purchases, not opening/closing stock or recipe consumption)
- **Inventory Wastage / Spoilage** (no inventory stock-movement or spoilage logs exist)
- **Free Cash Flow (FCF)** and **Order-Level Aggregator/Cashier Variance Root Causes** where source logs are absent

---

## System Architecture

```mermaid
flowchart LR
    subgraph Entry1["Entry Point 1 — Admin Upload, CFO Overview & Allocation Review"]
        Admin["Restaurant Administrator"] --> ReactUI["React Dashboard<br/>(TanStack Start + Vite + Recharts)"]
        ReactUI -->|"POST /import & /commit<br/>GET /analytics/overview<br/>GET/POST /reconciliation/allocations"| FastAPI["FastAPI Backend"]
        FastAPI --> Ingestion["File Security + CSV/XLSX Parser<br/>+ Normalizer + Pandera/Decimal Validators"]
        Ingestion -->|"Raw files"| SupaStorage[("Supabase Private Storage<br/>(financial-imports)")]
        Ingestion -->|"Atomic RLS commit"| SupaDB[("Supabase PostgreSQL<br/>(oota_app_role + RLS)")]
    end

    subgraph Entry2["Entry Point 2 — Conversational Telegram Assistant (Text & Voice)"]
        Owner["Restaurant Owner"] -->|"Text, Voice Note (.oga),<br/>/digest, /report, /proof"| TgAPI["Telegram Bot API<br/>(dev polling / webhook)"]
        TgAPI -->|"Private chat -> Tenant + DB session"| FastAPI
        FastAPI -->|"Audio transcription +<br/>Question + prior_context"| GeminiPlan["Gemini Audio & Query Planner<br/>(google-genai)"]
        GeminiPlan -->|"Typed JSON"| PydanticVal["Pydantic FinancialQueryPlan<br/>+ Metric Registry Allowlist"]
        PydanticVal -->|"Approved metric / budget / scenario"| QueryExec["SQLAlchemy Core/ORM Executor<br/>+ Decimal Engine + ReportLab PDF"]
        QueryExec -->|"Tenant-scoped read/write SQL"| SupaDB
        QueryExec -->|"Verified summary, rows & audit trail"| GuardedExplain["Deterministic Formatter + Integrity Guard<br/>+ Natural Gemini Narration"]
        GuardedExplain --> TgAPI
    end
```

### Key Architectural Rules
- **No LLM-generated SQL:** Gemini never generates or executes SQL against PostgreSQL.
- **No LLM-computed financial totals:** Authoritative calculations execute deterministically in PostgreSQL (`NUMERIC`) and Python (`Decimal`).
- **Synchronous request-lifecycle ingestion:** File parsing, validation, and explicit commits run directly within FastAPI without Celery, Redis, or external background worker queues.
- **Single source of truth:** Both the React upload dashboard and the Telegram bot operate against the same FastAPI services and Supabase PostgreSQL schema.

---

## User Workflows

### Workflow A — Upload Financial Data (Two-Step Dry-Run & Commit)
1. Administrator opens the web dashboard and supplies the server `ADMIN_API_KEY` (held in memory only).
2. Administrator drags and drops one or more `.csv`, `.xlsx`, or `.xls` files and chooses `Auto-detect` or an explicit dataset type.
3. Frontend sends `POST /api/v1/admin/import` (`dry_run=true`).
4. Backend validates file extensions, size, magic bytes, archive structure, and CSV delimiters/encodings, then computes SHA-256 hashes and stores the raw files in private Supabase Storage (`financial-imports/{tenant_id}/{batch_id}/...`).
5. Backend normalizes values, validates schemas via Pandera and financial business rules, checks duplicate file hashes / business-key conflicts, and returns accepted/rejected row counts, warnings, row errors, and normalized preview tables (`can_commit`).
6. Administrator reviews validation summaries, errors, warnings, and previews—no canonical financial tables have been touched yet.
7. Administrator clicks **Confirm Import**, triggering `POST /api/v1/admin/imports/{batch_id}/commit` (`acknowledge_warnings` if warnings exist, optional `?stream=true` NDJSON progress).
8. Backend runs an FK-ordered atomic transaction inside `tenant_session`, writing `raw_import_rows` lineage, canonical tables, and `completed` status into `import_batches`, then refreshes Import History (`GET /api/v1/admin/imports`).

### Workflow B — Ask Financial Questions Through Telegram

```mermaid
sequenceDiagram
    actor Owner as Restaurant Owner
    participant TG as Telegram Bot API
    participant API as FastAPI Telegram Service
    participant LLM as Gemini (google-genai)
    participant DB as Supabase PostgreSQL (RLS)

    Owner->>TG: "Show top 5 overdue vendors as of Nov 30, 2026"
    TG->>API: Update payload (sender_id checked against allowlist)
    API->>LLM: plan_financial_question(question, history, prior_context)
    LLM-->>API: FinancialQueryPlan(intent="metric_query", metric_id="vendor_overdue_balance", ...)
    API->>API: validate_query_plan(plan) against METRICS_REGISTRY
    API->>DB: SET LOCAL app.current_tenant_id; run SQLAlchemy Decimal query
    DB-->>API: Verified summary, portfolio totals, vendor rows
    API->>LLM: explain_financial_result(verified_payload)
    LLM-->>API: Concise summary
    API->>API: _passes_explanation_integrity_guard()
    API->>TG: Verified answer (falls back to deterministic reply if guard fails)
    TG-->>Owner: Formatted Telegram message
```

### Workflow C — Multi-Turn Follow-Ups, Budget Planning & Hypothetical Scenarios
- **PostgreSQL Context Persistence:** Conversation turns (`history_json`, bounded to recent messages) and validated structured results (`prior_context_json`, `schema_version = 1`) are persisted per `(tenant_id, chat_id, sender_id)` in `conversation_sessions` with PostgreSQL RLS—surviving process restarts without leaking across users or tenants.
- **Domain-Safe Follow-Ups:** Ordinal or contextual follow-ups (e.g., *"Tell me more about the second vendor you listed"*, *"What about Swiggy?"*) inherit the active domain scope (`as_of_date` for vendors; `date_basis` such as `period_to` vs. `payout_date` for aggregator settlements) while automatically pruning stale history across domain switches.
- **Chained Hypotheticals & Smart Treasury Planning (`intent="hypothetical_followup"` / `"payment_budget_plan"`):**
  - Supports **vendor payment hypotheticals** (full outstanding, overdue-only, or custom INR amounts sequentially across vendors), **smart cash-budget prioritization** (*"I have ₹5,00,000 today—who should I pay?"*), and **aggregator settlement hypotheticals**.
  - Performs **zero mutations to canonical ledgers**—bank balances, purchase invoices, and settlement records remain completely untouched.
- **Read-Only Scenario Enquiries & Audit Proof:** Questions such as *"After those payments, how much would I still owe?"* inspect preserved scenario state without double-subtracting, while `/proof` (or *"Show proof"*) displays calculation methodology, matched row counts, and sample Excel source lineage (`raw_import_rows`) without clobbering active `prior_context`.
- **Context Reset:** `/reset` or `/clear` clears the caller's `history_json` and `prior_context_json` in place (`UPDATE`, preserving `oota_app_role` no-`DELETE` restrictions).

---

## Technology Stack

| Layer | Technology | Responsibility |
|---|---|---|
| **Frontend UI** | React 19, TypeScript 5, Vite 8 | Interactive multi-file drag-and-drop admin dashboard and preview tables |
| **Frontend Routing & SSR** | TanStack Start, TanStack Router, TanStack Query, Nitro | Full-stack React routing, server entry, and client/server build pipeline |
| **Styling & Visualization** | Tailwind CSS v4, Radix UI, Lucide React, Recharts | Responsive UI primitives, accessible tables, and outlet/channel revenue charts |
| **Backend API & Reports** | Python (3.12+ / 3.13), FastAPI, Pydantic v2, Uvicorn, ReportLab | HTTP endpoints, typed query/config validation, streaming commits, A4 PDF board packs |
| **ORM & Migrations** | SQLAlchemy 2.x, Psycopg 3, Alembic | Type-safe database access, pooled RLS session scoping, schema migrations |
| **Data Processing** | Pandas 3, OpenPyXL 3, xlrd 2, Pandera, Python `Decimal` | Deterministic `.csv`/`.xlsx`/`.xls` parsing, schema checks, exact currency math |
| **Database & Storage** | Supabase PostgreSQL, Supabase Storage, PostgreSQL RLS | Multi-tenant relational ledger (`NUMERIC`) and private raw-file storage (`financial-imports`) |
| **AI & Query Planning** | Google Gemini API (`google-genai`), `FinancialQueryPlan`, Metric Registry | Natural-language intent classification, structured query plans, guarded narration |
| **Messaging** | Telegram Bot API | Local `getUpdates` polling (`dev_polling.py`) and HTTPS webhook (`/api/v1/telegram/webhook`) |
| **Testing & Quality** | Pytest, Hypothesis, Vitest, Testing Library, ESLint, Pyrefly | Backend/frontend automated tests, property tests, linting, and static type checking |

---

## Financial Integrity & AI Safety

- **Deterministic Financial Calculations:** Monetary columns use PostgreSQL `NUMERIC(14,2)` and Python `Decimal` quantized with `ROUND_HALF_UP`. Zero `FLOAT` monetary columns exist in canonical models.
- **Strict Planner Guardrails:** `GeminiFinancialClient` must emit a Pydantic `FinancialQueryPlan` validated by `validate_query_plan()`. Unregistered metrics or invalid date ranges fail closed (`422 PlanValidationError`).
- **Explanation Integrity Guard:** `_passes_explanation_integrity_guard` inspects Gemini's final wording before returning to Telegram—verifying exact AOV catering exclusion/inclusion labels, full-dataset vendor counts, hypothetical labeling, remaining balance consistency, and absence of hallucinated settlement IDs. Any mismatch automatically falls back to `render_deterministic_reply`.
- **Upload & Lineage Safety:**
  - SHA-256 checksum deduplication prevents accidental duplicate file imports.
  - Every canonical row links via composite foreign key `(tenant_id, raw_import_row_id)` back to `raw_import_rows` (`worksheet`, `source_row_number`, raw JSON payload).
  - Ambiguous bank-to-purchase-invoice payment matches stay `proposed_needs_review` in `vendor_payment_allocations` rather than being auto-confirmed.
- **Tenant & Runtime Role Isolation:** Every application query runs inside `tenant_session(...)` setting transaction-local `SET LOCAL app.current_tenant_id` via PostgreSQL Row-Level Security (`NOBYPASSRLS` role `oota_app_role` without `DELETE`/`TRUNCATE` privileges on financial evidence tables).

---

## Database Design

All 22 PostgreSQL tables are defined under `backend/app/models/` and managed by Alembic migrations (`0001_initial_schema.py`, `0002_revoke_runtime_delete_privileges.py`, and `0003_add_conversation_sessions.py`):

| Domain Module | Tables | Purpose |
|---|---|---|
| **Core & Tenant Control** | `tenants`, `import_batches`, `import_files` | Tenant registry, batch lifecycle status, file metadata & SHA-256 hashes |
| **Conversational State** | `conversation_sessions` | Tenant- & user-isolated Telegram conversation history and structured `prior_context_json` |
| **Lineage & Validation** | `raw_import_rows`, `import_errors`, `source_snapshots` | Raw row archival, row-level errors/warnings, derived `Summary`/`Vendor payables` snapshots |
| **Master Entities** | `outlets`, `cost_centers`, `vendors`, `financial_accounts` | Restaurant outlets, Central Kitchen & Staff Canteen cost centers, vendor master, financial accounts |
| **Sales & Billing** | `daily_sales`, `catering_invoices` | Canonical POS sales by outlet/channel (`is_catering_channel` flag) and event catering receivables |
| **Aggregator Finance** | `aggregator_settlements` | Weekly Swiggy/Zomato settlement windows, payout dates, deductions, and receipt status |
| **Vendor Payables** | `purchase_invoices`, `vendor_payment_allocations` | Purchase bills with preserved raw GSTIN/dates and many-to-many bank-payment allocation evidence |
| **Cash & Banking** | `petty_cash_transactions`, `cash_upi_variances`, `bank_transactions`, `financial_account_balance_snapshots` | Outlet petty cash, POS vs. physical variances, bank statement debits/credits, opening balances |
| **Reconciliation** | `reconciliation_runs`, `reconciliation_matches` | Reconciliation run records and matched evidence pointers |

### Security & Integrity Highlights
- **Composite Tenant Foreign Keys:** Parent-child FKs enforce `(tenant_id, parent_id) -> (tenant_id, id)` so cross-tenant references are rejected at the database constraint level.
- **Separated DB Roles:** Alembic schema migrations run via `DATABASE_MIGRATION_URL` (schema owner), while FastAPI runtime queries use `DATABASE_URL` connected as least-privilege `oota_app_role` (`LOGIN`, `NOBYPASSRLS`, `NOSUPERUSER`, no `alembic_version` access, no `DELETE`/`TRUNCATE` on canonical/audit tables, provisioned via `backend/scripts/provision_runtime_role.sql`).

---

## Local Setup & Installation

### Prerequisites
- **Git**
- **Python 3.12+** (tested on Python `3.12.8` target / Python `3.13.11` local; `render.yaml` specifies `3.12.8`)
- **Node.js 22+** and **npm 10+** (verified with Node `v22.22.0` / npm `10.9.4`)
- **Supabase project** with PostgreSQL Session Pooler URLs, migrated schema (`alembic upgrade head`), `oota_app_role` provisioned, and private storage bucket `financial-imports`
- **Google Gemini API key** (`google-genai`)
- **Telegram Bot token** from `@BotFather`

### 1. Clone the Repository

```bash
git clone https://github.com/kyarot/OotaCFO.git
cd OotaCFO
```

### 2. Backend Setup

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `backend/.env` locally with your Supabase, Gemini, Telegram, and `ADMIN_API_KEY` values, then apply database migrations and runtime role privileges if setting up a fresh database:

```bash
# Ensure DATABASE_MIGRATION_URL is set in backend/.env for Alembic
.venv/bin/alembic upgrade head
```

*(Provision `oota_app_role` using [backend/scripts/provision_runtime_role.sql](backend/scripts/provision_runtime_role.sql) and ensure the private `financial-imports` bucket exists in Supabase Storage.)*

### 3. Frontend Setup

```bash
cd ../frontend
npm ci
cp .env.example .env
```

Confirm `frontend/.env` sets `VITE_API_BASE_URL=http://127.0.0.1:8000` (never place server keys in `VITE_*` variables).

---

## Environment Variables & Credentials

### Backend (`backend/.env` from `backend/.env.example`)

| Variable | Category | Required | Secret | Purpose |
|---|---|---|---|---|
| `DATABASE_URL` | Database | Yes | Yes | PostgreSQL runtime URL (`postgresql+psycopg://oota_app_role.<ref>:<pass>@...`) with `NOBYPASSRLS` |
| `DATABASE_MIGRATION_URL` | Database | For migrations | Yes | Migration-owner PostgreSQL URL (`postgres.<ref>:<pass>@...`) used only by Alembic |
| `DB_SSL_MODE` | Database | Recommended | No | SSL mode (`require` for Supabase) |
| `SUPABASE_URL` | Storage | Yes (imports) | No | Supabase project HTTPS URL (`https://<ref>.supabase.co`) |
| `SUPABASE_SECRET_KEY` | Storage | Yes (imports) | Yes | Server-side Supabase API secret/service-role key for private Storage access |
| `ADMIN_API_KEY` | Auth | Yes (uploads) | Yes | Bearer token protecting `/api/v1/admin/*` endpoints (`>= 16` chars in production) |
| `GEMINI_API_KEY` | AI | Yes (Q&A) | Yes | Google Gemini API key consumed by `google-genai` |
| `GEMINI_MODEL` | AI | Yes (Q&A) | No | Explicit Gemini model identifier (e.g., `gemini-3.5-flash-lite`) |
| `TELEGRAM_BOT_TOKEN` | Messaging | Yes (Telegram) | Yes | Bot token from `@BotFather` |
| `TELEGRAM_BOT_USERNAME` | Messaging | Optional | No | Public Telegram bot handle (without `@`) |
| `TELEGRAM_ALLOW_ALL_USERS` | Messaging | No | No | `true` allows any user in a private 1-on-1 chat (groups remain denied); `false` enforces `TELEGRAM_ALLOWED_USER_IDS` |
| `TELEGRAM_ALLOWED_USER_IDS` | Messaging | When allowlist active | Private IDs | Comma-separated or JSON list of authorized numeric Telegram user IDs |
| `TELEGRAM_DEMO_TENANT_ID` | Messaging | Yes (Telegram) | No | Target `tenants.id` UUID bound to authorized Telegram interactions |
| `TELEGRAM_WEBHOOK_SECRET` | Messaging | Production webhook | Yes | Secret token checked in `X-Telegram-Bot-Api-Secret-Token` |
| `APP_ENV` | Application | No | No | `development` \| `staging` \| `production` \| `test` (default `development`) |
| `CORS_ORIGINS` | Security | Yes | No | Allowed frontend origins (e.g., `http://localhost:3000,http://127.0.0.1:3000`) |
| `API_V1_PREFIX` | Application | No | No | Versioned API prefix (default `/api/v1`) |
| `LOG_LEVEL` | Logging | No | No | `DEBUG` \| `INFO` \| `WARNING` \| `ERROR` \| `CRITICAL` |
| `SENTRY_DSN` | Monitoring | Optional | Yes | Sentry DSN (disabled when unset) |

### Frontend (`frontend/.env` from `frontend/.env.example`)

| Variable | Category | Required | Secret | Purpose |
|---|---|---|---|---|
| `VITE_API_BASE_URL` | API Client | Yes | No | Base URL of the FastAPI server (e.g., `http://127.0.0.1:8000`) |

> **Security Note:** Backend credentials (`ADMIN_API_KEY`, `DATABASE_URL`, `SUPABASE_SECRET_KEY`, `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`) must remain strictly server-side in `backend/.env`. Never place credentials in `VITE_*` variables or commit `.env` files to Git.

---

## Running the Project Locally

Run three independent terminal sessions from the repository root:

### Terminal 1 — FastAPI Backend (Port `8000`)

```bash
cd backend
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

- Health Liveness: `http://127.0.0.1:8000/health/live`
- Readiness Probe: `http://127.0.0.1:8000/health/ready`
- Swagger / OpenAPI UI: `http://127.0.0.1:8000/docs`

### Terminal 2 — React Admin Upload UI (Port `3000`)

```bash
cd frontend
npm run dev
```

- Admin Dashboard URL: `http://localhost:3000`

### Terminal 3 — Telegram Local Polling

```bash
cd backend
.venv/bin/python -m app.telegram.dev_polling
```

> Local development uses Telegram `getUpdates` long polling (`dev_polling.py`), while production deployments use `POST /api/v1/telegram/webhook`. Telegram rejects `getUpdates` when an active webhook URL is already registered; never enable polling and webhooks simultaneously for the same bot token.

---

## Telegram Bot Setup

1. Create a bot via `@BotFather` in Telegram (`/newbot`) to receive its handle and bot token.
2. Configured local bot link (when running against your bot credentials): [https://t.me/OotaCFOAssistantBot](https://t.me/OotaCFOAssistantBot).
3. Add `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME`, `TELEGRAM_DEMO_TENANT_ID`, and either `TELEGRAM_ALLOW_ALL_USERS=true` (for open private-chat testing) or `TELEGRAM_ALLOWED_USER_IDS` to your local `backend/.env`.
4. Non-private / group chats are always rejected (`denied_non_private`). When `TELEGRAM_ALLOW_ALL_USERS=false`, unauthorized senders receive a restricted-access denial displaying only their numeric Telegram ID so an administrator can add them to `TELEGRAM_ALLOWED_USER_IDS`.
5. Supported commands & inputs:
   - **Natural-language text or voice notes:** Ask any financial question (e.g., *"How much did Zomato pay us in October?"*, *"I have ₹5,00,000 today—who should I pay?"*) or greet/thank the bot naturally.
   - `/start` or `/help` — Friendly welcome and supported query categories/commands
   - `/digest` — Proactive CFO brief covering revenue, bank liquidity vs. overdue payables, top overdue vendors, aggregator gaps, petty cash missing bills, and Cash-UPI variances
   - `/report [YYYY-MM]` — Generate and send an A4 executive PDF financial pack directly in chat
   - `/proof` (or *"Show proof"*) — Inspect exact metric definition, date column, matched row count, and sample Excel source lineage (`raw_import_rows`) for the previous answer
   - `/status` — Check active tenant row counts across committed financial tables
   - `/reset` or `/clear` — Clear the caller's persisted conversation history and hypothetical scenario state in PostgreSQL
6. **Production Webhook Registration:** The Render backend webhook (`POST /api/v1/telegram/webhook`) is registered with Telegram using `TELEGRAM_WEBHOOK_SECRET`. Do not run local `dev_polling.py` while the webhook is active; delete the webhook (`deleteWebhook`) first if switching back to local polling.

---

## API Reference

All versioned endpoints live under `/api/v1` (root `/health/live` and `/health/ready` are also exposed for platform probes):

| Method | Route | Auth | Purpose |
|---|---|---|---|
| `GET` | `/health/live` | None | FastAPI process liveness probe |
| `GET` | `/health/ready` | None | Live PostgreSQL `SELECT 1` probe + integration configuration status |
| `POST` | `/api/v1/admin/import` | Bearer `ADMIN_API_KEY` | **Step A:** Upload `.csv`/`.xlsx`/`.xls`, store in private Supabase Storage, normalize, validate, and return dry-run report & previews (`dry_run=true`) |
| `POST` | `/api/v1/admin/imports/{batch_id}/commit` | Bearer `ADMIN_API_KEY` | **Step B:** Commit a validated dry-run batch into PostgreSQL (`acknowledge_warnings`, optional `?stream=true` NDJSON progress) |
| `GET` | `/api/v1/admin/imports` | Bearer `ADMIN_API_KEY` | Paginated tenant-scoped import batch history (`limit`, `offset`) |
| `GET` | `/api/v1/admin/imports/{batch_id}` | Bearer `ADMIN_API_KEY` | Detailed batch status, datasets summary, and persisted validation errors |
| `GET` | `/api/v1/admin/analytics/overview` | Bearer `ADMIN_API_KEY` | Live CFO overview KPIs, outlet/channel charts, top overdue vendors, and aggregator gaps (`date_from`, `date_to`) |
| `GET` | `/api/v1/admin/reconciliation/allocations` | Bearer `ADMIN_API_KEY` | List vendor payment allocations filtered by `status` (`proposed_needs_review`, `confirmed`, `rejected`, `all`) |
| `POST` | `/api/v1/admin/reconciliation/allocations/{allocation_id}/decision` | Bearer `ADMIN_API_KEY` | Explicitly `confirmed` or `rejected` audit sign-off for a proposed bank-to-invoice allocation |
| `POST` | `/api/v1/telegram/webhook` | `X-Telegram-Bot-Api-Secret-Token` | Telegram Bot API webhook update receiver |

Optional header `X-Tenant-ID` is validated when multiple active tenants exist; in single-tenant setups it resolves cleanly to the single active tenant. See [docs/API_CONTRACT.md](docs/API_CONTRACT.md) for request/response schemas.

---

## Supported Data Imports

| Category | Dataset Name (`Auto-detect` / Selector) | Destination Table | Required Prerequisites / Upload Order |
|---|---|---|---|
| **Master** | `Outlets` | `outlets`, `cost_centers` | Upload before transactional outlet sheets |
| **Master** | `Vendor Master` | `vendors` | Upload before `Purchase Invoices` |
| **Master** | `Bank Accounts` | `financial_accounts` | Upload before `Bank Transactions` |
| **Transactional** | `Daily Sales` | `daily_sales` | Requires `Outlets` |
| **Transactional** | `Catering Invoices` | `catering_invoices` | Requires `Outlets` |
| **Reconciliation** | `Aggregator Payouts` | `aggregator_settlements` | Requires `Outlets` |
| **Transactional** | `Purchase Invoices` | `purchase_invoices` | Requires `Vendors` & `Cost Centers` (via `Outlets`) |
| **Transactional** | `Petty Cash` | `petty_cash_transactions` | Requires `Outlets` |
| **Reconciliation** | `Cash / UPI Variance` | `cash_upi_variances` | Requires `Outlets` |
| **Transactional** | `Bank Transactions` | `bank_transactions`, `financial_account_balance_snapshots` | Requires `Bank Accounts` (and optional `Purchase Invoices` for `vendor_payment_allocations`) |

Multi-sheet workbooks also ingest `Readme`, `Summary`, and `Vendor payables` as non-transactional `source_snapshots` without double-counting into canonical financial tables. During Step A dry-run review, `error_count > 0` blocks commit until corrected; `warning_count > 0` flags data-quality notices (such as missing invoice payment refs or master-only GSTIN fallbacks) requiring explicit administrator acknowledgment (`acknowledge_warnings=true`) at Step B commit.

---

## Testing & Quality Assurance

### Verification Commands & Latest Results

```bash
# Backend automated test suite (SQLite isolation, Hypothesis property tests, API/ingestion/analytics/Telegram tests)
cd backend
.venv/bin/pytest tests -v

# Frontend tests, linting, TypeScript compilation, and SSR/Nitro production build
cd ../frontend
npm test
npm run lint
npx tsc --noEmit
npm run build
```

- **Backend (`pytest`):** **73 passed, 1 warning** — covering ingestion security, Pandera & Decimal normalization, PostgreSQL composite-FK & SQL generation tests, Fix 001–007 analytics acceptance scenarios, Gemini planning/audio MIME normalization/integrity guardrails, ReportLab PDF packs, `/digest`, `/proof`, `payment_budget_plan`, DB-persisted `conversation_sessions`, natural small talk, admin analytics/allocation review APIs, and isolated Telegram dispatcher/scenario tests.
- **Frontend (`vitest`):** **11 passed** across 4 test files (`analytics-service`, `app-routing`, `import-files`, `import-service`).
- **Frontend ESLint (`eslint .`):** **0 errors**, 6 pre-existing `react-refresh/only-export-components` warnings in generated UI primitives.
- **TypeScript (`tsc --noEmit`):** **0 errors**.
- **Frontend Production Build (`vite build` + Nitro SSR):** Passed cleanly.
- **Static Type Checking (`pyrefly`):** **0 errors** across all analytics, admin analytics/router, config, conversation model, and Telegram client/dispatcher modules.

*Verification Distinction:* Automated suites run against isolated in-memory SQLite fixtures, mocked storage/AI clients, and the anonymized dummy workbook; live Supabase PostgreSQL schema migrations (`0001`–`0003`), `oota_app_role` RLS privilege checks, Gemini audio/planning checks, `/digest`, and `/report` PDF generation were verified read-only locally without mutating financial records.

---

## Current Deployment Status

- **Live on Render (Free Tier):**
  - **Frontend (`oota-cfo-frontend`):** [https://oota-cfo-frontend.onrender.com/](https://oota-cfo-frontend.onrender.com/) (TanStack Start + Nitro SSR + Recharts CFO Overview & Payment Allocation Review UI).
  - **Backend (`oota-cfo-backend`):** [https://oota-cfo-backend.onrender.com/health/ready](https://oota-cfo-backend.onrender.com/health/ready) (FastAPI + Supabase PostgreSQL `0001`–`0003` + `oota_app_role` RLS + Supabase private Storage + Gemini text/voice + ReportLab PDF).
  - **Telegram Bot Webhook:** Active on `@OotaCFOAssistantBot` pointing to `https://oota-cfo-backend.onrender.com/api/v1/telegram/webhook`. Zero runtime dependency on Celery or Redis.

---

## Known Limitations & Future Improvements

- **Single-Tenant Telegram Binding:** Private Telegram users currently resolve to a single `TELEGRAM_DEMO_TENANT_ID`; self-serve multi-tenant Telegram user-to-tenant onboarding is planned for future work.
- **Synchronous Import Limits:** Large CSV/workbook uploads execute synchronously in the FastAPI request lifecycle; high-volume production files should be benchmarked against platform HTTP request timeout and memory ceilings.
- **Unsupported P&L / Inventory Metrics:** True EBITDA, net profit margin, COGS/food cost percentage, and inventory wastage remain unsupported until payroll outlet splits, Central Kitchen transfer logs, and inventory stock-take/wastage datasets are integrated.

---

## Repository Structure

```text
OotaCFO/
├── frontend/                              # React 19 + TypeScript + TanStack Start (Nitro SSR) + Tailwind CSS v4 + Recharts
│   ├── public/                            # Static public assets
│   ├── src/
│   │   ├── components/dashboard/          # CFO Overview (KPIs, Recharts, tables) & Payment Allocation Review UI
│   │   ├── components/import/             # Header switcher, upload dropzone, validation summary, preview & history UI
│   │   ├── components/ui/                 # Radix-backed UI primitives
│   │   ├── lib/analytics-service.ts       # CFO overview & allocation review HTTP API client
│   │   ├── lib/import-files.ts            # File extension/mode validation helpers
│   │   ├── lib/import-service.ts          # Step A dry-run, Step B commit (NDJSON stream), and history API client
│   │   ├── routes/index.tsx               # Tabbed financial upload, overview & reconciliation workspace page
│   │   └── test/                          # Vitest component, helper, and service tests
│   ├── package.json
│   └── .env.example
├── backend/                               # FastAPI + SQLAlchemy 2.x + Alembic + Pandas/Pandera + google-genai + ReportLab
│   ├── app/
│   │   ├── analytics/                     # Metric registry, query plan, Decimal executor, Gemini client, digest, PDF report, renderer
│   │   ├── api/                           # Health probes, admin import/commit/history, CFO analytics & allocation review, Telegram webhook
│   │   ├── core/                          # Custom exceptions and structured JSON logging
│   │   ├── database/                      # Psycopg 3 engine, pool reset guard, SET LOCAL RLS tenant context
│   │   ├── ingestion/                     # Security checks, CSV/XLSX readers, normalizer, Pandera/financial validators, storage
│   │   ├── models/                        # 22 multi-tenant SQLAlchemy ORM models (including ConversationSession)
│   │   ├── telegram/                      # Bot API client (text/voice/PDF), local getUpdates polling, DB-backed dispatcher
│   │   ├── config.py                      # Pydantic Settings configuration
│   │   └── main.py                        # FastAPI app factory & middleware
│   ├── migrations/                        # Alembic environment & PostgreSQL schema/privilege revisions (0001–0003)
│   ├── scripts/provision_runtime_role.sql # Least-privilege NOBYPASSRLS runtime role SQL
│   ├── tests/                             # Pytest & Hypothesis regression suites (73 tests)
│   ├── requirements.txt
│   └── .env.example
├── docs/                                  # System architecture, API contract, data dictionary & financial integrity docs
├── render.yaml                            # Render multi-service Web blueprint (frontend + backend)
└── README.md
```

---

## Project Documentation Links

- [Architecture Overview](docs/ARCHITECTURE.md)
- [API Contract](docs/API_CONTRACT.md)
- [Database Schema](docs/DB_SCHEMA.md)
- [Data Dictionary](docs/DATA_DICTIONARY.md)
- [Workbook Profile](docs/WORKBOOK_PROFILE.md)
- [Relationship Map](docs/RELATIONSHIP_MAP.md)
- [Financial Metrics Catalog](docs/FINANCIAL_METRICS_CATALOG.md)
- [Financial Integrity Rules](docs/FINANCIAL_INTEGRITY.md)

---

Oota CFO demonstrates an auditable financial intelligence architecture where natural-language LLMs enhance accessibility without ever bypassing deterministic accounting calculations, database-enforced tenant isolation, or explicit human confirmation before persisting financial records.
