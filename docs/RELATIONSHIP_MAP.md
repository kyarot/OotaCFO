# Oota CFO — Entity Relationship Map & Conceptual Schema Design (Phase 2A)

> **Phase 2B Status:** Approved database architecture implemented in `backend/app/models/` and `backend/migrations/versions/0001_initial_schema.py` (see [DB_SCHEMA.md](DB_SCHEMA.md)). Migrations have **not** yet been applied to a live Supabase PostgreSQL instance pending CTO review.

---

## 1. Entity Relationship Diagram

```mermaid
erDiagram
    TENANTS ||--o{ OUTLETS : "tenant_id"
    TENANTS ||--o{ VENDORS : "tenant_id"
    TENANTS ||--o{ FINANCIAL_ACCOUNTS : "tenant_id"
    OUTLETS ||--o{ COST_CENTERS : "parent_outlet_id"
    OUTLETS ||--o{ DAILY_SALES : "outlet_id"
    OUTLETS ||--o{ AGGREGATOR_SETTLEMENTS : "outlet_id"
    OUTLETS ||--o{ CATERING_INVOICES : "outlet_id"
    OUTLETS ||--o{ PETTY_CASH_TRANSACTIONS : "outlet_id"
    OUTLETS ||--o{ CASH_UPI_VARIANCES : "outlet_id"
    OUTLETS ||--o{ BANK_TRANSACTIONS : "outlet_id"

    VENDORS ||--o{ PURCHASE_INVOICES : "vendor_id"
    COST_CENTERS ||--o{ PURCHASE_INVOICES : "cost_center_id"

    FINANCIAL_ACCOUNTS ||--o{ BANK_TRANSACTIONS : "financial_account_id"
    FINANCIAL_ACCOUNTS ||--o{ FINANCIAL_ACCOUNT_BALANCE_SNAPSHOTS : "financial_account_id"

    BANK_TRANSACTIONS ||--o{ VENDOR_PAYMENT_ALLOCATIONS : "bank_transaction_id"
    PURCHASE_INVOICES ||--o{ VENDOR_PAYMENT_ALLOCATIONS : "purchase_invoice_id"
    BANK_TRANSACTIONS ||--o{ AGGREGATOR_SETTLEMENTS : "bank_transaction_id"
```

---

## 2. Detailed Relationship Analysis

### A. Outlet Relationships
- **Canonical key:** `Outlets.Outlet code` (`BLR01`–`BLR08`, `CK`) — **Confirmed by data**.
- **Supported joins:**
  - `Daily sales.Outlet code` -> `Outlets.Outlet code` (100% exact match for `BLR01`–`BLR08`).
  - `Aggregator payouts` (`Aggregator = 'Swiggy'`, `Restaurant ID`) -> `Outlets.Swiggy restaurant ID` (`8/8` match).
  - `Aggregator payouts` (`Aggregator = 'Zomato'`, `Restaurant ID`) -> `Outlets.Zomato restaurant ID` (`8/8` match).
  - `Catering invoices.Billed by outlet` -> `Outlets.Outlet` (`4/4` match).
  - `Petty cash.Outlet` -> `Outlets.Outlet` (`194` rows) OR `Outlets.Outlet code` (`24` rows) -> resolves 100% to `Outlet code`.
  - `Cash-UPI variance.Outlet` -> `Outlets.Outlet` (`148` exact + `11` spelling typos: `Indira Nagar`, `Malleswaram`, `Kormangala`) -> resolves 100% to `Outlet code`.
  - `Purchase invoices.Bill to` -> `Outlets.Outlet` for `BLR01`–`BLR08` (`107` rows); `'Central Kitchen - Bommasandra'` (`31` rows) maps to `CK`; `'Staff Canteen (CK)'` (`12` rows) is a **cost center at `CK`** (not a distinct row in `Outlets` — requires CTO decision whether to add `SC`/`CK-SC` cost-center dimension or tag `parent_outlet_code = 'CK'`).
  - `Bank statement.Narration` -> `Outlets`:
    - `UPI SETTLEMENT MID <UPI MID> ...` (`720` rows) -> `Outlets.UPI MID`
    - `MERCHANT SETTL <Card MID> ...` (`720` rows) -> `Outlets.Card MID`
    - `BILLPAY-BESCOM-<Outlet code>-...` (`24` rows) -> `Outlets.Outlet code`
    - `SI-RENT-<Outlet/CK>...` (`27` rows) -> `Outlets.Outlet` / `CK`
    - `CASH DEP <OUTLET> - <Outlet code>` (`161` rows) / `CASH DEPOSIT BY <Cashier>` (`127` rows) -> `Outlets.Cashiers`

