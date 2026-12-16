"""Shared finding dataclass for ingestion validation layers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Severity = Literal["FATAL", "ERROR", "WARNING", "INFO"]


@dataclass(frozen=True)
class ValidationFinding:
    """Structured audit finding traced to worksheet and 1-based Excel/CSV row."""

    severity: Severity
    error_code: str
    source_sheet: str
    source_row_number: int | None
    field_name: str | None
    description: str
    raw_value: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "severity": self.severity,
            "error_code": self.error_code,
            "source_sheet": self.source_sheet,
            "source_row_number": self.source_row_number,
            "field_name": self.field_name,
            "description": self.description,
            "raw_value": self.raw_value,
        }
