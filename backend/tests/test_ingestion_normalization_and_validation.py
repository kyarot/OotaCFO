"""Tests for normalization rules, Decimal precision, Pandera checks, and financial rules."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from hypothesis import given, settings as h_settings, strategies as st

from app.ingestion.dataset_detector import DatasetKind
from app.ingestion.normalizer import (
    OutletLookupIndex,
    parse_business_date,
    parse_decimal,
    resolve_gstin_status,
    resolve_purchase_invoice_date,
)
from app.ingestion.staging import stage_parsed_datasets
from app.ingestion.workbook_reader import ParsedDataset, ParsedRow


def test_date_normalization_and_purchase_ambiguous_slash_dates() -> None:
    assert parse_business_date(datetime(2026, 9, 1, 0, 0)).value == date(2026, 9, 1)
    assert parse_business_date("01-09-2026").value == date(2026, 9, 1)
    assert parse_business_date("04 Sep 2026").value == date(2026, 9, 4)

    # Ambiguous DD/MM/YY date '12/11/26' + 7 credit days == 2026-11-19 -> valid DD/MM/YY match
    ok = resolve_purchase_invoice_date("12/11/26", due_date=date(2026, 11, 19), vendor_credit_days=7)
    assert ok.value == date(2026, 11, 12)
    assert ok.validation_status == "valid_with_credit_days_match"

    # Mismatched credit days must quarantine rather than silently accept
    bad = resolve_purchase_invoice_date("12/11/26", due_date=date(2026, 12, 18), vendor_credit_days=7)
    assert bad.validation_status == "quarantined_mismatch"
    assert bad.error is not None


def test_gstin_resolution_never_backfills_raw_gstin() -> None:
    raw, master, status = resolve_gstin_status(None, "29ABCDE1234F1Z5")
    assert raw is None
    assert master == "29ABCDE1234F1Z5"
    assert status == "master_reference_only"

    raw2, master2, status2 = resolve_gstin_status("29AAAAA0000A1Z1", "29BBBBB1111B1Z2")
    assert status2 == "conflict"
    assert raw2 == "29AAAAA0000A1Z1"
    assert master2 == "29BBBBB1111B1Z2"


def test_outlet_aliases_and_staff_canteen_cost_center() -> None:
    idx = OutletLookupIndex()
    idx.register_outlet(outlet_code="BLR01", outlet_name="Koramangala")
    idx.register_outlet(outlet_code="BLR02", outlet_name="Indiranagar")
    idx.register_outlet(outlet_code="BLR07", outlet_name="Malleshwaram")
    idx.register_outlet(outlet_code="CK", outlet_name="Central Kitchen")

    assert idx.resolve_outlet_code("Indira Nagar")[0] == "BLR02"
    assert idx.resolve_outlet_code("Malleswaram")[0] == "BLR07"
    assert idx.resolve_outlet_code("Kormangala")[0] == "BLR01"
    assert idx.resolve_outlet_code("BLR01")[0] == "BLR01"

    cc_code, parent_code, cc_type, _ = idx.resolve_cost_center("Staff Canteen (CK)")
    assert (cc_code, parent_code, cc_type) == ("CK_CANTEEN", "CK", "staff_canteen")


@h_settings(max_examples=50)
@given(
    paise=st.integers(min_value=100, max_value=10_000_000),
    disc=st.integers(min_value=0, max_value=99),
)
def test_decimal_precision_hypothesis(paise: int, disc: int) -> None:
    gross = (Decimal(paise) / Decimal("100")).quantize(Decimal("0.01"))
    discount = (Decimal(disc) / Decimal("100")).quantize(Decimal("0.01"))
    parsed, err = parse_decimal(f"₹{gross:,.2f}")
    assert err is None
    assert parsed == gross
    assert isinstance(parsed, Decimal)
    net = parsed - discount
    assert net == gross - discount


def test_financial_and_pandera_validators_quarantine_invalid_rows() -> None:
    idx = OutletLookupIndex()
    idx.register_outlet(outlet_code="BLR01", outlet_name="Koramangala")

    # 1. Daily sales row with broken Total billed arithmetic (rejected!)
    ds = ParsedDataset(
        dataset_kind=DatasetKind.DAILY_SALES,
        source_sheet="Daily sales",
        headers=["Date", "Outlet code", "Channel", "Orders", "Gross sales", "Net sales", "GST @5%", "Total billed"],
        rows=[
            ParsedRow(
                source_sheet="Daily sales",
                source_row_number=2,
                dataset_kind=DatasetKind.DAILY_SALES,
                raw_payload={
                    "Date": "2026-09-01",
                    "Outlet code": "BLR01",
                    "Channel": "Dine-in",
                    "Orders": 10,
                    "Gross sales": "1000.00",
                    "Discounts": "0.00",
                    "Loyalty redeemed": "0.00",
                    "Net sales": "1000.00",
                    "GST @5%": "50.00",
                    "Total billed": "9999.00",  # intentional corruption!
                    "Cash": "9999.00",
                    "UPI": "0.00",
                    "Card": "0.00",
                    "Collected by aggregator / on credit": "0.00",
                },
            )
        ],
    )
    staged = stage_parsed_datasets([ds], existing_outlets=idx)
    assert staged.accepted_canonical_rows == 0
    assert staged.rejected_canonical_rows == 1
    assert any(f.error_code == "daily_sales_total_mismatch" for f in staged.findings)
