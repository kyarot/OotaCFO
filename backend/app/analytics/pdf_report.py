"""Deterministic executive CFO PDF board-pack generator powered by ReportLab."""

from __future__ import annotations

import calendar
import io
import uuid
from datetime import date, datetime, timezone
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.analytics.query_executor import execute_metric_plan
from app.analytics.query_plan import FinancialQueryPlan, QueryFilters
from app.database.tenant_context import tenant_session
from app.models import Tenant


def _month_bounds(month_str: str | None) -> tuple[date | None, date | None, str]:
    if not month_str:
        return None, None, "All Committed Periods"
    cleaned = month_str.strip()
    try:
        parts = cleaned.split("-")
        yr, mo = int(parts[0]), int(parts[1])
        last_day = calendar.monthrange(yr, mo)[1]
        d_from = date(yr, mo, 1)
        d_to = date(yr, mo, last_day)
        return d_from, d_to, f"{d_from.strftime('%B %Y')} ({d_from.isoformat()} to {d_to.isoformat()})"
    except Exception:
        return None, None, "All Committed Periods"


def _styled_table(data: list[list[str]], col_widths: list[float] | None = None) -> Table:
    tbl = Table(data, colWidths=col_widths, repeatRows=1)
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F172A")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 8.5),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 1), (-1, -1), 8),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return tbl


