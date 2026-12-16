# Oota CFO — Workbook Profile & Data Quality Report (Phase 2A)

- **Source File:** `backend/data/source/restaurant_chain_dummy_data_sep_nov_2026.xlsx`
- **Copied From:** `/Users/kyabarsikushalsai/Downloads/Copy of Restaurant chain dummy data Sep-Nov 2026.xlsx`
- **File Size:** `606,495` bytes
- **SHA-256 (Source & Destination Verified Identical):** `df4806bcca8085b399a98f2de025a597de89660fd0b6afb97ec962762924d26c`
- **Workbook Order:** `Readme`, `Summary`, `Outlets`, `Daily sales`, `Catering invoices`, `Aggregator payouts`, `Vendors`, `Purchase invoices`, `Vendor payables`, `Petty cash`, `Cash-UPI variance`, `Bank accounts`, `Bank statement` (13 sheets).

---

## 1. Record Counts & Completeness Summary

| Sheet | Total Non-Empty Rows | Header Row | Canonical Data Rows | Total / Metadata Rows | Null Cells Present |
|---|---:|---:|---:|---|---:|
| `Readme` | 17 | N/A | 0 | 17 text lines | N/A |
| `Summary` | 40 | Multi | 0 (Derived) | 40 lines across 4 tables | N/A |
| `Outlets` | 10 | 1 | 9 | None | 7 cells (all in `CK` row 10) |
| `Daily sales` | 2947 | 1 | 2946 | None | 0 |
| `Catering invoices` | 35 | 1 | 34 | None | 16 (`Received on` for unpaid invoices) |
| `Aggregator payouts` | 209 | 1 | 208 | None | 253 (`Amount received`: 18, `UTR`: 18, `Difference`: 18, `Remarks`: 199) |
| `Vendors` | 101 | 1 | 100 | None | 24 (`GSTIN`: 9, `Onboarded on`: 15) |
| `Purchase invoices` | 151 | 1 | 150 | None | 91 (`Vendor GSTIN`: 26, `Payment ref`: 65) |
| `Vendor payables` | 53 | 3 | 50 | Row 1 (`As of`), Row 54 (`Total`) | 0 in data rows |
| `Petty cash` | 219 | 1 | 218 | None | 11 (`Paid to` on Auto fare rows) |
| `Cash-UPI variance` | 160 | 1 | 159 | None | 34 (`Cashier remarks`) |
| `Bank accounts` | 5 | 1 | 4 | None | 12 (non-current-account rows) |
| `Bank statement` | 2088 | 1 | 2087 (1 opening + 2086 txns) | Row 2 (`OPENING BALANCE`) | `Ref no`: 1, `Dr`: 1937, `Cr`: 151 |

---

## 2. Data Quality Issues Inventory (Severity Classified)

### Issue DQ-01 [HIGH] — Mixed Date Formats in `Purchase invoices.Invoice date`
- **Location:** `Purchase invoices`, Column B (`Invoice date`), 150 rows (`Rows 2–151`).
- **Breakdown:**
  - Excel native `datetime`: **110 rows**
  - Text `dd-mm-yyyy`: **13 rows** — Rows `4, 9, 19, 32, 38, 60, 93, 98, 106, 112, 131, 138, 142` (e.g. `'01-09-2026'`, `'31-10-2026'`).
  - Text `dd/mm/yy`: **12 rows** — Rows `8, 17, 34, 47, 81, 91, 105, 110, 119, 122, 126, 139`.
    - **Ambiguous (`day <= 12` and `month <= 12`) — 4 rows:** Row 8 (`'02/09/26'`), Row 17 (`'06/09/26'`), Row 119 (`'07/11/26'`), Row 122 (`'12/11/26'`).
    - Cross-verification against `Due date` (`datetime`) and `Vendors.Credit days` confirms all 12 slash dates follow **`DD/MM/YY`** (Indian convention) — e.g., Row 122 `'12/11/26'` + 7 credit days = `2026-11-19` (`2026-11-12`, not Dec 11).
  - Text `dd Mon yyyy`: **15 rows** — Rows `12, 16, 21, 24, 35, 61, 62, 72, 78, 97, 108, 113, 144, 145, 148` (e.g. `'04 Sep 2026'`).
- **Rule:** Never parse `Purchase invoices.Invoice date` with US `MM/DD/YY` auto-inference; enforce explicit `dayfirst=True` / format list and cross-check `(Due date - Invoice date) == Credit days`.

