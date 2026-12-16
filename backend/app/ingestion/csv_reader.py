"""Deterministic CSV reader preserving strings, leading zeros, and line numbers."""

from __future__ import annotations

import csv
import io

from app.ingestion.dataset_detector import (
    DatasetKind,
    detect_dataset_from_headers,
    validate_headers_for_dataset,
)
from app.ingestion.exceptions import DatasetDetectionError, FileValidationError
from app.ingestion.workbook_reader import ParsedDataset, ParsedRow


def read_csv_dataset(
    content: bytes,
    *,
    filename: str,
    explicit_dataset: DatasetKind | None = None,
    delimiter: str = ",",
    encoding: str = "utf-8-sig",
) -> ParsedDataset:
    """Parse a CSV file into ParsedDataset without type coercion or silent drops."""
    try:
        text = content.decode(encoding)
    except UnicodeDecodeError as exc:
        raise FileValidationError(
            f"Failed to decode CSV '{filename}' using encoding '{encoding}'.",
            code="invalid_encoding",
        ) from exc

    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    all_rows = list(reader)
    if not all_rows:
        raise FileValidationError(f"CSV '{filename}' is empty.", code="empty_file")

    # Vendor payables exports may optionally include As of row 1 + blank row 2 + header row 3
    header_idx = 0
    if (
        len(all_rows) >= 3
        and all_rows[0]
        and all_rows[0][0].strip().lower() == "as of"
        and all_rows[2]
        and all_rows[2][0].strip() == "Vendor ID"
    ):
        header_idx = 2

    raw_headers = [col.strip() for col in all_rows[header_idx]]
    headers = [h for h in raw_headers if h]
    if not headers:
        raise FileValidationError(f"CSV '{filename}' contains an empty header row.", code="invalid_csv_header")
    seen_headers: set[str] = set()
    dup_headers: list[str] = []
    for h in headers:
        if h in seen_headers and h not in dup_headers:
            dup_headers.append(h)
        seen_headers.add(h)
    if dup_headers:
        raise FileValidationError(
            f"CSV '{filename}' contains duplicate column headers: {dup_headers}.",
            code="duplicate_csv_header",
            details={"filename": filename, "duplicate_headers": dup_headers},
        )

    if explicit_dataset is not None:
        kind = explicit_dataset
    else:
        kind = detect_dataset_from_headers(raw_headers, source_name=filename)

    if kind in (DatasetKind.README, DatasetKind.SUMMARY):
        raise DatasetDetectionError(
            f"CSV upload for '{kind.value}' is unsupported; upload workbook instead.",
            details={"filename": filename, "dataset": kind.value},
        )

    unknown_columns = validate_headers_for_dataset(raw_headers, kind, source_name=filename)

    parsed_rows: list[ParsedRow] = []
    for row_number, values in enumerate(all_rows[header_idx + 1 :], start=header_idx + 2):
        if not any(cell.strip() for cell in values):
            continue
        payload: dict[str, object] = {}
        for idx, col_name in enumerate(raw_headers):
            if not col_name:
                continue
            raw_cell = values[idx] if idx < len(values) else ""
            cleaned = raw_cell.strip()
            payload[col_name] = cleaned if cleaned != "" else None
        parsed_rows.append(
            ParsedRow(
                source_sheet=filename,
                source_row_number=row_number,
                raw_payload=payload,
                dataset_kind=kind,
            )
        )

    warnings: list[str] = []
    if unknown_columns:
        warnings.append(f"CSV '{filename}' contains unexpected columns: {unknown_columns}")

    return ParsedDataset(
        dataset_kind=kind,
        source_sheet=filename,
        headers=headers,
        unknown_columns=unknown_columns,
        rows=parsed_rows,
        warnings=warnings,
    )
