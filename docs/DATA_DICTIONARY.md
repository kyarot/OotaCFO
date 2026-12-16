# Oota CFO — Data Dictionary (Phase 2A)

## 1. Dataset Overview

- **Entity:** Namma Oota Kitchens Pvt Ltd (dummy dataset)
- **Source File:** `backend/data/source/restaurant_chain_dummy_data_sep_nov_2026.xlsx`
- **File Size:** `606,495` bytes
- **SHA-256 Checksum:** `df4806bcca8085b399a98f2de025a597de89660fd0b6afb97ec962762924d26c`
- **Reporting Period:** `2026-09-01` to `2026-11-30` (`91` calendar days)
- **Reporting Currency:** `INR` (recommended PostgreSQL `NUMERIC(14,2)`, Python `Decimal`)
- **Timezone Semantics:** Dates represent calendar business dates in IST (`Asia/Kolkata`, Bengaluru); Excel stores dates without timezone offsets.
- **Operational Scope:** 8 Bengaluru restaurant outlets (`BLR01`–`BLR08`), 1 Central Kitchen (`CK`), and Staff Canteen (`Staff Canteen (CK)` referenced in purchases).

---

## 2. Complete Worksheet Inventory & Classification

| # | Worksheet | Category | Header Row | Data Start | Last Row | Data Rows | Total Row | Cols | Purpose |
|---:|---|---|---:|---:|---:|---:|---|---:|---|
| 1 | `Readme` | Documentation | N/A | 1 | 19 | 17 non-empty lines | No | 1 | Dataset assumptions, sheet descriptions, data-quality warnings |
| 2 | `Summary` | Derived | Multi-section (4, 16, 25, 39) | 5, 17, 26, 40 | 44 | 4 sections | Rows 13, 22, 36 | 5 | Formula-driven monthly sales, location purchases, and open balances |
| 3 | `Outlets` | Master | 1 | 2 | 10 | 9 | No | 12 | Outlet/CK master, aggregator IDs, UPI/Card MIDs, managers, cashiers |
| 4 | `Daily sales` | Raw Transactional | 1 | 2 | 2947 | 2946 | No | 20 | Daily POS summary per outlet (`BLR01`–`BLR08`) and channel |
| 5 | `Catering invoices` | Raw Transactional | 1 | 2 | 35 | 34 | No | 18 | Corporate/event catering invoices and receipts |
| 6 | `Aggregator payouts` | Reconciliation / Settlement | 1 | 2 | 209 | 208 | No | 19 | Weekly Swiggy/Zomato settlement statements & bank UTR receipts |
| 7 | `Vendors` | Master | 1 | 2 | 101 | 100 | No | 12 | Vendor master (50 active, 50 inactive), GSTIN, credit days, bank |
| 8 | `Purchase invoices` | Raw Transactional | 1 | 2 | 151 | 150 | No | 19 | Vendor purchase bills, GST breakup, payments, payment references |
| 9 | `Vendor payables` | Derived | 3 | 4 | 54 | 50 (+ Total row 54) | Row 54 | 13 | Formula-driven AP aging snapshot as of `2026-11-30` (from `Purchase invoices`) |
| 10 | `Petty cash` | Raw Transactional | 1 | 2 | 219 | 218 | No | 7 | Outlet cash-counter purchases prior to bank cash deposit |
| 11 | `Cash-UPI variance` | Reconciliation | 1 | 2 | 160 | 159 | No | 11 | Daily POS vs physical cash count and UPI app report discrepancies |
| 12 | `Bank accounts` | Master | 1 | 2 | 5 | 4 | No | 8 | Operating bank account, payment gateways, and cash-in-hand descriptions |
| 13 | `Bank statement` | Raw Transactional | 1 | 2 | 2088 | 2087 (1 opening + 2086 txns) | No | 7 | Current account statement (`HDFC Bank XXXXXXXX4521`) `Sep–Nov 2026` |

### Ingestion Classification Rules (Anti-Double-Counting)
- **Ingest as Canonical Master:** `Outlets`, `Vendors`, `Bank accounts`.
- **Ingest as Canonical Raw Transactions:** `Daily sales`, `Catering invoices`, `Purchase invoices`, `Petty cash`, `Bank statement`.
- **Ingest as Canonical Settlement / Reconciliation Statements:** `Aggregator payouts`, `Cash-UPI variance`.
- **Store as Validation Snapshots Only (NEVER double-count into transactions):** `Summary`, `Vendor payables`, `Readme`.
  - `Daily sales` rows where `Channel = 'Catering'` (`34` rows, Net `2,765,828.00`) represent the **same underlying events** as `Catering invoices` (`34` rows, Net `2,765,828.00`) and must not be summed together as separate revenue.
  - `Daily sales` rows where `Channel IN ('Swiggy', 'Zomato')` represent POS order-level sales (`1 Sep–30 Nov`), while `Aggregator payouts` represents weekly settlement statements (`1 Sep–29 Nov`) and bank cash receipts.
  - `Vendor payables` (`50` rows) is 100% formula-derived from `Purchase invoices` and must never be added as additional payables.