def build_executive_pdf_report(
    session_factory: sessionmaker[Session],
    tenant_id: uuid.UUID,
    *,
    month_arg: str | None = None,
) -> tuple[bytes, str, str]:
    """Generate a deterministic PDF CFO pack from verified PostgreSQL metrics.

    Returns (pdf_bytes, filename, caption).
    """
    d_from, d_to, period_label = _month_bounds(month_arg)
    date_filters = QueryFilters(date_from=d_from, date_to=d_to)

    with session_factory() as db:
        t_obj = db.scalars(select(Tenant).where(Tenant.id == tenant_id)).first()
        tenant_name = t_obj.name if t_obj else "Oota CFO Restaurant Group"

    with tenant_session(session_factory, tenant_id) as sess:
        sales = execute_metric_plan(
            sess, tenant_id=tenant_id, plan=FinancialQueryPlan(intent="metric_query", metric_id="net_sales", filters=date_filters)
        )
        aov = execute_metric_plan(
            sess, tenant_id=tenant_id, plan=FinancialQueryPlan(intent="metric_query", metric_id="average_order_value", filters=date_filters)
        )
        by_outlet = execute_metric_plan(
            sess, tenant_id=tenant_id, plan=FinancialQueryPlan(intent="metric_query", metric_id="sales_by_outlet", group_by="outlet", filters=date_filters)
        )
        by_channel = execute_metric_plan(
            sess, tenant_id=tenant_id, plan=FinancialQueryPlan(intent="metric_query", metric_id="sales_by_channel", group_by="channel", filters=date_filters)
        )
        agg = execute_metric_plan(
            sess, tenant_id=tenant_id, plan=FinancialQueryPlan(intent="metric_query", metric_id="aggregator_short_and_unreceived", group_by="status", filters=date_filters)
        )
        vendors = execute_metric_plan(
            sess,
            tenant_id=tenant_id,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="vendor_overdue_balance",
                group_by="vendor",
                sort_by="overdue_amount",
                limit=10,
                filters=date_filters,
            ),
        )
        liquidity = execute_metric_plan(
            sess, tenant_id=tenant_id, plan=FinancialQueryPlan(intent="metric_query", metric_id="overdue_payables_cash_impact", filters=date_filters)
        )
        variances = execute_metric_plan(
            sess, tenant_id=tenant_id, plan=FinancialQueryPlan(intent="metric_query", metric_id="cash_upi_variance", group_by="outlet", filters=date_filters)
        )

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=f"Oota CFO Report - {period_label}",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("OotaTitle", parent=styles["Heading1"], fontSize=16, spaceAfter=4, textColor=colors.HexColor("#0F172A"))
    sub_style = ParagraphStyle("OotaSub", parent=styles["Normal"], fontSize=9, spaceAfter=10, textColor=colors.HexColor("#475569"))
    sec_style = ParagraphStyle("OotaSec", parent=styles["Heading2"], fontSize=11.5, spaceBefore=10, spaceAfter=6, textColor=colors.HexColor("#1E293B"))
    note_style = ParagraphStyle("OotaNote", parent=styles["Normal"], fontSize=8, textColor=colors.HexColor("#64748B"))

    elements: list[Any] = [
        Paragraph(f"Oota CFO — Executive Financial Pack", title_style),
        Paragraph(
            f"<b>Entity:</b> {tenant_name} &nbsp;|&nbsp; <b>Period:</b> {period_label} &nbsp;|&nbsp; "
            f"<b>Generated (UTC):</b> {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}",
            sub_style,
        ),
    ]

    # 1. KPI Overview
    elements.append(Paragraph("1. Executive Financial Summary", sec_style))
    kpi_rows = [["Metric", "Verified Value"]]
    if sales.status == "ok":
        kpi_rows.append(["POS Net Sales (excl. GST)", str(sales.summary.get("net_sales_inr"))])
        kpi_rows.append(["POS Total Billed (incl. GST)", str(sales.summary.get("total_billed_inr"))])
        kpi_rows.append(["POS Order Volume", str(sales.summary.get("orders_count"))])
    if aov.status == "ok":
        kpi_rows.append(["Default AOV (excl. Catering)", str(aov.summary.get("average_order_value_inr"))])
    if liquidity.status == "ok":
        kpi_rows.append(["Latest Closing Bank Balance", str(liquidity.summary.get("closing_bank_balance_inr"))])
        kpi_rows.append(["Total Overdue Vendor Payables", str(liquidity.summary.get("overdue_vendor_payables_inr"))])
        kpi_rows.append(["Post-Overdue Bank Buffer", str(liquidity.summary.get("post_overdue_payment_bank_balance_inr"))])
    if len(kpi_rows) > 1:
        elements.append(_styled_table(kpi_rows, col_widths=[85 * mm, 90 * mm]))
    else:
        elements.append(Paragraph("No committed KPI records found for this filter.", note_style))

    # 2. Sales by Outlet & Channel
    if by_outlet.status == "ok" and by_outlet.rows:
        elements.append(Paragraph("2. Sales by Outlet", sec_style))
        out_rows = [["Code", "Outlet", "Net Sales", "Orders", "AOV (excl. Catering)"]]
        for r in by_outlet.rows:
            out_rows.append([
                str(r.get("outlet_code", "")),
                str(r.get("outlet_name", "")),
                str(r.get("net_sales_inr", "")),
                str(r.get("orders_count", "")),
                str(r.get("aov_excluding_catering_inr", "N/A")),
            ])
        elements.append(_styled_table(out_rows, col_widths=[22 * mm, 50 * mm, 38 * mm, 25 * mm, 40 * mm]))

    if by_channel.status == "ok" and by_channel.rows:
        elements.append(Paragraph("3. Sales by Channel", sec_style))
        ch_rows = [["Channel", "Net Sales", "Orders", "Share %", "Channel AOV"]]
        for r in by_channel.rows:
            ch_rows.append([
                str(r.get("channel", "")),
                str(r.get("net_sales_inr", "")),
                str(r.get("orders_count", "")),
                str(r.get("share_percent", "")),
                str(r.get("channel_aov_inr", "")),
            ])
        elements.append(_styled_table(ch_rows, col_widths=[36 * mm, 42 * mm, 28 * mm, 28 * mm, 41 * mm]))

    # 4. Aggregator Settlements
    if agg.status == "ok":
        elements.append(Paragraph("4. Aggregator Settlement Health", sec_style))
        agg_rows = [
            ["Category", "Amount"],
            ["Expected Payouts", str(agg.summary.get("payout_expected_inr"))],
            ["Amount Received", str(agg.summary.get("amount_received_inr"))],
            ["Short Received Gap", str(agg.summary.get("short_received_gap_inr"))],
            ["Overdue Not Received", str(agg.summary.get("overdue_not_received_inr"))],
            ["Pending (Not Yet Due)", str(agg.summary.get("pending_not_yet_due_inr"))],
        ]
        elements.append(_styled_table(agg_rows, col_widths=[85 * mm, 90 * mm]))

    # 5. Top 10 Overdue Vendors
    if vendors.status == "ok" and vendors.rows:
        elements.append(Paragraph("5. Top 10 Overdue Vendors (Portfolio Aging)", sec_style))
        elements.append(
            Paragraph(
                f"Outstanding vendors: {vendors.summary.get('outstanding_vendor_count')} | "
                f"Overdue vendors: {vendors.summary.get('overdue_vendor_count')} | "
                f"Total overdue: {vendors.summary.get('total_overdue_inr')} | As of: {vendors.summary.get('as_of_date')}",
                note_style,
            )
        )
        elements.append(Spacer(1, 3 * mm))
        ven_rows = [["ID", "Vendor Name", "Terms", "Oldest Ovd", "Outstanding", "Overdue"]]
        for r in vendors.rows[:10]:
            ven_rows.append([
                str(r.get("vendor_id", "")),
                str(r.get("vendor_name", ""))[:32],
                f"{r.get('credit_terms_days', 0)}d",
                f"{r.get('oldest_overdue_days', 0)}d",
                str(r.get("outstanding_inr", "")),
                str(r.get("overdue_inr", "")),
            ])
        elements.append(_styled_table(ven_rows, col_widths=[16 * mm, 64 * mm, 16 * mm, 19 * mm, 30 * mm, 30 * mm]))

    # 6. Cash & UPI Variance
    if variances.status == "ok" and variances.rows:
        elements.append(Paragraph("6. Cash & UPI Reconciliation Variance", sec_style))
        var_rows = [["Outlet", "Records", "Cash Diff", "UPI Diff", "Net Diff"]]
        for r in variances.rows:
            var_rows.append([
                str(r.get("outlet_name", "")),
                str(r.get("records", "")),
                str(r.get("cash_difference_inr", "")),
                str(r.get("upi_difference_inr", "")),
                str(r.get("net_difference_inr", "")),
            ])
        elements.append(_styled_table(var_rows, col_widths=[45 * mm, 24 * mm, 35 * mm, 35 * mm, 36 * mm]))

    elements.append(Spacer(1, 6 * mm))
    elements.append(
        Paragraph(
            "Generated deterministically from Supabase PostgreSQL committed ledgers via Oota CFO. "
            "Unsupported metrics (EBITDA, net profit margin, COGS/inventory wastage) are intentionally excluded.",
            note_style,
        )
    )

    doc.build(elements)
    slug = (month_arg.strip() if month_arg else "all_periods").replace("/", "-")
    filename = f"oota_cfo_report_{slug}.pdf"
    caption = f"Oota CFO Executive Financial Pack — {period_label}"
    return buf.getvalue(), filename, caption
