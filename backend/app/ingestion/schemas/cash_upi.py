"""Pandera schema for normalized Cash-UPI variance reconciliation records."""

from __future__ import annotations

import pandera.pandas as pa

from app.ingestion.schemas._helpers import (
    check_date,
    check_decimal_any,
    check_decimal_ge_zero,
    check_non_empty_str,
)

CASH_UPI_VARIANCE_SCHEMA = pa.DataFrameSchema(
    {
        "business_date": pa.Column(checks=[check_date("business_date_valid")]),
        "outlet_code": pa.Column(checks=[check_non_empty_str("outlet_code_required")]),
        "outlet_raw": pa.Column(checks=[check_non_empty_str("outlet_raw_required")]),
        "cashier": pa.Column(checks=[check_non_empty_str("cashier_required")]),
        "cash_per_pos": pa.Column(checks=[check_decimal_ge_zero("cash_pos_non_negative")]),
        "upi_per_pos": pa.Column(checks=[check_decimal_ge_zero("upi_pos_non_negative")]),
        "cash_counted": pa.Column(checks=[check_decimal_ge_zero("cash_counted_non_negative")]),
        "upi_per_app_report": pa.Column(checks=[check_decimal_ge_zero("upi_app_non_negative")]),
        "cash_difference": pa.Column(checks=[check_decimal_any("cash_diff_decimal")]),
        "upi_difference": pa.Column(checks=[check_decimal_any("upi_diff_decimal")]),
        "net_difference": pa.Column(checks=[check_decimal_any("net_diff_decimal")]),
    },
    strict=False,
    coerce=False,
)
