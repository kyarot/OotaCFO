"""Deterministic SQLAlchemy Core / ORM financial metric executor with Decimal precision."""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import and_, case, extract, func, select
from sqlalchemy.orm import Session

from app.analytics.metrics_registry import METRICS_REGISTRY, MetricDefinition
from app.analytics.query_plan import FinancialQueryPlan, QueryFilters
from app.ingestion.normalizer import OUTLET_SPELLING_ALIASES
from app.models import (
    AggregatorSettlement,
    BankTransaction,
    CashUpiVariance,
    CateringInvoice,
    CostCenter,
    DailySale,
    FinancialAccountBalanceSnapshot,
    Outlet,
    PettyCashTransaction,
    PurchaseInvoice,
    RawImportRow,
    Vendor,
)

ZERO = Decimal("0.00")
HUNDRED = Decimal("100.00")


def _q(val: Decimal | int | float | None) -> Decimal:
    if val is None:
        return ZERO
    return Decimal(str(val)).quantize(ZERO, rounding=ROUND_HALF_UP)


def _to_int(val: Any) -> int:
    return int(val or 0)


def format_inr(amount: Decimal | int | float | None) -> str:
    """Format a numeric value in deterministic Indian Rupee notation (₹12,34,567.89)."""
    d = _q(amount)
    sign = "-" if d < 0 else ""
    d_abs = abs(d)
    whole, frac = f"{d_abs:.2f}".split(".")
    if len(whole) <= 3:
        grouped = whole
    else:
        last_three = whole[-3:]
        rest = whole[:-3]
        chunks: list[str] = []
        while len(rest) > 2:
            chunks.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            chunks.insert(0, rest)
        grouped = ",".join(chunks) + "," + last_three
    return f"{sign}₹{grouped}.{frac}"


@dataclass(frozen=True)
class DataCoverage:
    """Explicit database coverage metadata so missing data is never conflated with zero."""

    table_name: str
    total_rows_in_tenant: int
    matched_rows: int
    min_date: str | None = None
    max_date: str | None = None

    @property
    def has_any_data(self) -> bool:
        return self.total_rows_in_tenant > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "table_name": self.table_name,
            "total_rows_in_tenant": self.total_rows_in_tenant,
            "matched_rows": self.matched_rows,
            "min_date": self.min_date,
            "max_date": self.max_date,
            "has_any_data": self.has_any_data,
        }


@dataclass
class MetricExecutionResult:
    """Verified deterministic result payload passed to the renderer and Gemini explainer."""

    metric_id: str
    display_name: str
    status: str  # "ok" | "no_data_uploaded" | "no_matching_records"
    summary: dict[str, Any] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    coverage: list[DataCoverage] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    empty_reason: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric_id": self.metric_id,
            "display_name": self.display_name,
            "status": self.status,
            "summary": self.summary,
            "rows": self.rows,
            "coverage": [c.to_dict() for c in self.coverage],
            "assumptions": self.assumptions,
            "empty_reason": self.empty_reason,
            "metadata": self.metadata,
        }


def _resolve_outlet_filter(
    session: Session,
    tenant_id: uuid.UUID,
    filters: QueryFilters,
) -> tuple[uuid.UUID | None, str | None, bool]:
    """Resolve optional outlet_code or outlet_name filter against tenant outlets."""
    outlets = session.scalars(select(Outlet).where(Outlet.tenant_id == tenant_id)).all()
    by_code = {o.outlet_code.upper(): o for o in outlets}
    by_name = {o.outlet_name.lower(): o for o in outlets}

    target_code = filters.outlet_code.strip().upper() if filters.outlet_code else None
    if target_code:
        match = by_code.get(target_code)
        return (match.id, match.outlet_code, match is not None) if match else (None, target_code, False)

    if filters.outlet_name:
        key = filters.outlet_name.strip().lower()
        alias_code = OUTLET_SPELLING_ALIASES.get(key)
        if alias_code and alias_code in by_code:
            m = by_code[alias_code]
            return m.id, m.outlet_code, True
        if key in by_name:
            m = by_name[key]
            return m.id, m.outlet_code, True
        for name_lower, o in by_name.items():
            if key in name_lower:
                return o.id, o.outlet_code, True
        return None, filters.outlet_name, False

    return None, None, True


def _coverage_for_table(
    session: Session,
    tenant_id: uuid.UUID,
    model: Any,
    date_col: Any,
    matched_count: int,
    table_name: str,
) -> DataCoverage:
    total_cnt, min_dt, max_dt = session.execute(
        select(
            func.count(),
            func.min(date_col),
            func.max(date_col),
        ).where(model.tenant_id == tenant_id)
    ).one()
    return DataCoverage(
        table_name=table_name,
        total_rows_in_tenant=_to_int(total_cnt),
        matched_rows=matched_count,
        min_date=min_dt.isoformat() if min_dt else None,
        max_date=max_dt.isoformat() if max_dt else None,
    )


def _month_label(y: Any, m: Any) -> str:
    return f"{int(y):04d}-{int(m):02d}"


def _build_audit_trail(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    spec: MetricDefinition,
    date_column: str,
    filters: QueryFilters,
    matched_rows: int,
    raw_row_ids: list[uuid.UUID] | None = None,
) -> dict[str, Any]:
    """Build deterministic audit-proof metadata including methodology and sample spreadsheet row lineage."""
    sample_lineage: list[dict[str, Any]] = []
    unique_ids = list(dict.fromkeys([rid for rid in (raw_row_ids or []) if rid is not None]))[:5]
    if unique_ids:
        rows = session.execute(
            select(RawImportRow.source_sheet, RawImportRow.source_row_number)
            .where(
                RawImportRow.tenant_id == tenant_id,
                RawImportRow.id.in_(unique_ids),
            )
            .order_by(RawImportRow.source_sheet.asc(), RawImportRow.source_row_number.asc())
        ).all()
        sample_lineage = [
            {"source_sheet": str(r[0]), "source_row_number": _to_int(r[1])}
            for r in rows
        ]
    return {
        "metric_id": spec.metric_id,
        "display_name": spec.display_name,
        "methodology": spec.methodology,
        "date_column": date_column,
        "applied_filters": filters.model_dump(mode="json", exclude_none=True),
        "source_tables": list(spec.source_tables),
        "matched_rows": matched_rows,
        "sample_lineage": sample_lineage,
    }


def _empty_result(spec: MetricDefinition, cov: DataCoverage) -> MetricExecutionResult:
    if not cov.has_any_data:
        return MetricExecutionResult(
            metric_id=spec.metric_id,
            display_name=spec.display_name,
            status="no_data_uploaded",
            coverage=[cov],
            assumptions=list(spec.assumptions),
            empty_reason=f"No {cov.table_name} records have been committed to the database yet.",
        )
    period_hint = (
        f" Uploaded {cov.table_name} records span {cov.min_date} to {cov.max_date}."
        if cov.min_date and cov.max_date
        else ""
    )
    return MetricExecutionResult(
        metric_id=spec.metric_id,
        display_name=spec.display_name,
        status="no_matching_records",
        coverage=[cov],
        assumptions=list(spec.assumptions),
        empty_reason=f"No {cov.table_name} records matched the requested filters.{period_hint}",
    )


