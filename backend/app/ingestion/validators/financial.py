"""Deterministic Decimal financial arithmetic validation per dataset."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.ingestion.dataset_detector import DatasetKind
from app.ingestion.validators.models import ValidationFinding

TOLERANCE = Decimal("0.02")
EXACT_TOLERANCE = Decimal("0.01")
QUANT_2 = Decimal("0.01")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(QUANT_2, rounding=ROUND_HALF_UP)


def _check_diff(
    findings: list[ValidationFinding],
    *,
    expected: Decimal,
    actual: Decimal | None,
    tolerance: Decimal,
    error_code: str,
    source_sheet: str,
    row_number: int | None,
    field_name: str,
    description: str,
) -> None:
    if actual is None:
        return
    diff = abs(expected - actual)
    if diff > tolerance:
        findings.append(
            ValidationFinding(
                severity="ERROR",
                error_code=error_code,
                source_sheet=source_sheet,
                source_row_number=row_number,
                field_name=field_name,
                description=f"{description} (expected={expected:.2f}, actual={actual:.2f}, diff={diff:.2f}).",
                raw_value=str(actual),
            )
        )


def validate_financial_records(
    kind: DatasetKind,
    records: list[dict[str, Any]],
    *,
    source_sheet: str,
) -> list[ValidationFinding]:
    """Verify deterministic workbook financial formulas with Decimal precision."""
    findings: list[ValidationFinding] = []

    if kind == DatasetKind.DAILY_SALES:
        for r in records:
            row_num = r.get("_source_row_number")
            gross = r.get("gross_sales")
            disc = r.get("discounts")
            loy = r.get("loyalty_redeemed")
            net = r.get("net_sales")
            gst = r.get("gst_amount")
            total = r.get("total_billed")
            if None not in (gross, disc, loy, net):
                _check_diff(
                    findings,
                    expected=gross - disc - loy,
                    actual=net,
                    tolerance=EXACT_TOLERANCE,
                    error_code="daily_sales_net_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="net_sales",
                    description="Net sales != Gross sales - Discounts - Loyalty redeemed",
                )
            if None not in (net, gst):
                _check_diff(
                    findings,
                    expected=_q2(net * Decimal("0.05")),
                    actual=gst,
                    tolerance=TOLERANCE,
                    error_code="daily_sales_gst_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="gst_amount",
                    description="GST @5% != 5% of Net sales",
                )
            if None not in (net, gst, total):
                _check_diff(
                    findings,
                    expected=net + gst,
                    actual=total,
                    tolerance=EXACT_TOLERANCE,
                    error_code="daily_sales_total_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="total_billed",
                    description="Total billed != Net sales + GST",
                )
            tenders = [r.get("cash_amount"), r.get("upi_amount"), r.get("card_amount"), r.get("credit_or_aggregator_amount")]
            if total is not None and all(t is not None for t in tenders):
                _check_diff(
                    findings,
                    expected=sum(tenders, Decimal("0.00")),
                    actual=total,
                    tolerance=EXACT_TOLERANCE,
                    error_code="daily_sales_tender_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="total_billed",
                    description="Tender sum (Cash+UPI+Card+Credit/Aggregator) != Total billed",
                )

    elif kind == DatasetKind.CATERING_INVOICES:
        for r in records:
            row_num = r.get("_source_row_number")
            pax = r.get("pax")
            rate = r.get("rate_per_plate")
            gross = r.get("gross_amount")
            disc = r.get("discount_amount")
            net = r.get("net_amount")
            gst = r.get("gst_amount")
            total = r.get("invoice_total")
            rec = r.get("amount_received")
            bal = r.get("balance_due")
            if None not in (pax, rate, gross):
                _check_diff(
                    findings,
                    expected=_q2(Decimal(pax) * rate),
                    actual=gross,
                    tolerance=EXACT_TOLERANCE,
                    error_code="catering_gross_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="gross_amount",
                    description="Catering Gross != Pax * Rate per plate",
                )
            if None not in (gross, disc, net):
                _check_diff(
                    findings,
                    expected=gross - disc,
                    actual=net,
                    tolerance=EXACT_TOLERANCE,
                    error_code="catering_net_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="net_amount",
                    description="Catering Net != Gross - Discount",
                )
            if None not in (net, gst):
                _check_diff(
                    findings,
                    expected=_q2(net * Decimal("0.05")),
                    actual=gst,
                    tolerance=TOLERANCE,
                    error_code="catering_gst_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="gst_amount",
                    description="Catering GST != 5% of Net",
                )
            if None not in (net, gst, total):
                _check_diff(
                    findings,
                    expected=net + gst,
                    actual=total,
                    tolerance=EXACT_TOLERANCE,
                    error_code="catering_total_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="invoice_total",
                    description="Catering Invoice total != Net + GST",
                )
            if None not in (total, rec, bal):
                _check_diff(
                    findings,
                    expected=total - rec,
                    actual=bal,
                    tolerance=EXACT_TOLERANCE,
                    error_code="catering_balance_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="balance_due",
                    description="Catering Balance != Invoice total - Amount received",
                )
            inv_dt = r.get("invoice_date")
            due_dt = r.get("due_date")
            cdays = r.get("credit_days")
            if inv_dt is not None and due_dt is not None and cdays is not None:
                if (due_dt - inv_dt).days != cdays:
                    findings.append(
                        ValidationFinding(
                            severity="ERROR",
                            error_code="catering_due_date_mismatch",
                            source_sheet=source_sheet,
                            source_row_number=row_num,
                            field_name="due_date",
                            description=f"Due date - Invoice date = {(due_dt - inv_dt).days}, expected credit_days={cdays}.",
                            raw_value=str(due_dt),
                        )
                    )

    elif kind == DatasetKind.AGGREGATOR_PAYOUTS:
        for r in records:
            row_num = r.get("_source_row_number")
            net = r.get("net_order_value")
            comm = r.get("commission")
            gst_c = r.get("gst_on_commission")
            pen = r.get("penalties")
            ads = r.get("ads_promotions")
            tds = r.get("tds_194o")
            exp = r.get("payout_expected")
            rec = r.get("amount_received")
            diff_val = r.get("difference")
            if None not in (net, comm, gst_c, pen, ads, tds, exp):
                _check_diff(
                    findings,
                    expected=net - comm - gst_c - pen - ads - tds,
                    actual=exp,
                    tolerance=EXACT_TOLERANCE,
                    error_code="aggregator_payout_expected_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="payout_expected",
                    description="Payout expected != Net order value - Commission - GST on commission - Penalties - Ads - TDS 194-O",
                )
            if None not in (comm, gst_c):
                _check_diff(
                    findings,
                    expected=_q2(comm * Decimal("0.18")),
                    actual=gst_c,
                    tolerance=TOLERANCE,
                    error_code="aggregator_gst_commission_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="gst_on_commission",
                    description="GST on commission != 18% of Commission",
                )
            if None not in (net, tds):
                _check_diff(
                    findings,
                    expected=_q2(net * Decimal("0.001")),
                    actual=tds,
                    tolerance=TOLERANCE,
                    error_code="aggregator_tds_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="tds_194o",
                    description="TDS 194-O != 0.10% of Net order value",
                )
            if None not in (exp, rec, diff_val):
                _check_diff(
                    findings,
                    expected=rec - exp,
                    actual=diff_val,
                    tolerance=EXACT_TOLERANCE,
                    error_code="aggregator_difference_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="difference",
                    description="Aggregator Difference != Amount received - Payout expected",
                )

    elif kind == DatasetKind.PURCHASE_INVOICES:
        for r in records:
            row_num = r.get("_source_row_number")
            taxable = r.get("taxable_value")
            rate = r.get("gst_rate")
            cgst = r.get("cgst")
            sgst = r.get("sgst")
            igst = r.get("igst")
            total = r.get("invoice_total")
            paid = r.get("amount_paid")
            bal = r.get("balance_due")
            if None not in (taxable, cgst, sgst, igst, total):
                _check_diff(
                    findings,
                    expected=taxable + cgst + sgst + igst,
                    actual=total,
                    tolerance=EXACT_TOLERANCE,
                    error_code="purchase_total_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="invoice_total",
                    description="Invoice total != Taxable value + CGST + SGST + IGST",
                )
            if None not in (taxable, rate, cgst, sgst, igst):
                _check_diff(
                    findings,
                    expected=_q2(taxable * rate),
                    actual=cgst + sgst + igst,
                    tolerance=Decimal("0.05"),
                    error_code="purchase_gst_rate_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="gst_rate",
                    description="CGST + SGST + IGST does not match Taxable value * GST rate",
                )
            if None not in (total, paid, bal):
                _check_diff(
                    findings,
                    expected=total - paid,
                    actual=bal,
                    tolerance=EXACT_TOLERANCE,
                    error_code="purchase_balance_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="balance_due",
                    description="Balance due != Invoice total - Amount paid",
                )

    elif kind == DatasetKind.CASH_UPI_VARIANCE:
        for r in records:
            row_num = r.get("_source_row_number")
            c_pos = r.get("cash_per_pos")
            u_pos = r.get("upi_per_pos")
            c_cnt = r.get("cash_counted")
            u_app = r.get("upi_per_app_report")
            c_diff = r.get("cash_difference")
            u_diff = r.get("upi_difference")
            n_diff = r.get("net_difference")
            if None not in (c_cnt, c_pos, c_diff):
                _check_diff(
                    findings,
                    expected=c_cnt - c_pos,
                    actual=c_diff,
                    tolerance=EXACT_TOLERANCE,
                    error_code="cash_diff_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="cash_difference",
                    description="Cash difference != Cash counted - Cash as per POS",
                )
            if None not in (u_app, u_pos, u_diff):
                _check_diff(
                    findings,
                    expected=u_app - u_pos,
                    actual=u_diff,
                    tolerance=EXACT_TOLERANCE,
                    error_code="upi_diff_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="upi_difference",
                    description="UPI difference != UPI app report - UPI as per POS",
                )
            if None not in (c_diff, u_diff, n_diff):
                _check_diff(
                    findings,
                    expected=c_diff + u_diff,
                    actual=n_diff,
                    tolerance=EXACT_TOLERANCE,
                    error_code="net_diff_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="net_difference",
                    description="Net difference != Cash difference + UPI difference",
                )

    elif kind == DatasetKind.BANK_STATEMENT:
        prev_balance: Decimal | None = None
        seen_refs: set[str] = set()
        for r in records:
            row_num = r.get("_source_row_number")
            dr = r.get("withdrawal_dr")
            cr = r.get("deposit_cr")
            bal = r.get("balance")
            ref_no = r.get("ref_no")
            if r.get("_is_opening_balance"):
                prev_balance = bal
                continue
            if dr is not None and cr is not None:
                findings.append(
                    ValidationFinding(
                        severity="ERROR",
                        error_code="bank_double_sided_entry",
                        source_sheet=source_sheet,
                        source_row_number=row_num,
                        field_name="withdrawal_dr",
                        description="Bank row contains both Withdrawal (Dr) and Deposit (Cr).",
                    )
                )
            if prev_balance is not None and bal is not None:
                expected_bal = prev_balance - (dr or Decimal("0.00")) + (cr or Decimal("0.00"))
                _check_diff(
                    findings,
                    expected=expected_bal,
                    actual=bal,
                    tolerance=EXACT_TOLERANCE,
                    error_code="bank_running_balance_mismatch",
                    source_sheet=source_sheet,
                    row_number=row_num,
                    field_name="balance",
                    description="Bank running balance != prev_balance - Dr + Cr",
                )
            prev_balance = bal
            if ref_no:
                if ref_no in seen_refs:
                    findings.append(
                        ValidationFinding(
                            severity="ERROR",
                            error_code="bank_duplicate_ref_no",
                            source_sheet=source_sheet,
                            source_row_number=row_num,
                            field_name="ref_no",
                            description=f"Duplicate bank Ref no '{ref_no}' within statement.",
                            raw_value=ref_no,
                        )
                    )
                seen_refs.add(ref_no)

    return findings
