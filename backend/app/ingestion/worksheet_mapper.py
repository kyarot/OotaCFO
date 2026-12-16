"""Deterministic mapping of workbook sheet names to canonical DatasetKind."""

from __future__ import annotations

from app.ingestion.dataset_detector import DATASET_CONTRACTS, DatasetContract, DatasetKind

WORKSHEET_NAME_MAP: dict[str, DatasetKind] = {
    contract.sheet_name.strip().lower(): kind
    for kind, contract in DATASET_CONTRACTS.items()
}


def map_worksheet_name(sheet_name: str) -> DatasetKind | None:
    """Return canonical DatasetKind for an Excel worksheet name, or None if unknown."""
    return WORKSHEET_NAME_MAP.get((sheet_name or "").strip().lower())


def get_contract_for_sheet(sheet_name: str) -> DatasetContract | None:
    """Return the DatasetContract for a recognized worksheet name, or None."""
    kind = map_worksheet_name(sheet_name)
    return DATASET_CONTRACTS[kind] if kind is not None else None