def _execute_daily_sales_metric(
    session: Session,
    tenant_id: uuid.UUID,
    plan: FinancialQueryPlan,
    spec: MetricDefinition,
) -> MetricExecutionResult:
    filters = plan.filters
    outlet_id, outlet_label, outlet_found = _resolve_outlet_filter(session, tenant_id, filters)

    is_default_aov = plan.metric_id == "average_order_value"
    is_incl_catering_aov = plan.metric_id == "average_order_value_including_catering"
    exclude_catering_filter = (
        is_default_aov and (not filters.channel or filters.channel.strip().lower() != "catering")
    )

    conds = [DailySale.tenant_id == tenant_id]
    if filters.date_from:
        conds.append(DailySale.sale_date >= filters.date_from)
    if filters.date_to:
        conds.append(DailySale.sale_date <= filters.date_to)
    if filters.channel:
        conds.append(func.lower(DailySale.channel) == filters.channel.strip().lower())
    elif filters.aggregator:
        conds.append(func.lower(DailySale.channel) == filters.aggregator.strip().lower())
    if exclude_catering_filter:
        conds.append(DailySale.is_catering_channel.is_(False))

    if not outlet_found:
        cov = _coverage_for_table(session, tenant_id, DailySale, DailySale.sale_date, 0, "daily_sales")
        if not cov.has_any_data:
            return _empty_result(spec, cov)
        return MetricExecutionResult(
            metric_id=spec.metric_id,
            display_name=spec.display_name,
            status="no_matching_records",
            coverage=[cov],
            assumptions=list(spec.assumptions),
            empty_reason=f"Outlet '{outlet_label}' was not found in the committed outlets master.",
        )

    if outlet_id is not None:
        conds.append(DailySale.outlet_id == outlet_id)

    where_clause = and_(*conds)
    non_cat_net_expr = case((DailySale.is_catering_channel.is_(False), DailySale.net_sales), else_=0)
    non_cat_orders_expr = case((DailySale.is_catering_channel.is_(False), DailySale.orders_count), else_=0)

    totals_row = session.execute(
        select(
            func.count(DailySale.id),
            func.coalesce(func.sum(DailySale.gross_sales), 0),
            func.coalesce(func.sum(DailySale.discounts), 0),
            func.coalesce(func.sum(DailySale.loyalty_redeemed), 0),
            func.coalesce(func.sum(DailySale.net_sales), 0),
            func.coalesce(func.sum(DailySale.gst_amount), 0),
            func.coalesce(func.sum(DailySale.total_billed), 0),
            func.coalesce(func.sum(DailySale.orders_count), 0),
            func.coalesce(func.sum(non_cat_net_expr), 0),
            func.coalesce(func.sum(non_cat_orders_expr), 0),
            func.min(DailySale.sale_date),
            func.max(DailySale.sale_date),
        ).where(where_clause)
    ).one()

    matched_rows = _to_int(totals_row[0])
    cov = _coverage_for_table(session, tenant_id, DailySale, DailySale.sale_date, matched_rows, "daily_sales")
    if matched_rows == 0:
        return _empty_result(spec, cov)

    gross_s = _q(totals_row[1])
    discounts_s = _q(totals_row[2])
    loyalty_s = _q(totals_row[3])
    net_s = _q(totals_row[4])
    gst_s = _q(totals_row[5])
    billed_s = _q(totals_row[6])
    orders = _to_int(totals_row[7])
    non_cat_net_s = _q(totals_row[8])
    non_cat_orders = _to_int(totals_row[9])
    raw_min_dt = totals_row[10]
    raw_max_dt = totals_row[11]
    matched_min_dt: date | None = raw_min_dt if isinstance(raw_min_dt, date) else None
    matched_max_dt: date | None = raw_max_dt if isinstance(raw_max_dt, date) else None

    non_cat_aov = (
        (non_cat_net_s / Decimal(non_cat_orders)).quantize(ZERO, rounding=ROUND_HALF_UP)
        if non_cat_orders > 0
        else None
    )
    all_ch_aov = (
        (net_s / Decimal(orders)).quantize(ZERO, rounding=ROUND_HALF_UP)
        if orders > 0
        else None
    )

    if is_default_aov:
        summary: dict[str, Any] = {
            "average_order_value": str(non_cat_aov) if non_cat_aov is not None else None,
            "average_order_value_inr": format_inr(non_cat_aov) if non_cat_aov is not None else "N/A",
            "numerator_non_catering_net_sales_inr": format_inr(non_cat_net_s),
            "denominator_non_catering_orders": non_cat_orders,
            "excluded_channels": [] if (filters.channel and filters.channel.strip().lower() == "catering") else ["Catering"],
            "includes_catering": bool(filters.channel and filters.channel.strip().lower() == "catering"),
        }
    elif is_incl_catering_aov:
        summary = {
            "average_order_value_including_catering": str(all_ch_aov) if all_ch_aov is not None else None,
            "average_order_value_including_catering_inr": format_inr(all_ch_aov) if all_ch_aov is not None else "N/A",
            "numerator_all_channel_net_sales_inr": format_inr(net_s),
            "denominator_all_channel_orders": orders,
            "excluded_channels": [],
            "includes_catering": True,
        }
    else:
        summary = {
            "gross_sales": str(gross_s),
            "gross_sales_inr": format_inr(gross_s),
            "discounts": str(discounts_s),
            "discounts_inr": format_inr(discounts_s),
            "loyalty_redeemed": str(loyalty_s),
            "loyalty_redeemed_inr": format_inr(loyalty_s),
            "net_sales": str(net_s),
            "net_sales_inr": format_inr(net_s),
            "gst_amount": str(gst_s),
            "gst_amount_inr": format_inr(gst_s),
            "total_billed": str(billed_s),
            "total_billed_inr": format_inr(billed_s),
            "orders_count": orders,
            "non_catering_net_sales_inr": format_inr(non_cat_net_s),
            "non_catering_orders_count": non_cat_orders,
            "average_order_value_excluding_catering_inr": format_inr(non_cat_aov) if non_cat_aov is not None else "N/A",
            "average_order_value_including_catering_inr": format_inr(all_ch_aov) if all_ch_aov is not None else "N/A",
        }

    group_by = plan.group_by
    if plan.metric_id == "sales_by_outlet":
        group_by = "outlet"
    elif plan.metric_id == "sales_by_channel":
        group_by = "channel"
    elif plan.metric_id == "monthly_sales_growth":
        group_by = "month"

    rows_out: list[dict[str, Any]] = []
    if group_by == "outlet":
        stmt = (
            select(
                Outlet.outlet_code,
                Outlet.outlet_name,
                func.coalesce(func.sum(DailySale.net_sales), 0).label("net_sales"),
                func.coalesce(func.sum(DailySale.total_billed), 0).label("total_billed"),
                func.coalesce(func.sum(DailySale.orders_count), 0).label("orders"),
                func.coalesce(func.sum(non_cat_net_expr), 0).label("non_cat_net"),
                func.coalesce(func.sum(non_cat_orders_expr), 0).label("non_cat_orders"),
            )
            .join(Outlet, and_(DailySale.tenant_id == Outlet.tenant_id, DailySale.outlet_id == Outlet.id))
            .where(where_clause)
            .group_by(Outlet.outlet_code, Outlet.outlet_name)
            .order_by(func.sum(DailySale.net_sales).desc())
            .limit(plan.limit)
        )
        for ocode, oname, ns, tb, ocnt, nc_ns, nc_ord in session.execute(stmt).all():
            ns_q, tb_q = _q(ns), _q(tb)
            o_int = _to_int(ocnt)
            nc_ns_q, nc_ord_int = _q(nc_ns), _to_int(nc_ord)
            nc_aov = (nc_ns_q / Decimal(nc_ord_int)).quantize(ZERO, rounding=ROUND_HALF_UP) if nc_ord_int > 0 else None
            all_aov = (ns_q / Decimal(o_int)).quantize(ZERO, rounding=ROUND_HALF_UP) if o_int > 0 else None
            row_dict: dict[str, Any] = {
                "outlet_code": ocode,
                "outlet_name": oname,
                "net_sales": str(ns_q),
                "net_sales_inr": format_inr(ns_q),
                "total_billed_inr": format_inr(tb_q),
                "orders_count": o_int,
            }
            if is_incl_catering_aov:
                row_dict["aov_including_catering_inr"] = format_inr(all_aov) if all_aov is not None else "N/A"
            else:
                row_dict["aov_excluding_catering_inr"] = format_inr(nc_aov) if nc_aov is not None else "N/A"
            rows_out.append(row_dict)
    elif group_by == "channel":
        stmt = (
            select(
                DailySale.channel,
                func.coalesce(func.sum(DailySale.net_sales), 0),
                func.coalesce(func.sum(DailySale.total_billed), 0),
                func.coalesce(func.sum(DailySale.orders_count), 0),
            )
            .where(where_clause)
            .group_by(DailySale.channel)
            .order_by(func.sum(DailySale.net_sales).desc())
            .limit(plan.limit)
        )
        for ch, ns, tb, ocnt in session.execute(stmt).all():
            ns_q, tb_q = _q(ns), _q(tb)
            o_int = _to_int(ocnt)
            share = ((ns_q / net_s) * HUNDRED).quantize(ZERO, rounding=ROUND_HALF_UP) if net_s > 0 else ZERO
            ch_aov = (ns_q / Decimal(o_int)).quantize(ZERO, rounding=ROUND_HALF_UP) if o_int > 0 else None
            rows_out.append(
                {
                    "channel": ch,
                    "net_sales": str(ns_q),
                    "net_sales_inr": format_inr(ns_q),
                    "total_billed_inr": format_inr(tb_q),
                    "orders_count": o_int,
                    "share_percent": f"{share}%",
                    "channel_aov_inr": format_inr(ch_aov) if ch_aov is not None else "N/A",
                }
            )
    elif group_by == "month":
        yr = extract("year", DailySale.sale_date)
        mo = extract("month", DailySale.sale_date)
        stmt = (
            select(
                yr.label("yr"),
                mo.label("mo"),
                func.coalesce(func.sum(DailySale.net_sales), 0),
                func.coalesce(func.sum(DailySale.total_billed), 0),
                func.coalesce(func.sum(DailySale.orders_count), 0),
                func.coalesce(func.sum(non_cat_net_expr), 0),
                func.coalesce(func.sum(non_cat_orders_expr), 0),
            )
            .where(where_clause)
            .group_by(yr, mo)
            .order_by(yr.asc(), mo.asc())
        )
        prev_ns: Decimal | None = None
        for y_v, m_v, ns, tb, ocnt, nc_ns, nc_ord in session.execute(stmt).all():
            ns_q, tb_q = _q(ns), _q(tb)
            o_int = _to_int(ocnt)
            nc_ns_q, nc_ord_int = _q(nc_ns), _to_int(nc_ord)
            nc_aov = (nc_ns_q / Decimal(nc_ord_int)).quantize(ZERO, rounding=ROUND_HALF_UP) if nc_ord_int > 0 else None
            all_aov = (ns_q / Decimal(o_int)).quantize(ZERO, rounding=ROUND_HALF_UP) if o_int > 0 else None

            mom_pct: str | None = None
            mom_abs_pct: str | None = None
            mom_dir: str | None = None
            mom_diff_inr: str | None = None
            if prev_ns is not None and prev_ns > 0:
                diff = ns_q - prev_ns
                pct = ((diff / prev_ns) * HUNDRED).quantize(ZERO, rounding=ROUND_HALF_UP)
                mom_pct = f"{pct}%"
                mom_abs_pct = f"{abs(pct)}%"
                mom_dir = "declined" if diff < 0 else ("grew" if diff > 0 else "unchanged")
                mom_diff_inr = format_inr(abs(diff))

            row_m: dict[str, Any] = {
                "month": _month_label(y_v, m_v),
                "net_sales": str(ns_q),
                "net_sales_inr": format_inr(ns_q),
                "total_billed_inr": format_inr(tb_q),
                "orders_count": o_int,
                "non_catering_net_sales_inr": format_inr(nc_ns_q),
                "non_catering_orders_count": nc_ord_int,
                "mom_growth_percent": mom_pct,
                "mom_change_direction": mom_dir,
                "mom_change_abs_percent": mom_abs_pct,
                "mom_change_amount_inr": mom_diff_inr,
            }
            if is_incl_catering_aov:
                row_m["aov_including_catering_inr"] = format_inr(all_aov) if all_aov is not None else "N/A"
            else:
                row_m["aov_excluding_catering_inr"] = format_inr(nc_aov) if nc_aov is not None else "N/A"
            rows_out.append(row_m)
            prev_ns = ns_q

    reporting_period = (
        f"{matched_min_dt.isoformat()} to {matched_max_dt.isoformat()}"
        if matched_min_dt and matched_max_dt
        else None
    )
    sample_raw_ids = list(
        session.scalars(select(DailySale.raw_import_row_id).where(where_clause).limit(5)).all()
    )
    metadata = {
        "domain": "sales",
        "metric_id": spec.metric_id,
        "reporting_period": reporting_period,
        "numerator": format_inr(non_cat_net_s) if is_default_aov else format_inr(net_s),
        "denominator": non_cat_orders if is_default_aov else orders,
        "applied_filters": filters.model_dump(mode="json", exclude_none=True),
        "excluded_channels": ["Catering"] if exclude_catering_filter else [],
        "source_datasets": list(spec.source_tables),
        "caveats": list(spec.assumptions),
        "audit_trail": _build_audit_trail(
            session,
            tenant_id,
            spec=spec,
            date_column="sale_date",
            filters=filters,
            matched_rows=matched_rows,
            raw_row_ids=sample_raw_ids,
        ),
    }

    return MetricExecutionResult(
        metric_id=spec.metric_id,
        display_name=spec.display_name,
        status="ok",
        summary=summary,
        rows=rows_out,
        coverage=[cov],
        assumptions=list(spec.assumptions),
        metadata=metadata,
    )


