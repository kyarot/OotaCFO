# Oota CFO — Financial Metrics Catalog (Phase 2A)

All approved metrics must be computed deterministically in PostgreSQL (`NUMERIC`) and Python (`Decimal`) with source-row lineage. Gemini must never compute, estimate, or extrapolate these numbers.

---

## 1. Metric Support Classification

### A. Fully Supported Metrics (Approved for Semantic Registry)

| Metric ID | Metric Name | Source Worksheet(s) | Exact Calculation Methodology | Date Basis | Required Relationships & Validation |
|---|---|---|---|---|---|
| `net_sales` | Net Sales (excl. GST) | `Daily sales` | `SUM(net_sales)` (`gross_sales - discounts - loyalty_redeemed`) | `sale_date` | None (self-contained); **must NOT add `Catering invoices.net` or `Summary`** |
| `gross_sales` | Gross Sales (excl. GST) | `Daily sales` | `SUM(gross_sales)` | `sale_date` | None |
| `total_billed` | Total Billed Sales (incl. 5% GST) | `Daily sales` | `SUM(total_billed)` (`net_sales + gst_amount`) | `sale_date` | None |
| `orders_count` | Order Volume | `Daily sales` | `SUM(orders_count)` | `sale_date` | Note: `Catering` rows always have `orders_count = 1` (1 event) |
| `average_order_value` | Average Order Value (AOV, excl. Catering) | `Daily sales` | Default AOV: `SUM(net_sales WHERE is_catering_channel = FALSE) / NULLIF(SUM(orders_count WHERE is_catering_channel = FALSE), 0)` across all days, months, multi-month windows, and outlets | `sale_date` | Division guard (`NULLIF(..., 0)`); Catering strictly excluded from both numerator and denominator |
| `average_order_value_including_catering` | Average Order Value (All Channels, incl. Catering) | `Daily sales` | Explicit all-channel AOV: `SUM(net_sales) / NULLIF(SUM(orders_count), 0)` | `sale_date` | Used only when Catering/all-channel AOV is explicitly requested |
| `sales_by_channel` | Sales by Channel | `Daily sales` | `SUM(net_sales)` grouped by `channel` (`Dine-in`, `Takeaway`, `Swiggy`, `Zomato`, `Catering`) | `sale_date` | None |
| `monthly_sales_growth` | Monthly Net Sales Growth (%) | `Daily sales` | `(Period_N - Period_N_1) / NULLIF(Period_N_1, 0) * 100` across `Sep–Nov 2026` | `sale_date` (full months) | Guard partial months |
| `aggregator_payout_received` | Aggregator Payouts Received in Bank | `Aggregator payouts` (+ `Bank statement` UTR verification) | `SUM(amount_received)` where `status IN ('Reconciled', 'Short received')` | `payout_date` (`Bank statement.txn_date`) vs `period_from..period_to` (explicit!) | Join `Aggregator payouts.restaurant_id` -> `Outlets` (`swiggy_restaurant_id` / `zomato_restaurant_id`); verify `utr` in `Bank statement.narration` |
| `aggregator_payout_expected` | Expected Aggregator Payout | `Aggregator payouts` | `SUM(net_order_value - commission - gst_on_commission - penalties - ads_promotions - tds_194o)` | `payout_date` or `period_to` (must state basis!) | Join `restaurant_id` -> `Outlets`; note `2026-11-30` POS sales are unbilled |
| `aggregator_short_and_unreceived` | Aggregator Missing / Short Receipts | `Aggregator payouts` | Shortfalls: `SUM(payout_expected - amount_received)` where `status = 'Short received'`; Overdue unreceived: `SUM(payout_expected)` where `status = 'Not received'` | `payout_date` | Separate `'Not received'` (`118,926.12`) from `'Pending - not yet due'` (`999,246.99`) |
| `vendor_purchases_total` | Total Purchases (incl. / excl. GST) | `Purchase invoices` | `SUM(invoice_total)` (incl. GST) or `SUM(taxable_value)` (excl. GST) | `invoice_date` (normalized from mixed formats) | Join `vendor_id` -> `Vendors.vendor_id` (NEVER by name) |
| `vendor_outstanding_balance` | Vendor Outstanding Payables | `Purchase invoices` (cross-checked vs `Vendor payables`) | `SUM(balance_due)` and `COUNT(DISTINCT vendor_id)` over full dataset BEFORE display limit truncation | `invoice_date` (reporting `As of` vs `due_date`) | Join by canonical `vendor_id`; separate invoice transaction coverage (`2026-09-01..2026-11-30`) from future due-date range (`2026-09-02..2027-01-14`) |
| `vendor_overdue_balance` | Overdue Vendor Payables | `Purchase invoices` | `SUM(balance_due)` and `COUNT(DISTINCT vendor_id)` where `balance_due > 0 AND due_date < as_of_date`; default top-N ranked by overdue amount descending | `invoice_date` / `due_date` | `oldest_overdue_days = MAX(as_of_date - due_date)` strictly separated from contractual `vendor.credit_days` |
| `vendor_aging` | Vendor AP Aging Buckets & Longest Overdue | `Purchase invoices` | Bucket `balance_due` by `(as_of_date - due_date)` into `Not yet due`, `1-30`, `31-60`, `61-90`, `90+`; supports ranking by `oldest_overdue_days` | `invoice_date` / `due_date` vs `as_of_date` (`2026-11-30`) | Keep credit terms separate from `Oldest overdue invoice: X days overdue` |
| `catering_receivables` | Catering Receivables & Overdue | `Catering invoices` | `SUM(invoice_total - amount_received)` (`overdue` where `due_date < as_of_date AND balance > 0`) | `invoice_date` / `due_date` | None |
| `bank_closing_balance` | Bank Account Balance | `Bank statement` | `balance` of last chronological row (`opening_balance - SUM(dr) + SUM(cr)`) | `txn_date` | Verify running-balance integrity (`0` discrepancies) |
| `cash_upi_variance` | Cash & UPI Closing Variance | `Cash-UPI variance` | `SUM(cash_difference)`, `SUM(upi_difference)`, `SUM(net_difference)` | `business_date` | Normalize misspelled outlet names (`Indira Nagar`, `Malleswaram`, `Kormangala`) to `outlet_code` |
| `petty_cash_spend` | Petty Cash Outflow | `Petty cash` | `SUM(amount)` | `txn_date` | Normalize `BLR01`–`BLR08` vs outlet names to `outlet_code` |
| `cash_reconciliation` | Outlet Cash Movement Reconciliation | `Daily sales`, `Cash-UPI variance`, `Petty cash`, `Bank statement` | `POS Cash + Cash diff - Petty cash - Bank cash deposits = Undeposited cash on hand` (`165,295.00` as of `2026-11-30`) | Period cumulative / `txn_date` | Map cashier-named `CASH DEP` rows via `Outlets.cashiers` |
| `bank_operating_outflows` | Direct Bank Operating Outflows (Rent, Salaries, Power, GST, Charges) | `Bank statement` | Categorized `SUM(withdrawal_dr)` by narration rule (`SI-RENT-`, `BULK SALARY`, `BILLPAY-BESCOM-`, `GST CHALLAN`, `CHGS-`) | `txn_date` | Exact narration prefix rules |

