"""Tests for upload file security, zip-bomb guards, CSV detection, and real workbook dry-run."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import openpyxl
import pytest

from app.ingestion.csv_reader import read_csv_dataset
from app.ingestion.dataset_detector import DatasetKind, resolve_explicit_dataset_type
from app.ingestion.exceptions import DatasetDetectionError, FileValidationError
from app.ingestion.file_validator import OLE2_MAGIC, sanitize_filename, validate_uploaded_file
from app.ingestion.import_service import run_dry_run
from app.ingestion.workbook_reader import read_excel_workbook


def _make_minimal_xlsx_bytes(sheets: dict[str, list[list[object]]]) -> bytes:
    wb = openpyxl.Workbook()
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(title=name)
        ws.title = name
        first = False
        for row in rows:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def test_file_security_rejects_bad_extensions_empty_oversize_and_magic_bytes() -> None:
    assert sanitize_filename("../../evil report (Sep).xlsx") == "evil_report_Sep.xlsx"

    with pytest.raises(FileValidationError, match="Unsupported file type"):
        validate_uploaded_file("script.exe", b"MZ...")

    with pytest.raises(FileValidationError, match="empty"):
        validate_uploaded_file("data.csv", b"")

    with pytest.raises(FileValidationError, match="exceeds limit"):
        validate_uploaded_file("big.csv", b"a,b\n1,2\n", max_file_bytes=5)

    with pytest.raises(FileValidationError, match="magic bytes"):
        validate_uploaded_file("fake.xlsx", b"not-a-zip-file")

    with pytest.raises(FileValidationError, match="magic bytes"):
        validate_uploaded_file("fake.xls", b"not-an-ole2-file")

    with pytest.raises(FileValidationError, match="corrupt_xls|could not be opened"):
        validate_uploaded_file("broken.xls", OLE2_MAGIC + b"\x00" * 64)

    with pytest.raises(FileValidationError, match="binary data"):
        validate_uploaded_file("fake.csv", b"PK\x03\x04\x00\x01\x02")


def test_xlsx_security_rejects_zip_bomb_path_traversal_and_macros() -> None:
    # 1. ZIP path traversal member inside OOXML archive
    buf_trav = io.BytesIO()
    with zipfile.ZipFile(buf_trav, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<workbook/>")
        zf.writestr("../../outside.txt", "evil")
    with pytest.raises(FileValidationError, match="unsafe archive member path"):
        validate_uploaded_file("trav.xlsx", buf_trav.getvalue())

    # 2. Macro-enabled VBA project inside .xlsx
    buf_macro = io.BytesIO()
    with zipfile.ZipFile(buf_macro, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<workbook/>")
        zf.writestr("xl/vbaProject.bin", "macro-payload")
    with pytest.raises(FileValidationError, match="Macro-enabled"):
        validate_uploaded_file("macro.xlsx", buf_macro.getvalue())

    # 3. Excessive compression ratio zip-bomb check
    buf_bomb = io.BytesIO()
    with zipfile.ZipFile(buf_bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "A" * 500_000)
    with pytest.raises(FileValidationError, match="compression ratio"):
        validate_uploaded_file("bomb.xlsx", buf_bomb.getvalue())


def test_csv_detection_explicit_ambiguous_and_leading_zeros() -> None:
    csv_bytes = (
        "Outlet code,Outlet,Address,Format,Seats,Swiggy restaurant ID,Zomato restaurant ID,UPI MID,Card MID,Outlet manager,Cashiers,POS\n"
        "BLR01,Koramangala,Addr,Casual dining,90,00412305,18904103,PTM7710400,38800120,Prakash,Manju,Petpooja\n"
    ).encode("utf-8")
    vf = validate_uploaded_file("outlets.csv", csv_bytes)
    ds = read_csv_dataset(vf.content, filename=vf.safe_filename, delimiter=vf.detected_delimiter or ",")
    assert ds.dataset_kind == DatasetKind.OUTLETS
    assert ds.rows[0].source_row_number == 2
    assert ds.rows[0].raw_payload["Swiggy restaurant ID"] == "00412305"

    # Explicit selection works cleanly
    assert resolve_explicit_dataset_type("Daily Sales") == DatasetKind.DAILY_SALES
    assert resolve_explicit_dataset_type("Auto-detect") is None

    # Unrecognized headers fail closed
    unknown_csv = b"Foo,Bar,Baz\n1,2,3\n"
    with pytest.raises(DatasetDetectionError, match="Unrecognized headers"):
        read_csv_dataset(unknown_csv, filename="unknown.csv")


def test_workbook_flags_unknown_sheets() -> None:
    wb_bytes = _make_minimal_xlsx_bytes(
        {
            "Outlets": [
                ["Outlet code", "Outlet", "Address", "Format", "Seats"],
                ["BLR01", "Koramangala", "Road", "QSR", 40],
            ],
            "MysterySheet": [["A", "B"], [1, 2]],
        }
    )
    vf = validate_uploaded_file("test.xlsx", wb_bytes)
    parsed = read_excel_workbook(vf.content, extension=".xlsx")
    assert parsed.unknown_sheets == ["MysterySheet"]
    assert len(parsed.datasets) == 1
    assert parsed.datasets[0].dataset_kind == DatasetKind.OUTLETS


def test_real_source_workbook_dry_run_all_13_sheets() -> None:
    wb_path = Path(__file__).resolve().parents[1] / "data" / "source" / "restaurant_chain_dummy_data_sep_nov_2026.xlsx"
    if not wb_path.exists():
        pytest.skip("Source workbook not present in environment")

    content = wb_path.read_bytes()
    report = run_dry_run([(wb_path.name, content)], dataset_type="Auto-detect", mode="workbook")

    assert report["dry_run"] is True
    assert report["files"][0]["sha256"] == "df4806bcca8085b399a98f2de025a597de89660fd0b6afb97ec962762924d26c"
    assert len(report["datasets"]) == 13
    assert report["unknown_sheets"] == []
    assert report["totals"]["total_canonical_rows"] == 5915
    assert report["totals"]["accepted_canonical_rows"] == 5915
    assert report["totals"]["rejected_canonical_rows"] == 0
    assert report["totals"]["fatal_count"] == 0
    assert report["totals"]["error_count"] == 0

    recon = report["reconciliation_summary"]
    assert recon["catering_vs_daily_sales"]["matched_exact"] == 34
    assert recon["aggregator_vs_bank_and_pos"]["utr_bank_matched"] == 190
    assert recon["vendor_payables_snapshot_check"]["mismatches"] == 0
    assert recon["cash_upi_vs_daily_sales"]["matched_exact"] == 159