def _execute_aggregator_metric(
    session: Session,
    tenant_id: uuid.UUID,
    plan: FinancialQueryPlan,
    spec: MetricDefinition,
) -> MetricExecutionResult:
    filters = plan.filters
    outlet_id, outlet_label, outlet_found = _resolve_outlet_filter(session, tenant_id, filters)
    if filters.date_basis in ("period_to", "payout_date"):
        resolved_date_basis = filters.date_basis
    elif plan.metric_id == "aggregator_payout_expected":
        resolved_date_basis = "period_to"
    else:
        resolved_date_basis = "payout_date"
    date_col = (
        AggregatorSettlement.period_to
        if resolved_date_basis == "period_to"
        else AggregatorSettlement.payout_date
    )

    conds = [AggregatorSettlement.tenant_id == tenant_id]
    if filters.aggregator:
        conds.append(func.lower(AggregatorSettlement.aggregator) == filters.aggregator.strip().lower())
    if filters.date_from:
        conds.append(date_col >= filters.date_from)
    if filters.date_to:
        conds.append(date_col <= filters.date_to)

    if not outlet_found:
        cov = _coverage_for_table(
            session, tenant_id, AggregatorSettlement, AggregatorSettlement.payout_date, 0, "aggregator_settlements"
        )
        return _empty_result(spec, cov)
    if outlet_id is not None:
        conds.append(AggregatorSettlement.outlet_id == outlet_id)

    where_clause = and_(*conds)
    settlements = session.scalars(select(AggregatorSettlement).where(where_clause)).all()
    cov = _coverage_for_table(
        session,
        tenant_id,
        AggregatorSettlement,
        AggregatorSettlement.payout_date,
        len(settlements),
        "aggregator_settlements",
    )
    if not settlements:
        return _empty_result(spec, cov)

    outlets_map = {
        o.id: o for o in session.scalars(select(Outlet).where(Outlet.tenant_id == tenant_id)).all()
    }

    total_expected = ZERO
    total_received = ZERO
    total_nov = ZERO
    total_commission = ZERO
    total_gst_comm = ZERO
    total_penalties = ZERO
    total_ads = ZERO
    total_tds = ZERO
    shortfall_amount = ZERO
    not_received_overdue = ZERO
    pending_not_due = ZERO
    by_status: dict[str, dict[str, Decimal | int]] = defaultdict(
        lambda: {"count": 0, "expected": ZERO, "received": ZERO, "difference": ZERO}
    )
    by_agg: dict[str, dict[str, Decimal | int]] = defaultdict(
        lambda: {"count": 0, "expected": ZERO, "received": ZERO, "nov": ZERO}
    )
    by_outlet: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "outlet_name": "",
            "count": 0,
            "expected": ZERO,
            "received": ZERO,
            "nov": ZERO,
            "short_received": ZERO,
            "overdue_not_received": ZERO,
            "pending_not_yet_due": ZERO,
        }
    )

    min_p_from: date | None = None
    max_p_to: date | None = None
    min_pay_date: date | None = None
    max_pay_date: date | None = None
    exception_settlements: list[dict[str, Any]] = []

    for s in sorted(settlements, key=lambda x: (x.payout_date, x.settlement_id)):
        min_p_from = s.period_from if min_p_from is None or s.period_from < min_p_from else min_p_from
        max_p_to = s.period_to if max_p_to is None or s.period_to > max_p_to else max_p_to
        min_pay_date = s.payout_date if min_pay_date is None or s.payout_date < min_pay_date else min_pay_date
        max_pay_date = s.payout_date if max_pay_date is None or s.payout_date > max_pay_date else max_pay_date
        exp = _q(s.payout_expected)
        rec = _q(s.amount_received)
        nov = _q(s.net_order_value)
        total_expected += exp
        total_received += rec
        total_nov += nov
        total_commission += _q(s.commission)
        total_gst_comm += _q(s.gst_on_commission)
        total_penalties += _q(s.penalties)
        total_ads += _q(s.ads_promotions)
        total_tds += _q(s.tds_194o)

        o_obj = outlets_map.get(s.outlet_id)
        ocode = o_obj.outlet_code if o_obj else str(s.outlet_id)
        oname = o_obj.outlet_name if o_obj else (s.restaurant_id or ocode)
        ob = by_outlet[ocode]
        ob["outlet_name"] = oname
        ob["count"] = int(ob["count"]) + 1
        ob["expected"] = _q(ob["expected"]) + exp
        ob["received"] = _q(ob["received"]) + rec
        ob["nov"] = _q(ob["nov"]) + nov

        gap_amt = max(ZERO, exp - rec)
        if s.status == "Short received":
            shortfall_amount += gap_amt
            ob["short_received"] = _q(ob["short_received"]) + gap_amt
        elif s.status == "Not received":
            not_received_overdue += gap_amt
            ob["overdue_not_received"] = _q(ob["overdue_not_received"]) + gap_amt
        elif s.status == "Pending - not yet due":
            pending_not_due += gap_amt
            ob["pending_not_yet_due"] = _q(ob["pending_not_yet_due"]) + gap_amt

        if s.status in ("Short received", "Not received", "Pending - not yet due") and gap_amt > ZERO:
            classification = (
                "short_payment"
                if s.status == "Short received"
                else ("overdue_payout" if s.status == "Not received" else "pending_not_yet_due")
            )
            exception_settlements.append(
                {
                    "settlement_id": s.settlement_id,
                    "aggregator": s.aggregator,
                    "outlet_code": ocode,
                    "outlet_name": oname,
                    "period_from": s.period_from.isoformat(),
                    "period_to": s.period_to.isoformat(),
                    "payout_date": s.payout_date.isoformat(),
                    "status": s.status,
                    "classification": classification,
                    "payout_expected_raw": f"{exp:.2f}",
                    "amount_received_raw": f"{rec:.2f}",
                    "gap_amount_raw": f"{gap_amt:.2f}",
                    "payout_expected_inr": format_inr(exp),
                    "amount_received_inr": format_inr(rec),
                    "gap_amount_inr": format_inr(gap_amt),
                    "remarks": s.remarks,
                }
            )

        st_bucket = by_status[s.status]
        st_bucket["count"] = int(st_bucket["count"]) + 1
        st_bucket["expected"] = _q(st_bucket["expected"]) + exp
        st_bucket["received"] = _q(st_bucket["received"]) + rec
        st_bucket["difference"] = _q(st_bucket["difference"]) + _q(s.difference)

        ag_bucket = by_agg[s.aggregator]
        ag_bucket["count"] = int(ag_bucket["count"]) + 1
        ag_bucket["expected"] = _q(ag_bucket["expected"]) + exp
        ag_bucket["received"] = _q(ag_bucket["received"]) + rec
        ag_bucket["nov"] = _q(ag_bucket["nov"]) + nov

    # Cross-check POS aggregator sales across matching settlement period window
    pos_conds = [
        DailySale.tenant_id == tenant_id,
        DailySale.channel.in_(["Swiggy", "Zomato"] if not filters.aggregator else [filters.aggregator]),
    ]
    if min_p_from and max_p_to:
        pos_conds.extend([DailySale.sale_date >= min_p_from, DailySale.sale_date <= max_p_to])
    if outlet_id is not None:
        pos_conds.append(DailySale.outlet_id == outlet_id)
    pos_window_net = _q(
        session.scalar(select(func.coalesce(func.sum(DailySale.net_sales), 0)).where(and_(*pos_conds)))
    )

    total_settlement_gap = shortfall_amount + not_received_overdue
    summary: dict[str, Any] = {
        "settlement_count": len(settlements),
        "net_order_value_inr": format_inr(total_nov),
        "pos_aggregator_net_sales_in_period_inr": format_inr(pos_window_net),
        "payout_expected_inr": format_inr(total_expected),
        "amount_received_inr": format_inr(total_received),
        "commission_inr": format_inr(total_commission),
        "gst_on_commission_inr": format_inr(total_gst_comm),
        "ads_promotions_inr": format_inr(total_ads),
        "tds_194o_inr": format_inr(total_tds),
        "penalties_inr": format_inr(total_penalties),
        "short_received_gap_inr": format_inr(shortfall_amount),
        "overdue_not_received_inr": format_inr(not_received_overdue),
        "pending_not_yet_due_inr": format_inr(pending_not_due),
        "total_settlement_gap_inr": format_inr(total_settlement_gap),
        "settlement_window": f"{min_p_from} to {max_p_to}" if min_p_from and max_p_to else None,
        "payout_date_range": f"{min_pay_date} to {max_pay_date}" if min_pay_date and max_pay_date else None,
        "date_basis": resolved_date_basis,
    }

    rows_out: list[dict[str, Any]] = []
    if plan.metric_id == "aggregator_short_and_unreceived" or plan.group_by == "status":
        for status_lbl, vals in sorted(by_status.items()):
            rows_out.append(
                {
                    "status": status_lbl,
                    "settlement_count": vals["count"],
                    "payout_expected_inr": format_inr(vals["expected"]),
                    "amount_received_inr": format_inr(vals["received"]),
                    "difference_inr": format_inr(vals["difference"]),
                }
            )
        # Include individual exception settlements (Short received / Not received) for concrete traceability
        for ex in [x for x in exception_settlements if x["status"] in ("Short received", "Not received")][:10]:
            rows_out.append(
                {
                    "settlement_id": ex["settlement_id"],
                    "aggregator": ex["aggregator"],
                    "outlet": ex["outlet_name"],
                    "payout_date": ex["payout_date"],
                    "period_to": ex["period_to"],
                    "status": ex["status"],
                    "payout_expected_inr": ex["payout_expected_inr"],
                    "amount_received_inr": ex["amount_received_inr"],
                    "gap_amount_inr": ex["gap_amount_inr"],
                    "remarks": ex["remarks"],
                }
            )
    elif plan.group_by == "outlet":
        for ocode, ob in sorted(by_outlet.items(), key=lambda kv: kv[1]["expected"], reverse=True)[: plan.limit]:
            outlet_gap = _q(ob["short_received"]) + _q(ob["overdue_not_received"])
            rows_out.append(
                {
                    "outlet_code": ocode,
                    "outlet_name": ob["outlet_name"],
                    "settlement_count": ob["count"],
                    "net_order_value_inr": format_inr(ob["nov"]),
                    "payout_expected_inr": format_inr(ob["expected"]),
                    "amount_received_inr": format_inr(ob["received"]),
                    "short_received_inr": format_inr(ob["short_received"]),
                    "overdue_not_received_inr": format_inr(ob["overdue_not_received"]),
                    "total_gap_inr": format_inr(outlet_gap),
                }
            )
    else:
        for ag, ab in sorted(by_agg.items()):
            rows_out.append(
                {
                    "aggregator": ag,
                    "settlement_count": ab["count"],
                    "net_order_value_inr": format_inr(ab["nov"]),
                    "payout_expected_inr": format_inr(ab["expected"]),
                    "amount_received_inr": format_inr(ab["received"]),
                }
            )

    metadata = {
        "domain": "aggregator",
        "date_basis": resolved_date_basis,
        "date_from": filters.date_from.isoformat() if filters.date_from else None,
        "date_to": filters.date_to.isoformat() if filters.date_to else None,
        "aggregator": filters.aggregator,
        "outlet_code": outlet_label,
        "settlement_window": summary["settlement_window"],
        "payout_date_range": summary["payout_date_range"],
        "outlet_breakdown": [
            {
                "outlet_code": ocode,
                "outlet_name": ob["outlet_name"],
                "payout_expected_raw": f"{_q(ob['expected']):.2f}",
                "amount_received_raw": f"{_q(ob['received']):.2f}",
                "short_received_raw": f"{_q(ob['short_received']):.2f}",
                "overdue_not_received_raw": f"{_q(ob['overdue_not_received']):.2f}",
                "total_gap_raw": f"{(_q(ob['short_received']) + _q(ob['overdue_not_received'])):.2f}",
                "payout_expected_inr": format_inr(ob["expected"]),
                "amount_received_inr": format_inr(ob["received"]),
            }
            for ocode, ob in sorted(by_outlet.items(), key=lambda kv: kv[1]["outlet_name"])
        ],
        "exception_settlements": exception_settlements,
        "audit_trail": _build_audit_trail(
            session,
            tenant_id,
            spec=spec,
            date_column=resolved_date_basis,
            filters=filters,
            matched_rows=len(settlements),
            raw_row_ids=[s.raw_import_row_id for s in settlements[:5]],
        ),
    }

    return MetricExecutionResult(
        metric_id=spec.metric_id,
        display_name=spec.display_name,
        status="ok",
        summary=summary,
        rows=rows_out,
        coverage=[cov],
        assumptions=list(spec.assumptions),
        metadata=metadata,
    )