### B. Vendor Relationships
- **Canonical key:** `Vendors.Vendor ID` (`V001`–`V100`) — **Confirmed by data**.
- **Join rule:** `Purchase invoices.Vendor ID` -> `Vendors.Vendor ID` (`150/150` exact). **Never join by `Vendor name (as on bill)`**, which fails on `49/150` rows and has ambiguous truncated strings (`'Green Valley'`, `'Shree Balaji'`).
- **Independently derivable balances:** `Vendor payables` (`50` active vendors, `10,793,153.30` invoiced, `6,581,937.80` paid, `4,211,215.50` outstanding) is 100% derivable from `Purchase invoices`.
- **Credit days & due dates:** `Purchase invoices.Due date == Invoice date + Vendors.Credit days` on `150/150` rows.

### C. Aggregator Settlement Relationships
- **Sales date vs Settlement period vs Payout date vs Bank date:**
  - `Daily sales.Date` (`2026-09-01`–`2026-11-30`) is POS order date.
  - `Aggregator payouts` groups weekly `Period from` -> `Period to` (`2026-09-01`–`2026-11-29`, 13 cycles).
  - `Payout date` is `3` days after `Period to` for Swiggy (`Wed`) and `4` days after `Period to` for Zomato (`Thu`).
  - `Bank statement.Txn date` == `Value date` == `Payout date` on all `190` settled payouts (`0` delay).
- **Expected payout formula (confirmed):** `Net order value - Commission - GST on commission (18%) - Penalties - Ads / promotions - TDS 194-O`.
- **Bank matching evidence:** `Aggregator payouts.UTR` appears as a substring at the end of `Bank statement.Narration` (`NEFT CR-SWIGGY LIMITED-<UTR>` / `IMPS/NEFT CR-ZOMATO LIMITED-<UTR>`) with exact `Deposit (Cr) == Amount received` (`190/190`).
- **Discrepancy detection:**
  - `Short received`: `Amount received < Payout expected` (`7` rows, `-15,710.00`).
  - `Not received`: `Amount received IS NULL` AND `Payout date <= as_of_date` (`2` rows, `118,926.12`).
  - `Pending - not yet due`: `Amount received IS NULL` AND `Payout date > as_of_date` (`16` rows, `999,246.99`).
  - Unbilled POS lag: `Daily sales` on `2026-11-30` (`95,544` Swiggy, `78,882` Zomato) is not yet in any weekly settlement statement.

### D. Bank Relationships
- **Accounts:** `Bank accounts` Row 2 (`HDFC Bank XXXXXXXX4521`, opening `4,500,000.00` on `2026-09-01`) corresponds 100% to `Bank statement`. Rows 3–5 describe clearing rails (`Paytm UPI`, `HDFC Card POS`, `Outlet cash`), not separate bank statements.
- **Matching evidence required (cannot rely on narration alone):**
  - **Aggregator receipts:** Exact `UTR` substring in `Narration` + exact `Deposit (Cr)` + date alignment.
  - **Vendor payments:** `Purchase invoices.Payment ref == Bank statement.Ref no` (handles 1-to-1 and N-to-1 batched payments via an allocation bridge table); when `Payment ref` is blank on the invoice (`10` rows), fallback evidence requires `(vendor_name_token in Narration AND exact amount)` or `(invoice_no in Narration AND exact amount)` or explicit human-approved batch allocation (`4` batched rows).
  - **Catering receipts:** Invoice number (`NO/CAT/...`) in `Narration` (present on `13/18` rows) OR `(client_name_prefix in Narration AND Txn date == Received on AND Deposit (Cr) == Amount received)` (`5/18` rows end with `-PMT` without invoice number).
  - **UPI / Card settlements:** Next-day credit (`Txn date = sale_date + 1 day`), exact `UPI MID` / `Card MID` in `Narration`.