### Issue DQ-02 [HIGH] — Vendor Name Mismatches Across `Purchase invoices` vs `Vendors`
- **Location:** `Purchase invoices` Column D (`Vendor name (as on bill)`) vs `Vendors` Column B (`Vendor name`).
- **Magnitude:** **49 of 150 invoices (32.7%)** across **43 distinct `(Vendor ID, bill_name)` pairs** do not match `Vendors.Vendor name` verbatim, even though **`Vendor ID` (`V001`–`V050`) is 100% present and exact**!
- **Mapping Table (Evidence-Backed via `Vendor ID`):**

| Canonical ID | Normalized Name (`Vendors`) | Original Name (`Purchase invoices`) | Evidence (Rows) |
|---|---|---|---|
| `V001` | `Manjunatha Fruits & Vegetables Enterprises` | `Manjunatha Fruits & Veg. Enterprises` | Row 26 |
| `V003` | `Green Valley Poultry Farms Agencies` | `Green Valley` | Row 117 |
| `V004` | `Malnad Oil Mills Pvt Ltd` | `Malnad Oil` / `Malnad Oil Mills Private Limited` | Rows 36, 144 |
| `V005` | `Sri Ganesh Paper Products Traders` | `Shri Ganesh Paper Products Traders` | Row 23 |
| `V006` | `Sri Lakshmi Fuel Services Pvt Ltd` | `Shri Laxmi Fuel Services Pvt Ltd` / `... Private Limited` | Rows 10, 68 |
| `V007` | `Srinivasa Cleaning Supplies & Sons` | `Srinivasa Cleaning Supplies and Sons` | Row 47 |
| `V011` | `Srinivasa Fruits & Vegetables Traders` | `Srinivasa Fruits & Veg. Traders` | Row 32 |
| `V012` | `Basaveshwara Milk Distributors Agencies` | `BASAVESHWARA MILK DISTRIBUTORS AGENCIES` | Row 99 |
| `V013` | `Hoysala Meat Suppliers Pvt Ltd` | `Hoysala Meat Suppliers Private Limited` / `Hoysala Meat` | Rows 39, 53 |
| `V014` | `Ashirwad Oil Mills & Sons` | `Ashirwad Oil` | Row 108 |
| `V015` | `Srinivasa Paper Products` | `SRINIVASA PAPER PRODUCTS` | Row 14 |
| `V016` | `Ashirwad Gas Agencies Pvt Ltd` | `Ashirwad Gas` | Row 114 |
| `V017` | `Green Valley Hygiene Solutions Enterprises` | `GREEN VALLEY HYGIENE SOLUTIONS ENTERPRISES` / `Green Valley` | Rows 22, 33 |
| `V019` | `Banashankari Cold Drinks Agencies Traders` | `BANASHANKARI COLD DRINKS AGENCIES TRADERS` | Row 54 |
| `V020` | `Sri Lakshmi Bakers Traders` | `SRI LAKSHMI BAKERS TRADERS` | Rows 37, 55 |
| `V022` | `Sri Renuka Dairy Products Agencies` | `Shri Renuka Dairy Products Agencies` | Rows 109, 137 |
| `V024` | `Vinayaka Provision Stores Agencies` | `VINAYAKA PROVISION STORES AGENCIES` | Rows 58, 73 |
| `V027` | `Srinivasa Cleaning Supplies Pvt Ltd` | `Srinivasa Cleaning` / `SRINIVASA CLEANING SUPPLIES PVT LTD` | Rows 71, 140 |
| `V028` | `Sri Lakshmi Engineering Services` | `Sri Lakshmi` | Rows 18, 113 |
| `V029` | `Srinivasa Beverages Co.` | `Srinivasa Beverages` | Row 119 |
| `V030` | `Shree Balaji Bakery Supplies Traders` | `Shree Balaji` | Row 120 |
| `V031` | `Sai Durga Vegetables Pvt Ltd` | `Sai Durga Vegetables Private Limited` | Row 51 |
| `V033` | `Sri Lakshmi Poultry Farms Traders` | `SRI LAKSHMI POULTRY FARMS TRADERS` | Row 52 |
| `V034` | `Om Sai Wholesale Traders Agencies` | `OM SAI WHOLESALE TRADERS AGENCIES` | Row 145 |
| `V035` | `Green Valley Plastics Traders` | `GREEN VALLEY PLASTICS TRADERS` | Row 134 |
| `V037` | `Shree Balaji Cleaning Supplies Co.` | `Shree Balaji` | Row 5 |
| `V038` | `Raghavendra Refrigeration Works Traders` | `Raghavendra Refrigeration` | Row 100 |
| `V039` | `Annapoorna Beverages Traders` | `Annapoorna Beverages` | Row 42 |
| `V040` | `Amma Bakers & Sons` | `Amma Bakers` | Row 115 |
| `V041` | `Kaveri Fruits & Vegetables Enterprises` | `Kaveri Fruits` | Row 60 |
| `V043` | `Amma Meat Suppliers Pvt Ltd` | `AMMA MEAT SUPPLIERS PVT LTD` | Rows 101, 149 |
| `V044` | `Raghavendra Rice Traders Pvt Ltd` | `RAGHAVENDRA RICE TRADERS PVT LTD` / `... Private Limited` | Rows 21, 142 |
| `V045` | `Vinayaka Packaging Enterprises` | `VINAYAKA PACKAGING ENTERPRISES` | Row 95 |
| `V048` | `Venkateshwara Refrigeration Works Pvt Ltd` | `VENKATESHWARA REFRIGERATION WORKS PVT LTD` | Row 25 |
| `V049` | `Green Valley Beverages` | `Green Valley` | Row 146 |
| `V050` | `Sri Krishna Bakers & Sons` | `SRI KRISHNA BAKERS & SONS` / `Sri Krishna Bakers and Sons` | Rows 46, 105, 107 |

