"""Admin API endpoints for the Web CFO Overview dashboard and payment allocation review."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.analytics.query_executor import execute_metric_plan
from app.analytics.query_plan import FinancialQueryPlan, QueryFilters
from app.api.admin_imports import (
    _get_session_factory,
    resolve_tenant_id,
    verify_admin_token,
)
from app.database.tenant_context import tenant_session
from app.models import (
    BankTransaction,
    PurchaseInvoice,
    Vendor,
    VendorPaymentAllocation,
)

router = APIRouter(prefix="/admin", tags=["admin-analytics"])


class AllocationDecisionRequest(BaseModel):
    """Administrator confirmation or rejection payload for proposed vendor payment allocations."""

    decision: Literal["confirmed", "rejected"]
    note: str | None = Field(default=None, max_length=500)


def _to_float(val: Any) -> float:
    if val is None:
        return 0.0
    if isinstance(val, Decimal):
        return float(val)
    if isinstance(val, str):
        cleaned = val.replace("₹", "").replace(",", "").strip()
        if not cleaned or cleaned in ("N/A", "-", "None"):
            return 0.0
        return float(cleaned)
    return float(val)


@router.get("/analytics/overview")
def get_cfo_overview(
    request: Request,
    _admin: Annotated[str, Depends(verify_admin_token)],
    tenant_id: Annotated[uuid.UUID, Depends(resolve_tenant_id)],
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
) -> dict[str, Any]:
    """Return deterministic CFO overview KPIs, outlet/channel breakdowns, overdue vendors, and aggregator gaps."""
    session_factory: sessionmaker[Session] = _get_session_factory(request)
    filters = QueryFilters(date_from=date_from, date_to=date_to)

    with tenant_session(session_factory, tenant_id) as sess:
        sales_total = execute_metric_plan(
            sess,
            tenant_id=tenant_id,
            plan=FinancialQueryPlan(intent="metric_query", metric_id="net_sales", filters=filters),
        )
        aov = execute_metric_plan(
            sess,
            tenant_id=tenant_id,
            plan=FinancialQueryPlan(intent="metric_query", metric_id="average_order_value", filters=filters),
        )
        by_outlet = execute_metric_plan(
            sess,
            tenant_id=tenant_id,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="sales_by_outlet",
                filters=filters,
                group_by="outlet",
                sort_by="amount",
                limit=15,
            ),
        )
        by_channel = execute_metric_plan(
            sess,
            tenant_id=tenant_id,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="sales_by_channel",
                filters=filters,
                group_by="channel",
                sort_by="amount",
                limit=10,
            ),
        )
        overdue_vendors = execute_metric_plan(
            sess,
            tenant_id=tenant_id,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="vendor_overdue_balance",
                group_by="vendor",
                sort_by="overdue_amount",
                limit=10,
            ),
        )
        agg_gap = execute_metric_plan(
            sess,
            tenant_id=tenant_id,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="aggregator_short_and_unreceived",
                filters=filters,
                group_by="status",
                limit=25,
            ),
        )
        bank_bal = execute_metric_plan(
            sess,
            tenant_id=tenant_id,
            plan=FinancialQueryPlan(intent="metric_query", metric_id="bank_closing_balance"),
        )

        status_counts_rows = sess.execute(
            select(VendorPaymentAllocation.matching_status, func.count(VendorPaymentAllocation.id))
            .where(VendorPaymentAllocation.tenant_id == tenant_id)
            .group_by(VendorPaymentAllocation.matching_status)
        ).all()
        allocation_counts = {str(st): int(cnt) for st, cnt in status_counts_rows}

    sales_cov = sales_total.coverage[0] if sales_total.coverage else None

    outlet_rows = [
        {
            "outlet_code": str(r.get("outlet_code", "")),
            "outlet_name": str(r.get("outlet_name", "")),
            "net_sales": _to_float(r.get("net_sales")),
            "gross_sales": _to_float(r.get("net_sales")),
            "total_orders": int(r.get("orders_count") or 0),
        }
        for r in by_outlet.rows
    ]
    channel_rows = [
        {
            "channel": str(r.get("channel", "")),
            "net_sales": _to_float(r.get("net_sales")),
            "gross_sales": _to_float(r.get("net_sales")),
            "total_orders": int(r.get("orders_count") or 0),
        }
        for r in by_channel.rows
    ]
    vendor_rows = [
        {
            "vendor_id": str(r.get("vendor_id", "")),
            "vendor_name": str(r.get("vendor_name", "")),
            "outstanding_amount": _to_float(r.get("outstanding_inr")),
            "overdue_amount": _to_float(r.get("overdue_inr")),
            "oldest_overdue_days": int(r.get("oldest_overdue_days") or 0),
        }
        for r in overdue_vendors.rows
    ]
    agg_exception_rows = [
        {
            "outlet_name": str(r.get("outlet", "")),
            "aggregator": str(r.get("aggregator", "")),
            "expected_payout": _to_float(r.get("payout_expected_inr")),
            "received_amount": _to_float(r.get("amount_received_inr")),
            "gap_amount": _to_float(r.get("gap_amount_inr")),
            "status_bucket": str(r.get("status", "")),
        }
        for r in agg_gap.rows
        if "settlement_id" in r
    ]

    return {
        "tenant_id": str(tenant_id),
        "applied_filters": {
            "date_from": date_from.isoformat() if date_from else None,
            "date_to": date_to.isoformat() if date_to else None,
        },
        "coverage": {
            "min_date": sales_cov.min_date if sales_cov else None,
            "max_date": sales_cov.max_date if sales_cov else None,
            "daily_sales_rows": sales_cov.total_rows_in_tenant if sales_cov else 0,
        },
        "kpis": {
            "total_net_sales": _to_float(sales_total.summary.get("net_sales")),
            "total_gross_sales": _to_float(sales_total.summary.get("gross_sales")),
            "total_orders": int(sales_total.summary.get("orders_count") or 0),
            "average_order_value_excl_catering": _to_float(aov.summary.get("average_order_value")),
            "bank_closing_balance": _to_float(bank_bal.summary.get("closing_bank_balance_inr")),
            "bank_balance_as_of": bank_bal.summary.get("as_of_date"),
            "total_vendor_outstanding": _to_float(overdue_vendors.summary.get("total_outstanding_inr")),
            "total_vendor_overdue": _to_float(overdue_vendors.summary.get("total_overdue_inr")),
            "aggregator_total_gap": _to_float(agg_gap.summary.get("total_settlement_gap_inr")),
            "aggregator_short_received": _to_float(agg_gap.summary.get("short_received_gap_inr")),
            "aggregator_overdue_not_received": _to_float(agg_gap.summary.get("overdue_not_received_inr")),
            "pending_allocation_reviews": allocation_counts.get("proposed_needs_review", 0),
            "confirmed_allocations": allocation_counts.get("confirmed", 0),
        },
        "sales_by_outlet": outlet_rows,
        "sales_by_channel": channel_rows,
        "top_overdue_vendors": vendor_rows,
        "aggregator_gaps": agg_exception_rows[:12],
    }


@router.get("/reconciliation/allocations")
def list_payment_allocations(
    request: Request,
    _admin: Annotated[str, Depends(verify_admin_token)],
    tenant_id: Annotated[uuid.UUID, Depends(resolve_tenant_id)],
    status_filter: Literal["proposed_needs_review", "confirmed", "rejected", "all"] = Query(
        default="proposed_needs_review",
        alias="status",
    ),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    """List vendor payment allocations requiring admin review or already audited."""
    session_factory: sessionmaker[Session] = _get_session_factory(request)

    with tenant_session(session_factory, tenant_id) as sess:
        stmt = (
            select(VendorPaymentAllocation, BankTransaction, PurchaseInvoice, Vendor)
            .join(
                BankTransaction,
                (BankTransaction.tenant_id == VendorPaymentAllocation.tenant_id)
                & (BankTransaction.id == VendorPaymentAllocation.bank_transaction_id),
            )
            .join(
                PurchaseInvoice,
                (PurchaseInvoice.tenant_id == VendorPaymentAllocation.tenant_id)
                & (PurchaseInvoice.id == VendorPaymentAllocation.purchase_invoice_id),
            )
            .join(
                Vendor,
                (Vendor.tenant_id == PurchaseInvoice.tenant_id)
                & (Vendor.id == PurchaseInvoice.vendor_id),
            )
            .where(VendorPaymentAllocation.tenant_id == tenant_id)
        )
        if status_filter != "all":
            stmt = stmt.where(VendorPaymentAllocation.matching_status == status_filter)
        stmt = stmt.order_by(BankTransaction.txn_date.desc(), VendorPaymentAllocation.created_at.desc()).limit(limit)

        rows = sess.execute(stmt).all()
        items = [
            {
                "allocation_id": str(alloc.id),
                "matching_status": alloc.matching_status,
                "matching_method": alloc.matching_method,
                "allocated_amount": _to_float(alloc.allocated_amount),
                "evidence": alloc.evidence or {},
                "confirmed_by": alloc.confirmed_by,
                "confirmed_at": alloc.confirmed_at.isoformat() if alloc.confirmed_at else None,
                "bank_transaction": {
                    "id": str(bank.id),
                    "txn_date": bank.txn_date.isoformat(),
                    "ref_no": bank.ref_no,
                    "narration": bank.narration,
                    "withdrawal_dr": _to_float(bank.withdrawal_dr),
                },
                "purchase_invoice": {
                    "id": str(inv.id),
                    "vendor_id": vendor.vendor_id,
                    "vendor_name": vendor.vendor_name,
                    "vendor_invoice_no": inv.vendor_invoice_no,
                    "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
                    "due_date": inv.due_date.isoformat(),
                    "invoice_total": _to_float(inv.invoice_total),
                    "balance_due": _to_float(inv.balance_due),
                    "payment_status": inv.payment_status,
                },
            }
            for alloc, bank, inv, vendor in rows
        ]

    return {
        "tenant_id": str(tenant_id),
        "status_filter": status_filter,
        "count": len(items),
        "items": items,
    }


@router.post("/reconciliation/allocations/{allocation_id}/decision")
def decide_payment_allocation(
    allocation_id: str,
    body: AllocationDecisionRequest,
    request: Request,
    _admin: Annotated[str, Depends(verify_admin_token)],
    tenant_id: Annotated[uuid.UUID, Depends(resolve_tenant_id)],
) -> dict[str, Any]:
    """Confirm or reject a proposed vendor payment allocation without issuing any DELETE."""
    try:
        alloc_uuid = uuid.UUID(allocation_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid allocation UUID.") from exc

    session_factory: sessionmaker[Session] = _get_session_factory(request)
    now = datetime.now(timezone.utc)

    with tenant_session(session_factory, tenant_id) as sess:
        alloc = sess.scalars(
            select(VendorPaymentAllocation).where(
                VendorPaymentAllocation.tenant_id == tenant_id,
                VendorPaymentAllocation.id == alloc_uuid,
            )
        ).first()
        if alloc is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Vendor payment allocation not found for this tenant.",
            )

        alloc.matching_status = body.decision
        alloc.confirmed_by = "admin_ui"
        alloc.confirmed_at = now
        if body.note and body.note.strip():
            ev = dict(alloc.evidence or {})
            ev["decision_note"] = body.note.strip()
            alloc.evidence = ev

        return {
            "allocation_id": str(alloc.id),
            "matching_status": alloc.matching_status,
            "confirmed_by": alloc.confirmed_by,
            "confirmed_at": now.isoformat(),
        }