---

## 3. Field-Level Data Dictionary (All 13 Worksheets)

### 3.1 `Readme` (Documentation Sheet)
- **Structure:** Unstructured single-column notes (`A1:A19`, 17 non-empty lines).
- **Handling:** Store workbook metadata / sheet version notes in import audit metadata if desired; no structured domain rows.

### 3.2 `Summary` (Derived Validation Snapshot)
Contains 4 multi-row sections (`A1:E44`):
- **Section 1 (`Rows 3–13`):** `Net sales by outlet` — Columns: `Outlet`, `Sep-2026`, `Oct-2026`, `Nov-2026`, `Total`. Formulas: `=SUMIFS('Daily sales'!$K$2:$K$2947,'Daily sales'!$E$2:$E$2947,$A5,'Daily sales'!$C$2:$C$2947,B$4)`. Row 13 = `Total` (`14,578,649`, `16,375,119`, `14,588,351`, `45,542,119`).
- **Section 2 (`Rows 15–22`):** `Net sales by channel` — Columns: `Channel`, `Sep-2026`, `Oct-2026`, `Nov-2026`, `Total`. Row 22 = `Total` (`45,542,119`).
- **Section 3 (`Rows 24–36`):** `Purchases by location (invoice total incl. GST)` — Columns: `Bill to`, `Invoices`, `Invoice total`, `Paid`, `Balance due`. Formulas: `COUNTIF` / `SUMIFS` on `'Purchase invoices'!$F$2:$F$151`. Row 36 = `Total` (`150`, `10,793,153.30`, `6,581,937.80`, `4,211,215.50`).
- **Section 4 (`Rows 38–44`):** `Open balances as of 30 Nov 2026` — Columns: `Item`, `Amount`:
  - `Vendor payables outstanding`: `4,211,215.50` (`='Vendor payables'!H54`)
  - `Catering receivable`: `1,420,172.60` (`=SUM('Catering invoices'!Q2:Q35)`)
  - `Aggregator payouts not yet received`: `1,118,173.11` (`Pending - not yet due` + `Not received`)
  - `Aggregator short receipts`: `15,710.00` (`=-SUMIFS(...,"Short received")`)
  - `Bank closing balance`: `19,165,031.95` (`='Bank statement'!G2088`)

---

### 3.3 `Outlets` (9 rows, Header Row 1)

| Field | Original Excel column | Actual type | Proposed canonical type | Meaning | Nullable | Issues |
|---|---|---|---|---|---|---|
| `outlet_code` | `Outlet code` | `str` (9) | `VARCHAR(16)` | Canonical outlet identifier (`BLR01`–`BLR08`, `CK`) | No | None |
| `outlet_name` | `Outlet` | `str` (9) | `VARCHAR(100)` | Canonical location name (`Koramangala`, ..., `Central Kitchen`) | No | `Purchase invoices` uses `'Central Kitchen - Bommasandra'` & `'Staff Canteen (CK)'`; `Cash-UPI variance` has typos |
| `address` | `Address` | `str` (9) | `TEXT` | Street address in Bengaluru | No | None |
| `format` | `Format` | `str` (9) | `VARCHAR(50)` | Format (`Casual dining`, `QSR`, `Takeaway + delivery`, `Central kitchen + staff canteen`) | No | None |
| `seats` | `Seats` | `float` (8), `None` (1) | `INTEGER` | Dining seat count (`12`–`90`); `NULL` for `CK` | Yes | Stored as Excel float; `CK` has `None` |
| `swiggy_restaurant_id` | `Swiggy restaurant ID` | `str` (8), `None` (1) | `VARCHAR(32)` | Swiggy numeric-looking string ID (`412305`–`412564`) | Yes | Keep as `TEXT/VARCHAR`; `CK` is `None` |
| `zomato_restaurant_id` | `Zomato restaurant ID` | `str` (8), `None` (1) | `VARCHAR(32)` | Zomato numeric-looking string ID (`18904103`–`18905580`) | Yes | Keep as `TEXT/VARCHAR`; `CK` is `None` |
| `upi_mid` | `UPI MID` | `str` (8), `None` (1) | `VARCHAR(32)` | Paytm UPI merchant ID (`PTM7710400`–`PTM7710491`) | Yes | `CK` is `None` |
| `card_mid` | `Card MID` | `str` (8), `None` (1) | `VARCHAR(32)` | HDFC Card merchant ID (`38800120`–`38800169`) | Yes | Keep as `TEXT/VARCHAR`; `CK` is `None` |
| `outlet_manager` | `Outlet manager` | `str` (9) | `VARCHAR(100)` | Responsible outlet/CK manager name | No | None |
| `cashiers` | `Cashiers` | `str` (8), `None` (1) | `TEXT` / normalized child list | Comma-separated cashier first names (`Manju, Lokesh`) | Yes | Multi-valued string; `CK` is `None` |
| `pos_system` | `POS` | `str` (8), `None` (1) | `VARCHAR(50)` | POS vendor (`Petpooja` for all 8 outlets) | Yes | `CK` is `None` |

