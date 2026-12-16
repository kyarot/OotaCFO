"""Pandera schema for normalized Purchase invoices records."""

from __future__ import annotations

import pandera.pandas as pa

from app.ingestion.schemas._helpers import (
    check_date,
    check_decimal_ge_zero,
    check_non_empty_str,
    check_optional_date,
)

PURCHASE_INVOICES_SCHEMA = pa.DataFrameSchema(
    {
        "vendor_invoice_no": pa.Column(checks=[check_non_empty_str("vendor_invoice_no_required")]),
        "normalized_vendor_invoice_no": pa.Column(
            checks=[check_non_empty_str("norm_invoice_no_required")]
        ),
        "raw_invoice_date": pa.Column(checks=[check_non_empty_str("raw_invoice_date_required")]),
        "invoice_date": pa.Column(nullable=True, checks=[check_optional_date("invoice_date_valid")]),
        "date_parsing_rule": pa.Column(checks=[check_non_empty_str("date_parsing_rule_required")]),
        "date_validation_status": pa.Column(
            checks=[
                pa.Check.isin(["valid", "valid_with_credit_days_match", "quarantined_mismatch", "invalid"])
            ],
        ),
        "vendor_id": pa.Column(checks=[check_non_empty_str("vendor_id_required")]),
        "vendor_name_as_on_bill": pa.Column(checks=[check_non_empty_str("bill_vendor_name_required")]),
        "gstin_resolution_status": pa.Column(
            checks=[pa.Check.isin(["source_provided", "master_reference_only", "missing", "conflict"])],
        ),
        "bill_to_raw": pa.Column(checks=[check_non_empty_str("bill_to_required")]),
        "category": pa.Column(checks=[check_non_empty_str("category_required")]),
        "taxable_value": pa.Column(checks=[check_decimal_ge_zero("taxable_non_negative")]),
        "gst_rate": pa.Column(checks=[check_decimal_ge_zero("gst_rate_non_negative")]),
        "cgst": pa.Column(checks=[check_decimal_ge_zero("cgst_non_negative")]),
        "sgst": pa.Column(checks=[check_decimal_ge_zero("sgst_non_negative")]),
        "igst": pa.Column(checks=[check_decimal_ge_zero("igst_non_negative")]),
        "invoice_total": pa.Column(checks=[check_decimal_ge_zero("invoice_total_non_negative")]),
        "due_date": pa.Column(checks=[check_date("due_date_valid")]),
        "amount_paid": pa.Column(checks=[check_decimal_ge_zero("amount_paid_non_negative")]),
        "balance_due": pa.Column(checks=[check_decimal_ge_zero("balance_due_non_negative")]),
        "payment_status": pa.Column(
            checks=[pa.Check.isin(["Paid", "Unpaid", "Part paid"])],
        ),
    },
    strict=False,
    coerce=False,
)
