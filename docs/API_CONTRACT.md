# Oota CFO — API Contract

All API endpoints are served by the FastAPI backend under `/api/v1` (with `/health/*` also exposed at the root for platform probes).

---

## 1. Admin Upload Authentication Contract

Administrative import endpoints must **never** be unauthenticated.

- **Mechanism:** Bearer token header validated server-side against `ADMIN_API_KEY` (using constant-time comparison `hmac.compare_digest`).
- **Request header:**
  ```http
  Authorization: Bearer <ADMIN_API_KEY>
  ```
- **Optional Tenant Header:** `X-Tenant-ID: <tenant_uuid>` (required when multiple active tenants exist; when omitted and exactly one active tenant exists, the backend resolves that tenant).
- **Frontend handling:**
  - `ADMIN_API_KEY` must **never** be placed in any `VITE_*` environment variable or bundled client JavaScript.
  - The frontend admin UI accepts the key in-session without an account-registration system and attaches `Authorization: Bearer ...` per request.
- **Failure responses:**
  - `401 Unauthorized` — Missing or malformed `Authorization` header.
  - `403 Forbidden` — Invalid admin key.
  - `503 Service Unavailable` — `ADMIN_API_KEY` or database not configured on the server (fail-closed).

---

## 2. Synchronous Upload Endpoints (Implemented)

Uploads run synchronously inside the FastAPI request lifecycle (no Celery, Redis, or separate background workers).

### Endpoint 1 — Upload & Validate / Commit

```http
POST /api/v1/admin/import
Content-Type: multipart/form-data
Authorization: Bearer ADMIN_TOKEN
```

**Multipart form fields:**

| Field | Type | Default | Description |
|---|---|---|---|
| `files` | `UploadFile[]` (repeated) | Required | One or more `.xlsx`, `.xls`, or `.csv` files |
| `dataset_type` | `string` | `"Auto-detect"` | Dataset classification (`Auto-detect`, `Outlets`, `Vendor Master`, `Bank Accounts`, `Daily Sales`, `Aggregator Payouts`, `Purchase Invoices`, `Bank Transactions`, `Catering Invoices`, `Petty Cash`, `Cash / UPI Variance`) |
| `mode` | `string` | `"workbook"` | `workbook`, `csv`, or `mixed` |
| `dry_run` | `boolean` | `true` | When `true`, runs full validation & stores metadata/private raw file only (writes **0** `raw_import_rows` or canonical financial rows). Explicit `dry_run=false` commits validated records transactionally. |
| `allow_partial` | `boolean` | `false` | Fail-closed by default when any `ERROR` or `FATAL` rows exist |

**Response (`200 OK`):**

```json
{
  "batch_id": "uuid",
  "status": "completed",
  "dry_run": true,
  "message": "Dry-run validation completed without committing financial rows.",
  "status_url": "/api/v1/admin/imports/uuid",
  "total_rows": 5915,
  "accepted_rows": 5915,
  "rejected_rows": 0,
  "datasets": [
    {
      "dataset": "Daily sales",
      "dataset_kind": "daily_sales",
      "category": "canonical",
      "total_rows": 2946,
      "accepted": 2946,
      "rejected": 0,
      "errors": 0,
      "warnings": 0,
      "status": "passed"
    }
  ],
  "errors": [],
  "warnings_sample": [],
  "finding_breakdown": [],
  "reconciliation_summary": {},
  "conflicts": {"has_conflicts": false, "details": []}
}
```

---

### Endpoint 2 — Step B Confirm & Commit

```http
POST /api/v1/admin/imports/{batch_id}/commit
Authorization: Bearer ADMIN_TOKEN
Content-Type: application/json

{
  "acknowledge_warnings": false,
  "allow_partial": false
}
```

Downloads the stored original file(s) from private Supabase Storage, verifies SHA-256 checksums against `ImportFile.file_sha256`, re-runs Pandera and business validation inside `tenant_session`, enforces `acknowledge_warnings=true` if warnings exist, and commits validated records transactionally in strict FK order.

---

### Endpoint 3 — Import Batch Details

```http
GET /api/v1/admin/imports/{batch_id}
Authorization: Bearer ADMIN_TOKEN
```

Returns the persisted batch metadata (`status`, `dry_run`, `progress_percent`, `current_stage`, `datasets`, `errors`, timestamps) scoped strictly by `tenant_id`.

---

### Endpoint 4 — Import History

```http
GET /api/v1/admin/imports?limit=20&offset=0
Authorization: Bearer ADMIN_TOKEN
```

Returns real, tenant-scoped import batch records ordered by `created_at DESC` with pagination metadata (`items`, `total`, `limit`, `offset`).

---

## 3. Health Endpoints

### `GET /health/live`

Confirms the FastAPI process is alive (`200 OK`).

### `GET /health/ready`

Reports actual configuration presence and live PostgreSQL connectivity (`SELECT 1`). Never reports an unconfigured or unreachable service as healthy.

- Returns `200 OK` (`"status": "ready"`) when `database` is configured and reachable.
- Returns `503 Service Unavailable` (`"status": "not_ready"` or `"unhealthy"`) otherwise.

---

## 4. Telegram Webhook Endpoint

```http
POST /api/v1/telegram/webhook
X-Telegram-Bot-Api-Secret-Token: <TELEGRAM_WEBHOOK_SECRET>
Content-Type: application/json
```

Validates the constant-time secret header (`503` if unset, `401` on mismatch), deduplicates `update_id`, enforces private chat & `TELEGRAM_ALLOWED_USER_IDS`, resolves fixed `TELEGRAM_DEMO_TENANT_ID`, and runs the Gemini query planner + deterministic metric executor + Telegram `sendMessage` reply.
