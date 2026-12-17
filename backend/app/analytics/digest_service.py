"""Deterministic proactive CFO morning briefing / anomaly digest service."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.analytics.query_executor import execute_metric_plan, format_inr
from app.analytics.query_plan import FinancialQueryPlan, QueryFilters
from app.database.tenant_context import tenant_session
from app.models import PettyCashTransaction


def build_cfo_digest(
    session_factory: sessionmaker[Session],
    tenant_id: uuid.UUID,
) -> str:
    """Build a concise, deterministic CFO health digest strictly from committed PostgreSQL data."""
    with tenant_session(session_factory, tenant_id) as sess:
        sales_res = execute_metric_plan(
            sess,
            tenant_id=tenant_id,
            plan=FinancialQueryPlan(intent="metric_query", metric_id="net_sales"),
        )
        aov_res = execute_metric_plan(
            sess,
            tenant_id=tenant_id,
            plan=FinancialQueryPlan(intent="metric_query", metric_id="average_order_value"),
        )
        vendor_res = execute_metric_plan(
            sess,
            tenant_id=tenant_id,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="vendor_overdue_balance",
                group_by="vendor",
                sort_by="overdue_amount",
                limit=3,
            ),
        )
        agg_res = execute_metric_plan(
            sess,
            tenant_id=tenant_id,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="aggregator_short_and_unreceived",
                group_by="status",
            ),
        )
        cash_res = execute_metric_plan(
            sess,
            tenant_id=tenant_id,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="overdue_payables_cash_impact",
            ),
        )
        var_res = execute_metric_plan(
            sess,
            tenant_id=tenant_id,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="cash_upi_variance",
                group_by="outlet",
                limit=3,
            ),
        )
        missing_bill_cnt, missing_bill_amt = sess.execute(
            select(
                func.count(PettyCashTransaction.id),
                func.coalesce(func.sum(PettyCashTransaction.amount), 0),
            ).where(
                PettyCashTransaction.tenant_id == tenant_id,
                PettyCashTransaction.bill_available.is_(False),
            )
        ).one()

    if sales_res.status == "no_data_uploaded" and vendor_res.status == "no_data_uploaded":
        return (
            "*Oota CFO — Proactive Briefing*\n"
            "No committed financial datasets exist yet. Upload & commit CSV files on the web dashboard first."
        )

    lines = ["*Oota CFO — Executive Financial Digest*"]

    # 1. Revenue & AOV pulse
    if sales_res.status == "ok":
        lines.append(
            f"\n*1. POS Revenue Pulse*\n"
            f"• Net Sales (excl. GST): {sales_res.summary.get('net_sales_inr')} "
            f"({sales_res.summary.get('orders_count')} orders)\n"
            f"• Default AOV (excl. Catering): {aov_res.summary.get('average_order_value_inr', 'N/A')}"
        )

    # 2. Liquidity & Bank vs Overdue buffer
    if cash_res.status == "ok":
        lines.append(
            f"\n*2. Liquidity vs Overdue Payables (as of {cash_res.summary.get('as_of_date')})*\n"
            f"• Closing Bank Balance: {cash_res.summary.get('closing_bank_balance_inr')}\n"
            f"• Total Vendor Payables: {cash_res.summary.get('total_vendor_payables_inr')} "
            f"(Overdue: {cash_res.summary.get('overdue_vendor_payables_inr')})\n"
            f"• Post-Overdue Payment Cash Buffer: {cash_res.summary.get('post_overdue_payment_bank_balance_inr')}"
        )

    # 3. Urgent overdue vendors
    if vendor_res.status == "ok":
        lines.append(
            f"\n*3. Top Overdue Vendors ({vendor_res.summary.get('overdue_vendor_count')} overdue / "
            f"{vendor_res.summary.get('outstanding_vendor_count')} outstanding)*"
        )
        for idx, row in enumerate(vendor_res.rows[:3], start=1):
            lines.append(
                f"• #{idx} {row['vendor_name']} ({row['vendor_id']}): "
                f"Overdue {row['overdue_inr']} (Outstanding {row['outstanding_inr']}, {row['oldest_overdue_days']}d overdue)"
            )

    # 4. Aggregator settlement alerts
    if agg_res.status == "ok":
        short_inr = agg_res.summary.get("short_received_gap_inr", "₹0.00")
        ovd_inr = agg_res.summary.get("overdue_not_received_inr", "₹0.00")
        pend_inr = agg_res.summary.get("pending_not_yet_due_inr", "₹0.00")
        lines.append(
            f"\n*4. Aggregator Settlement Alerts*\n"
            f"• Short Received Gap: {short_inr} | Overdue Not Received: {ovd_inr} | Pending (not yet due): {pend_inr}"
        )

    # 5. Operational controls
    ctrl_lines: list[str] = []
    if int(missing_bill_cnt or 0) > 0:
        ctrl_lines.append(
            f"• Petty cash without supporting bills: {int(missing_bill_cnt or 0)} txn(s) totaling {format_inr(Decimal(str(missing_bill_amt or 0)))}"
        )
    if var_res.status == "ok":
        ctrl_lines.append(
            f"• Net Cash-UPI variance across outlets: {var_res.summary.get('net_difference_inr')} "
            f"(Cash: {var_res.summary.get('cash_difference_inr')}, UPI: {var_res.summary.get('upi_difference_inr')})"
        )
    if ctrl_lines:
        lines.append("\n*5. Operational Control Checks*\n" + "\n".join(ctrl_lines))

    lines.append("\nWant me to prioritize who to pay first with a cash budget today, or pull `/report` for a full PDF pack?")
    return "\n".join(lines)