### B. Supported With Documented Assumptions

| Metric | Assumption Required | Evidence & Impact |
|---|---|---|
| **Aggregator Sales vs Bank Receipts Comparison** | Must compare **same settlement window (`2026-09-01`–`2026-11-29`)**, NOT calendar-month POS sales vs calendar-month bank credits. | E.g., `2026-11-30` POS sales (`95,544` Swiggy, `78,882` Zomato) and `23–29 Nov` settlements (`payout_date = Dec 2–3`) settle in December. Also POS does not track `Ads / promotions` (`162,000`) or `TDS 194-O` (`17,453.21`). |
| **Overdue Vendor Pay Scenario ("What if we pay all overdue vendors?")** | Simple bank liquidity impact (`Bank closing balance - Overdue vendor payables`, i.e., `19,165,031.95 - 1,860,082.70 = 17,304,949.25`) is a **point-in-time bank cash buffer check**, NOT a forward cash-flow forecast. | Does not include upcoming payroll (`~3.2M/mo`), upcoming rent (`~1.85M/mo`), or Dec inflows beyond known pending receivables. |
| **Card MDR Fee Analysis** | Implied MDR (`1.8000%` of `Card` POS sales `<= Nov 29`) is derived by comparing `Daily sales.Card` vs `Bank statement` `MERCHANT SETTL` credits (`4,319,540.39 - 4,241,788.76 = 77,751.63`). | Rate is inferred from arithmetic (`Bank accounts` notes MDR deduction but does not print `1.8%` explicitly). |

