# Oota CFO — PostgreSQL Database Schema (Phase 2B)

- **Target Engine:** Supabase PostgreSQL (`psycopg` 3, SQLAlchemy 2.x, Alembic)
- **Initial Migration:** [0001_initial_schema.py](file:///Users/kyabarsikushalsai/Desktop/OotaCFO/backend/migrations/versions/0001_initial_schema.py)
- **Total Tables:** `21` (1 root `tenants` table + 20 tenant-owned tables)
- **Monetary Precision:** PostgreSQL `NUMERIC(14, 2)` for currency, `NUMERIC(5, 4)` for rates (`FLOAT` / `DOUBLE PRECISION` prohibited)
- **Timestamps:** `TIMESTAMP WITH TIME ZONE` (`TIMESTAMPTZ`) for system/audit events; `DATE` for business dates

---

## 1. Complete Entity-Relationship Diagram

```mermaid
erDiagram
    TENANTS ||--o{ IMPORT_BATCHES : "tenant_id"
    TENANTS ||--o{ OUTLETS : "tenant_id"
    TENANTS ||--o{ VENDORS : "tenant_id"
    TENANTS ||--o{ FINANCIAL_ACCOUNTS : "tenant_id"

    IMPORT_BATCHES ||--o{ IMPORT_FILES : "import_batch_id"
    IMPORT_BATCHES ||--o{ RAW_IMPORT_ROWS : "import_batch_id"
    IMPORT_BATCHES ||--o{ IMPORT_ERRORS : "import_batch_id"
    IMPORT_BATCHES ||--o{ SOURCE_SNAPSHOTS : "import_batch_id"
    IMPORT_BATCHES ||--o{ RECONCILIATION_RUNS : "import_batch_id"
    IMPORT_FILES ||--o{ RAW_IMPORT_ROWS : "import_file_id"
    RAW_IMPORT_ROWS ||--o{ IMPORT_ERRORS : "raw_import_row_id"

    OUTLETS ||--o{ COST_CENTERS : "parent_outlet_id"
    OUTLETS ||--o{ DAILY_SALES : "outlet_id"
    OUTLETS ||--o{ CATERING_INVOICES : "outlet_id"
    OUTLETS ||--o{ AGGREGATOR_SETTLEMENTS : "outlet_id"
    OUTLETS ||--o{ PETTY_CASH_TRANSACTIONS : "outlet_id"
    OUTLETS ||--o{ CASH_UPI_VARIANCES : "outlet_id"
    OUTLETS ||--o{ BANK_TRANSACTIONS : "outlet_id"

    VENDORS ||--o{ PURCHASE_INVOICES : "vendor_id"
    COST_CENTERS ||--o{ PURCHASE_INVOICES : "cost_center_id"

    FINANCIAL_ACCOUNTS ||--o{ BANK_TRANSACTIONS : "financial_account_id"
    FINANCIAL_ACCOUNTS ||--o{ FINANCIAL_ACCOUNT_BALANCE_SNAPSHOTS : "financial_account_id"

    BANK_TRANSACTIONS ||--o{ AGGREGATOR_SETTLEMENTS : "bank_transaction_id"
    BANK_TRANSACTIONS ||--o{ VENDOR_PAYMENT_ALLOCATIONS : "bank_transaction_id"
    PURCHASE_INVOICES ||--o{ VENDOR_PAYMENT_ALLOCATIONS : "purchase_invoice_id"

    RECONCILIATION_RUNS ||--o{ RECONCILIATION_MATCHES : "reconciliation_run_id"
```

---

## 2. Multi-Tenant Isolation, Composite FKs & PostgreSQL Row Level Security (RLS)

1. **Structural Isolation (`tenant_id`):** Every table except `tenants` has `tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT`, indexed as the leading column of composite indexes.
2. **Same-Tenant Composite Foreign Keys (36 Constraints):** Every relationship connecting two tenant-owned tables enforces `(tenant_id, parent_id) -> parent_table(tenant_id, id)` supported by `UNIQUE(tenant_id, id)` on parent tables (`import_batches`, `import_files`, `raw_import_rows`, `outlets`, `cost_centers`, `vendors`, `financial_accounts`, `bank_transactions`, `purchase_invoices`, `reconciliation_runs`). A child record owned by Tenant B can **never** reference a parent record owned by Tenant A.
3. **Database RLS Policy (Created in Migration `0001_initial_schema`):**
   - `ALTER TABLE <table_name> ENABLE ROW LEVEL SECURITY;`
   - `CREATE POLICY tenant_isolation_<table_name> ON <table_name> USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);`
   - **Fail-Closed:** If `app.current_tenant_id` is unset or empty, `NULLIF` returns `NULL` and PostgreSQL returns zero rows and rejects inserts/updates.
4. **Transaction-Scoped Tenant Context (`backend/app/database/tenant_context.py`):**
   - Runtime queries use `tenant_session(session_factory, tenant_id)` / `set_tenant_context(session, tenant_id)`, which validates `tenant_id` as a strict `uuid.UUID` from authenticated backend context and executes parameterized `SELECT set_config('app.current_tenant_id', :tenant_id, true)` (`is_local = true`).
   - `create_db_engine()` attaches a SQLAlchemy `reset` pool listener executing `SELECT set_config('app.current_tenant_id', '', false)` on PostgreSQL connection return so tenant state cannot leak across pooled connections.
5. **Least-Privilege Runtime Role (`backend/scripts/provision_runtime_role.sql`):**
   - FastAPI backend runtime connects as `oota_app_role` (`LOGIN`, `NOBYPASSRLS`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOINHERIT`, no DB ownership, no `CREATE` on `public`, no access to `alembic_version`).
   - Alembic migrations run separately via `DATABASE_MIGRATION_URL` (schema owner role `postgres.nysuajsyjuevwmchcvbg`).
6. **Supabase `eu-west-1` Connectivity Recommendation (Empirically Verified):**
   - **Session Pooler (`aws-0-eu-west-1.pooler.supabase.com:5432`):** Resolves to IPv4 (`AF_INET`) and TCP connects cleanly; supports Psycopg 3 prepared statements, `set_config(..., true)`, and Alembic DDL locks. **Recommended for both `DATABASE_URL` and `DATABASE_MIGRATION_URL`.**
   - **Direct Host (`db.nysuajsyjuevwmchcvbg.supabase.co:5432`):** Fails IPv4 DNS resolution (`gaierror [Errno 8]`) without IPv6/IPv4 add-on; not suitable for standard IPv4 hosts.
   - All remote URLs automatically normalize to `postgresql+psycopg://...` with `sslmode=require`.
   - On Supabase Supavisor Session Pooler, usernames must be project-qualified (`oota_app_role.nysuajsyjuevwmchcvbg` for runtime, `postgres.nysuajsyjuevwmchcvbg` for migrations).

---

## 2B. Safe Live Migration Execution Procedure (After CTO Approval)

1. Set `DATABASE_MIGRATION_URL` in `backend/.env` (using `postgres.nysuajsyjuevwmchcvbg` on `aws-0-eu-west-1.pooler.supabase.com:5432` with `sslmode=require`).
2. Preview SQL without modifying the database:
   `cd backend && .venv/bin/alembic upgrade head --sql`
3. Apply the schema migration:
   `cd backend && .venv/bin/alembic upgrade head`
4. Provision `oota_app_role` (`NOBYPASSRLS`) supplying a freshly generated password via `psql -v`:
   `psql "$DATABASE_MIGRATION_URL" -v app_password="<STRONG_RANDOM_PASSWORD>" -f backend/scripts/provision_runtime_role.sql`
5. Set `DATABASE_URL` to use `oota_app_role.nysuajsyjuevwmchcvbg` and verify `/health/ready` returns `200` (`database.status == "healthy"`).

---

## 3. Table Catalog (All 21 Tables)

### 3.1 Core Infrastructure

#### `tenants`
| Column | Type | Nullable | Constraints / Default |
|---|---|---|---|
| `id` | `UUID` | No | `PK (pk_tenants)` |
| `code` | `VARCHAR(64)` | No | `UNIQUE (uq_tenants_code)` |
| `name` | `VARCHAR(200)` | No | |
| `reporting_currency` | `VARCHAR(3)` | No | Default `'INR'` |
| `timezone` | `VARCHAR(64)` | No | Default `'Asia/Kolkata'` |
| `is_active` | `BOOLEAN` | No | Default `true` |
| `created_at`, `updated_at` | `TIMESTAMPTZ` | No | Default `now()` |

#### `import_batches`
| Column | Type | Nullable | Constraints / Indexes |
|---|---|---|---|
| `id` | `UUID` | No | `PK` |
| `tenant_id` | `UUID` | No | `FK tenants.id (RESTRICT)`, `IX` |
| `status` | `VARCHAR(32)` | No | Default `'queued'` |
| `current_stage` | `VARCHAR(32)` | No | Default `'queued'` |
| `progress_percent` | `INTEGER` | No | `CHECK (0..100)` |
| `dataset_type` | `VARCHAR(64)` | No | |
| `mode` | `VARCHAR(16)` | No | |
| `total_files`, `total_rows`, `accepted_rows`, `rejected_rows` | `INTEGER` | No | `CHECK (>= 0)` |
| `summary_payload` | `JSONB` | Yes | |
| `error_message` | `TEXT` | Yes | |
| `created_by` | `VARCHAR(100)` | Yes | |
| `created_at`, `updated_at`, `completed_at` | `TIMESTAMPTZ` | `completed_at` Yes | `IX (tenant_id, created_at)`, `IX (tenant_id, status)` |

#### `import_files`
| Column | Type | Nullable | Constraints / Indexes |
|---|---|---|---|
| `id` | `UUID` | No | `PK` |
| `tenant_id` | `UUID` | No | `FK tenants.id (RESTRICT)`, `IX` |
| `import_batch_id` | `UUID` | No | `FK import_batches.id (CASCADE)`, `IX` |
| `original_filename` | `VARCHAR(255)` | No | |
| `file_extension` | `VARCHAR(16)` | No | |
| `file_size_bytes` | `BIGINT` | No | `CHECK (>= 0)` |
| `file_sha256` | `VARCHAR(64)` | No | `IX (tenant_id, file_sha256)` |
| `storage_bucket`, `storage_path` | `VARCHAR(100)` / `TEXT` | Yes | Supabase Storage pointer |
| `status` | `VARCHAR(32)` | No | Default `'uploaded'` |
| `created_at`, `updated_at` | `TIMESTAMPTZ` | No | `UQ (tenant_id, import_batch_id, file_sha256, original_filename)` |

---

### 3.2 Source Lineage & Validation

#### `raw_import_rows`
| Column | Type | Nullable | Constraints / Indexes |
|---|---|---|---|
| `id` | `UUID` | No | `PK` |
| `tenant_id` | `UUID` | No | `FK tenants.id (RESTRICT)` |
| `import_batch_id` | `UUID` | No | `FK import_batches.id (CASCADE)` |
| `import_file_id` | `UUID` | No | `FK import_files.id (CASCADE)` |
| `source_file_sha256` | `VARCHAR(64)` | No | Part of idempotent `UQ` |
| `source_sheet` | `VARCHAR(100)` | No | Part of idempotent `UQ` |
| `source_row_number` | `INTEGER` | No | `CHECK (>= 1)`, Part of idempotent `UQ` |
| `raw_payload` | `JSONB` | No | Exact unparsed source cells |
| `normalized_payload` | `JSONB` | Yes | |
| `transformation_metadata` | `JSONB` | Yes | Parsing rules & name/date resolutions |
| `validation_status` | `VARCHAR(32)` | No | Default `'pending'` |
| `row_fingerprint` | `VARCHAR(64)` | Yes | |
| `created_at` | `TIMESTAMPTZ` | No | `UQ uq_raw_import_rows_source_identity (tenant_id, source_file_sha256, source_sheet, source_row_number)` |

#### `import_errors`
- **PK:** `id (UUID)` | **FKs:** `tenant_id`, `import_batch_id (CASCADE)`, `import_file_id (CASCADE)`, `raw_import_row_id (SET NULL)`
- **Columns:** `source_sheet VARCHAR(100)`, `source_row_number INTEGER`, `field_name VARCHAR(100)`, `error_code VARCHAR(64)`, `severity VARCHAR(16)`, `description TEXT`, `raw_value TEXT`, `created_at TIMESTAMPTZ`
- **Indexes:** `(import_batch_id, severity)`, `(raw_import_row_id)`

#### `source_snapshots`
- **PK:** `id (UUID)` | **FKs:** `tenant_id`, `import_batch_id (CASCADE)`, `import_file_id (CASCADE)`, `raw_import_row_id (SET NULL)`
- **Columns:** `snapshot_type VARCHAR(64)`, `as_of_date DATE`, `entity_key VARCHAR(150)`, `metrics_payload JSONB`, `formula_payload JSONB`, `created_at TIMESTAMPTZ`
- **Purpose:** Stores `Summary`, `Vendor payables`, and `Readme` as validation snapshots (never financial transactions).

---

### 3.3 Master Entities

#### `outlets`
- **PK:** `id (UUID)` | **FKs:** `tenant_id`, `raw_import_row_id (SET NULL)`
- **Columns:** `outlet_code VARCHAR(16)`, `outlet_name VARCHAR(100)`, `address TEXT`, `outlet_format VARCHAR(64)`, `is_central_kitchen BOOLEAN`, `seats INTEGER`, `swiggy_restaurant_id VARCHAR(32)`, `zomato_restaurant_id VARCHAR(32)`, `upi_mid VARCHAR(32)`, `card_mid VARCHAR(32)`, `outlet_manager VARCHAR(100)`, `cashiers_raw TEXT`, `cashier_names JSONB`, `pos_system VARCHAR(50)`, `is_active BOOLEAN`, `created_at`, `updated_at`
- **Unique Constraints / Partial Indexes:** `UQ (tenant_id, outlet_code)`; partial unique indexes `WHERE <col> IS NOT NULL` on `(tenant_id, swiggy_restaurant_id)`, `(tenant_id, zomato_restaurant_id)`, `(tenant_id, upi_mid)`, `(tenant_id, card_mid)`.

#### `cost_centers`
- **PK:** `id (UUID)` | **FKs:** `tenant_id`, `parent_outlet_id -> outlets.id (RESTRICT)`
- **Columns:** `cost_center_code VARCHAR(32)`, `cost_center_name VARCHAR(150)`, `cost_center_type VARCHAR(32)` (`CHECK IN ('commercial_outlet', 'central_kitchen', 'staff_canteen')`), `source_aliases JSONB`, `is_active BOOLEAN`, `created_at`, `updated_at`
- **Unique:** `UQ (tenant_id, cost_center_code)`
- **Note:** Links `Staff Canteen (CK)` as a `staff_canteen` cost center under `CK` (`Central Kitchen`).

#### `vendors`
- **PK:** `id (UUID)` | **FKs:** `tenant_id`, `raw_import_row_id (SET NULL)`
- **Columns:** `vendor_id VARCHAR(32)`, `vendor_name VARCHAR(200)`, `category VARCHAR(100)`, `status VARCHAR(32)`, `gstin VARCHAR(15)`, `area VARCHAR(100)`, `credit_days INTEGER (CHECK >= 0)`, `contact_person VARCHAR(100)`, `phone_masked VARCHAR(32)`, `bank_name VARCHAR(100)`, `account_no_masked VARCHAR(32)`, `onboarded_on DATE`, `created_at`, `updated_at`
- **Unique:** `UQ (tenant_id, vendor_id)`

#### `financial_accounts`
- **PK:** `id (UUID)` | **FKs:** `tenant_id`, `raw_import_row_id (SET NULL)`
- **Columns:** `account_code VARCHAR(64)`, `account_name VARCHAR(150)`, `account_type VARCHAR(32)` (`CHECK IN ('bank_current', 'payment_gateway', 'card_acquirer', 'cash_in_hand')`), `institution_name VARCHAR(150)`, `branch_or_scope VARCHAR(150)`, `account_number_masked VARCHAR(32)`, `ifsc_masked VARCHAR(16)`, `currency VARCHAR(3)`, `used_for TEXT`, `is_active BOOLEAN`, `created_at`, `updated_at`
- **Unique:** `UQ (tenant_id, account_code)`

---

### 3.4 Sales

#### `daily_sales`
- **PK:** `id (UUID)` | **FKs:** `tenant_id`, `outlet_id -> outlets.id`, `raw_import_row_id -> raw_import_rows.id (UNIQUE)`
- **Columns:** `sale_date DATE`, `outlet_code VARCHAR(16)`, `channel VARCHAR(32)`, `orders_count INTEGER`, `gross_sales NUMERIC(14,2)`, `discounts NUMERIC(14,2)`, `loyalty_redeemed NUMERIC(14,2)`, `net_sales NUMERIC(14,2)`, `gst_rate NUMERIC(5,4)`, `gst_amount NUMERIC(14,2)`, `total_billed NUMERIC(14,2)`, `cash_amount NUMERIC(14,2)`, `upi_amount NUMERIC(14,2)`, `card_amount NUMERIC(14,2)`, `credit_or_aggregator_amount NUMERIC(14,2)`, `aggregator_commission NUMERIC(14,2)`, `gst_on_commission NUMERIC(14,2)`, `penalties NUMERIC(14,2)`, `is_catering_channel BOOLEAN`, `created_at`, `updated_at`
- **Unique:** `UQ (tenant_id, sale_date, outlet_code, channel)` (**Confirmed by 2,946/2,946 workbook rows**)

#### `catering_invoices`
- **PK:** `id (UUID)` | **FKs:** `tenant_id`, `outlet_id -> outlets.id`, `raw_import_row_id -> raw_import_rows.id (UNIQUE)`
- **Columns:** `invoice_no VARCHAR(64)`, `invoice_date DATE`, `event_date DATE`, `client_name VARCHAR(200)`, `pax INTEGER`, `rate_per_plate NUMERIC(14,2)`, `gross_amount NUMERIC(14,2)`, `discount_amount NUMERIC(14,2)`, `net_amount NUMERIC(14,2)`, `gst_rate NUMERIC(5,4)`, `gst_amount NUMERIC(14,2)`, `invoice_total NUMERIC(14,2)`, `credit_days INTEGER`, `due_date DATE`, `amount_received NUMERIC(14,2)`, `received_on DATE`, `balance_due NUMERIC(14,2)`, `status VARCHAR(32)`, `created_at`, `updated_at`
- **Unique:** `UQ (tenant_id, invoice_no)` (**Confirmed by 34/34 workbook rows**)

---

### 3.5 Aggregator Settlements

#### `aggregator_settlements`
- **PK:** `id (UUID)` | **FKs:** `tenant_id`, `outlet_id -> outlets.id`, `raw_import_row_id -> raw_import_rows.id (UNIQUE)`, `bank_transaction_id -> bank_transactions.id (SET NULL)`
- **Columns:** `settlement_id VARCHAR(64)`, `aggregator VARCHAR(32)`, `restaurant_id VARCHAR(32)`, `period_from DATE`, `period_to DATE`, `orders_count INTEGER`, `net_order_value NUMERIC(14,2)`, `commission_rate NUMERIC(5,4)`, `commission NUMERIC(14,2)`, `gst_on_commission NUMERIC(14,2)`, `penalties NUMERIC(14,2)`, `ads_promotions NUMERIC(14,2)`, `tds_194o NUMERIC(14,2)`, `payout_expected NUMERIC(14,2)`, `payout_date DATE`, `amount_received NUMERIC(14,2)`, `utr VARCHAR(64)`, `difference NUMERIC(14,2)`, `status VARCHAR(32)`, `remarks TEXT`, `created_at`, `updated_at`
- **Unique:** `UQ (tenant_id, settlement_id)` (**Confirmed by 208/208 workbook rows**)
- **Checks:** `period_to >= period_from`, non-negative amounts/orders.

---

### 3.6 Vendor Finance

#### `purchase_invoices`
- **PK:** `id (UUID)` | **FKs:** `tenant_id`, `vendor_id -> vendors.id`, `cost_center_id -> cost_centers.id`, `raw_import_row_id -> raw_import_rows.id (UNIQUE)`
- **Columns:** `vendor_invoice_no VARCHAR(64)`, `normalized_vendor_invoice_no VARCHAR(64)`, `raw_invoice_date VARCHAR(64)`, `invoice_date DATE`, `date_parsing_rule VARCHAR(64)`, `date_validation_status VARCHAR(32)`, `vendor_name_as_on_bill VARCHAR(200)`, `raw_vendor_gstin VARCHAR(32)`, `master_reference_gstin VARCHAR(15)`, `gstin_resolution_status VARCHAR(32)`, `bill_to_raw VARCHAR(150)`, `category VARCHAR(100)`, `description TEXT`, `taxable_value NUMERIC(14,2)`, `gst_rate NUMERIC(5,4)`, `cgst NUMERIC(14,2)`, `sgst NUMERIC(14,2)`, `igst NUMERIC(14,2)`, `invoice_total NUMERIC(14,2)`, `due_date DATE`, `amount_paid NUMERIC(14,2)`, `balance_due NUMERIC(14,2)`, `payment_status VARCHAR(32)`, `source_payment_ref VARCHAR(64)`, `created_at`, `updated_at`
- **Indexes:** Non-unique candidate identity `IX (tenant_id, vendor_id, normalized_vendor_invoice_no, invoice_date)`, `IX (tenant_id, payment_status, due_date)`, `IX (tenant_id, cost_center_id)`.
- **Checks:** `gstin_resolution_status IN ('source_provided', 'master_reference_only', 'missing', 'conflict')`, `date_validation_status IN ('valid', 'valid_with_credit_days_match', 'quarantined_mismatch', 'invalid')`, non-negative monetary amounts.

#### `vendor_payment_allocations`
- **PK:** `id (UUID)` | **FKs:** `tenant_id`, `bank_transaction_id -> bank_transactions.id`, `purchase_invoice_id -> purchase_invoices.id`
- **Columns:** `allocated_amount NUMERIC(14,2) (CHECK > 0)`, `matching_method VARCHAR(64)`, `matching_status VARCHAR(32)` (`CHECK IN ('confirmed', 'proposed_needs_review', 'rejected')`), `evidence JSONB`, `confirmed_by VARCHAR(100)`, `confirmed_at TIMESTAMPTZ`, `created_at`, `updated_at`
- **Unique:** `UQ (tenant_id, bank_transaction_id, purchase_invoice_id)`

---

### 3.7 Cash Operations

#### `petty_cash_transactions`
- **PK:** `id (UUID)` | **FKs:** `tenant_id`, `outlet_id -> outlets.id`, `raw_import_row_id -> raw_import_rows.id (UNIQUE)`
- **Columns:** `txn_date DATE`, `outlet_raw VARCHAR(100)`, `item VARCHAR(150)`, `paid_to VARCHAR(150)`, `amount NUMERIC(14,2) (CHECK > 0)`, `bill_available BOOLEAN`, `paid_by_cashier VARCHAR(100)`, `duplicate_fingerprint VARCHAR(64)`, `created_at`, `updated_at`
- **Indexes:** `IX (tenant_id, duplicate_fingerprint)` (non-unique), `IX (tenant_id, outlet_id, txn_date)`.

#### `cash_upi_variances`
- **PK:** `id (UUID)` | **FKs:** `tenant_id`, `outlet_id -> outlets.id`, `raw_import_row_id -> raw_import_rows.id (UNIQUE)`
- **Columns:** `business_date DATE`, `outlet_raw VARCHAR(100)`, `cashier VARCHAR(100)`, `cash_per_pos NUMERIC(14,2)`, `upi_per_pos NUMERIC(14,2)`, `cash_counted NUMERIC(14,2)`, `upi_per_app_report NUMERIC(14,2)`, `cash_difference NUMERIC(14,2)`, `upi_difference NUMERIC(14,2)`, `net_difference NUMERIC(14,2)`, `cashier_remarks TEXT`, `created_at`, `updated_at`
- **Indexes:** Non-unique candidate key `IX (tenant_id, business_date, outlet_id, cashier)`, `IX (tenant_id, outlet_id, business_date)`.

---

### 3.8 Banking

#### `bank_transactions`
- **PK:** `id (UUID)` | **FKs:** `tenant_id`, `financial_account_id -> financial_accounts.id`, `outlet_id -> outlets.id (SET NULL)`, `raw_import_row_id -> raw_import_rows.id (UNIQUE)`
- **Columns:** `txn_date DATE`, `value_date DATE`, `narration TEXT`, `ref_no VARCHAR(64)`, `withdrawal_dr NUMERIC(14,2)`, `deposit_cr NUMERIC(14,2)`, `balance NUMERIC(14,2)`, `txn_category VARCHAR(64)`, `extracted_utr VARCHAR(64)`, `extracted_mid VARCHAR(32)`, `created_at`, `updated_at`
- **Partial Unique Index:** `UQ (tenant_id, financial_account_id, ref_no) WHERE ref_no IS NOT NULL`
- **Checks:** Non-negative `withdrawal_dr` / `deposit_cr`; `NOT (withdrawal_dr IS NOT NULL AND deposit_cr IS NOT NULL)`.

#### `financial_account_balance_snapshots`
- **PK:** `id (UUID)` | **FKs:** `tenant_id`, `financial_account_id -> financial_accounts.id`, `raw_import_row_id (SET NULL)`
- **Columns:** `snapshot_kind VARCHAR(32)` (`CHECK IN ('opening_balance', 'closing_balance', 'daily_eod')`), `balance_date DATE`, `balance_amount NUMERIC(14,2)`, `source_label VARCHAR(100)`, `created_at TIMESTAMPTZ`
- **Unique:** `UQ (tenant_id, financial_account_id, snapshot_kind, balance_date)`

---

### 3.9 Reconciliation

#### `reconciliation_runs`
- **PK:** `id (UUID)` | **FKs:** `tenant_id`, `import_batch_id (SET NULL)`
- **Columns:** `run_type VARCHAR(64)`, `period_from DATE`, `period_to DATE`, `status VARCHAR(32)`, `matched_count INTEGER`, `unmatched_count INTEGER`, `variance_amount NUMERIC(14,2)`, `summary_payload JSONB`, `started_at`, `completed_at`

#### `reconciliation_matches`
- **PK:** `id (UUID)` | **FKs:** `tenant_id`, `reconciliation_run_id -> reconciliation_runs.id (CASCADE)`
- **Columns:** `source_entity_type VARCHAR(64)`, `source_entity_id UUID`, `target_entity_type VARCHAR(64)`, `target_entity_id UUID`, `match_status VARCHAR(32)` (`CHECK IN ('matched', 'partial', 'short', 'unmatched', 'ambiguous')`), `confidence NUMERIC(5,4)`, `expected_amount NUMERIC(14,2)`, `actual_amount NUMERIC(14,2)`, `variance_amount NUMERIC(14,2)`, `evidence JSONB`, `reviewed_by VARCHAR(100)`, `reviewed_at TIMESTAMPTZ`, `created_at TIMESTAMPTZ`