---

### 3.4 `Daily sales` (2,946 rows, Header Row 1)

| Field | Original Excel column | Actual type | Proposed canonical type | Meaning | Nullable | Issues |
|---|---|---|---|---|---|---|
| `sale_date` | `Date` | `datetime` (2946) | `DATE` | POS business/event date (`2026-09-01` to `2026-11-30`) | No | None |
| `day_of_week` | `Day` | `str` (2946) | `VARCHAR(10)` | 3-letter weekday (`Mon`–`Sun`) | No | Redundant with `sale_date` |
| `month_label` | `Month` | `str` (2946) | `VARCHAR(16)` | Month label (`Sep-2026`, `Oct-2026`, `Nov-2026`) | No | Redundant with `sale_date` |
| `outlet_code` | `Outlet code` | `str` (2946) | `VARCHAR(16)` | FK to `Outlets.Outlet code` (`BLR01`–`BLR08` only) | No | None |
| `outlet_name` | `Outlet` | `str` (2946) | `VARCHAR(100)` | Outlet name matching `Outlets.Outlet` | No | Denormalized from `Outlets` |
| `channel` | `Channel` | `str` (2946) | `VARCHAR(32)` | `Dine-in`, `Takeaway`, `Swiggy`, `Zomato`, `Catering` | No | Catering rows (`34`) duplicate `Catering invoices` revenue if summed together |
| `orders_count` | `Orders` | `float` (2946) | `INTEGER` | Daily order count (`1`–`90`; always `1` on Catering rows) | No | Stored as Excel float |
| `gross_sales` | `Gross sales` | `float` (2946) | `NUMERIC(14,2)` | Pre-discount sales in INR, excl. GST | No | Negative values not expected (`min=2215.0`) |
| `discounts` | `Discounts` | `float` (2946) | `NUMERIC(14,2)` | Promotional/bill discounts in INR, excl. GST (`>=0`) | No | None |
| `loyalty_redeemed` | `Loyalty redeemed` | `float` (2946) | `NUMERIC(14,2)` | Loyalty point value deducted before net sales (`>=0`) | No | None |
| `net_sales` | `Net sales` | `float` (2946) | `NUMERIC(14,2)` | `Gross sales - Discounts - Loyalty redeemed` (INR, excl. GST) | No | Exact match across all 2,946 rows |
| `gst_amount` | `GST @5%` | `float` (2946) | `NUMERIC(14,2)` | 5% GST on `Net sales` (INR) | No | Exact to 0.01 across all rows |
| `total_billed` | `Total billed` | `float` (2946) | `NUMERIC(14,2)` | `Net sales + GST @5%` (INR, incl. GST) | No | Exact match across all rows |
| `cash_amount` | `Cash` | `float` (2946) | `NUMERIC(14,2)` | POS-recorded cash tender (INR, incl. GST) | No | Subject to cashier miskeying (`Cash-UPI variance`); `0` on Swiggy/Zomato/Catering |
| `upi_amount` | `UPI` | `float` (2946) | `NUMERIC(14,2)` | POS-recorded UPI tender (INR, incl. GST) | No | Subject to miskeying (`Cash-UPI variance`); `0` on Swiggy/Zomato/Catering |
| `card_amount` | `Card` | `float` (2946) | `NUMERIC(14,2)` | POS-recorded Card tender (INR, incl. GST, gross before 1.8% MDR) | No | `0` on Swiggy/Zomato/Catering |
| `credit_or_aggregator_amount` | `Collected by aggregator / on credit` | `float` (2946) | `NUMERIC(14,2)` | Amount collected by Swiggy/Zomato or billed on credit (Catering) incl. GST | No | Equals `Total billed` for Swiggy, Zomato, Catering |
| `aggregator_commission` | `Aggregator commission` | `float` (2946) | `NUMERIC(14,2)` | Commission expense charged on Swiggy (`22%` of Net) / Zomato (`20%` of Net), excl. GST | No | `0` for Dine-in, Takeaway, Catering |
| `gst_on_commission` | `GST on commission` | `float` (2946) | `NUMERIC(14,2)` | 18% GST on `Aggregator commission` (INR) | No | `0` for Dine-in, Takeaway, Catering |
| `penalties` | `Penalties` | `float` (2946) | `NUMERIC(14,2)` | Aggregator order penalties (INR) | No | Does NOT include `Ads / promotions` or `TDS 194-O` (only in `Aggregator payouts`) |

