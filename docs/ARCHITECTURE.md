# Oota CFO — System Architecture

## 1. Monorepo Separation

Oota CFO is structured as a cleanly separated monorepo:

- **`frontend/`**: React 19 + TypeScript + TanStack Start (Nitro Node SSR server) + Tailwind CSS v4. Responsible only for the administrative data-import UI and client-side file selection. Communicates with the backend strictly over documented HTTP contracts (`VITE_API_BASE_URL`). Contains zero backend secrets or database credentials.
- **`backend/`**: Independent Python + FastAPI application. Owns authentication, synchronous file ingestion, validation, deterministic financial computations, PostgreSQL persistence, AI orchestration, and messaging integrations.
- **`docs/`**: Shared architecture, API contracts, data dictionary, and financial integrity rules.

## 2. Component Responsibilities

### Frontend (`frontend/`)
- Renders the SSR/client administrative import interface via TanStack Start + Nitro (`.output/server/index.mjs`).
- Validates file extensions (`.xlsx`, `.xls`, `.csv`) locally and submits Step A dry-run `multipart/form-data` requests and Step B explicit JSON commit requests through `src/lib/import-service.ts`.
- Displays normalized preview rows, destination tables, warnings, errors, and live import history (`GET /api/v1/admin/imports`).
- Prompts the admin for the access key in-session memory only when authenticating upload/commit/history requests (never saved to browser storage or bundled into `VITE_*` variables).

### FastAPI Web Service (`backend/app/main.py`)
- Exposes versioned REST endpoints under `/api/v1` plus `/health/live` and `/health/ready`.
- Enforces admin bearer-token authentication (`ADMIN_API_KEY`) on administrative upload and batch endpoints.
- Stores raw uploaded files in private Supabase Storage, creates batch tracking records in PostgreSQL, runs synchronous workbook/CSV validation and commits inside transaction-scoped `tenant_session` (`200 OK`).
- Enforces explicit CORS origins, request validation, structured JSON logging, and centralized exception handling.

### Synchronous Ingestion Engine (`backend/app/ingestion/`)
- Runs directly inside the FastAPI request lifecycle (no Celery, Redis, or separate background worker processes):
  - Security checks (magic bytes, zip-bomb/macro guards, SHA-256 hashing) and private Supabase Storage upload (`financial-imports`).
  - Deterministic Pandas + OpenPyXL + `xlrd` parsing, Pandera schema validation, `Decimal` normalization, cross-sheet reconciliation, and transactional PostgreSQL commits.

### PostgreSQL / Supabase (`backend/app/database/`)
- Single source of truth for all verified financial facts, normalized dimensions, import batch metadata, source-row lineage, and tenant-scoped records.
- Uses SQLAlchemy 2.x with `psycopg` 3 and Alembic migrations.
- Stores all monetary amounts in `NUMERIC` (never floating-point types).

### Gemini & Deterministic Financial Analytics Layer (`backend/app/analytics/`)
- Uses the official Google Gen AI SDK (`google-genai`) with `GEMINI_API_KEY` and `GEMINI_MODEL` configured via environment variables.
- Gemini outputs a **typed Pydantic query plan (`FinancialQueryPlan`)** — never raw SQL and never computed financial numbers.
- A deterministic Python **metric registry** (`metrics_registry.py`) + **SQLAlchemy Core** query executor (`query_executor.py`) calculates all INR totals (`Decimal` / PostgreSQL `NUMERIC`) inside transaction-scoped `tenant_session` RLS.
- Gemini may explain verified results verbatim from the deterministic JSON output, falling back safely to deterministic formatting.

### Telegram Bot Layer (`backend/app/telegram/`, `backend/app/api/telegram_webhook.py`)
- Single FastAPI monolith handles Telegram Bot API text queries and commands (`/start`, `/help`, `/status`) using the same Supabase database:
  - **Local development:** synchronous `getUpdates` long-polling runner (`python -m app.telegram.dev_polling`).
  - **Webhook endpoint:** `POST /api/v1/telegram/webhook` validating `X-Telegram-Bot-Api-Secret-Token` with constant-time `hmac.compare_digest`.
- Enforces private chats, update-ID deduplication, numeric user-ID allowlist (`TELEGRAM_ALLOWED_USER_IDS`), and server-resolved tenant context (`TELEGRAM_DEMO_TENANT_ID`).
- **Monitoring**: Structured JSON stdout logs + optional Sentry SDK (`SENTRY_DSN`).
