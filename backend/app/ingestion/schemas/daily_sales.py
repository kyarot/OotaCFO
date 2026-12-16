"""Pandera schema for normalized Daily sales records."""

from __future__ import annotations

import pandera.pandas as pa

from app.ingestion.schemas._helpers import (
    check_bool,
    check_date,
    check_decimal_ge_zero,
    check_int_ge_zero,
    check_non_empty_str,
)

DAILY_SALES_SCHEMA = pa.DataFrameSchema(
    {
        "sale_date": pa.Column(checks=[check_date("sale_date_valid")]),
        "outlet_code": pa.Column(checks=[check_non_empty_str("outlet_code_required")]),
        "channel": pa.Column(
            checks=[
                check_non_empty_str("channel_required"),
                pa.Check.isin(["Dine-in", "Takeaway", "Swiggy", "Zomato", "Catering"]),
            ],
        ),
        "orders_count": pa.Column(checks=[check_int_ge_zero("orders_non_negative")]),
        "gross_sales": pa.Column(checks=[check_decimal_ge_zero("gross_sales_non_negative")]),
        "discounts": pa.Column(checks=[check_decimal_ge_zero("discounts_non_negative")]),
        "loyalty_redeemed": pa.Column(checks=[check_decimal_ge_zero("loyalty_non_negative")]),
        "net_sales": pa.Column(checks=[check_decimal_ge_zero("net_sales_non_negative")]),
        "gst_amount": pa.Column(checks=[check_decimal_ge_zero("gst_non_negative")]),
        "total_billed": pa.Column(checks=[check_decimal_ge_zero("total_billed_non_negative")]),
        "cash_amount": pa.Column(checks=[check_decimal_ge_zero("cash_non_negative")]),
        "upi_amount": pa.Column(checks=[check_decimal_ge_zero("upi_non_negative")]),
        "card_amount": pa.Column(checks=[check_decimal_ge_zero("card_non_negative")]),
        "credit_or_aggregator_amount": pa.Column(
            checks=[check_decimal_ge_zero("credit_or_agg_non_negative")]
        ),
        "aggregator_commission": pa.Column(checks=[check_decimal_ge_zero("commission_non_negative")]),
        "gst_on_commission": pa.Column(checks=[check_decimal_ge_zero("gst_commission_non_negative")]),
        "penalties": pa.Column(checks=[check_decimal_ge_zero("penalties_non_negative")]),
        "is_catering_channel": pa.Column(checks=[check_bool("is_catering_bool")]),
    },
    strict=False,
    coerce=False,
)