- **Critical warning:** Truncated names like `'Green Valley'` map to **3 different vendors** (`V003`, `V017`, `V049`), and `'Shree Balaji'` maps to **2 different vendors** (`V030`, `V037`). Joining by vendor name would corrupt financial data; **always join by `Vendor ID`**.

### Issue DQ-03 [HIGH] — Missing `Payment ref` on Paid Bills & Batched Bank Vendor Payments
- **Location:** `Purchase invoices` Column S (`Payment ref`).
- **Findings:**
  - **10 paid/part-paid bills** have `Payment ref = None`: Rows `3` (`SK0002`), `11` (`GV/26-27/176`), `14` (`SP0013`), `22` (`GV0021`), `30` (`AB/26-27/309`), `35` (`INV-2470`), `39` (`INV-2522`), `49` (`659`), `95` (`INV-3250`), `103` (`BC0102`).
  - Of those 10, **6** match standalone bank debits in `Bank statement` (`Rows 223, 390, 864, 1042, 1364, 1365`) by exact amount and/or invoice number in narration.
  - The remaining **4** (`Rows 39, 49, 95, 103`) are **batched with a second paid bill of the same vendor** into a single bank NEFT/IMPS debit whose `Ref no` was only recorded on the other bill:
    - `N26101603622` (`57,010.40`): Row 50 (`26,000.00`) + Row 49 (`31,010.40`)
    - `I26103001388` (`174,200.00`): Row 53 (`122,370.00`) + Row 39 (`51,830.00`)
    - `N26110604510` (`168,834.40`): Row 83 (`74,540.60`) + Row 95 (`94,293.80`)
    - `I26112002323` (`158,320.00`): Row 118 (`90,610.00`) + Row 103 (`67,710.00`)
  - Additionally, **`R26103002467` (`499,884.00`)** appears explicitly on **2 bills** (`Row 73` `252,021.00` + `Row 92` `247,863.00`, both `V024`).
- **Implication:** `Payment ref` is **not** a 1-to-1 unique key on `Purchase invoices`; reconciliation requires a **many-to-one** (`payment_allocations`) model between invoices and bank transactions.

### Issue DQ-04 [MEDIUM] — Outlet Name & Code Inconsistencies Across Sheets
- **`Petty cash.Outlet` (218 rows):** **24 rows (11.0%)** use `Outlet code` (`BLR01`–`BLR08`) instead of outlet name (e.g., `BLR01` on Rows `4, 10, 19, 24, 26`; `BLR02` on Rows `30, 38, 40, 41, 44`; etc.).
- **`Cash-UPI variance.Outlet` (159 rows):** **11 rows (6.9%)** contain spelling variations:
  - `'Indira Nagar'` (6 rows: `19, 45, 82, 86, 131, 132`) -> `BLR02` (`Indiranagar`)
  - `'Malleswaram'` (4 rows: `16, 28, 60, 105`) -> `BLR07` (`Malleshwaram`)
  - `'Kormangala'` (1 row: `112`) -> `BLR01` (`Koramangala`)
