"""Safe read-only Excel (.xlsx / .xls) parser preserving row numbers and special layouts."""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

import openpyxl
import xlrd

from app.ingestion.dataset_detector import DATASET_CONTRACTS, DatasetKind, validate_headers_for_dataset
from app.ingestion.exceptions import FileValidationError
from app.ingestion.worksheet_mapper import map_worksheet_name


def cell_to_json_value(value: Any) -> Any:
    """Convert raw Excel/CSV cell values into lossless JSON-serializable primitives."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, time):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, float):
        # Preserve exact text/decimal look where clean while avoiding binary noise
        return value
    if isinstance(value, int):
        return value
    return str(value)


@dataclass(frozen=True)
class ParsedRow:
    """One raw data row with 1-based Excel/CSV row index and raw column map."""

    source_sheet: str
    source_row_number: int
    raw_payload: dict[str, Any]
    dataset_kind: DatasetKind


@dataclass
class ParsedDataset:
    """Parsed worksheet or CSV table plus derived/special metadata snapshots."""

    dataset_kind: DatasetKind
    source_sheet: str
    headers: list[str]
    unknown_columns: list[str] = field(default_factory=list)
    rows: list[ParsedRow] = field(default_factory=list)
    snapshots: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class ParsedWorkbook:
    """Complete parsed workbook result including unknown sheets and summary snapshots."""

    datasets: list[ParsedDataset] = field(default_factory=list)
    unknown_sheets: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _trim_row(values: list[Any]) -> list[Any]:
    end = len(values)
    while end > 0 and (values[end - 1] is None or str(values[end - 1]).strip() == ""):
        end -= 1
    return values[:end]


def _read_xlsx_rows(content: bytes, *, data_only: bool = True) -> dict[str, list[tuple[int, list[Any]]]]:
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=data_only)
    except Exception as exc:
        raise FileValidationError(f"Failed to read .xlsx workbook: {exc}", code="corrupt_xlsx") from exc

    sheets: dict[str, list[tuple[int, list[Any]]]] = {}
    try:
        for name in wb.sheetnames:
            ws = wb[name]
            sheet_rows: list[tuple[int, list[Any]]] = []
            for idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
                trimmed = _trim_row(list(row))
                if any(cell is not None and str(cell).strip() != "" for cell in trimmed):
                    sheet_rows.append((idx, trimmed))
            sheets[name] = sheet_rows
    finally:
        wb.close()
    return sheets


def _read_xls_rows(content: bytes) -> dict[str, list[tuple[int, list[Any]]]]:
    try:
        book = xlrd.open_workbook(file_contents=content)
    except Exception as exc:
        raise FileValidationError(f"Failed to read .xls workbook: {exc}", code="corrupt_xls") from exc

    sheets: dict[str, list[tuple[int, list[Any]]]] = {}
    try:
        for name in book.sheet_names():
            sheet = book.sheet_by_name(name)
            sheet_rows: list[tuple[int, list[Any]]] = []
            for r_idx in range(sheet.nrows):
                row_vals: list[Any] = []
                for c_idx in range(sheet.ncols):
                    cell = sheet.cell(r_idx, c_idx)
                    if cell.ctype == xlrd.XL_CELL_EMPTY:
                        row_vals.append(None)
                    elif cell.ctype == xlrd.XL_CELL_DATE:
                        row_vals.append(xlrd.xldate_as_datetime(cell.value, book.datemode))
                    elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                        row_vals.append(bool(cell.value))
                    else:
                        row_vals.append(cell.value)
                trimmed = _trim_row(row_vals)
                if any(c is not None and str(c).strip() != "" for c in trimmed):
                    sheet_rows.append((r_idx + 1, trimmed))
            sheets[name] = sheet_rows
    finally:
        book.release_resources()
    return sheets


def _parse_readme_sheet(
    sheet_name: str,
    rows: list[tuple[int, list[Any]]],
) -> ParsedDataset:
    lines = [
        {"row_number": row_num, "text": str(vals[0])}
        for row_num, vals in rows
        if vals and vals[0] is not None
    ]
    raw_rows = [
        ParsedRow(
            source_sheet=sheet_name,
            source_row_number=row_num,
            raw_payload={"line": str(vals[0])},
            dataset_kind=DatasetKind.README,
        )
        for row_num, vals in rows
        if vals and vals[0] is not None
    ]
    return ParsedDataset(
        dataset_kind=DatasetKind.README,
        source_sheet=sheet_name,
        headers=[],
        rows=raw_rows,
        snapshots=[
            {
                "snapshot_type": "readme_metadata",
                "as_of_date": None,
                "entity_key": "workbook_readme",
                "metrics_payload": {"lines": lines},
                "formula_payload": None,
            }
        ],
    )


def _parse_summary_sheet(
    sheet_name: str,
    rows: list[tuple[int, list[Any]]],
    formula_rows: list[tuple[int, list[Any]]] | None = None,
) -> ParsedDataset:
    formula_by_row = {row_num: vals for row_num, vals in (formula_rows or [])}
    sections: list[dict[str, Any]] = []
    current_section: dict[str, Any] | None = None
    raw_rows: list[ParsedRow] = []

    for row_num, vals in rows:
        raw_rows.append(
            ParsedRow(
                source_sheet=sheet_name,
                source_row_number=row_num,
                raw_payload={f"col_{idx + 1}": cell_to_json_value(v) for idx, v in enumerate(vals)},
                dataset_kind=DatasetKind.SUMMARY,
            )
        )
        if row_num == 1 and len(vals) == 1:
            continue
        if len(vals) == 1 and vals[0] is not None:
            current_section = {
                "title": str(vals[0]).strip(),
                "start_row": row_num,
                "headers": [],
                "rows": [],
            }
            sections.append(current_section)
            continue

        if current_section is None:
            current_section = {"title": f"Section row {row_num}", "start_row": row_num, "headers": [], "rows": []}
            sections.append(current_section)

        if not current_section["headers"]:
            current_section["headers"] = [str(v).strip() if v is not None else "" for v in vals]
            continue

        row_dict = {
            (current_section["headers"][i] if i < len(current_section["headers"]) and current_section["headers"][i] else f"col_{i + 1}"): cell_to_json_value(v)
            for i, v in enumerate(vals)
        }
        fvals = formula_by_row.get(row_num)
        entry: dict[str, Any] = {"source_row_number": row_num, "values": row_dict}
        if fvals:
            entry["formulas"] = [cell_to_json_value(v) for v in fvals]
        current_section["rows"].append(entry)

    snapshots = [
        {
            "snapshot_type": "summary_section",
            "as_of_date": None,
            "entity_key": sec["title"][:150],
            "metrics_payload": {"headers": sec["headers"], "rows": sec["rows"]},
            "formula_payload": None,
        }
        for sec in sections
    ]
    return ParsedDataset(
        dataset_kind=DatasetKind.SUMMARY,
        source_sheet=sheet_name,
        headers=[],
        rows=raw_rows,
        snapshots=snapshots,
    )


def _parse_vendor_payables_sheet(
    sheet_name: str,
    rows: list[tuple[int, list[Any]]],
    formula_rows: list[tuple[int, list[Any]]] | None = None,
) -> ParsedDataset:
    formula_by_row = {row_num: vals for row_num, vals in (formula_rows or [])}
    as_of_raw: Any = None
    header_row_vals: list[Any] | None = None
    data_start_idx = 0

    for idx, (row_num, vals) in enumerate(rows):
        if row_num == 1 and vals and str(vals[0]).strip().lower() == "as of":
            as_of_raw = vals[1] if len(vals) > 1 else None
        elif row_num == 3 or (vals and str(vals[0]).strip() == "Vendor ID"):
            header_row_vals = vals
            data_start_idx = idx + 1
            break

    if not header_row_vals:
        raise FileValidationError(
            "Worksheet 'Vendor payables' is missing its expected header row on Row 3.",
            code="missing_header_row",
        )

    headers = [str(h).strip() if h is not None else "" for h in header_row_vals]
    unknown = validate_headers_for_dataset(headers, DatasetKind.VENDOR_PAYABLES, source_name=sheet_name)

    parsed_rows: list[ParsedRow] = []
    snapshots: list[dict[str, Any]] = []
    as_of_iso = cell_to_json_value(as_of_raw)

    for row_num, vals in rows[data_start_idx:]:
        row_payload = {
            headers[i]: cell_to_json_value(vals[i] if i < len(vals) else None)
            for i in range(len(headers))
        }
        parsed_rows.append(
            ParsedRow(
                source_sheet=sheet_name,
                source_row_number=row_num,
                raw_payload=row_payload,
                dataset_kind=DatasetKind.VENDOR_PAYABLES,
            )
        )
        vendor_id_val = str(row_payload.get("Vendor ID") or "").strip()
        is_total = vendor_id_val.lower() == "total"
        fvals = formula_by_row.get(row_num)
        snapshots.append(
            {
                "snapshot_type": "vendor_payables_total" if is_total else "vendor_payables_line",
                "as_of_date": as_of_iso,
                "entity_key": "TOTAL" if is_total else vendor_id_val[:150],
                "source_row_number": row_num,
                "metrics_payload": row_payload,
                "formula_payload": {"formulas": [cell_to_json_value(v) for v in fvals]} if fvals else None,
            }
        )

    return ParsedDataset(
        dataset_kind=DatasetKind.VENDOR_PAYABLES,
        source_sheet=sheet_name,
        headers=headers,
        unknown_columns=unknown,
        rows=parsed_rows,
        snapshots=snapshots,
    )


def _parse_standard_table_sheet(
    kind: DatasetKind,
    sheet_name: str,
    rows: list[tuple[int, list[Any]]],
) -> ParsedDataset:
    contract = DATASET_CONTRACTS[kind]
    expected_header_row = contract.header_row or 1
    header_vals: list[Any] | None = None
    data_start_idx = 0

    for idx, (row_num, vals) in enumerate(rows):
        if row_num == expected_header_row:
            header_vals = vals
            data_start_idx = idx + 1
            break

    if not header_vals:
        raise FileValidationError(
            f"Worksheet '{sheet_name}' has no header row at row {expected_header_row}.",
            code="missing_header_row",
        )

    headers = [str(h).strip() if h is not None else "" for h in header_vals]
    unknown = validate_headers_for_dataset(headers, kind, source_name=sheet_name)

    parsed_rows: list[ParsedRow] = []
    for row_num, vals in rows[data_start_idx:]:
        payload = {
            headers[i]: cell_to_json_value(vals[i] if i < len(vals) else None)
            for i in range(len(headers))
            if headers[i]
        }
        parsed_rows.append(
            ParsedRow(
                source_sheet=sheet_name,
                source_row_number=row_num,
                raw_payload=payload,
                dataset_kind=kind,
            )
        )

    warnings: list[str] = []
    if unknown:
        warnings.append(f"Worksheet '{sheet_name}' contains unexpected columns: {unknown}")

    return ParsedDataset(
        dataset_kind=kind,
        source_sheet=sheet_name,
        headers=headers,
        unknown_columns=unknown,
        rows=parsed_rows,
        warnings=warnings,
    )


def read_excel_workbook(content: bytes, *, extension: str) -> ParsedWorkbook:
    """Parse an .xlsx or .xls workbook read-only, preserving row indices & snapshots."""
    ext = extension.lower()
    if ext == ".xlsx":
        data_sheets = _read_xlsx_rows(content, data_only=True)
        formula_sheets = _read_xlsx_rows(content, data_only=False)
    elif ext == ".xls":
        data_sheets = _read_xls_rows(content)
        formula_sheets = {}
    else:
        raise FileValidationError(f"Unsupported Excel extension '{extension}'.", code="unsupported_extension")

    result = ParsedWorkbook()
    for sheet_name, rows in data_sheets.items():
        kind = map_worksheet_name(sheet_name)
        if kind is None:
            result.unknown_sheets.append(sheet_name)
            result.warnings.append(f"Unknown worksheet '{sheet_name}' detected and flagged (not silently ignored).")
            continue

        if kind == DatasetKind.README:
            ds = _parse_readme_sheet(sheet_name, rows)
        elif kind == DatasetKind.SUMMARY:
            ds = _parse_summary_sheet(sheet_name, rows, formula_sheets.get(sheet_name))
        elif kind == DatasetKind.VENDOR_PAYABLES:
            ds = _parse_vendor_payables_sheet(sheet_name, rows, formula_sheets.get(sheet_name))
        else:
            ds = _parse_standard_table_sheet(kind, sheet_name, rows)

        result.datasets.append(ds)
        result.warnings.extend(ds.warnings)

    return result