---

### 3.5 `Catering invoices` (34 rows, Header Row 1)

| Field | Original Excel column | Actual type | Proposed canonical type | Meaning | Nullable | Issues |
|---|---|---|---|---|---|---|
| `invoice_no` | `Invoice no` | `str` (34) | `VARCHAR(32)` | Unique catering invoice number (`NO/CAT/260101`–`260134`) | No | None |
| `invoice_date` | `Invoice date` | `datetime` (34) | `DATE` | Date invoice was raised (`2026-09-03` to `2026-12-01`) | No | Row 35 (`NO/CAT/260134`) has `Invoice date = 2026-12-01` (> Nov 30 reporting cutoff) |
| `event_date` | `Event date` | `datetime` (34) | `DATE` | Catering event date (`2026-09-01` to `2026-11-29`); matches `Daily sales.Date` | No | Can precede `Invoice date` by 0–2 days |
| `client_name` | `Client` | `str` (34) | `VARCHAR(150)` | Corporate/event client name (10 distinct clients; no Client ID) | No | No separate Client master table or GSTIN |
| `billed_by_outlet` | `Billed by outlet` | `str` (34) | `VARCHAR(100)` | Outlet name (`Koramangala`, `Whitefield`, `Jayanagar`, `Indiranagar`) | No | String name instead of `Outlet code` |
| `pax` | `Pax` | `float` (34) | `INTEGER` | Guest count (`60`–`400`) | No | Stored as Excel float |
| `rate_per_plate` | `Rate per plate` | `float` (34) | `NUMERIC(14,2)` | Price per plate in INR, excl. GST (`380`–`650`) | No | None |
| `gross_amount` | `Gross` | `float` (34) | `NUMERIC(14,2)` | `Pax * Rate per plate` (INR, excl. GST) | No | None |
| `discount_amount` | `Discount` | `float` (34) | `NUMERIC(14,2)` | Discount in INR, excl. GST (`>=0`) | No | None |
| `net_amount` | `Net` | `float` (34) | `NUMERIC(14,2)` | `Gross - Discount` (INR, excl. GST); equals `Daily sales.Net sales` for Catering | No | None |
| `gst_amount` | `GST @5%` | `float` (34) | `NUMERIC(14,2)` | 5% GST on `Net` (INR) | No | None |
| `invoice_total` | `Invoice total` | `float` (34) | `NUMERIC(14,2)` | `Net + GST @5%` (INR, incl. GST, receivable gross) | No | None |
| `credit_days` | `Credit days` | `float` (34) | `INTEGER` | Allowed credit days (`15`, `30`, `45`) | No | Stored as Excel float |
| `due_date` | `Due date` | `datetime` (34) | `DATE` | `Invoice date + Credit days` (`2026-10-03` to `2026-12-30`) | No | None |
| `amount_received` | `Amount received` | `float` (34) | `NUMERIC(14,2)` | Cash received in bank so far (INR, `>=0`) | No | All 18 non-zero receipts match `Bank statement` |
| `received_on` | `Received on` | `datetime` (18), `None` (16) | `DATE` | Bank receipt date (`2026-09-28` to `2026-11-30`) | Yes | `NULL` for 16 unpaid invoices |
| `balance_due` | `Balance` | `int` (31), `float` (3) | `NUMERIC(14,2)` | Formula `=L-O` (`Invoice total - Amount received`, INR) | No | Total `1,420,172.60` |
| `status` | `Status` | `str` (34) | `VARCHAR(32)` | `Paid` (15), `Not due` (12), `Overdue` (4), `Part paid` (3) | No | Status evaluated as of `2026-11-30` |

---

### 3.6 `Aggregator payouts` (208 rows, Header Row 1)

