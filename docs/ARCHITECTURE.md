# Oota CFO — System Architecture

## 1. Monorepo Separation

Oota CFO is structured as a cleanly separated monorepo:

- **`frontend/`**: React 19 + TypeScript + TanStack Start (Nitro Node SSR server) + Tailwind CSS v4. Responsible only for the administrative data-import UI and client-side file selection. Communicates with the backend strictly over documented HTTP contracts (`VITE_API_BASE_URL`). Contains zero backend secrets or database credentials.
- **`backend/`**: Independent Python + FastAPI application + Celery worker. Owns authentication, file ingestion, validation, deterministic financial computations, PostgreSQL persistence, AI orchestration, and messaging integrations.
- **`docs/`**: Shared architecture, API contracts, data dictionary, and financial integrity rules.

## 2. Component Responsibilities

### Frontend (`frontend/`)
- Renders the SSR/client administrative import interface via TanStack Start + Nitro (`.output/server/index.mjs`).
- Validates file extensions (`.xlsx`, `.xls`, `.csv`) locally and submits `multipart/form-data` requests through `src/lib/import-service.ts`.
- Polls batch status endpoints for asynchronous validation progress and renders import history.
- Prompts the admin for the access key in-session when authenticating upload requests (never bundled into `VITE_*` variables).

### FastAPI Web Service (`backend/app/main.py`)
- Exposes versioned REST endpoints under `/api/v1` plus `/health/live` and `/health/ready`.
- Enforces admin bearer-token authentication (`ADMIN_API_KEY`) on administrative upload and batch endpoints.
- Stores raw uploaded files in Supabase Storage, creates batch tracking records in PostgreSQL, and dispatches Celery ingestion jobs (`202 Accepted`).
- Enforces explicit CORS origins, request validation, structured JSON logging, and centralized exception handling.

### Celery Workers & Redis Broker (`backend/app/tasks/celery_app.py`)
- Uses a Redis-compatible broker with JSON-only serialization and three logical queues:
  - `ingestion`: workbook/CSV parsing (Pandas + OpenPyXL), Pandera schema validation, `Decimal` normalization, and transactional PostgreSQL commits.
  - `chat`: asynchronous conversational query orchestration and Gemini audio transcription.
  - `reporting`: ReportLab PDF generation.
- Supports automatic exponential-backoff retries on transient connection/timeout failures.

### PostgreSQL / Supabase (`backend/app/database/`)
- Single source of truth for all verified financial facts, normalized dimensions, import batch metadata, source-row lineage, and tenant-scoped records.
- Uses SQLAlchemy 2.x with `psycopg` 3 and Alembic migrations.
- Stores all monetary amounts in `NUMERIC` (never floating-point types).

### Gemini 3.5 Flash-Lite & Semantic Query Layer (Planned Phase)
- Gemini (via Google Gen AI SDK) parses natural-language questions, classifies intent, and transcribes voice notes.
- Gemini outputs a **typed Pydantic query plan** — never raw unvalidated SQL and never computed financial numbers.
- A deterministic Python **metric registry** + **SQLAlchemy Core** compiler translates the plan into parameterized queries validated by **SQLGlot** against explicit table/column allowlists.

### Messaging & Reporting Layer (Planned Phase)
- **Telegram Bot API**: receives restaurant owner/finance head text and voice messages, enforces user/tenant authorization, routes queries, and returns verified answers or ReportLab PDF attachments.
- **Monitoring**: Structured JSON stdout logs + optional Sentry SDK (`SENTRY_DSN`).