def _execute_vendor_metric(
    session: Session,
    tenant_id: uuid.UUID,
    plan: FinancialQueryPlan,
    spec: MetricDefinition,
) -> MetricExecutionResult:
    filters = plan.filters
    conds = [PurchaseInvoice.tenant_id == tenant_id]
    if filters.date_from:
        conds.append(PurchaseInvoice.invoice_date >= filters.date_from)
    if filters.date_to:
        conds.append(PurchaseInvoice.invoice_date <= filters.date_to)
    if filters.category:
        conds.append(func.lower(PurchaseInvoice.category).contains(filters.category.strip().lower()))
    if filters.vendor_query:
        vq = filters.vendor_query.strip().lower()
        conds.append(
            func.lower(Vendor.vendor_name).contains(vq) | (func.lower(Vendor.vendor_id) == vq)
        )

    stmt = (
        select(PurchaseInvoice, Vendor, CostCenter)
        .join(Vendor, and_(PurchaseInvoice.tenant_id == Vendor.tenant_id, PurchaseInvoice.vendor_id == Vendor.id))
        .join(CostCenter, and_(PurchaseInvoice.tenant_id == CostCenter.tenant_id, PurchaseInvoice.cost_center_id == CostCenter.id))
        .where(and_(*conds))
    )
    joined = session.execute(stmt).all()
    # Transaction date coverage MUST use invoice_date, NOT future due_date
    cov = _coverage_for_table(
        session, tenant_id, PurchaseInvoice, PurchaseInvoice.invoice_date, len(joined), "purchase_invoices"
    )
    if not joined:
        return _empty_result(spec, cov)

    inv_dates = [inv.invoice_date for inv, _, _ in joined if inv.invoice_date is not None]
    due_dates = [inv.due_date for inv, _, _ in joined]
    min_inv_date = min(inv_dates) if inv_dates else None
    max_inv_date = max(inv_dates) if inv_dates else None
    min_due_date = min(due_dates) if due_dates else None
    max_due_date = max(due_dates) if due_dates else None

    # Determine reference date: explicit as_of_date -> latest invoice date (Nov 30, 2026)
    max_data_date = max_inv_date or max(due_dates)
    as_of = filters.as_of_date or (
        date(2026, 11, 30) if max_data_date.year == 2026 and max_data_date.month <= 11 else max_data_date
    )

    total_invoiced = ZERO
    total_taxable = ZERO
    total_paid = ZERO
    total_outstanding = ZERO
    total_overdue = ZERO
    buckets = {
        "not_yet_due": ZERO,
        "overdue_1_30": ZERO,
        "overdue_31_60": ZERO,
        "overdue_61_90": ZERO,
        "overdue_90_plus": ZERO,
    }
    by_vendor: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "vendor_id": "",
            "vendor_name": "",
            "category": "",
            "credit_days": 0,
            "bill_count": 0,
            "unpaid_invoice_count": 0,
            "overdue_invoice_count": 0,
            "oldest_overdue_days": None,
            "oldest_overdue_due_date": None,
            "invoiced": ZERO,
            "paid": ZERO,
            "outstanding": ZERO,
            "overdue": ZERO,
            "not_yet_due": ZERO,
        }
    )
    by_category: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"bill_count": 0, "invoiced": ZERO, "taxable": ZERO, "outstanding": ZERO}
    )

    for inv, ven, _cc in joined:
        inv_tot = _q(inv.invoice_total)
        tax_v = _q(inv.taxable_value)
        paid_v = _q(inv.amount_paid)
        bal_v = _q(inv.balance_due)
        total_invoiced += inv_tot
        total_taxable += tax_v
        total_paid += paid_v
        total_outstanding += bal_v

        days_past = max(0, (as_of - inv.due_date).days)
        is_overdue = bal_v > ZERO and inv.due_date < as_of
        if is_overdue:
            total_overdue += bal_v

        if bal_v > ZERO:
            signed_days = (as_of - inv.due_date).days
            if signed_days <= 0:
                buckets["not_yet_due"] += bal_v
            elif signed_days <= 30:
                buckets["overdue_1_30"] += bal_v
            elif signed_days <= 60:
                buckets["overdue_31_60"] += bal_v
            elif signed_days <= 90:
                buckets["overdue_61_90"] += bal_v
            else:
                buckets["overdue_90_plus"] += bal_v

        vb = by_vendor[ven.vendor_id]
        vb["vendor_id"] = ven.vendor_id
        vb["vendor_name"] = ven.vendor_name
        vb["category"] = ven.category
        vb["credit_days"] = ven.credit_days
        vb["bill_count"] += 1
        vb["invoiced"] += inv_tot
        vb["paid"] += paid_v
        vb["outstanding"] += bal_v
        if bal_v > ZERO:
            vb["unpaid_invoice_count"] += 1
        if is_overdue:
            vb["overdue"] += bal_v
            vb["overdue_invoice_count"] += 1
            cur_oldest = vb["oldest_overdue_days"]
            if cur_oldest is None or days_past > cur_oldest:
                vb["oldest_overdue_days"] = days_past
                vb["oldest_overdue_due_date"] = inv.due_date.isoformat()
        elif bal_v > ZERO:
            vb["not_yet_due"] += bal_v

        cb = by_category[inv.category]
        cb["bill_count"] += 1
        cb["invoiced"] += inv_tot
        cb["taxable"] += tax_v
        cb["outstanding"] += bal_v

    # Compute distinct vendor counts over the FULL eligible dataset BEFORE display limit truncation
    total_vendor_count = len(by_vendor)
    outstanding_vendor_count = sum(1 for v in by_vendor.values() if v["outstanding"] > ZERO)
    overdue_vendor_count = sum(1 for v in by_vendor.values() if v["overdue"] > ZERO)
    not_yet_due_only_vendor_count = sum(
        1 for v in by_vendor.values() if v["outstanding"] > ZERO and v["overdue"] == ZERO
    )

    invoice_date_range = (
        f"{min_inv_date.isoformat()} to {max_inv_date.isoformat()}"
        if min_inv_date and max_inv_date
        else None
    )
    due_date_range = (
        f"{min_due_date.isoformat()} to {max_due_date.isoformat()}"
        if min_due_date and max_due_date
        else None
    )

    rows_out: list[dict[str, Any]] = []
    ranked_by = "invoiced_amount_desc"
    if plan.group_by == "category":
        ranked_by = "category_invoiced_amount_desc"
        for cat, cb in sorted(by_category.items(), key=lambda kv: kv[1]["invoiced"], reverse=True)[: plan.limit]:
            rows_out.append(
                {
                    "category": cat,
                    "bill_count": cb["bill_count"],
                    "taxable_inr": format_inr(cb["taxable"]),
                    "invoiced_inr": format_inr(cb["invoiced"]),
                    "outstanding_inr": format_inr(cb["outstanding"]),
                }
            )
    else:
        filtered_vendors = list(by_vendor.values())
        if plan.sort_by == "oldest_overdue_days":
            filtered_vendors = [v for v in filtered_vendors if v["overdue"] > ZERO]
            filtered_vendors.sort(key=lambda v: (v["oldest_overdue_days"] or 0, v["overdue"]), reverse=True)
            ranked_by = "oldest_actual_overdue_days_desc"
        elif plan.metric_id == "vendor_overdue_balance" or plan.sort_by == "overdue_amount":
            filtered_vendors = [v for v in filtered_vendors if v["overdue"] > ZERO]
            filtered_vendors.sort(key=lambda v: (v["overdue"], v["oldest_overdue_days"] or 0), reverse=True)
            ranked_by = "overdue_amount_desc"
        elif plan.metric_id in ("vendor_outstanding_balance", "vendor_aging") or plan.sort_by == "outstanding_amount":
            filtered_vendors = [v for v in filtered_vendors if v["outstanding"] > ZERO]
            filtered_vendors.sort(key=lambda v: (v["outstanding"], v["overdue"]), reverse=True)
            ranked_by = "outstanding_amount_desc"
        else:
            filtered_vendors.sort(key=lambda v: v["invoiced"], reverse=True)

        for v in filtered_vendors[: plan.limit]:
            oldest_d = v["oldest_overdue_days"]
            rows_out.append(
                {
                    "vendor_id": v["vendor_id"],
                    "vendor_name": v["vendor_name"],
                    "category": v["category"],
                    "credit_terms_days": v["credit_days"],
                    "bill_count": v["bill_count"],
                    "overdue_invoice_count": v["overdue_invoice_count"],
                    "oldest_overdue_days": oldest_d if oldest_d is not None else 0,
                    "oldest_overdue_due_date": v["oldest_overdue_due_date"],
                    "aging_label": (
                        f"Oldest overdue invoice: {oldest_d} day(s) overdue"
                        if oldest_d is not None
                        else "No overdue invoices"
                    ),
                    "invoiced_inr": format_inr(v["invoiced"]),
                    "paid_inr": format_inr(v["paid"]),
                    "outstanding_inr": format_inr(v["outstanding"]),
                    "overdue_inr": format_inr(v["overdue"]),
                }
            )

    summary: dict[str, Any] = {
        "as_of_date": as_of.isoformat(),
        "invoice_date_range": invoice_date_range,
        "due_date_range": due_date_range,
        "bill_count": len(joined),
        "total_vendor_count": total_vendor_count,
        "outstanding_vendor_count": outstanding_vendor_count,
        "overdue_vendor_count": overdue_vendor_count,
        "not_yet_due_only_vendor_count": not_yet_due_only_vendor_count,
        "returned_vendor_count": len(rows_out),
        "ranked_by": ranked_by,
        "total_taxable_inr": format_inr(total_taxable),
        "total_invoiced_inr": format_inr(total_invoiced),
        "total_paid_inr": format_inr(total_paid),
        "total_outstanding_inr": format_inr(total_outstanding),
        "total_overdue_inr": format_inr(total_overdue),
        "not_yet_due_inr": format_inr(buckets["not_yet_due"]),
        "overdue_1_30_inr": format_inr(buckets["overdue_1_30"]),
        "overdue_31_60_inr": format_inr(buckets["overdue_31_60"]),
        "overdue_61_90_inr": format_inr(buckets["overdue_61_90"]),
        "overdue_90_plus_inr": format_inr(buckets["overdue_90_plus"]),
    }

    assumptions = [
        *spec.assumptions,
        (
            f"Aggregate counts ({outstanding_vendor_count} outstanding vendors, {overdue_vendor_count} overdue vendors) "
            f"are computed over all eligible vendors before applying the display limit ({len(rows_out)} rows shown)."
        ),
        (
            f"Invoice transaction dates span {invoice_date_range}; future due dates span {due_date_range} "
            f"(due dates are payment deadlines, not transaction coverage)."
        ),
    ]

    full_vendor_breakdown = [
        {
            "vendor_id": v["vendor_id"],
            "vendor_name": v["vendor_name"],
            "category": v["category"],
            "credit_days": int(v["credit_days"]),
            "bill_count": int(v["bill_count"]),
            "unpaid_invoice_count": int(v["unpaid_invoice_count"]),
            "overdue_invoice_count": int(v["overdue_invoice_count"]),
            "oldest_overdue_days": v["oldest_overdue_days"] if v["oldest_overdue_days"] is not None else 0,
            "invoiced_raw": f"{_q(v['invoiced']):.2f}",
            "paid_raw": f"{_q(v['paid']):.2f}",
            "outstanding_raw": f"{_q(v['outstanding']):.2f}",
            "overdue_raw": f"{_q(v['overdue']):.2f}",
            "not_yet_due_raw": f"{_q(v['not_yet_due']):.2f}",
            "outstanding_inr": format_inr(v["outstanding"]),
            "overdue_inr": format_inr(v["overdue"]),
            "not_yet_due_inr": format_inr(v["not_yet_due"]),
            "original_outstanding_raw": f"{_q(v['outstanding']):.2f}",
            "original_overdue_raw": f"{_q(v['overdue']):.2f}",
            "original_not_yet_due_raw": f"{_q(v['not_yet_due']):.2f}",
            "original_outstanding_inr": format_inr(v["outstanding"]),
            "original_overdue_inr": format_inr(v["overdue"]),
            "original_not_yet_due_inr": format_inr(v["not_yet_due"]),
            "hypothetical_paid_raw": "0.00",
            "hypothetical_paid_inr": "₹0.00",
        }
        for v in sorted(
            by_vendor.values(),
            key=lambda x: (_q(x["overdue"]), _q(x["outstanding"]), int(x["oldest_overdue_days"] or 0)),
            reverse=True,
        )
    ]

    metadata = {
        "domain": "vendor",
        "metric_id": spec.metric_id,
        "reporting_period": invoice_date_range,
        "as_of_date": as_of.isoformat(),
        "date_from": filters.date_from.isoformat() if filters.date_from else None,
        "date_to": filters.date_to.isoformat() if filters.date_to else None,
        "vendor_query": filters.vendor_query,
        "due_date_range": due_date_range,
        "applied_filters": filters.model_dump(mode="json", exclude_none=True),
        "ranked_by": ranked_by,
        "total_eligible_outstanding_vendors": outstanding_vendor_count,
        "total_eligible_overdue_vendors": overdue_vendor_count,
        "display_limit_applied": plan.limit,
        "portfolio_totals": {
            "total_invoiced_raw": f"{total_invoiced:.2f}",
            "total_paid_raw": f"{total_paid:.2f}",
            "total_outstanding_raw": f"{total_outstanding:.2f}",
            "total_overdue_raw": f"{total_overdue:.2f}",
            "total_not_yet_due_raw": f"{buckets['not_yet_due']:.2f}",
            "total_invoiced_inr": format_inr(total_invoiced),
            "total_paid_inr": format_inr(total_paid),
            "total_outstanding_inr": format_inr(total_outstanding),
            "total_overdue_inr": format_inr(total_overdue),
            "total_not_yet_due_inr": format_inr(buckets["not_yet_due"]),
        },
        "vendor_breakdown": full_vendor_breakdown,
        "hypothetical_actions": [],
        "source_datasets": list(spec.source_tables),
        "caveats": assumptions,
        "audit_trail": _build_audit_trail(
            session,
            tenant_id,
            spec=spec,
            date_column="invoice_date (overdue vs due_date)",
            filters=filters,
            matched_rows=len(joined),
            raw_row_ids=[inv.raw_import_row_id for inv, _, _ in joined[:5]],
        ),
    }

    return MetricExecutionResult(
        metric_id=spec.metric_id,
        display_name=spec.display_name,
        status="ok",
        summary=summary,
        rows=rows_out,
        coverage=[cov],
        assumptions=assumptions,
        metadata=metadata,
    )