| Field | Original Excel column | Actual type | Proposed canonical type | Meaning | Nullable | Issues |
|---|---|---|---|---|---|---|
| `settlement_id` | `Settlement ID` | `str` (208) | `VARCHAR(64)` | Unique settlement statement ID (`SWG-...` / `ZMT...`) | No | None |
| `aggregator` | `Aggregator` | `str` (208) | `VARCHAR(32)` | `Swiggy` (104) or `Zomato` (104) | No | None |
| `restaurant_id` | `Restaurant ID` | `str` (208) | `VARCHAR(32)` | FK to `Outlets.Swiggy restaurant ID` or `Zomato restaurant ID` | No | Keep as `VARCHAR` (16 distinct IDs across 8 outlets) |
| `period_from` | `Period from` | `datetime` (208) | `DATE` | Settlement cycle start date (`2026-09-01` to `2026-11-23`) | No | None |
| `period_to` | `Period to` | `datetime` (208) | `DATE` | Settlement cycle end date (`2026-09-06` to `2026-11-29`) | No | `2026-11-30` POS sales not yet in any settlement cycle |
| `orders_count` | `Orders` | `float` (208) | `INTEGER` | Aggregator orders in settlement window (`129`–`316`) | No | Stored as Excel float |
| `net_order_value` | `Net order value` | `float` (208) | `NUMERIC(14,2)` | Order sales excl. 5% GST in INR (`52,182`–`122,616`) | No | Exact match to `Daily sales.Net sales` for `2026-09-01`–`2026-11-29` |
| `commission` | `Commission` | `float` (208) | `NUMERIC(14,2)` | Platform commission (`22%` Swiggy, `20%` Zomato on `Net order value`, INR) | No | None |
| `gst_on_commission` | `GST on commission (18%)` | `float` (208) | `NUMERIC(14,2)` | 18% GST on `Commission` (INR) | No | None |
| `penalties` | `Penalties` | `float` (208) | `NUMERIC(14,2)` | Rejection/SLA penalties (INR, `>=0`) | No | None |
| `ads_promotions` | `Ads / promotions` | `float` (208) | `NUMERIC(14,2)` | Sponsored ads/promotions deducted from payout (INR, `>=0`) | No | Present ONLY here, NOT in `Daily sales` |
| `tds_194o` | `TDS 194-O` | `float` (208) | `NUMERIC(14,2)` | Income tax Sec 194-O deducted at `0.10%` of `Net order value` (INR) | No | Present ONLY here, NOT in `Daily sales` |
| `payout_expected` | `Payout expected` | `float` (206), `int` (2) | `NUMERIC(14,2)` | Formula `=G-H-I-J-K-L` (INR net expected in bank) | No | None |
| `payout_date` | `Payout date` | `datetime` (208) | `DATE` | Scheduled/actual bank payout date (`2026-09-09` to `2026-12-03`) | No | 16 rows have payout dates `2026-12-02` / `2026-12-03` |
| `amount_received` | `Amount received` | `float` (190), `None` (18) | `NUMERIC(14,2)` | Actual amount credited in bank (INR) | Yes | `NULL` for 16 Pending + 2 Not received |
| `utr` | `UTR` | `str` (190), `None` (18) | `VARCHAR(64)` | Bank settlement UTR (`UTIB...` / `HDFC...`) | Yes | Matches `Bank statement.Narration` substring (NOT `Ref no`) |
| `difference` | `Difference` | `int` (190), `None` (18) | `NUMERIC(14,2)` | Formula `=O-M` (`Amount received - Payout expected`); negative = short receipt | Yes | Negative on 7 `Short received` rows (`min=-5600`); `NULL` on 18 unpaid rows |
| `status` | `Status` | `str` (208) | `VARCHAR(32)` | `Reconciled` (183), `Pending - not yet due` (16), `Short received` (7), `Not received` (2) | No | None |
| `remarks` | `Remarks` | `str` (9), `None` (199) | `TEXT` | Escalation notes (`Check with KAM`, `Ticket raised`, `Mail sent to partner support`) | Yes | Populated only on the 9 disputed rows |

---

### 3.7 `Vendors` (100 rows, Header Row 1)

| Field | Original Excel column | Actual type | Proposed canonical type | Meaning | Nullable | Issues |
|---|---|---|---|---|---|---|
| `vendor_id` | `Vendor ID` | `str` (100) | `VARCHAR(16)` | Canonical unique vendor identifier (`V001`–`V100`) | No | None |
| `vendor_name` | `Vendor name` | `str` (100) | `VARCHAR(200)` | Canonical vendor legal/trade name | No | `V026`, `V046`, `V089`, `V094` contain repeated words (`Agencies Agencies`, `Traders Traders`) |
| `category` | `Category` | `str` (100) | `VARCHAR(64)` | Expense category (10 distinct categories) | No | None |
| `status` | `Status` | `str` (100) | `VARCHAR(16)` | `Active` (`V001`–`V050`, 50 rows) or `Inactive` (`V051`–`V100`, 50 rows) | No | None |
| `gstin` | `GSTIN` | `str` (91), `None` (9) | `VARCHAR(15)` | 15-char GSTIN (`29*` KA or `33*` TN) | Yes | 9 vendors (unregistered veg/meat vendors) lack GSTIN |
| `area` | `Area` | `str` (100) | `VARCHAR(64)` | Vendor locality/city (12 values, incl. `Chennai (TN)`, `Hosur (TN)`) | No | None |
| `credit_days` | `Credit days` | `float` (100) | `INTEGER` | Standard credit period (`0`, `7`, `15`, `30`, `45`) | No | Stored as Excel float |
| `contact_person` | `Contact person` | `str` (100) | `VARCHAR(100)` | Contact name | No | None |
| `phone` | `Phone` | `str` (100) | `VARCHAR(32)` | Masked phone (`98XXXXX613`) | No | 2 masked strings (`99XXXXX882`, `98XXXXX446`) repeat across 2 unrelated vendors |
| `bank_name` | `Bank` | `str` (100) | `VARCHAR(64)` | Beneficiary bank (7 banks) | No | None |
| `account_no` | `Account no` | `str` (100) | `VARCHAR(32)` | Masked bank account (`XXXXXXX8328`) | No | Keep as `VARCHAR` |
| `onboarded_on` | `Onboarded on` | `datetime` (85), `None` (15) | `DATE` | Vendor onboarding date (`2021-01-04` to `2026-08-17`) | Yes | 15 `NULL` values |

