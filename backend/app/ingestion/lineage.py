"""Source lineage serialization and deterministic row fingerprinting."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.ingestion.dataset_detector import DatasetKind


def to_json_safe(value: Any) -> Any:
    """Recursively convert Decimal/date/datetime values into JSON-safe primitives."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): to_json_safe(v) for k, v in value.items() if not str(k).startswith("_")}
    if isinstance(value, (list, tuple)):
        return [to_json_safe(v) for v in value]
    return value


def compute_row_fingerprint(kind: DatasetKind, normalized_record: dict[str, Any]) -> str:
    """Compute canonical SHA-256 fingerprint over normalized fields for conflict/change detection."""
    clean = to_json_safe(normalized_record)
    payload = json.dumps({"kind": kind.value, "fields": clean}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def extract_business_identity_key(kind: DatasetKind, rec: dict[str, Any]) -> str | None:
    """Return canonical or candidate business key string for conflict detection on reimports."""
    if kind == DatasetKind.OUTLETS:
        return rec.get("outlet_code")
    if kind == DatasetKind.VENDORS:
        return rec.get("vendor_id")
    if kind == DatasetKind.BANK_ACCOUNTS:
        return rec.get("account_code")
    if kind == DatasetKind.DAILY_SALES:
        sd = rec.get("sale_date")
        return f"{sd.isoformat() if sd else ''}|{rec.get('outlet_code')}|{rec.get('channel')}"
    if kind == DatasetKind.CATERING_INVOICES:
        return rec.get("invoice_no")
    if kind == DatasetKind.AGGREGATOR_PAYOUTS:
        return rec.get("settlement_id")
    if kind == DatasetKind.PURCHASE_INVOICES:
        inv_dt = rec.get("invoice_date")
        return f"{rec.get('vendor_id')}|{rec.get('normalized_vendor_invoice_no')}|{inv_dt.isoformat() if inv_dt else 'NULL'}"
    if kind == DatasetKind.CASH_UPI_VARIANCE:
        bd = rec.get("business_date")
        return f"{bd.isoformat() if bd else ''}|{rec.get('outlet_code')}|{rec.get('cashier')}"
    if kind == DatasetKind.BANK_STATEMENT:
        if rec.get("_is_opening_balance"):
            bd = rec.get("txn_date")
            return f"OPENING_BALANCE|{bd.isoformat() if bd else ''}"
        return rec.get("ref_no") or rec.get("duplicate_fingerprint")
    if kind == DatasetKind.PETTY_CASH:
        return rec.get("duplicate_fingerprint")
    return None
