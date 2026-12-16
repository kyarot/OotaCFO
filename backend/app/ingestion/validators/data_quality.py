"""Data quality warnings and audit findings that do not automatically quarantine rows."""

from __future__ import annotations

from collections import Counter
from datetime import date
from decimal import Decimal
from typing import Any

from app.ingestion.dataset_detector import DatasetKind
from app.ingestion.validators.models import ValidationFinding


def collect_data_quality_findings(
    *,
    normalized_by_kind: dict[DatasetKind, list[dict[str, Any]]],
    vendors_by_id: dict[str, dict[str, Any]],
) -> list[ValidationFinding]:
    """Produce WARNING / INFO audit findings per Phase 2A data quality observations."""
    findings: list[ValidationFinding] = []

    # 1. Purchase invoices: vendor name variations, missing GSTIN on registered vendors, missing payment ref
    for p in normalized_by_kind.get(DatasetKind.PURCHASE_INVOICES, []):
        row_num = p.get("_source_row_number")
        vid = p.get("vendor_id")
        vendor = vendors_by_id.get(vid or "")
        if vendor and p.get("vendor_name_as_on_bill") != vendor.get("vendor_name"):
            findings.append(
                ValidationFinding(
                    severity="INFO",
                    error_code="vendor_bill_name_differs_from_master",
                    source_sheet="Purchase invoices",
                    source_row_number=row_num,
                    field_name="vendor_name_as_on_bill",
                    description=(
                        f"Bill name '{p.get('vendor_name_as_on_bill')}' differs from Vendors master "
                        f"'{vendor.get('vendor_name')}' (joined safely on Vendor ID '{vid}')."
                    ),
                    raw_value=p.get("vendor_name_as_on_bill"),
                )
            )

        gstin_status = p.get("gstin_resolution_status")
        if gstin_status == "master_reference_only":
            tax_amt = (p.get("cgst") or Decimal("0")) + (p.get("sgst") or Decimal("0")) + (p.get("igst") or Decimal("0"))
            findings.append(
                ValidationFinding(
                    severity="WARNING",
                    error_code="missing_invoice_gstin_registered_vendor",
                    source_sheet="Purchase invoices",
                    source_row_number=row_num,
                    field_name="raw_vendor_gstin",
                    description=(
                        f"Invoice '{p.get('vendor_invoice_no')}' has blank Vendor GSTIN while master vendor "
                        f"'{vid}' has GSTIN '{p.get('master_reference_gstin')}' (tax={tax_amt:.2f}; master GSTIN stored as reference only)."
                    ),
                )
            )
        elif gstin_status == "conflict":
            findings.append(
                ValidationFinding(
                    severity="WARNING",
                    error_code="invoice_gstin_conflicts_with_master",
                    source_sheet="Purchase invoices",
                    source_row_number=row_num,
                    field_name="raw_vendor_gstin",
                    description=f"Invoice GSTIN '{p.get('raw_vendor_gstin')}' conflicts with master '{p.get('master_reference_gstin')}'.",
                    raw_value=p.get("raw_vendor_gstin"),
                )
            )

        if p.get("payment_status") in ("Paid", "Part paid") and not p.get("source_payment_ref"):
            findings.append(
                ValidationFinding(
                    severity="WARNING",
                    error_code="paid_invoice_missing_payment_ref",
                    source_sheet="Purchase invoices",
                    source_row_number=row_num,
                    field_name="source_payment_ref",
                    description=f"Paid/Part-paid invoice '{p.get('vendor_invoice_no')}' has blank Payment ref (needs bank allocation review).",
                )
            )

        if p.get("date_parsing_rule") == "strptime:%d/%m/%y":
            findings.append(
                ValidationFinding(
                    severity="INFO",
                    error_code="purchase_slash_date_normalized_ddmmyy",
                    source_sheet="Purchase invoices",
                    source_row_number=row_num,
                    field_name="invoice_date",
                    description=f"Slash date '{p.get('raw_invoice_date')}' normalized via DD/MM/YY and verified against Due date & Credit days.",
                    raw_value=p.get("raw_invoice_date"),
                )
            )

    # 2. Catering invoices out-of-period dates (> Nov 30, 2026)
    for c in normalized_by_kind.get(DatasetKind.CATERING_INVOICES, []):
        if c.get("invoice_date") and c["invoice_date"] > date(2026, 11, 30):
            findings.append(
                ValidationFinding(
                    severity="INFO",
                    error_code="out_of_period_invoice_date",
                    source_sheet="Catering invoices",
                    source_row_number=c.get("_source_row_number"),
                    field_name="invoice_date",
                    description=f"Catering invoice {c.get('invoice_no')} has invoice_date={c['invoice_date']} after 2026-11-30.",
                    raw_value=str(c["invoice_date"]),
                )
            )

    # 3. Petty cash missing supporting bill, missing paid_to, outlet code mix, duplicate fingerprint
    fp_counts = Counter(
        r.get("duplicate_fingerprint")
        for r in normalized_by_kind.get(DatasetKind.PETTY_CASH, [])
        if r.get("duplicate_fingerprint")
    )
    for pc in normalized_by_kind.get(DatasetKind.PETTY_CASH, []):
        row_num = pc.get("_source_row_number")
        if not pc.get("bill_available"):
            findings.append(
                ValidationFinding(
                    severity="WARNING",
                    error_code="petty_cash_missing_bill",
                    source_sheet="Petty cash",
                    source_row_number=row_num,
                    field_name="bill_available",
                    description=f"Petty cash '{pc.get('item')}' (INR {pc.get('amount')}) lacks supporting bill.",
                )
            )
        if not pc.get("paid_to"):
            findings.append(
                ValidationFinding(
                    severity="INFO",
                    error_code="petty_cash_missing_paid_to",
                    source_sheet="Petty cash",
                    source_row_number=row_num,
                    field_name="paid_to",
                    description=f"Petty cash '{pc.get('item')}' has blank Paid to field.",
                )
            )
        fp = pc.get("duplicate_fingerprint")
        if fp and fp_counts[fp] > 1:
            findings.append(
                ValidationFinding(
                    severity="WARNING",
                    error_code="petty_cash_potential_duplicate_fingerprint",
                    source_sheet="Petty cash",
                    source_row_number=row_num,
                    field_name="duplicate_fingerprint",
                    description=f"Multiple petty cash entries share fingerprint (same date, outlet, item, amount, cashier).",
                )
            )

    # 4. Cash-UPI variance missing remarks & outlet spelling normalizations
    for cu in normalized_by_kind.get(DatasetKind.CASH_UPI_VARIANCE, []):
        row_num = cu.get("_source_row_number")
        if not cu.get("cashier_remarks"):
            findings.append(
                ValidationFinding(
                    severity="WARNING",
                    error_code="cash_upi_missing_remarks",
                    source_sheet="Cash-UPI variance",
                    source_row_number=row_num,
                    field_name="cashier_remarks",
                    description="Cash-UPI variance row has blank Cashier remarks.",
                )
            )
        for tr in cu.get("_transforms", []):
            if tr.startswith("mapped_outlet_alias:"):
                findings.append(
                    ValidationFinding(
                        severity="INFO",
                        error_code="outlet_spelling_normalized",
                        source_sheet="Cash-UPI variance",
                        source_row_number=row_num,
                        field_name="outlet_raw",
                        description=f"Normalized outlet alias ({tr}).",
                        raw_value=cu.get("outlet_raw"),
                    )
                )

    return findings