---

### 3.8 `Purchase invoices` (150 rows, Header Row 1 -> Canonical Table: `purchase_invoices`)

| Field (`purchase_invoices`) | Original Excel column | Actual type | Canonical PostgreSQL type | Meaning | Nullable | Issues / Phase 2B Decision |
|---|---|---|---|---|---|---|
| `vendor_invoice_no` | `Vendor invoice no` | `str` (150) | `VARCHAR(64)` | Raw vendor bill reference number | No | Preserved raw; `normalized_vendor_invoice_no` stored alongside |
| `raw_invoice_date` / `invoice_date` | `Invoice date` | `datetime` (110), `str` (40) | `VARCHAR(64)` / `DATE` | Raw invoice date + normalized `DATE` (`2026-09-01`–`2026-11-30`) | `invoice_date` Yes | **CTO Decision D:** 12 slash dates parsed `DD/MM/YY` verified vs `due_date`; `date_parsing_rule` & `date_validation_status` recorded; mismatches quarantined |
| `vendor_id` | `Vendor ID` | `str` (150) | `UUID` (`FK vendors.id`) | Canonical FK to `vendors.id` (resolved by `Vendors.vendor_id`) | No | Always join on `vendor_id`, never bill name |
| `vendor_name_as_on_bill` | `Vendor name (as on bill)` | `str` (150) | `VARCHAR(200)` | Untidy raw vendor name printed on bill | No | **49 rows (43 variants)** differ from `vendors.vendor_name`; audit-only |
| `raw_vendor_gstin` / `master_reference_gstin` | `Vendor GSTIN` | `str` (124), `None` (26) | `VARCHAR(32)` / `VARCHAR(15)` | Bill GSTIN preserved verbatim + separate `vendors.gstin` reference | Yes | **CTO Decision C:** Never backfill `raw_vendor_gstin`; tracked via `gstin_resolution_status` (`source_provided`, `master_reference_only`, `missing`, `conflict`) |
| `cost_center_id` / `bill_to_raw` | `Bill to` | `str` (150) | `UUID` (`FK cost_centers.id`) / `VARCHAR(150)` | Maps outlets, `Central Kitchen - Bommasandra`, and `Staff Canteen (CK)` to `cost_centers` | No | **CTO Decision A:** `Staff Canteen (CK)` is a `staff_canteen` cost center under `CK` |
| `category` | `Category` | `str` (150) | `VARCHAR(100)` | Purchase expense category (10 categories) | No | Matches `vendors.category` on all 150 rows |
| `description` | `Description` | `str` (150) | `TEXT` | Line-item summary description | Yes | None |
| `taxable_value` | `Taxable value` | `float` (150) | `NUMERIC(14,2)` | Pre-GST bill amount (INR, `>=0`) | No | None |
| `gst_rate` | `GST rate` | `float` (150) | `NUMERIC(5,4)` | Tax rate (`0.0000`, `0.0500`, `0.1800`) | No | None |
| `cgst` | `CGST` | `float` (150) | `NUMERIC(14,2)` | Central GST (INR, intra-state KA `29*`) | No | None |
| `sgst` | `SGST` | `float` (150) | `NUMERIC(14,2)` | State GST (INR, intra-state KA `29*`) | No | None |
| `igst` | `IGST` | `float` (150) | `NUMERIC(14,2)` | Integrated GST (INR, inter-state TN `33*`) | No | None |
| `invoice_total` | `Invoice total` | `int` (65), `float` (85) | `NUMERIC(14,2)` | `taxable_value + cgst + sgst + igst` (INR) | No | None |
| `due_date` | `Due date` | `datetime` (150) | `DATE` | `invoice_date + credit_days` (`2026-09-02`–`2027-01-14`) | No | Always Excel `datetime` |
| `amount_paid` | `Amount paid` | `float` (150) | `NUMERIC(14,2)` | Cash paid against this bill as of `2026-11-30` (INR) | No | Reconciled to bank via `vendor_payment_allocations` |
| `balance_due` | `Balance due` | `int` (107), `float` (43) | `NUMERIC(14,2)` | `invoice_total - amount_paid` (INR) | No | None |
| `payment_status` | `Payment status` | `str` (150) | `VARCHAR(32)` | `Paid` (82), `Unpaid` (55), `Part paid` (13) | No | None |
| `source_payment_ref` | `Payment ref` | `str` (85), `None` (65) | `VARCHAR(64)` | Raw bank payment ref (`N...`, `I...`, `R...`) | Yes | **CTO Decision B:** 10 paid bills blank; batched refs resolved via `vendor_payment_allocations` |

