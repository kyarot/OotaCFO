"""Pandera schema registry keyed by DatasetKind."""

from __future__ import annotations

import pandera.pandas as pa

from app.ingestion.dataset_detector import DatasetKind
from app.ingestion.schemas.aggregator import AGGREGATOR_PAYOUTS_SCHEMA
from app.ingestion.schemas.banking import BANK_ACCOUNTS_SCHEMA, BANK_STATEMENT_SCHEMA
from app.ingestion.schemas.cash_upi import CASH_UPI_VARIANCE_SCHEMA
from app.ingestion.schemas.catering import CATERING_INVOICES_SCHEMA
from app.ingestion.schemas.daily_sales import DAILY_SALES_SCHEMA
from app.ingestion.schemas.outlets import OUTLETS_SCHEMA
from app.ingestion.schemas.petty_cash import PETTY_CASH_SCHEMA
from app.ingestion.schemas.purchases import PURCHASE_INVOICES_SCHEMA
from app.ingestion.schemas.vendors import VENDORS_SCHEMA

SCHEMA_REGISTRY: dict[DatasetKind, pa.DataFrameSchema] = {
    DatasetKind.OUTLETS: OUTLETS_SCHEMA,
    DatasetKind.DAILY_SALES: DAILY_SALES_SCHEMA,
    DatasetKind.CATERING_INVOICES: CATERING_INVOICES_SCHEMA,
    DatasetKind.AGGREGATOR_PAYOUTS: AGGREGATOR_PAYOUTS_SCHEMA,
    DatasetKind.VENDORS: VENDORS_SCHEMA,
    DatasetKind.PURCHASE_INVOICES: PURCHASE_INVOICES_SCHEMA,
    DatasetKind.PETTY_CASH: PETTY_CASH_SCHEMA,
    DatasetKind.CASH_UPI_VARIANCE: CASH_UPI_VARIANCE_SCHEMA,
    DatasetKind.BANK_ACCOUNTS: BANK_ACCOUNTS_SCHEMA,
    DatasetKind.BANK_STATEMENT: BANK_STATEMENT_SCHEMA,
}

__all__ = [
    "AGGREGATOR_PAYOUTS_SCHEMA",
    "BANK_ACCOUNTS_SCHEMA",
    "BANK_STATEMENT_SCHEMA",
    "CASH_UPI_VARIANCE_SCHEMA",
    "CATERING_INVOICES_SCHEMA",
    "DAILY_SALES_SCHEMA",
    "OUTLETS_SCHEMA",
    "PETTY_CASH_SCHEMA",
    "PURCHASE_INVOICES_SCHEMA",
    "SCHEMA_REGISTRY",
    "VENDORS_SCHEMA",
]
