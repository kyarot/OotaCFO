"""Pandera structural schema validation runner mapping failures to source row numbers."""

from __future__ import annotations

from typing import Any

import pandas as pd
import pandera.errors

from app.ingestion.dataset_detector import DatasetKind
from app.ingestion.schemas import SCHEMA_REGISTRY
from app.ingestion.validators.models import ValidationFinding


def validate_structural_records(
    kind: DatasetKind,
    normalized_records: list[dict[str, Any]],
    *,
    source_sheet: str,
) -> list[ValidationFinding]:
    """Run lazy Pandera DataFrameSchema validation and return row-indexed ERROR findings."""
    schema = SCHEMA_REGISTRY.get(kind)
    if schema is None or not normalized_records:
        return []

    df = pd.DataFrame(normalized_records)
    findings: list[ValidationFinding] = []
    try:
        schema.validate(df, lazy=True)
    except pandera.errors.SchemaErrors as exc:
        failure_cases = exc.failure_cases
        for _, case in failure_cases.iterrows():
            col = str(case.get("column") or "")
            check_name = str(case.get("check") or "schema_check")
            idx = case.get("index")
            row_num: int | None = None
            if isinstance(idx, (int, float)) and not pd.isna(idx):
                pos = int(idx)
                if 0 <= pos < len(normalized_records):
                    row_num = normalized_records[pos].get("_source_row_number")
            raw_val = case.get("failure_case")
            findings.append(
                ValidationFinding(
                    severity="ERROR",
                    error_code=f"pandera_{check_name}",
                    source_sheet=source_sheet,
                    source_row_number=row_num,
                    field_name=col or None,
                    description=f"Pandera check '{check_name}' failed on column '{col}'.",
                    raw_value=None if raw_val is None else str(raw_val),
                )
            )
    except pandera.errors.SchemaError as exc:
        findings.append(
            ValidationFinding(
                severity="ERROR",
                error_code="pandera_schema_error",
                source_sheet=source_sheet,
                source_row_number=None,
                field_name=None,
                description=f"Pandera schema validation failed: {exc}",
            )
        )
    return findings