---

### 3.9 `Vendor payables` (50 Vendor Rows + 1 Total Row, Header Row 3)

Metadata header on Row 1: `A1 = "As of"`, `B1 = 2026-11-30`. Row 2 is blank. Row 3 is table header. Row 54 is `Total`.
All numerical columns (`E4:M54`) are Excel formulas aggregating `'Purchase invoices'!$2:$151` by `Vendor ID`:
- `Vendor ID` (`str`), `Vendor name` (`str`), `Category` (`str`), `Credit days` (`float`), `No. of bills` (`int`), `Invoiced` (`int/float` -> `NUMERIC(14,2)`), `Paid` (`int/float` -> `NUMERIC(14,2)`), `Outstanding` (`=F-G`, `NUMERIC(14,2)`), `Not yet due` (`>= 2026-11-30`), `Overdue 1-30 days`, `Overdue 31-60 days`, `Overdue 61-90 days`, `Overdue 90+ days` (`0` for all rows).

---

### 3.10 `Petty cash` (218 rows, Header Row 1)

| Field | Original Excel column | Actual type | Proposed canonical type | Meaning | Nullable | Issues |
|---|---|---|---|---|---|---|
| `txn_date` | `Date` | `datetime` (218) | `DATE` | Expense date (`2026-09-01` to `2026-11-30`) | No | None |
| `outlet_ref` | `Outlet` | `str` (218) | `VARCHAR(100)` (normalize to `outlet_code`) | Outlet name OR `Outlet code` (`BLR01`–`BLR08` on **24 rows**) | No | Mixes canonical names (`194` rows) and outlet codes (`24` rows) |
| `item` | `Item` | `str` (218) | `VARCHAR(100)` | Expense item description (12 distinct values) | No | None |
| `paid_to` | `Paid to` | `str` (207), `None` (11) | `VARCHAR(100)` | Payee description | Yes | `NULL` on all 11 `'Auto fare - stock pickup'` rows |
| `amount` | `Amount` | `float` (218) | `NUMERIC(14,2)` | Cash paid from counter in INR (`90`–`1630`) | No | Total `110,770.00` |
| `bill_available` | `Bill available` | `str` (218) | `BOOLEAN` / `VARCHAR(8)` | `Yes` (161) or `No` (57) | No | 26.1% lack supporting bills |
| `paid_by_cashier` | `Paid by (cashier)` | `str` (218) | `VARCHAR(64)` | Cashier first name (16 cashiers matching `Outlets.Cashiers`) | No | None |

---

### 3.11 `Cash-UPI variance` (159 rows, Header Row 1)

| Field | Original Excel column | Actual type | Proposed canonical type | Meaning | Nullable | Issues |
|---|---|---|---|---|---|---|
| `business_date` | `Date` | `datetime` (159) | `DATE` | Business day (`2026-09-01` to `2026-11-30`) | No | None |
| `outlet_ref` | `Outlet` | `str` (159) | `VARCHAR(100)` (normalize to `outlet_code`) | Outlet name | No | **11 rows** have typos: `'Indira Nagar'` (6), `'Malleswaram'` (4), `'Kormangala'` (1) |
| `cashier` | `Cashier` | `str` (159) | `VARCHAR(64)` | Cashier first name | No | None |
| `cash_per_pos` | `Cash as per POS` | `float` (159) | `NUMERIC(14,2)` | Expected cash from `Daily sales` (`Dine-in + Takeaway`) in INR | No | Matches `Daily sales` 100% |
| `upi_per_pos` | `UPI as per POS` | `float` (159) | `NUMERIC(14,2)` | Expected UPI from `Daily sales` (`Dine-in + Takeaway`) in INR | No | Matches `Daily sales` 100% |
| `cash_counted` | `Cash counted at closing` | `float` (159) | `NUMERIC(14,2)` | Actual physical cash counted at closing (INR) | No | None |
| `upi_per_app_report` | `UPI as per payment app report` | `float` (159) | `NUMERIC(14,2)` | Actual UPI per Paytm report (INR) | No | Matches bank UPI settlement next day |
| `cash_difference` | `Cash difference` | `int` (159) | `NUMERIC(14,2)` | Formula `=F-D` (`Cash counted - Cash as per POS`, INR) | No | Negative permitted (`-3100` to `+1250`) |
| `upi_difference` | `UPI difference` | `int` (159) | `NUMERIC(14,2)` | Formula `=G-E` (`UPI app - UPI as per POS`, INR) | No | Negative permitted (`-1250` to `+3100`) |
| `net_difference` | `Net difference` | `int` (159) | `NUMERIC(14,2)` | Formula `=H+I` (`Cash diff + UPI diff`, INR) | No | Negative permitted (`-750` to `+200`); `0` when pure tender miskey |
| `cashier_remarks` | `Cashier remarks` | `str` (125), `None` (34) | `TEXT` | Explanation (e.g., `QR payment, cash key pressed`) | Yes | 34 `NULL`s; trailing `; ` on 2 rows |

