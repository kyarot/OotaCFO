"""Deterministic financial metrics registry and unsupported-topic guardrails."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MetricDefinition:
    """Authoritative metric specification from FINANCIAL_METRICS_CATALOG.md."""

    metric_id: str
    display_name: str
    description: str
    source_tables: tuple[str, ...]
    default_date_column: str
    supported_group_bys: tuple[str, ...]
    supported_sort_bys: tuple[str, ...]
    methodology: str
    unit: str  # "INR" | "count" | "percent" | "mixed"
    assumptions: tuple[str, ...] = ()


METRICS_REGISTRY: dict[str, MetricDefinition] = {
    "net_sales": MetricDefinition(
        metric_id="net_sales",
        display_name="Net Sales (excl. GST)",
        description="POS net sales after discounts and loyalty redemptions, excluding GST.",
        source_tables=("daily_sales", "outlets"),
        default_date_column="sale_date",
        supported_group_bys=("none", "outlet", "channel", "month"),
        supported_sort_bys=("default", "amount", "orders_count"),
        methodology="SUM(daily_sales.net_sales) grouped optionally by outlet, channel, or month.",
        unit="INR",
        assumptions=(
            "Uses canonical daily_sales only; excludes catering_invoices and summary snapshots to avoid double counting.",
        ),
    ),
    "gross_sales": MetricDefinition(
        metric_id="gross_sales",
        display_name="Gross Sales (excl. GST)",
        description="Gross POS sales before discounts and loyalty redemptions.",
        source_tables=("daily_sales", "outlets"),
        default_date_column="sale_date",
        supported_group_bys=("none", "outlet", "channel", "month"),
        supported_sort_bys=("default", "amount", "orders_count"),
        methodology="SUM(daily_sales.gross_sales).",
        unit="INR",
    ),
    "total_billed": MetricDefinition(
        metric_id="total_billed",
        display_name="Total Billed Sales (incl. GST)",
        description="Customer billed POS total including 5% GST.",
        source_tables=("daily_sales", "outlets"),
        default_date_column="sale_date",
        supported_group_bys=("none", "outlet", "channel", "month"),
        supported_sort_bys=("default", "amount", "orders_count"),
        methodology="SUM(daily_sales.total_billed).",
        unit="INR",
    ),
    "orders_count": MetricDefinition(
        metric_id="orders_count",
        display_name="Order Volume",
        description="Total POS order count (Catering rows represent 1 event order each).",
        source_tables=("daily_sales", "outlets"),
        default_date_column="sale_date",
        supported_group_bys=("none", "outlet", "channel", "month"),
        supported_sort_bys=("default", "orders_count", "amount"),
        methodology="SUM(daily_sales.orders_count).",
        unit="count",
    ),
    "average_order_value": MetricDefinition(
        metric_id="average_order_value",
        display_name="Average Order Value (AOV, excl. Catering)",
        description="Default AOV: non-catering Net Sales (excl. GST) divided by non-catering order count.",
        source_tables=("daily_sales", "outlets"),
        default_date_column="sale_date",
        supported_group_bys=("none", "outlet", "channel", "month"),
        supported_sort_bys=("default", "amount"),
        methodology=(
            "SUM(net_sales WHERE is_catering_channel = FALSE) / "
            "NULLIF(SUM(orders_count WHERE is_catering_channel = FALSE), 0)."
        ),
        unit="INR",
        assumptions=(
            "Excludes the Catering channel from BOTH numerator (net sales) and denominator (orders) across all dates, outlets, and combined periods.",
        ),
    ),
    "average_order_value_including_catering": MetricDefinition(
        metric_id="average_order_value_including_catering",
        display_name="Average Order Value (All Channels, incl. Catering)",
        description="All-channel AOV explicitly including Catering in both net sales numerator and orders denominator.",
        source_tables=("daily_sales", "outlets"),
        default_date_column="sale_date",
        supported_group_bys=("none", "outlet", "channel", "month"),
        supported_sort_bys=("default", "amount"),
        methodology="SUM(daily_sales.net_sales) / NULLIF(SUM(daily_sales.orders_count), 0) across all channels including Catering.",
        unit="INR",
        assumptions=(
            "Explicitly includes Catering high-ticket event orders in BOTH numerator and denominator.",
        ),
    ),
    "sales_by_outlet": MetricDefinition(
        metric_id="sales_by_outlet",
        display_name="Sales Performance by Outlet",
        description="Outlet ranking by Net Sales, Orders, and Total Billed.",
        source_tables=("daily_sales", "outlets"),
        default_date_column="sale_date",
        supported_group_bys=("outlet",),
        supported_sort_bys=("default", "amount", "orders_count"),
        methodology="SUM(daily_sales.net_sales) and SUM(orders_count) grouped by outlet and ordered descending.",
        unit="INR",
    ),
    "sales_by_channel": MetricDefinition(
        metric_id="sales_by_channel",
        display_name="Sales by Channel",
        description="Breakdown of Net Sales and order share across Dine-in, Takeaway, Swiggy, Zomato, and Catering.",
        source_tables=("daily_sales",),
        default_date_column="sale_date",
        supported_group_bys=("channel",),
        supported_sort_bys=("default", "amount", "orders_count"),
        methodology="SUM(daily_sales.net_sales) grouped by daily_sales.channel.",
        unit="INR",
    ),
    "monthly_sales_growth": MetricDefinition(
        metric_id="monthly_sales_growth",
        display_name="Monthly Net Sales Growth",
        description="Month-over-month net sales change and percentage growth across imported months.",
        source_tables=("daily_sales",),
        default_date_column="sale_date",
        supported_group_bys=("month",),
        supported_sort_bys=("default",),
        methodology="(Period_N - Period_N_1) / NULLIF(Period_N_1, 0) * 100 by YYYY-MM.",
        unit="mixed",
    ),
    "aggregator_payout_received": MetricDefinition(
        metric_id="aggregator_payout_received",
        display_name="Aggregator Payouts Received",
        description="Actual payouts received from Swiggy or Zomato by payout date or outlet.",
        source_tables=("aggregator_settlements", "outlets"),
        default_date_column="payout_date",
        supported_group_bys=("none", "aggregator", "outlet", "month", "status"),
        supported_sort_bys=("default", "amount"),
        methodology="SUM(aggregator_settlements.amount_received) for settled payouts.",
        unit="INR",
        assumptions=("Filtered on payout_date unless period window comparison is requested.",),
    ),
    "aggregator_payout_expected": MetricDefinition(
        metric_id="aggregator_payout_expected",
        display_name="Aggregator Payouts Expected vs POS Sales",
        description="Compare aggregator expected payouts, received payouts, deductions, and POS aggregator net sales.",
        source_tables=("aggregator_settlements", "daily_sales", "outlets"),
        default_date_column="period_to",
        supported_group_bys=("none", "aggregator", "outlet", "status"),
        supported_sort_bys=("default", "amount"),
        methodology="Compare settlement payout_expected & amount_received vs POS aggregator net_sales within settlement period_from..period_to.",
        unit="INR",
        assumptions=("Settlement cutoff lag rows after latest period_to (e.g., pending settlement cycle) are not overdue payouts.",),
    ),
    "aggregator_short_and_unreceived": MetricDefinition(
        metric_id="aggregator_short_and_unreceived",
        display_name="Missing / Short Aggregator Payouts",
        description="Breakdown of short-received, overdue not-received, and pending-not-yet-due aggregator settlements.",
        source_tables=("aggregator_settlements", "outlets"),
        default_date_column="payout_date",
        supported_group_bys=("none", "aggregator", "outlet", "status"),
        supported_sort_bys=("default", "amount"),
        methodology="Separate status='Short received' shortfalls (payout_expected - amount_received) from 'Not received' and 'Pending - not yet due'.",
        unit="INR",
    ),
    "vendor_purchases_total": MetricDefinition(
        metric_id="vendor_purchases_total",
        display_name="Vendor Purchases Spend",
        description="Total purchase invoice billed amount (incl. GST) and taxable value by vendor, category, or cost center.",
        source_tables=("purchase_invoices", "vendors", "cost_centers"),
        default_date_column="invoice_date",
        supported_group_bys=("none", "vendor", "category", "outlet"),
        supported_sort_bys=("default", "amount"),
        methodology="SUM(purchase_invoices.invoice_total) and SUM(taxable_value) joined via canonical vendor_id.",
        unit="INR",
        assumptions=("Summary-level billed purchases only (not consumed COGS); Central Kitchen & Staff Canteen bills are not allocated to retail outlets.",),
    ),
    "vendor_outstanding_balance": MetricDefinition(
        metric_id="vendor_outstanding_balance",
        display_name="Outstanding Vendor Payables",
        description="Unpaid vendor invoice balances aggregated at vendor level across all eligible vendors.",
        source_tables=("purchase_invoices", "vendors"),
        default_date_column="invoice_date",
        supported_group_bys=("vendor", "category", "status"),
        supported_sort_bys=("default", "outstanding_amount", "overdue_amount", "oldest_overdue_days"),
        methodology="SUM(purchase_invoices.balance_due) joined by canonical vendor_id; COUNT(DISTINCT vendor_id) over full dataset before display limit.",
        unit="INR",
    ),
    "vendor_overdue_balance": MetricDefinition(
        metric_id="vendor_overdue_balance",
        display_name="Overdue Vendor Payables",
        description="Vendors and invoices past due_date with balance_due > 0 as of reporting date.",
        source_tables=("purchase_invoices", "vendors"),
        default_date_column="invoice_date",
        supported_group_bys=("vendor", "category"),
        supported_sort_bys=("default", "overdue_amount", "oldest_overdue_days", "outstanding_amount"),
        methodology="SUM(purchase_invoices.balance_due) where balance_due > 0 AND due_date < as_of_date; oldest_overdue_days = max(as_of_date - due_date).",
        unit="INR",
    ),
    "vendor_aging": MetricDefinition(
        metric_id="vendor_aging",
        display_name="Vendor Payables Aging & Longest Overdue",
        description="Outstanding vendor balances split into Not yet due and overdue aging buckets, with oldest actual overdue days.",
        source_tables=("purchase_invoices", "vendors"),
        default_date_column="invoice_date",
        supported_group_bys=("vendor", "status"),
        supported_sort_bys=("default", "oldest_overdue_days", "overdue_amount", "outstanding_amount"),
        methodology="Bucket purchase_invoices.balance_due by (as_of_date - due_date); track vendor credit_days separately from actual max(0, as_of_date - due_date).",
        unit="INR",
    ),
    "catering_receivables": MetricDefinition(
        metric_id="catering_receivables",
        display_name="Catering Billing & Receivables",
        description="Corporate and event catering invoice totals, receipts, and unpaid balances.",
        source_tables=("catering_invoices", "outlets"),
        default_date_column="invoice_date",
        supported_group_bys=("none", "outlet", "status"),
        supported_sort_bys=("default", "amount"),
        methodology="SUM(invoice_total), SUM(amount_received), and SUM(balance_due) from catering_invoices.",
        unit="INR",
        assumptions=("Event billing detail only; not added on top of POS daily_sales.",),
    ),
    "bank_closing_balance": MetricDefinition(
        metric_id="bank_closing_balance",
        display_name="Bank Account Balance",
        description="Latest closing bank balance plus total debits, credits, and opening snapshot.",
        source_tables=("bank_transactions", "financial_accounts", "financial_account_balance_snapshots"),
        default_date_column="txn_date",
        supported_group_bys=("none", "txn_category"),
        supported_sort_bys=("default", "amount"),
        methodology="Closing balance from chronologically latest bank_transactions row.",
        unit="INR",
    ),
    "bank_operating_outflows": MetricDefinition(
        metric_id="bank_operating_outflows",
        display_name="Direct Bank Operating Outflows",
        description="Bank withdrawals categorized by rent, salaries, electricity (BESCOM), GST challans, vendor NEFT/IMPS, and charges.",
        source_tables=("bank_transactions",),
        default_date_column="txn_date",
        supported_group_bys=("txn_category", "month"),
        supported_sort_bys=("default", "amount"),
        methodology="SUM(bank_transactions.withdrawal_dr) grouped by txn_category.",
        unit="INR",
    ),
    "cash_upi_variance": MetricDefinition(
        metric_id="cash_upi_variance",
        display_name="Cash & UPI Closing Variance",
        description="Difference between POS Cash/UPI totals and physical cash count / payment app reports.",
        source_tables=("cash_upi_variances", "outlets"),
        default_date_column="business_date",
        supported_group_bys=("none", "outlet"),
        supported_sort_bys=("default", "amount"),
        methodology="SUM(cash_difference), SUM(upi_difference), SUM(net_difference).",
        unit="INR",
    ),
    "petty_cash_spend": MetricDefinition(
        metric_id="petty_cash_spend",
        display_name="Petty Cash Spend",
        description="Outlet-level cash disbursements and bill-availability breakdown.",
        source_tables=("petty_cash_transactions", "outlets"),
        default_date_column="txn_date",
        supported_group_bys=("none", "outlet", "month"),
        supported_sort_bys=("default", "amount"),
        methodology="SUM(petty_cash_transactions.amount).",
        unit="INR",
    ),
    "cash_reconciliation": MetricDefinition(
        metric_id="cash_reconciliation",
        display_name="Outlet Cash Movement Reconciliation",
        description="Reconciles POS cash + cash variance - petty cash - bank cash deposits.",
        source_tables=("daily_sales", "cash_upi_variances", "petty_cash_transactions", "bank_transactions"),
        default_date_column="sale_date",
        supported_group_bys=("none", "outlet"),
        supported_sort_bys=("default",),
        methodology="POS Cash + Cash Difference - Petty Cash - Bank Cash Deposits.",
        unit="INR",
    ),
    "overdue_payables_cash_impact": MetricDefinition(
        metric_id="overdue_payables_cash_impact",
        display_name="Bank Liquidity Impact of Paying Overdue Vendors",
        description="Point-in-time cash buffer check comparing current bank balance against overdue vendor invoices.",
        source_tables=("bank_transactions", "purchase_invoices"),
        default_date_column="txn_date",
        supported_group_bys=("none",),
        supported_sort_bys=("default",),
        methodology="Latest Bank Closing Balance - SUM(overdue purchase_invoices.balance_due).",
        unit="INR",
        assumptions=(
            "Point-in-time bank cash buffer calculation only — NOT a full forward cash-flow forecast "
            "(does not include upcoming payroll, upcoming rent, or unscheduled working-capital obligations).",
        ),
    ),
}


UNSUPPORTED_TOPICS: dict[str, dict[str, str]] = {
    "ebitda": {
        "label": "EBITDA",
        "reason": (
            "Cannot calculate chain or outlet EBITDA reliably: missing full operating expense breakdown "
            "(salaries are bulk bank transfers with no outlet split, Central Kitchen/Staff Canteen costs have no outlet "
            "allocations, and accrual expenses/provisions outside paid bank/purchase rows are absent)."
        ),
        "needed": "Accrual P&L expense ledger, payroll allocation by outlet, and inventory consumption/COGS.",
    },
    "net_profit": {
        "label": "Net Profit",
        "reason": (
            "Cannot calculate Net Profit reliably: depreciation, amortization, interest/financing costs, corporate overhead, "
            "tax provisions, and consumed Cost of Goods Sold (COGS) are unavailable."
        ),
        "needed": "Opening/closing inventory, depreciation schedule, interest/tax provisions, and full expense accruals.",
    },
    "net_profit_margin": {
        "label": "Net Profit Margin",
        "reason": (
            "Cannot calculate Net Profit Margin reliably because verified Net Profit cannot be computed without COGS, "
            "depreciation, interest, tax provisions, and complete accrual operating costs."
        ),
        "needed": "Complete income statement inputs required for Net Profit alongside Net Sales.",
    },
    "outlet_profitability_ebitda": {
        "label": "Outlet-Level Profitability / Most Profitable Outlet",
        "reason": (
            "Cannot identify the most profitable outlet or compute outlet profitability/EBITDA: "
            "(1) salaries are recorded only as bulk bank debits with zero outlet breakdown, "
            "(2) Central Kitchen and Staff Canteen purchases lack internal transfer/consumption allocations to outlets, and "
            "(3) opening/closing inventory, wastage, depreciation, and overhead allocations are missing."
        ),
        "needed": "Outlet payroll allocation, CK recipe/transfer logs, and outlet-level inventory/overhead schedules.",
    },
    "food_cost_percentage": {
        "label": "Food Cost Percentage (of Revenue)",
        "reason": (
            "Cannot calculate true Food Cost Percentage: purchase invoices record summary billed purchases (not consumed COGS), "
            "and opening/closing stock values are unavailable (billed purchases ≠ consumed ingredients)."
        ),
        "needed": "Opening stock, closing stock, and kitchen recipe/consumption logs (plus CK-to-outlet transfers).",
    },
    "gross_margin_cogs": {
        "label": "Gross Margin / COGS Percentage",
        "reason": (
            "Cannot calculate Gross Margin or COGS Percentage because consumed Cost of Goods Sold cannot be derived without "
            "opening/closing inventory valuations and wastage records."
        ),
        "needed": "Periodic inventory stock-take valuations and wastage/spoilage logs.",
    },
    "inventory_wastage": {
        "label": "Food Inventory Wastage / Spoilage",
        "reason": (
            "Cannot quantify food inventory wastage (neither amount nor percentage): no inventory stock-movement, spoilage, "
            "or kitchen wastage records exist in the dataset (absence of records does NOT mean zero wastage)."
        ),
        "needed": "POS/inventory wastage logs, spoilage entries, and stock-variance counts.",
    },
    "free_cash_flow": {
        "label": "Free Cash Flow (FCF)",
        "reason": (
            "Cannot determine complete Free Cash Flow because CapEx vs OpEx classifications, debt/financing schedules, "
            "tax provisions, and inventory movements are absent."
        ),
        "needed": "CapEx ledger, debt/lease schedules, tax provisions, and working-capital schedule.",
    },
    "payout_dispute_root_cause": {
        "label": "Exact Root Cause of Short / Missing Aggregator Payouts",
        "reason": (
            "Order-level dispute root causes are unavailable because aggregator settlement statements contain only summary "
            "remarks (e.g., ticket raised) without order-level adjustment/deduction logs."
        ),
        "needed": "Order-level Swiggy/Zomato settlement breakdown CSVs and dispute ticket logs.",
    },
    "cash_variance_root_cause": {
        "label": "Exact Reason for Unexplained Cash/UPI Variance",
        "reason": (
            "Root cause of unexplained cash/UPI differences cannot be definitively proven where cashier remarks are blank."
        ),
        "needed": "Signed EOD cashier reconciliation notes and POS audit trails.",
    },
}
