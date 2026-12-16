# Oota CFO — API Contract (Phase 1)

All API endpoints are served by the FastAPI backend under `/api/v1` (with `/health/*` also exposed at the root for platform probes).

---

## 1. Admin Upload Authentication Contract

Administrative import endpoints must **never** be unauthenticated.

- **Mechanism:** Bearer token header validated server-side against `ADMIN_API_KEY` (using constant-time comparison `hmac.compare_digest`).
- **Request header:**
  ```http
  Authorization: Bearer <ADMIN_API_KEY>
  ```
- **Frontend handling:**
  - `ADMIN_API_KEY` must **never** be placed in any `VITE_*` environment variable or bundled client JavaScript.
  - The frontend admin UI will accept the key via a compact in-memory / session prompt input (without a full user registration or account-login system) and attach it as an `Authorization: Bearer ...` header per request.
- **Tenant scoping:** All future database queries and import batch records will be scoped by tenant identifier (`tenant_id`), ensuring strict isolation across restaurant organizations.
- **Failure responses:**
  - `401 Unauthorized` — Missing or malformed `Authorization` header.
  - `403 Forbidden` — Invalid admin key.
  - `503 Service Unavailable` — `ADMIN_API_KEY` not configured on the server (fail-closed).

---

## 2. Asynchronous Upload Endpoints (Target Contract)

> **Phase 1 status:** Documented contract only. These endpoints are not implemented yet and must not return mocked data.

### Endpoint 1 — Start Upload

```http
POST /api/v1/admin/import
Content-Type: multipart/form-data
Authorization: Bearer ADMIN_TOKEN
```

**Multipart form fields:**

| Field | Type | Description |
|---|---|---|
| `files` | `UploadFile[]` (repeated field) | One or more `.xlsx`, `.xls`, or `.csv` files |
| `dataset_type` | `string` | Classification (`Auto-detect`, `Daily Sales`, `Aggregator Payouts`, `Vendor Master`, `Purchase Invoices`, `Bank Transactions`, `Catering Invoices`, `Petty Cash`, `Cash / UPI Variance`) |
| `mode` | `string` | `workbook`, `csv`, or `mixed` |

**Response (`202 Accepted`):**

```json
{
  "batch_id": "uuid",
  "status": "queued",
  "message": "Import request accepted",
  "status_url": "/api/v1/admin/imports/uuid"
}
```

---

### Endpoint 2 — Import Status (Polling)

```http
GET /api/v1/admin/imports/{batch_id}
Authorization: Bearer ADMIN_TOKEN
```

**Response (`200 OK`):**

```json
{
  "batch_id": "uuid",
  "status": "processing",
  "progress_percent": 60,
  "current_stage": "normalizing",
  "datasets": [],
  "errors": [],
  "created_at": "timestamp",
  "updated_at": "timestamp"
}
```

**Supported `current_stage` values:**
- `queued`
- `uploading`
- `reading`
- `identifying`
- `normalizing`
- `validating`
- `committing`
- `completed`
- `failed`

**Polling behavior:**
- Frontend polls `GET /api/v1/admin/imports/{batch_id}` on a bounded interval (e.g., 1.5–2.5s) while `current_stage` is not `completed` or `failed`.
- When `completed` (or `failed` with row-level `errors`), `datasets` and `errors` match the `ImportResult` schema consumed by `ValidationSummary`:
  - `datasets[]`: `{ dataset, total_rows, accepted, rejected, status }`
  - `errors[]`: `{ description, worksheet, row }`

---

### Endpoint 3 — Import History

```http
GET /api/v1/admin/imports?limit=20&offset=0
Authorization: Bearer ADMIN_TOKEN
```

Returns real, tenant-scoped import batch records ordered by `created_at DESC` with pagination metadata (`items`, `total`, `limit`, `offset`). Never returns hardcoded sample records.

---

## 3. Health Endpoints (Implemented in Phase 1)

### `GET /health/live`

Confirms the FastAPI process is alive.

**Response (`200 OK`):**

```json
{
  "status": "ok",
  "service": "Oota CFO API",
  "environment": "development"
}
```

### `GET /health/ready`

Reports actual configuration presence and live connectivity checks (`SELECT 1` for PostgreSQL, `PING` for Redis) when configured. Never reports an unconfigured or unreachable service as healthy.

- Returns `200 OK` (`"status": "ready"`) only when core dependencies (`database`, `redis`) are configured and reachable.
- Returns `503 Service Unavailable` (`"status": "not_ready"` or `"unhealthy"`) otherwise.