### E. Cash & UPI Relationships
- `Daily sales.UPI` + `Cash-UPI variance.UPI difference` (`<= 2026-11-29`) == `Bank statement` `UPI SETTLEMENT` (`15,003,631.26`, exact `0.00` variance).
- `Daily sales.Cash` + `Cash-UPI variance.Cash difference` - `Petty cash.Amount` - `Bank statement` `CASH DEP` == `165,295.00` undeposited cash-in-hand (exact net cash of `2026-11-29` & `2026-11-30`).
- **Rule:** Never treat `Bank statement` `CASH DEP` credits as new sales (that would double-count `Daily sales.Cash`); they are internal cash-to-bank transfers!

---

## 3. Approved PostgreSQL Table Mapping (Phase 2B Implemented)

| Worksheet / Module | Target Table | Primary Key | Natural / Idempotency Key & Classification | Foreign Keys | Key Constraints / Notes |
|---|---|---|---|---|---|
| Core Infrastructure | `tenants`, `import_batches`, `import_files` | `id (UUID)` | `tenants.code` (**Confirmed**) | `tenant_id`, `import_batch_id` | Tracks async upload batches & Supabase Storage objects |
| Row Lineage | `raw_import_rows`, `import_errors`, `source_snapshots` | `id (UUID)` | `(tenant_id, source_file_sha256, source_sheet, source_row_number)` (**Confirmed**) | `tenant_id`, `import_batch_id`, `import_file_id` | Idempotent reimport identity; `source_snapshots` stores `Summary`, `Vendor payables`, `Readme` |
| `Outlets` | `outlets` | `id (UUID)` | `(tenant_id, outlet_code)` (**Confirmed**) | `tenant_id`, `raw_import_row_id` | Partial unique indexes on non-null `swiggy_restaurant_id`, `zomato_restaurant_id`, `upi_mid`, `card_mid` |
| `Staff Canteen` / Locations | `cost_centers` | `id (UUID)` | `(tenant_id, cost_center_code)` (**CTO Approved**) | `tenant_id`, `parent_outlet_id -> outlets.id` | Links `Staff Canteen (CK)` (`staff_canteen`) under `CK` |
| `Vendors` | `vendors` | `id (UUID)` | `(tenant_id, vendor_id)` (**Confirmed**) | `tenant_id`, `raw_import_row_id` | `gstin VARCHAR(15)`, `credit_days INTEGER` |
| `Bank accounts` | `financial_accounts` | `id (UUID)` | `(tenant_id, account_code)` (**CTO Approved**) | `tenant_id`, `raw_import_row_id` | `account_type IN ('bank_current', 'payment_gateway', 'card_acquirer', 'cash_in_hand')` |
| Opening/Closing Balances | `financial_account_balance_snapshots` | `id (UUID)` | `(tenant_id, financial_account_id, snapshot_kind, balance_date)` | `tenant_id`, `financial_account_id`, `raw_import_row_id` | Stores ₹45L opening bank balance without fake deposit row |
| `Daily sales` | `daily_sales` | `id (UUID)` | `(tenant_id, sale_date, outlet_code, channel)` (**Confirmed**) | `tenant_id`, `outlet_id`, `raw_import_row_id` | `is_catering_channel` flag prevents revenue double-counting with `catering_invoices` |
| `Catering invoices` | `catering_invoices` | `id (UUID)` | `(tenant_id, invoice_no)` (**Confirmed**) | `tenant_id`, `outlet_id`, `raw_import_row_id` | Preserves `event_date` and `invoice_date` independently |
| `Aggregator payouts` | `aggregator_settlements` | `id (UUID)` | `(tenant_id, settlement_id)` (**Confirmed**) | `tenant_id`, `outlet_id`, `bank_transaction_id`, `raw_import_row_id` | Preserves `period_from`, `period_to`, `payout_date`, `utr` |
| `Purchase invoices` | `purchase_invoices` | `id (UUID)` | Candidate index `(tenant_id, vendor_id, normalized_vendor_invoice_no, invoice_date)` (**CTO Decision E**) | `tenant_id`, `vendor_id`, `cost_center_id`, `raw_import_row_id` | Preserves `raw_invoice_date` + `raw_vendor_gstin` separately from `master_reference_gstin` |
| `Purchase <-> Bank` Bridge | `vendor_payment_allocations` | `id (UUID)` | `(tenant_id, bank_transaction_id, purchase_invoice_id)` (**CTO Decision B**) | `tenant_id`, `bank_transaction_id`, `purchase_invoice_id` | Tracks `allocated_amount`, `matching_method`, `matching_status`, `evidence`, `confirmed_by/at` |
| `Petty cash` | `petty_cash_transactions` | `id (UUID)` | Idempotent via `raw_import_row_id` (**CTO Decision E**) | `tenant_id`, `outlet_id`, `raw_import_row_id` | Non-unique `duplicate_fingerprint` index for review |
| `Cash-UPI variance` | `cash_upi_variances` | `id (UUID)` | Non-unique index `(tenant_id, business_date, outlet_id, cashier)` | `tenant_id`, `outlet_id`, `raw_import_row_id` | Signed `NUMERIC(14,2)` difference fields |
| `Bank statement` | `bank_transactions` | `id (UUID)` | Partial unique `(tenant_id, financial_account_id, ref_no) WHERE ref_no IS NOT NULL` | `tenant_id`, `financial_account_id`, `outlet_id`, `raw_import_row_id` | Single-sided Dr/Cr check constraint |
| Reconciliation Engine | `reconciliation_runs`, `reconciliation_matches` | `id (UUID)` | `(reconciliation_run_id, source_entity_id)` | `tenant_id`, `import_batch_id`, `reconciliation_run_id` | Stores deterministic audit match results & evidence |

