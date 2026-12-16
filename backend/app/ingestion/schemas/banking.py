"""Pandera schemas for Bank accounts master and Bank statement records."""

from __future__ import annotations

import pandera.pandas as pa

from app.ingestion.schemas._helpers import (
    check_date,
    check_decimal_any,
    check_non_empty_str,
    check_optional_decimal_ge_zero,
)

BANK_ACCOUNTS_SCHEMA = pa.DataFrameSchema(
    {
        "account_code": pa.Column(checks=[check_non_empty_str("account_code_required")]),
        "account_name": pa.Column(checks=[check_non_empty_str("account_name_required")]),
        "account_type": pa.Column(
            checks=[pa.Check.isin(["bank_current", "payment_gateway", "card_acquirer", "cash_in_hand"])],
        ),
        "institution_name": pa.Column(checks=[check_non_empty_str("institution_required")]),
        "opening_balance": pa.Column(
            nullable=True, checks=[check_optional_decimal_ge_zero("opening_balance_non_negative")]
        ),
    },
    strict=False,
    coerce=False,
)

BANK_STATEMENT_SCHEMA = pa.DataFrameSchema(
    {
        "txn_date": pa.Column(checks=[check_date("txn_date_valid")]),
        "value_date": pa.Column(checks=[check_date("value_date_valid")]),
        "narration": pa.Column(checks=[check_non_empty_str("narration_required")]),
        "withdrawal_dr": pa.Column(nullable=True, checks=[check_optional_decimal_ge_zero("dr_non_negative")]),
        "deposit_cr": pa.Column(nullable=True, checks=[check_optional_decimal_ge_zero("cr_non_negative")]),
        "balance": pa.Column(checks=[check_decimal_any("balance_decimal")]),
    },
    strict=False,
    coerce=False,
)
