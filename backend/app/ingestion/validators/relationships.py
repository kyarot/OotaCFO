"""Cross-sheet relationship & reconciliation verification checks."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from app.ingestion.dataset_detector import DatasetKind
from app.ingestion.normalizer import OutletLookupIndex, parse_decimal
from app.ingestion.validators.models import ValidationFinding


def validate_cross_sheet_relationships(
    *,
    normalized_by_kind: dict[DatasetKind, list[dict[str, Any]]],
    snapshots_by_kind: dict[DatasetKind, list[dict[str, Any]]],
    outlet_index: OutletLookupIndex,
    vendors_by_id: dict[str, dict[str, Any]],
) -> tuple[list[ValidationFinding], dict[str, Any]]:
    """Verify foreign keys, settlement windows, bank matches, and summary snapshots."""
    findings: list[ValidationFinding] = []
    recon_summary: dict[str, Any] = {}

    daily_sales = normalized_by_kind.get(DatasetKind.DAILY_SALES, [])
    catering = normalized_by_kind.get(DatasetKind.CATERING_INVOICES, [])
    agg_payouts = normalized_by_kind.get(DatasetKind.AGGREGATOR_PAYOUTS, [])
    purchases = normalized_by_kind.get(DatasetKind.PURCHASE_INVOICES, [])
    cash_upi = normalized_by_kind.get(DatasetKind.CASH_UPI_VARIANCE, [])
    bank_txns = normalized_by_kind.get(DatasetKind.BANK_STATEMENT, [])

    # 1. Catering invoices <-> Daily sales (Channel='Catering')
    if catering and daily_sales:
        ds_catering = {
            (r["sale_date"], r["outlet_code"]): r["net_sales"]
            for r in daily_sales
            if r.get("channel") == "Catering"
        }
        matched_catering = 0
        for c in catering:
            key = (c.get("event_date"), c.get("outlet_code"))
            ds_net = ds_catering.get(key)
            if ds_net is None:
                findings.append(
                    ValidationFinding(
                        severity="WARNING",
                        error_code="catering_missing_pos_counterpart",
                        source_sheet="Catering invoices",
                        source_row_number=c.get("_source_row_number"),
                        field_name="event_date",
                        description=f"Catering invoice {c.get('invoice_no')} has no matching Daily sales Catering row for {key}.",
                    )
                )
            elif abs(ds_net - c["net_amount"]) > Decimal("0.01"):
                findings.append(
                    ValidationFinding(
                        severity="ERROR",
                        error_code="catering_pos_amount_mismatch",
                        source_sheet="Catering invoices",
                        source_row_number=c.get("_source_row_number"),
                        field_name="net_amount",
                        description=f"Catering invoice {c.get('invoice_no')} Net ({c['net_amount']}) != Daily sales ({ds_net}).",
                    )
                )
            else:
                matched_catering += 1
        recon_summary["catering_vs_daily_sales"] = {
            "catering_rows": len(catering),
            "daily_sales_catering_rows": len(ds_catering),
            "matched_exact": matched_catering,
        }

    # 2. Aggregator payouts <-> Daily sales settlement window & Bank statement UTR
    if agg_payouts:
        bank_by_utr = {
            b["extracted_utr"]: b
            for b in bank_txns
            if b.get("extracted_utr") and not b.get("_is_opening_balance")
        }
        utr_matched = 0
        max_settled_date: date | None = None

        for a in agg_payouts:
            row_num = a.get("_source_row_number")
            p_to = a.get("period_to")
            if p_to and (max_settled_date is None or p_to > max_settled_date):
                max_settled_date = p_to

            if a.get("outlet_code") is None:
                findings.append(
                    ValidationFinding(
                        severity="ERROR",
                        error_code="aggregator_unknown_restaurant_id",
                        source_sheet="Aggregator payouts",
                        source_row_number=row_num,
                        field_name="restaurant_id",
                        description=f"Restaurant ID '{a.get('restaurant_id')}' ({a.get('aggregator')}) could not be mapped to Outlets.",
                        raw_value=a.get("restaurant_id"),
                    )
                )

            if daily_sales:
                ds_slice = [
                    d
                    for d in daily_sales
                    if d.get("outlet_code") == a.get("outlet_code")
                    and d.get("channel") == a.get("aggregator")
                    and a.get("period_from") <= d.get("sale_date") <= a.get("period_to")
                ]
                ds_net_sum = sum((d["net_sales"] for d in ds_slice), Decimal("0.00"))
                if abs(ds_net_sum - a["net_order_value"]) > Decimal("0.02"):
                    findings.append(
                        ValidationFinding(
                            severity="ERROR",
                            error_code="aggregator_window_sales_mismatch",
                            source_sheet="Aggregator payouts",
                            source_row_number=row_num,
                            field_name="net_order_value",
                            description=(
                                f"Settlement {a.get('settlement_id')} net_order_value ({a['net_order_value']}) != "
                                f"Daily sales sum ({ds_net_sum}) for {a.get('period_from')}..{a.get('period_to')}."
                            ),
                        )
                    )

            utr = a.get("utr")
            if utr and bank_txns:
                b_match = bank_by_utr.get(utr)
                if b_match is None:
                    findings.append(
                        ValidationFinding(
                            severity="ERROR",
                            error_code="aggregator_utr_not_found_in_bank",
                            source_sheet="Aggregator payouts",
                            source_row_number=row_num,
                            field_name="utr",
                            description=f"Settlement UTR '{utr}' not found in Bank statement narrations.",
                            raw_value=utr,
                        )
                    )
                elif a.get("amount_received") is not None and b_match.get("deposit_cr") is not None:
                    if abs(a["amount_received"] - b_match["deposit_cr"]) > Decimal("0.01"):
                        findings.append(
                            ValidationFinding(
                                severity="ERROR",
                                error_code="aggregator_bank_amount_mismatch",
                                source_sheet="Aggregator payouts",
                                source_row_number=row_num,
                                field_name="amount_received",
                                description=f"UTR '{utr}' amount_received ({a['amount_received']}) != Bank Cr ({b_match['deposit_cr']}).",
                            )
                        )
                    else:
                        utr_matched += 1

        unbilled_pos_rows = [
            d
            for d in daily_sales
            if d.get("channel") in ("Swiggy", "Zomato") and max_settled_date and d.get("sale_date") > max_settled_date
        ]
        if unbilled_pos_rows:
            unbilled_dates = sorted({d["sale_date"].isoformat() for d in unbilled_pos_rows})
            findings.append(
                ValidationFinding(
                    severity="INFO",
                    error_code="aggregator_unsettled_cutoff_lag",
                    source_sheet="Daily sales",
                    source_row_number=None,
                    field_name="sale_date",
                    description=(
                        f"{len(unbilled_pos_rows)} aggregator POS rows on {unbilled_dates} fall after latest settlement "
                        f"period_to ({max_settled_date}) and are expected unbilled lag (not missing payouts)."
                    ),
                )
            )
        recon_summary["aggregator_vs_bank_and_pos"] = {
            "settlement_rows": len(agg_payouts),
            "utr_bank_matched": utr_matched,
            "max_settled_date": max_settled_date.isoformat() if max_settled_date else None,
            "unbilled_pos_rows_after_cutoff": len(unbilled_pos_rows),
        }

    # 3. Purchase invoices <-> Vendors, CostCenters, Bank statement Payment ref, and Vendor payables snapshot
    if purchases:
        bank_by_ref = {
            b["ref_no"]: b for b in bank_txns if b.get("ref_no") and not b.get("_is_opening_balance")
        }
        ref_matched = 0
        for p in purchases:
            row_num = p.get("_source_row_number")
            if vendors_by_id and p.get("vendor_id") not in vendors_by_id:
                findings.append(
                    ValidationFinding(
                        severity="ERROR",
                        error_code="purchase_unknown_vendor_id",
                        source_sheet="Purchase invoices",
                        source_row_number=row_num,
                        field_name="vendor_id",
                        description=f"Vendor ID '{p.get('vendor_id')}' does not exist in Vendors master.",
                        raw_value=p.get("vendor_id"),
                    )
                )
            if p.get("cost_center_code") is None:
                findings.append(
                    ValidationFinding(
                        severity="ERROR",
                        error_code="purchase_unknown_cost_center",
                        source_sheet="Purchase invoices",
                        source_row_number=row_num,
                        field_name="bill_to_raw",
                        description=f"Bill to '{p.get('bill_to_raw')}' could not be resolved to Outlets/CostCenters.",
                        raw_value=p.get("bill_to_raw"),
                    )
                )
            pref = p.get("source_payment_ref")
            if pref and bank_txns:
                if pref not in bank_by_ref:
                    findings.append(
                        ValidationFinding(
                            severity="ERROR",
                            error_code="purchase_payment_ref_missing_in_bank",
                            source_sheet="Purchase invoices",
                            source_row_number=row_num,
                            field_name="source_payment_ref",
                            description=f"Payment ref '{pref}' not found in Bank statement.Ref no.",
                            raw_value=pref,
                        )
                    )
                else:
                    ref_matched += 1

        # Cross-check Vendor payables derived snapshot if present
        vp_snaps = snapshots_by_kind.get(DatasetKind.VENDOR_PAYABLES, [])
        if vp_snaps:
            by_vendor_calc: dict[str, dict[str, Decimal]] = defaultdict(
                lambda: {"invoiced": Decimal("0.00"), "paid": Decimal("0.00"), "outstanding": Decimal("0.00"), "count": Decimal("0")}
            )
            for p in purchases:
                vid = p["vendor_id"]
                by_vendor_calc[vid]["invoiced"] += p["invoice_total"]
                by_vendor_calc[vid]["paid"] += p["amount_paid"]
                by_vendor_calc[vid]["outstanding"] += p["balance_due"]
                by_vendor_calc[vid]["count"] += Decimal("1")

            vp_mismatches = 0
            for snap in vp_snaps:
                if snap.get("snapshot_type") != "vendor_payables_line":
                    continue
                vid = snap["entity_key"]
                mp = snap["metrics_payload"]
                snap_out, _ = parse_decimal(mp.get("Outstanding"))
                calc_out = by_vendor_calc[vid]["outstanding"]
                if snap_out is not None and abs(snap_out - calc_out) > Decimal("0.02"):
                    vp_mismatches += 1
                    findings.append(
                        ValidationFinding(
                            severity="ERROR",
                            error_code="vendor_payables_snapshot_mismatch",
                            source_sheet="Vendor payables",
                            source_row_number=snap.get("source_row_number"),
                            field_name="Outstanding",
                            description=f"Vendor {vid} snapshot Outstanding ({snap_out}) != Purchase invoices sum ({calc_out}).",
                        )
                    )
            recon_summary["vendor_payables_snapshot_check"] = {
                "snapshot_vendors": sum(1 for s in vp_snaps if s.get("snapshot_type") == "vendor_payables_line"),
                "mismatches": vp_mismatches,
            }
        recon_summary["purchase_payment_refs"] = {"matched_in_bank": ref_matched}

    # 4. Cash-UPI variance <-> Daily sales (Dine-in + Takeaway)
    if cash_upi and daily_sales:
        pos_cash_upi: dict[tuple[date, str], tuple[Decimal, Decimal]] = defaultdict(
            lambda: (Decimal("0.00"), Decimal("0.00"))
        )
        for d in daily_sales:
            if d.get("channel") in ("Dine-in", "Takeaway"):
                k = (d["sale_date"], d["outlet_code"])
                c_prev, u_prev = pos_cash_upi[k]
                pos_cash_upi[k] = (c_prev + d["cash_amount"], u_prev + d["upi_amount"])

        cu_matched = 0
        for row in cash_upi:
            key = (row.get("business_date"), row.get("outlet_code"))
            if key in pos_cash_upi:
                exp_c, exp_u = pos_cash_upi[key]
                if abs(exp_c - row["cash_per_pos"]) > Decimal("0.02") or abs(exp_u - row["upi_per_pos"]) > Decimal("0.02"):
                    findings.append(
                        ValidationFinding(
                            severity="ERROR",
                            error_code="cash_upi_pos_mismatch",
                            source_sheet="Cash-UPI variance",
                            source_row_number=row.get("_source_row_number"),
                            field_name="cash_per_pos",
                            description=f"Cash-UPI POS totals for {key} do not match Daily sales.",
                        )
                    )
                else:
                    cu_matched += 1
        recon_summary["cash_upi_vs_daily_sales"] = {"rows": len(cash_upi), "matched_exact": cu_matched}

    return findings, recon_summary