### C. Partially Supported Metrics

| Metric | What Is Supported | What Is Missing |
|---|---|---|
| **Purchases by Outlet** | Direct purchases billed to `BLR01`–`BLR08` (`107` bills, `5,511,635.60`) + `Central Kitchen - Bommasandra` (`31` bills, `3,685,675.70`) + `Staff Canteen (CK)` (`12` bills, `1,595,842.00`). | No **internal transfer / recipe / dispatch allocation** exists to allocate Central Kitchen (`3.69M`) or Staff Canteen (`1.60M`) costs down to the 8 retail outlets. |
| **Vegetable / Category Spend** | Total spend per `Vendors.Category` (e.g. `Vegetables & Fruits` in `Purchase invoices`) + `Petty cash` `'Vegetables top-up'` (`Local market`). | `Purchase invoices` are summary-level bills (no SKU/line-item quantities/unit prices). |
| **Bank Transaction Matching** | `100%` (`2,087/2,087`) of bank rows match by explicit rule/reference in this dataset. | For future uploads: `10` paid vendor bills lack `Payment ref`, `4` vendor payments are batched across 2 bills without split amounts, and `127` `CASH DEP` narrations name cashiers rather than outlet codes. |

---

## 2. Unsupported Metrics (Fail-Closed — Do NOT Compute or Answer)

| Metric | Why Unsupported (Missing Data) |
|---|---|
| **Outlet-Level Profitability / EBITDA / Net Margin** | 1. Salaries (`9,630,000` `BULK SALARY UPLOAD`) have **zero outlet breakdown**.<br>2. Central Kitchen (`3,685,675.70`) and Staff Canteen (`1,595,842.00`) purchases have **no outlet consumption/transfer allocation**.<br>3. No depreciation, marketing outside aggregator ads, insurance, or corporate overhead.<br>4. Inventory opening/closing stock values are absent (purchases != COGS). |
| **Gross Margin / Food Cost Percentage (COGS %)** | **No inventory opening/closing stock** or wastage records exist; `Purchase invoices` only records cash/credit purchases received, not consumed COGS (and `CK` inventory distribution to outlets is unrecorded). |
| **Complete Free Cash Flow (FCF)** | Missing CapEx vs OpEx classification, working-capital policy, tax liabilities/provisions beyond GST challans & TDS 194-O, debt/interest/financing schedules, and opening/closing inventory. |
| **Exact Root Cause of Short / Missing Aggregator Payouts** | `Aggregator payouts` only has high-level `Remarks` (`Check with KAM`, `Ticket raised`, `Mail sent to partner support`) without order-level dispute logs or deduction breakdowns. |
| **Exact Reason for Unexplained Net Cash Variance** | `Cash-UPI variance` has `34` rows with blank `Cashier remarks`, and `Net difference` (`-12,370.00` total) reflects unverified cash shortages/excesses. |
