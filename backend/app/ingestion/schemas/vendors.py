"""Pandera schema for normalized Vendors master records."""

from __future__ import annotations

import pandera.pandas as pa

from app.ingestion.schemas._helpers import check_int_ge_zero, check_non_empty_str, check_optional_date

VENDORS_SCHEMA = pa.DataFrameSchema(
    {
        "vendor_id": pa.Column(checks=[check_non_empty_str("vendor_id_required")]),
        "vendor_name": pa.Column(checks=[check_non_empty_str("vendor_name_required")]),
        "category": pa.Column(checks=[check_non_empty_str("category_required")]),
        "status": pa.Column(checks=[pa.Check.isin(["Active", "Inactive"])]),
        "credit_days": pa.Column(checks=[check_int_ge_zero("credit_days_non_negative")]),
        "onboarded_on": pa.Column(nullable=True, checks=[check_optional_date("onboarded_on_valid")]),
    },
    strict=False,
    coerce=False,
)