---

## 4. Proposed Source Lineage System

To guarantee every AI/Telegram answer can be audited down to exact Excel rows:

1. **Batch & File Provenance (`import_batches` / `import_files`):**
   - `batch_id (UUID)`, `tenant_id`, `original_filename`, `file_sha256`, `storage_object_path` (Supabase Storage), `uploaded_at`, `status`.
2. **Row-Level Lineage (`raw_import_rows` + provenance columns on fact tables):**
   - Every canonical fact row stores `import_batch_id`, `source_sheet`, `source_row_number` (exact 1-based Excel row number, e.g. Row `4` in `Purchase invoices`), and `raw_row_id`.
   - `raw_import_rows` stores the immutable `raw_payload (JSONB)` (exact unparsed cell values/types as read from Excel), `normalized_payload (JSONB)`, `transformations_applied (JSONB)` (e.g., `["parsed_date:%d/%m/%y", "mapped_outlet_typo:Indira Nagar->BLR02"]`), and `validation_status` (`accepted` / `rejected` + Pandera/rule errors).
3. **Explainability Flow for Queries:**
   - When a user asks *"How much did Zomato pay us in October?"*, the semantic query aggregates `fact_aggregator_payouts` (`aggregator = 'Zomato'`, `payout_date` or `period_to` in Oct 2026) and can return the exact contributing `settlement_id`s, `utr`s, `source_sheet`, and `source_row_number`s.