- **`Purchase invoices.Bill to` (150 rows):** Uses `'Central Kitchen - Bommasandra'` (`31` rows) and `'Staff Canteen (CK)'` (`12` rows), whereas `Outlets` only lists `CK` / `'Central Kitchen'`. Staff Canteen is a sub-entity/cost center at `CK` rather than a separate row in `Outlets`.

### Issue DQ-05 [MEDIUM] — Missing `Vendor GSTIN` on Taxable Purchase Bills
- **Location:** `Purchase invoices` Column E (`Vendor GSTIN`).
- **Findings:** `26` of `150` rows (`17.3%`) are blank (`NULL`).
  - `15` correspond to unregistered `Vegetables & Fruits` / `Meat & Poultry` vendors (`V001, V011, V021, V033, V043`) with `GST rate = 0%`.
  - **11 rows** (`Rows 12, 13, 30, 48, 61, 64, 70, 73, 85, 130, 131`) are blank **even though `Vendors.GSTIN` is populated** — and **10 of those 11 rows charge 5% or 18% GST** (critical for ITC eligibility tracking!).

### Issue DQ-06 [MEDIUM] — Bank Statement Narration Truncation & Embedded Keys
- **Findings:**
  - `Narration` max length is `52` characters; vendor/client names are truncated (e.g., `'NEFT DR-SRI KRISHNA FRESH VEG -SK0002'`, `'NEFT CR-SUNRISE MEADOWS APARTMEN-NO/CAT/260115'`).
  - **Aggregator UTRs** (`190` rows) are **not** in `Bank statement.Ref no` (which holds `NEFTCR000000`–`NEFTCR000189`); instead the UTR is the trailing suffix of `Narration` (`NEFT CR-SWIGGY LIMITED-UTIB260909000000`).
  - **`CASH DEP` (288 rows):** `161` rows include outlet code/name (`CASH DEP KORAMANGALA - BLR01`), while **`127` rows** show only cashier name (`CASH DEPOSIT BY LOKESH`, `CASH DEPOSIT BY HARISH`), requiring lookup via `Outlets.Cashiers` (which works only if cashier first names are unique across outlets — confirmed 16 unique first names across 8 outlets).

### Issue DQ-07 [LOW / INFO] — Out-of-Period Dates & Master Quirks
- `Catering invoices` Row 35 (`NO/CAT/260134`): `Event date = 2026-11-29`, `Invoice date = 2026-12-01` (1 day after `2026-11-30`).
- `Aggregator payouts` Rows 194–209: `Period to = 2026-11-29`, `Payout date = 2026-12-02` / `2026-12-03` (`Pending - not yet due`).
- `Purchase invoices`: `25` invoices have `Due date > 2026-11-30` (up to `2027-01-14`, `Not yet due`).
- `Vendors`: `4` vendor names contain doubled legal suffixes (`V026` `'... Agencies Agencies'`, `V046` `'... Agencies Agencies'`, `V089` `'... Agencies Agencies'`, `V094` `'... Traders Traders'`). `2` masked phone numbers (`99XXXXX882`, `98XXXXX446`) collide across unrelated vendor pairs (`V007`/`V030`, `V029`/`V058`) due to masking.
- `Petty cash`: `57/218` (`26.1%`) have `Bill available = 'No'`; `11/218` (`5.0%`) have `Paid to = None` (all `'Auto fare - stock pickup'`).
- `Cash-UPI variance`: `34/159` (`21.4%`) have `Cashier remarks = None`; 2 rows end with trailing `'; '`.

---

## 3. Financial Validation & Arithmetic Audit

All internal formulas in the workbook were verified using Python `Decimal` arithmetic:

1. **`Daily sales` (2,946 rows):**
   - `Net sales == Gross sales - Discounts - Loyalty redeemed`: **0 mismatches** (`45,542,119.00`).
   - `GST @5% == round(Net sales * 0.05, 2)`: **0 mismatches** (`2,277,105.95`).
   - `Total billed == Net sales + GST @5%`: **0 mismatches** (`47,819,224.95`).
   - `Cash + UPI + Card + Collected by aggregator / on credit == Total billed`: **0 mismatches**.
2. **`Catering invoices` (34 rows):**
   - `Gross == Pax * Rate per plate`, `Net == Gross - Discount`, `GST @5% == round(Net * 0.05, 2)`, `Invoice total == Net + GST @5%`, `Balance == Invoice total - Amount received`, `Due date == Invoice date + Credit days`: **0 mismatches**.
   - **Cross-sheet match:** `34` Catering invoices (`Net = 2,765,828.00`) match `34` `Daily sales` rows (`Channel = 'Catering'`, `Net sales = 2,765,828.00`) 1-to-1 on `(Event date, Outlet)`.
