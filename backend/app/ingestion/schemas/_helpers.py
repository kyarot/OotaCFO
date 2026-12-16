"""Shared Pandera element checks preserving Python Decimal and date types."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pandera.pandas as pa
import pandas as pd


def is_non_empty_str(series: pd.Series) -> pd.Series:
    return series.map(lambda v: isinstance(v, str) and v.strip() != "")


def is_optional_str(series: pd.Series) -> pd.Series:
    return series.map(lambda v: v is None or pd.isna(v) or isinstance(v, str))


def is_date_value(series: pd.Series) -> pd.Series:
    return series.map(lambda v: isinstance(v, date))


def is_optional_date(series: pd.Series) -> pd.Series:
    return series.map(lambda v: v is None or pd.isna(v) or isinstance(v, date))


def is_decimal_non_negative(series: pd.Series) -> pd.Series:
    return series.map(lambda v: isinstance(v, Decimal) and v.is_finite() and v >= Decimal("0"))


def is_decimal_positive(series: pd.Series) -> pd.Series:
    return series.map(lambda v: isinstance(v, Decimal) and v.is_finite() and v > Decimal("0"))


def is_decimal_any(series: pd.Series) -> pd.Series:
    return series.map(lambda v: isinstance(v, Decimal) and v.is_finite())


def is_optional_decimal_non_negative(series: pd.Series) -> pd.Series:
    return series.map(
        lambda v: v is None or pd.isna(v) or (isinstance(v, Decimal) and v.is_finite() and v >= Decimal("0"))
    )


def is_optional_decimal_any(series: pd.Series) -> pd.Series:
    return series.map(lambda v: v is None or pd.isna(v) or (isinstance(v, Decimal) and v.is_finite()))


def is_int_non_negative(series: pd.Series) -> pd.Series:
    return series.map(lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= 0)


def is_int_positive(series: pd.Series) -> pd.Series:
    return series.map(lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= 1)


def is_optional_int_non_negative(series: pd.Series) -> pd.Series:
    def _ok(v: Any) -> bool:
        if v is None or pd.isna(v):
            return True
        if isinstance(v, bool):
            return False
        if isinstance(v, int):
            return v >= 0
        if isinstance(v, float):
            return v.is_integer() and v >= 0
        return False

    return series.map(_ok)


def check_non_empty_str(name: str = "non_empty_str") -> pa.Check:
    return pa.Check(is_non_empty_str, name=name)


def check_date(name: str = "valid_date") -> pa.Check:
    return pa.Check(is_date_value, name=name)


def check_optional_date(name: str = "optional_date") -> pa.Check:
    return pa.Check(is_optional_date, name=name)


def check_decimal_ge_zero(name: str = "decimal_non_negative") -> pa.Check:
    return pa.Check(is_decimal_non_negative, name=name)


def check_decimal_gt_zero(name: str = "decimal_positive") -> pa.Check:
    return pa.Check(is_decimal_positive, name=name)


def check_decimal_any(name: str = "decimal_finite") -> pa.Check:
    return pa.Check(is_decimal_any, name=name)


def check_optional_decimal_ge_zero(name: str = "optional_decimal_non_negative") -> pa.Check:
    return pa.Check(is_optional_decimal_non_negative, name=name)


def check_optional_decimal_any(name: str = "optional_decimal_finite") -> pa.Check:
    return pa.Check(is_optional_decimal_any, name=name)


def check_int_ge_zero(name: str = "int_non_negative") -> pa.Check:
    return pa.Check(is_int_non_negative, name=name)


def check_int_gt_zero(name: str = "int_positive") -> pa.Check:
    return pa.Check(is_int_positive, name=name)


def check_optional_int_ge_zero(name: str = "optional_int_non_negative") -> pa.Check:
    return pa.Check(is_optional_int_non_negative, name=name)


def check_bool(name: str = "valid_bool") -> pa.Check:
    return pa.Check(lambda s: s.map(lambda v: isinstance(v, bool)), name=name)
