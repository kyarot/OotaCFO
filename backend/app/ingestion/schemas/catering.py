"""Pandera schema for normalized Catering invoices records."""

from __future__ import annotations

import pandera.pandas as pa

from app.ingestion.schemas._helpers import (
    check_date,
    check_decimal_ge_zero,
    check_int_ge_zero,
    check_int_gt_zero,
    check_non_empty_str,
    check_optional_date,
)

CATERING_INVOICES_SCHEMA = pa.DataFrameSchema(
    {
        "invoice_no": pa.Column(checks=[check_non_empty_str("invoice_no_required")]),
        "invoice_date": pa.Column(checks=[check_date("invoice_date_valid")]),
        "event_date": pa.Column(checks=[check_date("event_date_valid")]),
        "client_name": pa.Column(checks=[check_non_empty_str("client_name_required")]),
        "outlet_code": pa.Column(checks=[check_non_empty_str("outlet_code_required")]),
        "pax": pa.Column(checks=[check_int_gt_zero("pax_positive")]),
        "rate_per_plate": pa.Column(checks=[check_decimal_ge_zero("rate_non_negative")]),
        "gross_amount": pa.Column(checks=[check_decimal_ge_zero("gross_non_negative")]),
        "discount_amount": pa.Column(checks=[check_decimal_ge_zero("discount_non_negative")]),
        "net_amount": pa.Column(checks=[check_decimal_ge_zero("net_non_negative")]),
        "gst_amount": pa.Column(checks=[check_decimal_ge_zero("gst_non_negative")]),
        "invoice_total": pa.Column(checks=[check_decimal_ge_zero("total_non_negative")]),
        "credit_days": pa.Column(checks=[check_int_ge_zero("credit_days_non_negative")]),
        "due_date": pa.Column(checks=[check_date("due_date_valid")]),
        "amount_received": pa.Column(checks=[check_decimal_ge_zero("received_non_negative")]),
        "received_on": pa.Column(nullable=True, checks=[check_optional_date("received_on_valid")]),
        "balance_due": pa.Column(checks=[check_decimal_ge_zero("balance_non_negative")]),
        "status": pa.Column(
            checks=[pa.Check.isin(["Paid", "Not due", "Overdue", "Part paid"])],
        ),
    },
    strict=False,
    coerce=False,
)