3. **`Aggregator payouts` (208 rows):**
   - `Payout expected == Net order value - Commission - GST on commission (18%) - Penalties - Ads / promotions - TDS 194-O`: **0 mismatches** (`12,883,046.04`).
   - **Rates observed:** Swiggy commission = `22.00%` of `Net order value`; Zomato commission = `20.00%`; GST on commission = `18%` of commission; TDS 194-O = `0.10%` of `Net order value`.
   - **Cross-sheet match (`2026-09-01` to `2026-11-29`):** Exact 0.00 match between `Daily sales` and `Aggregator payouts` on Orders (`24,301` Swiggy, `20,168` Zomato), Net sales (`9,318,322.00`, `8,134,769.00`), Commission (`2,050,030.84`, `1,626,953.80`), GST on commission (`369,005.40`, `292,851.71`), and Penalties (`21,400.00`, `30,350.00`). `2026-11-30` (`246` Swiggy orders / `95,544.00` net; `193` Zomato orders / `78,882.00` net) is not yet settled in `Aggregator payouts`.
   - **Unreceived / Short:** `16` Pending (`999,246.99`) + `2` Not received (`118,926.12`) = `1,118,173.11`; `7` Short received = `-15,710.00` shortfall.
4. **`Purchase invoices` (150 rows) & `Vendor payables` (50 rows):**
   - `Invoice total == Taxable value + CGST + SGST + IGST`, `Balance due == Invoice total - Amount paid`, `Due date == Invoice date + Credit days`: **0 mismatches**.
   - `Vendor payables` (`150` bills, `10,793,153.30` invoiced, `6,581,937.80` paid, `4,211,215.50` outstanding) matches `Purchase invoices` **0 mismatches**.
5. **`Bank statement` (2,087 rows):**
   - Running balance `prev_balance - Dr + Cr == balance`: **0 mismatches** (`4,500,000.00` opening -> `19,165,031.95` closing; `Dr = 24,421,406.80`, `Cr = 39,086,438.75`).
   - **Complete 100% reconciliation of every credit and debit (`2,087/2,087` rows):**
     - `1` Opening balance (`4,500,000.00`)
     - `720` UPI settlements (`15,003,631.26`) == `Daily sales.UPI (<=Nov 29) 14,922,094.26 + Cash-UPI variance.UPI diff (<=Nov 29) 81,537.00` (`0.00` diff!)
     - `720` Card settlements (`4,241,788.76`) == `Daily sales.Card (<=Nov 29) 4,319,540.39` net of **1.8000% MDR** (`77,751.63`)
     - `288` Cash deposits (`6,607,909.00`) == `DS Cash (6,977,061.00) + Cash variance (-93,087.00) - Petty cash (110,770.00) - Nov 29–30 cash on hand (165,295.00)` (`0.00` diff!)
     - `190` Aggregator receipts (`11,749,162.93`) == `190/190` non-null `Aggregator payouts` UTRs (`0.00` diff!)
     - `18` Catering receipts (`1,483,946.80`) == `18/18` non-zero `Catering invoices` receipts (`0.00` diff!)
     - `90` Vendor payments (`6,581,937.80`) == `Purchase invoices.Amount paid` (`0.00` diff!)
     - `27` Rent SIs (`5,535,000.00`), `24` BESCOM electricity (`1,278,784.00`), `3` Bulk salaries (`9,630,000.00`), `3` GST challans (`1,392,145.00`), `3` Bank charges (`3,540.00`).

---

## 4. Duplicate Analysis Summary

- `Outlets.Outlet code`: `0` duplicates (`9` unique).
- `Daily sales.(Date, Outlet code, Channel)`: `0` duplicates (`2,946` unique).
- `Catering invoices.Invoice no`: `0` duplicates (`34` unique).
- `Aggregator payouts.Settlement ID`: `0` duplicates (`208` unique).
- `Vendors.Vendor ID`: `0` duplicates (`100` unique). `Vendors.Phone` has `2` masked collisions across unrelated vendors.
- `Purchase invoices.Vendor invoice no`: `0` duplicates (`150` unique). `Purchase invoices.Payment ref` has `1` intentional batched duplicate (`R26103002467` on `Row 73` & `Row 92`).
- `Bank statement.Ref no`: `0` duplicates across `2,086` non-null rows.