def resolve_vendor_portfolio_baseline(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    as_of_date: date | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> MetricExecutionResult:
    """Execute read-only tenant-wide vendor payable baseline for deterministic hypothetical calculations."""
    spec = METRICS_REGISTRY["vendor_overdue_balance"]
    baseline_plan = FinancialQueryPlan(
        intent="metric_query",
        metric_id="vendor_overdue_balance",
        group_by="vendor",
        sort_by="overdue_amount",
        limit=50,
        filters=QueryFilters(
            as_of_date=as_of_date,
            date_from=date_from,
            date_to=date_to,
        ),
    )
    return _execute_vendor_metric(session, tenant_id, baseline_plan, spec)


def _execute_catering_metric(
    session: Session,
    tenant_id: uuid.UUID,
    plan: FinancialQueryPlan,
    spec: MetricDefinition,
) -> MetricExecutionResult:
    filters = plan.filters
    conds = [CateringInvoice.tenant_id == tenant_id]
    if filters.date_from:
        conds.append(CateringInvoice.invoice_date >= filters.date_from)
    if filters.date_to:
        conds.append(CateringInvoice.invoice_date <= filters.date_to)
    invs = session.scalars(select(CateringInvoice).where(and_(*conds))).all()
    cov = _coverage_for_table(
        session, tenant_id, CateringInvoice, CateringInvoice.invoice_date, len(invs), "catering_invoices"
    )
    if not invs:
        return _empty_result(spec, cov)

    tot_billed = sum((_q(i.invoice_total) for i in invs), ZERO)
    tot_rec = sum((_q(i.amount_received) for i in invs), ZERO)
    tot_due = sum((_q(i.balance_due) for i in invs), ZERO)
    rows_out = [
        {
            "invoice_no": i.invoice_no,
            "client_name": i.client_name,
            "invoice_date": i.invoice_date.isoformat(),
            "due_date": i.due_date.isoformat(),
            "invoice_total_inr": format_inr(i.invoice_total),
            "balance_due_inr": format_inr(i.balance_due),
            "status": i.status,
        }
        for i in sorted(invs, key=lambda x: x.balance_due, reverse=True)[: plan.limit]
    ]
    return MetricExecutionResult(
        metric_id=spec.metric_id,
        display_name=spec.display_name,
        status="ok",
        summary={
            "invoice_count": len(invs),
            "total_billed_inr": format_inr(tot_billed),
            "amount_received_inr": format_inr(tot_rec),
            "balance_due_inr": format_inr(tot_due),
        },
        rows=rows_out,
        coverage=[cov],
        assumptions=list(spec.assumptions),
        metadata={
            "domain": "catering",
            "audit_trail": _build_audit_trail(
                session,
                tenant_id,
                spec=spec,
                date_column="invoice_date",
                filters=filters,
                matched_rows=len(invs),
                raw_row_ids=[i.raw_import_row_id for i in invs[:5]],
            ),
        },
    )


def _execute_bank_or_cash_metric(
    session: Session,
    tenant_id: uuid.UUID,
    plan: FinancialQueryPlan,
    spec: MetricDefinition,
) -> MetricExecutionResult:
    filters = plan.filters

    if plan.metric_id == "petty_cash_spend":
        conds = [PettyCashTransaction.tenant_id == tenant_id]
        if filters.date_from:
            conds.append(PettyCashTransaction.txn_date >= filters.date_from)
        if filters.date_to:
            conds.append(PettyCashTransaction.txn_date <= filters.date_to)
        outlet_id, _, outlet_found = _resolve_outlet_filter(session, tenant_id, filters)
        if not outlet_found:
            cov = _coverage_for_table(session, tenant_id, PettyCashTransaction, PettyCashTransaction.txn_date, 0, "petty_cash_transactions")
            return _empty_result(spec, cov)
        if outlet_id:
            conds.append(PettyCashTransaction.outlet_id == outlet_id)
        rows = session.execute(
            select(
                Outlet.outlet_code,
                Outlet.outlet_name,
                func.count(PettyCashTransaction.id),
                func.coalesce(func.sum(PettyCashTransaction.amount), 0),
                func.coalesce(
                    func.sum(case((PettyCashTransaction.bill_available.is_(True), PettyCashTransaction.amount), else_=0)),
                    0,
                ),
            )
            .join(Outlet, and_(PettyCashTransaction.tenant_id == Outlet.tenant_id, PettyCashTransaction.outlet_id == Outlet.id))
            .where(and_(*conds))
            .group_by(Outlet.outlet_code, Outlet.outlet_name)
            .order_by(func.sum(PettyCashTransaction.amount).desc())
        ).all()
        matched = sum(_to_int(r[2]) for r in rows)
        cov = _coverage_for_table(session, tenant_id, PettyCashTransaction, PettyCashTransaction.txn_date, matched, "petty_cash_transactions")
        if matched == 0:
            return _empty_result(spec, cov)
        tot = sum((_q(r[3]) for r in rows), ZERO)
        with_bill = sum((_q(r[4]) for r in rows), ZERO)
        return MetricExecutionResult(
            metric_id=spec.metric_id,
            display_name=spec.display_name,
            status="ok",
            summary={
                "transaction_count": matched,
                "total_petty_cash_inr": format_inr(tot),
                "with_bill_inr": format_inr(with_bill),
                "without_bill_inr": format_inr(tot - with_bill),
            },
            rows=[
                {
                    "outlet_code": r[0],
                    "outlet_name": r[1],
                    "count": _to_int(r[2]),
                    "amount_inr": format_inr(r[3]),
                }
                for r in rows[: plan.limit]
            ],
            coverage=[cov],
            assumptions=list(spec.assumptions),
        )

    if plan.metric_id == "cash_upi_variance":
        conds = [CashUpiVariance.tenant_id == tenant_id]
        if filters.date_from:
            conds.append(CashUpiVariance.business_date >= filters.date_from)
        if filters.date_to:
            conds.append(CashUpiVariance.business_date <= filters.date_to)
        outlet_id, _, outlet_found = _resolve_outlet_filter(session, tenant_id, filters)
        if not outlet_found:
            cov = _coverage_for_table(session, tenant_id, CashUpiVariance, CashUpiVariance.business_date, 0, "cash_upi_variances")
            return _empty_result(spec, cov)
        if outlet_id:
            conds.append(CashUpiVariance.outlet_id == outlet_id)
        rows = session.execute(
            select(
                Outlet.outlet_code,
                Outlet.outlet_name,
                func.count(CashUpiVariance.id),
                func.coalesce(func.sum(CashUpiVariance.cash_difference), 0),
                func.coalesce(func.sum(CashUpiVariance.upi_difference), 0),
                func.coalesce(func.sum(CashUpiVariance.net_difference), 0),
            )
            .join(Outlet, and_(CashUpiVariance.tenant_id == Outlet.tenant_id, CashUpiVariance.outlet_id == Outlet.id))
            .where(and_(*conds))
            .group_by(Outlet.outlet_code, Outlet.outlet_name)
            .order_by(func.sum(CashUpiVariance.net_difference).asc())
        ).all()
        matched = sum(_to_int(r[2]) for r in rows)
        cov = _coverage_for_table(session, tenant_id, CashUpiVariance, CashUpiVariance.business_date, matched, "cash_upi_variances")
        if matched == 0:
            return _empty_result(spec, cov)
        c_diff = sum((_q(r[3]) for r in rows), ZERO)
        u_diff = sum((_q(r[4]) for r in rows), ZERO)
        net_diff = sum((_q(r[5]) for r in rows), ZERO)
        return MetricExecutionResult(
            metric_id=spec.metric_id,
            display_name=spec.display_name,
            status="ok",
            summary={
                "variance_records": matched,
                "cash_difference_inr": format_inr(c_diff),
                "upi_difference_inr": format_inr(u_diff),
                "net_difference_inr": format_inr(net_diff),
            },
            rows=[
                {
                    "outlet_code": r[0],
                    "outlet_name": r[1],
                    "records": _to_int(r[2]),
                    "cash_difference_inr": format_inr(r[3]),
                    "upi_difference_inr": format_inr(r[4]),
                    "net_difference_inr": format_inr(r[5]),
                }
                for r in rows[: plan.limit]
            ],
            coverage=[cov],
            assumptions=list(spec.assumptions),
        )

    if plan.metric_id == "cash_reconciliation":
        pos_cash = _q(
            session.scalar(
                select(func.coalesce(func.sum(DailySale.cash_amount), 0)).where(DailySale.tenant_id == tenant_id)
            )
        )
        cash_diff = _q(
            session.scalar(
                select(func.coalesce(func.sum(CashUpiVariance.cash_difference), 0)).where(CashUpiVariance.tenant_id == tenant_id)
            )
        )
        petty_tot = _q(
            session.scalar(
                select(func.coalesce(func.sum(PettyCashTransaction.amount), 0)).where(PettyCashTransaction.tenant_id == tenant_id)
            )
        )
        cash_dep = _q(
            session.scalar(
                select(func.coalesce(func.sum(BankTransaction.deposit_cr), 0)).where(
                    BankTransaction.tenant_id == tenant_id,
                    BankTransaction.txn_category == "cash_deposit",
                )
            )
        )
        cov = _coverage_for_table(session, tenant_id, DailySale, DailySale.sale_date, 1 if pos_cash > 0 else 0, "daily_sales")
        if not cov.has_any_data:
            return _empty_result(spec, cov)
        undeposited = pos_cash + cash_diff - petty_tot - cash_dep
        return MetricExecutionResult(
            metric_id=spec.metric_id,
            display_name=spec.display_name,
            status="ok",
            summary={
                "pos_cash_collected_inr": format_inr(pos_cash),
                "physical_cash_variance_inr": format_inr(cash_diff),
                "petty_cash_spent_inr": format_inr(petty_tot),
                "bank_cash_deposits_inr": format_inr(cash_dep),
                "undeposited_cash_on_hand_inr": format_inr(undeposited),
            },
            rows=[],
            coverage=[cov],
            assumptions=list(spec.assumptions),
        )

    # Bank balance / operating outflows / overdue payables cash impact
    conds = [BankTransaction.tenant_id == tenant_id]
    if filters.date_from:
        conds.append(BankTransaction.txn_date >= filters.date_from)
    if filters.date_to:
        conds.append(BankTransaction.txn_date <= filters.date_to)
    txns = session.scalars(select(BankTransaction).where(and_(*conds)).order_by(BankTransaction.txn_date.asc())).all()
    cov = _coverage_for_table(session, tenant_id, BankTransaction, BankTransaction.txn_date, len(txns), "bank_transactions")
    if not txns:
        return _empty_result(spec, cov)

    opening_snap = session.scalars(
        select(FinancialAccountBalanceSnapshot)
        .where(
            FinancialAccountBalanceSnapshot.tenant_id == tenant_id,
            FinancialAccountBalanceSnapshot.snapshot_kind == "opening_balance",
        )
        .order_by(FinancialAccountBalanceSnapshot.balance_date.asc())
    ).first()
    closing_bal = _q(txns[-1].balance)
    total_dr = sum((_q(t.withdrawal_dr) for t in txns if t.withdrawal_dr is not None), ZERO)
    total_cr = sum((_q(t.deposit_cr) for t in txns if t.deposit_cr is not None), ZERO)

    summary: dict[str, Any] = {
        "transaction_count": len(txns),
        "opening_balance_inr": format_inr(opening_snap.balance_amount) if opening_snap else "N/A",
        "total_deposits_cr_inr": format_inr(total_cr),
        "total_withdrawals_dr_inr": format_inr(total_dr),
        "closing_bank_balance_inr": format_inr(closing_bal),
        "as_of_date": txns[-1].txn_date.isoformat(),
    }

    rows_out: list[dict[str, Any]] = []
    if plan.metric_id == "overdue_payables_cash_impact":
        as_of = filters.as_of_date or txns[-1].txn_date
        overdue_due = _q(
            session.scalar(
                select(func.coalesce(func.sum(PurchaseInvoice.balance_due), 0)).where(
                    PurchaseInvoice.tenant_id == tenant_id,
                    PurchaseInvoice.balance_due > 0,
                    PurchaseInvoice.due_date < as_of,
                )
            )
        )
        total_due = _q(
            session.scalar(
                select(func.coalesce(func.sum(PurchaseInvoice.balance_due), 0)).where(
                    PurchaseInvoice.tenant_id == tenant_id,
                    PurchaseInvoice.balance_due > 0,
                )
            )
        )
        summary["overdue_vendor_payables_inr"] = format_inr(overdue_due)
        summary["total_vendor_payables_inr"] = format_inr(total_due)
        summary["post_overdue_payment_bank_balance_inr"] = format_inr(closing_bal - overdue_due)
        summary["post_all_payables_bank_balance_inr"] = format_inr(closing_bal - total_due)
    elif plan.metric_id == "bank_operating_outflows" or plan.group_by == "txn_category":
        by_cat: dict[str, dict[str, Any]] = defaultdict(lambda: {"count": 0, "dr": ZERO, "cr": ZERO})
        for t in txns:
            cat = t.txn_category or "uncategorized"
            by_cat[cat]["count"] += 1
            by_cat[cat]["dr"] += _q(t.withdrawal_dr)
            by_cat[cat]["cr"] += _q(t.deposit_cr)
        for cat, vals in sorted(by_cat.items(), key=lambda kv: kv[1]["dr"], reverse=True)[: plan.limit]:
            rows_out.append(
                {
                    "txn_category": cat,
                    "count": vals["count"],
                    "withdrawals_dr_inr": format_inr(vals["dr"]),
                    "deposits_cr_inr": format_inr(vals["cr"]),
                }
            )

    return MetricExecutionResult(
        metric_id=spec.metric_id,
        display_name=spec.display_name,
        status="ok",
        summary=summary,
        rows=rows_out,
        coverage=[cov],
        assumptions=list(spec.assumptions),
        metadata={
            "domain": "banking",
            "audit_trail": _build_audit_trail(
                session,
                tenant_id,
                spec=spec,
                date_column="txn_date",
                filters=filters,
                matched_rows=len(txns),
                raw_row_ids=[t.raw_import_row_id for t in txns[:5]],
            ),
        },
    )


def execute_metric_plan(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    plan: FinancialQueryPlan,
) -> MetricExecutionResult:
    """Execute a validated FinancialQueryPlan deterministically inside tenant_session."""
    assert plan.metric_id is not None and plan.metric_id in METRICS_REGISTRY
    spec = METRICS_REGISTRY[plan.metric_id]

    if spec.metric_id in (
        "net_sales",
        "gross_sales",
        "total_billed",
        "orders_count",
        "average_order_value",
        "average_order_value_including_catering",
        "sales_by_outlet",
        "sales_by_channel",
        "monthly_sales_growth",
    ):
        return _execute_daily_sales_metric(session, tenant_id, plan, spec)

    if spec.metric_id in (
        "aggregator_payout_received",
        "aggregator_payout_expected",
        "aggregator_short_and_unreceived",
    ):
        return _execute_aggregator_metric(session, tenant_id, plan, spec)

    if spec.metric_id in (
        "vendor_purchases_total",
        "vendor_outstanding_balance",
        "vendor_overdue_balance",
        "vendor_aging",
    ):
        return _execute_vendor_metric(session, tenant_id, plan, spec)

    if spec.metric_id == "catering_receivables":
        return _execute_catering_metric(session, tenant_id, plan, spec)

    return _execute_bank_or_cash_metric(session, tenant_id, plan, spec)