---

### 3.12 `Bank accounts` (4 rows, Header Row 1)

| Field | Original Excel column | Actual type | Proposed canonical type | Meaning | Nullable | Issues |
|---|---|---|---|---|---|---|
| `account_label` | `Account` | `str` (4) | `VARCHAR(100)` | Account/rail name (`Main operating account`, `UPI / QR collections`, `Card machines`, `Outlet cash`) | No | Mixes bank account, settlement rails, and physical cash |
| `bank_or_provider` | `Bank` | `str` (4) | `VARCHAR(100)` | Institution (`HDFC Bank`, `via Paytm for Business`, `HDFC Bank POS`, `Cash counter`) | No | None |
| `branch` | `Branch` | `str` (2), `None` (2) | `VARCHAR(100)` | Branch/location (`Koramangala, Bengaluru`, `Each outlet`) | Yes | `NULL` for gateways |
| `account_no_masked` | `Account no` | `str` (1), `None` (3) | `VARCHAR(32)` | Masked account no (`XXXXXXXX4521`) | Yes | Masked |
| `ifsc_masked` | `IFSC` | `str` (1), `None` (3) | `VARCHAR(16)` | Masked IFSC (`HDFC0XXXXXX`) | Yes | Masked |
| `account_type` | `Type` | `str` (4) | `VARCHAR(50)` | `Current account`, `Payment gateway`, `Card acquiring`, `Cash in hand` | No | None |
| `used_for` | `Used for` | `str` (4) | `TEXT` | Settlement/usage description | No | Documents next-day settlement & MDR fee |
| `opening_balance` | `Opening balance 1 Sep 2026` | `float` (1), `None` (3) | `NUMERIC(14,2)` | Opening bank balance (`4,500,000.00` INR) | Yes | Only populated for `Main operating account` |

---

### 3.13 `Bank statement` (2,087 rows, Header Row 1)

| Field | Original Excel column | Actual type | Proposed canonical type | Meaning | Nullable | Issues |
|---|---|---|---|---|---|---|
| `txn_date` | `Txn date` | `datetime` (2087) | `DATE` | Bank ledger transaction date (`2026-09-01` to `2026-11-30`) | No | None |
| `value_date` | `Value date` | `datetime` (2087) | `DATE` | Bank value date (`2026-09-01` to `2026-11-30`) | No | Equals `txn_date` on all 2,087 rows in this dataset |
| `narration` | `Narration` | `str` (2087) | `TEXT` | Bank transaction description (max 52 chars) | No | Truncated vendor/client names (`NEFT DR-SRI KRISHNA FRESH VEG -SK0002`); embeds aggregator UTRs & MIDs |
| `ref_no` | `Ref no` | `str` (2086), `None` (1) | `VARCHAR(64)` | Bank reference number (unique on all 2,086 txns; `None` on Row 2 `OPENING BALANCE`) | Yes | For aggregators, `Ref no` is `NEFTCR000000` while real UTR is inside `Narration` |
| `withdrawal_dr` | `Withdrawal (Dr)` | `float` (150), `None` (1937) | `NUMERIC(14,2)` | Cash outflow / debit in INR (`1,180.00` to `3,240,000.00`) | Yes | `NULL` on credits and opening row |
| `deposit_cr` | `Deposit (Cr)` | `float` (1936), `None` (151) | `NUMERIC(14,2)` | Cash inflow / credit in INR (`442.41` to `218,400.00`) | Yes | `NULL` on debits and opening row |
| `balance` | `Balance` | `float` (2087) | `NUMERIC(14,2)` | Running bank balance after row in INR (`607,087.41` to `19,165,031.95`) | No | Exact running balance on all 2,087 rows |
