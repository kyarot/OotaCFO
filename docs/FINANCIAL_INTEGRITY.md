# Oota CFO — Financial Integrity Principles

These seven principles are non-negotiable across all backend, ingestion, analytics, and AI layers.

## 1. No Financial Calculations by Gemini
- The LLM (Gemini) **must never** add, subtract, average, reconcile, extrapolate, or invent financial figures.
- All totals, variances, commissions, outstanding balances, and comparisons must be computed deterministically in PostgreSQL and Python (`Decimal`) and passed as verified facts for natural-language formatting.

## 2. No Direct Unrestricted LLM Database Access
- Gemini must never hold database credentials or execute arbitrary database queries directly.
- All data retrieval flows through a typed Pydantic query plan into the custom Python semantic metric registry and SQLAlchemy Core compiler.

## 3. No Unrestricted Generated SQL
- Free-form LLM-generated SQL is prohibited.
- Any compiled SQL must pass **SQLGlot AST inspection** and strict **explicit allowlists** (read-only `SELECT` only, approved tables/columns only, mandatory `tenant_id` predicate, bounded row limits, parameterized values).

## 4. Decimal Precision for Money
- **Never** use IEEE 754 `float` for currency amounts, tax rates, commission percentages, or quantities tied to monetary settlements.
- Use Python `decimal.Decimal` in application/validation logic and PostgreSQL `NUMERIC(precision, scale)` in database schemas.

## 5. Source-Row Lineage
- Every accepted financial record must retain traceability back to its `batch_id`, original stored file in Supabase Storage, source worksheet name, and source row number.
- Rejected rows must record exact worksheet, row number, and failure reason for auditability and error-report download.

## 6. Independent Financial Validation
- Ingestion must enforce Pandera schema checks plus independent accounting/business rules (e.g., non-empty keys, valid date ranges, numeric/currency parsing, reconciliation tolerances) before committing records.
- Invalid or partial imports must never silently corrupt verified financial tables.

## 7. Fail-Closed Behaviour for Unverified Answers
- If a question cannot be mapped to verified metrics/columns, if required data is missing for a period, or if validation/SQL checks fail, the system **must fail closed** and explicitly state what data or verification is missing rather than guessing.

---

## 8. Schema-Level & Database Integrity Protections (Phase 2B)

The PostgreSQL schema ([0001_initial_schema.py](file:///Users/kyabarsikushalsai/Desktop/OotaCFO/backend/migrations/versions/0001_initial_schema.py)) enforces the following structural safeguards:

1. **Strict `NUMERIC` Monetary Storage:** All financial amounts use `NUMERIC(14, 2)` and rates use `NUMERIC(5, 4)` (`FLOAT`/`DOUBLE PRECISION` forbidden and tested in Pytest).
2. **Non-Destructive Raw GSTIN & Date Preservation:** `purchase_invoices` preserves `raw_vendor_gstin` separately from `master_reference_gstin` with `gstin_resolution_status`, preventing master-derived GSTINs from masquerading as verified tax-credit evidence. Similarly, `raw_invoice_date`, `date_parsing_rule`, and `date_validation_status` preserve raw text dates and quarantine mismatches.
3. **Ambiguous Payment Guardrail:** `vendor_payment_allocations` requires explicit `matching_method`, `matching_status` (defaulting to `'proposed_needs_review'`), `evidence (JSONB)`, and `confirmed_by`/`confirmed_at`. Ambiguous bank-to-invoice matches are never silently marked `'confirmed'`.
4. **Anti-Double-Counting Guarantees:**
   - Derived sheets (`Summary`, `Vendor payables`, `Readme`) are stored solely in `source_snapshots`, never as financial transactions.
   - `daily_sales` flags catering rows via `is_catering_channel = true` so combined revenue queries never add `daily_sales` Catering rows and `catering_invoices` together.
   - Opening bank balances (`₹45,00,000.00`) are stored in `financial_account_balance_snapshots`, never as `bank_transactions` deposits.
5. **Idempotent Lineage & Multi-Tenant Isolation:**
   - `raw_import_rows` enforces `UNIQUE(tenant_id, source_file_sha256, source_sheet, source_row_number)`.
   - All 20 tenant-owned tables require `tenant_id NOT NULL`, enforce **36 composite `(tenant_id, parent_id) -> (tenant_id, id)` foreign keys** preventing cross-tenant references, and define PostgreSQL Row Level Security policies bound to transaction-local `set_config('app.current_tenant_id', :tenant_id, true)`.
   - Runtime queries connect via `oota_app_role` (`NOBYPASSRLS`), separate from the migration owner role, with pool-reset GUC cleanup on connection checkin.

