"""Pandera schema for normalized Outlets master records."""

from __future__ import annotations

import pandera.pandas as pa

from app.ingestion.schemas._helpers import check_non_empty_str, check_optional_int_ge_zero

OUTLETS_SCHEMA = pa.DataFrameSchema(
    {
        "outlet_code": pa.Column(checks=[check_non_empty_str("outlet_code_required")]),
        "outlet_name": pa.Column(checks=[check_non_empty_str("outlet_name_required")]),
        "outlet_format": pa.Column(checks=[check_non_empty_str("outlet_format_required")]),
        "seats": pa.Column(nullable=True, checks=[check_optional_int_ge_zero("seats_non_negative")]),
    },
    strict=False,
    coerce=False,
)
