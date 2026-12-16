"""Pandera schema for normalized Aggregator payouts settlement records."""

from __future__ import annotations

import pandera.pandas as pa

from app.ingestion.schemas._helpers import (
    check_date,
    check_decimal_any,
    check_decimal_ge_zero,
    check_int_ge_zero,
    check_non_empty_str,
    check_optional_decimal_any,
    check_optional_decimal_ge_zero,
)

AGGREGATOR_PAYOUTS_SCHEMA = pa.DataFrameSchema(
    {
        "settlement_id": pa.Column(checks=[check_non_empty_str("settlement_id_required")]),
        "aggregator": pa.Column(checks=[pa.Check.isin(["Swiggy", "Zomato"])]),
        "restaurant_id": pa.Column(checks=[check_non_empty_str("restaurant_id_required")]),
        "period_from": pa.Column(checks=[check_date("period_from_valid")]),
        "period_to": pa.Column(checks=[check_date("period_to_valid")]),
        "orders_count": pa.Column(checks=[check_int_ge_zero("orders_non_negative")]),
        "net_order_value": pa.Column(checks=[check_decimal_ge_zero("net_order_value_non_negative")]),
        "commission": pa.Column(checks=[check_decimal_ge_zero("commission_non_negative")]),
        "gst_on_commission": pa.Column(checks=[check_decimal_ge_zero("gst_commission_non_negative")]),
        "penalties": pa.Column(checks=[check_decimal_ge_zero("penalties_non_negative")]),
        "ads_promotions": pa.Column(checks=[check_decimal_ge_zero("ads_non_negative")]),
        "tds_194o": pa.Column(checks=[check_decimal_ge_zero("tds_non_negative")]),
        "payout_expected": pa.Column(checks=[check_decimal_any("payout_expected_decimal")]),
        "payout_date": pa.Column(checks=[check_date("payout_date_valid")]),
        "amount_received": pa.Column(
            nullable=True, checks=[check_optional_decimal_ge_zero("amount_received_non_negative")]
        ),
        "difference": pa.Column(nullable=True, checks=[check_optional_decimal_any("difference_decimal")]),
        "status": pa.Column(
            checks=[pa.Check.isin(["Reconciled", "Pending - not yet due", "Short received", "Not received"])],
        ),
    },
    strict=False,
    coerce=False,
)
