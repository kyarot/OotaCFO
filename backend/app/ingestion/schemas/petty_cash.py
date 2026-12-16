"""Pandera schema for normalized Petty cash transactions."""

from __future__ import annotations

import pandera.pandas as pa

from app.ingestion.schemas._helpers import (
    check_bool,
    check_date,
    check_decimal_gt_zero,
    check_non_empty_str,
)

PETTY_CASH_SCHEMA = pa.DataFrameSchema(
    {
        "txn_date": pa.Column(checks=[check_date("txn_date_valid")]),
        "outlet_code": pa.Column(checks=[check_non_empty_str("outlet_code_required")]),
        "outlet_raw": pa.Column(checks=[check_non_empty_str("outlet_raw_required")]),
        "item": pa.Column(checks=[check_non_empty_str("item_required")]),
        "amount": pa.Column(checks=[check_decimal_gt_zero("amount_positive")]),
        "bill_available": pa.Column(checks=[check_bool("bill_available_bool")]),
        "paid_by_cashier": pa.Column(checks=[check_non_empty_str("cashier_required")]),
        "duplicate_fingerprint": pa.Column(checks=[check_non_empty_str("fingerprint_required")]),
    },
    strict=False,
    coerce=False,
)
