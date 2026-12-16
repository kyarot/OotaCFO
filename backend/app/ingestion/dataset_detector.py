"""Deterministic dataset classification and header signature matching."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from app.ingestion.exceptions import DatasetDetectionError


class DatasetKind(str, Enum):
    """Canonical dataset identifiers across workbook sheets and CSV uploads."""

    README = "readme"
    SUMMARY = "summary"
    OUTLETS = "outlets"
    DAILY_SALES = "daily_sales"
    CATERING_INVOICES = "catering_invoices"
    AGGREGATOR_PAYOUTS = "aggregator_payouts"
    VENDORS = "vendors"
    PURCHASE_INVOICES = "purchase_invoices"
    VENDOR_PAYABLES = "vendor_payables"
    PETTY_CASH = "petty_cash"
    CASH_UPI_VARIANCE = "cash_upi_variance"
    BANK_ACCOUNTS = "bank_accounts"
    BANK_STATEMENT = "bank_statement"


@dataclass(frozen=True)
class DatasetContract:
    """Contract describing expected columns, category, and header layout for a dataset."""

    kind: DatasetKind
    display_name: str
    sheet_name: str
    category: str  # master | transactional | reconciliation | derived | documentation
    header_row: int | None
    expected_columns: tuple[str, ...]
    required_columns: tuple[str, ...]


DATASET_CONTRACTS: dict[DatasetKind, DatasetContract] = {
    DatasetKind.README: DatasetContract(
        kind=DatasetKind.README,
        display_name="Readme",
        sheet_name="Readme",
        category="documentation",
        header_row=None,
        expected_columns=(),
        required_columns=(),
    ),
    DatasetKind.SUMMARY: DatasetContract(
        kind=DatasetKind.SUMMARY,
        display_name="Summary",
        sheet_name="Summary",
        category="derived",
        header_row=None,
        expected_columns=(),
        required_columns=(),
    ),
    DatasetKind.OUTLETS: DatasetContract(
        kind=DatasetKind.OUTLETS,
        display_name="Outlets",
        sheet_name="Outlets",
        category="master",
        header_row=1,
        expected_columns=(
            "Outlet code",
            "Outlet",
            "Address",
            "Format",
            "Seats",
            "Swiggy restaurant ID",
            "Zomato restaurant ID",
            "UPI MID",
            "Card MID",
            "Outlet manager",
            "Cashiers",
            "POS",
        ),
        required_columns=("Outlet code", "Outlet", "Format"),
    ),
    DatasetKind.DAILY_SALES: DatasetContract(
        kind=DatasetKind.DAILY_SALES,
        display_name="Daily Sales",
        sheet_name="Daily sales",
        category="transactional",
        header_row=1,
        expected_columns=(
            "Date",
            "Day",
            "Month",
            "Outlet code",
            "Outlet",
            "Channel",
            "Orders",
            "Gross sales",
            "Discounts",
            "Loyalty redeemed",
            "Net sales",
            "GST @5%",
            "Total billed",
            "Cash",
            "UPI",
            "Card",
            "Collected by aggregator / on credit",
            "Aggregator commission",
            "GST on commission",
            "Penalties",
        ),
        required_columns=(
            "Date",
            "Outlet code",
            "Channel",
            "Orders",
            "Gross sales",
            "Net sales",
            "GST @5%",
            "Total billed",
        ),
    ),
    DatasetKind.CATERING_INVOICES: DatasetContract(
        kind=DatasetKind.CATERING_INVOICES,
        display_name="Catering Invoices",
        sheet_name="Catering invoices",
        category="transactional",
        header_row=1,
        expected_columns=(
            "Invoice no",
            "Invoice date",
            "Event date",
            "Client",
            "Billed by outlet",
            "Pax",
            "Rate per plate",
            "Gross",
            "Discount",
            "Net",
            "GST @5%",
            "Invoice total",
            "Credit days",
            "Due date",
            "Amount received",
            "Received on",
            "Balance",
            "Status",
        ),
        required_columns=(
            "Invoice no",
            "Invoice date",
            "Event date",
            "Client",
            "Billed by outlet",
            "Pax",
            "Rate per plate",
            "Net",
            "Invoice total",
            "Due date",
        ),
    ),
    DatasetKind.AGGREGATOR_PAYOUTS: DatasetContract(
        kind=DatasetKind.AGGREGATOR_PAYOUTS,
        display_name="Aggregator Payouts",
        sheet_name="Aggregator payouts",
        category="reconciliation",
        header_row=1,
        expected_columns=(
            "Settlement ID",
            "Aggregator",
            "Restaurant ID",
            "Period from",
            "Period to",
            "Orders",
            "Net order value",
            "Commission",
            "GST on commission (18%)",
            "Penalties",
            "Ads / promotions",
            "TDS 194-O",
            "Payout expected",
            "Payout date",
            "Amount received",
            "UTR",
            "Difference",
            "Status",
            "Remarks",
        ),
        required_columns=(
            "Settlement ID",
            "Aggregator",
            "Restaurant ID",
            "Period from",
            "Period to",
            "Orders",
            "Net order value",
            "Payout expected",
            "Payout date",
            "Status",
        ),
    ),
    DatasetKind.VENDORS: DatasetContract(
        kind=DatasetKind.VENDORS,
        display_name="Vendor Master",
        sheet_name="Vendors",
        category="master",
        header_row=1,
        expected_columns=(
            "Vendor ID",
            "Vendor name",
            "Category",
            "Status",
            "GSTIN",
            "Area",
            "Credit days",
            "Contact person",
            "Phone",
            "Bank",
            "Account no",
            "Onboarded on",
        ),
        required_columns=("Vendor ID", "Vendor name", "Category", "Status", "Credit days"),
    ),
    DatasetKind.PURCHASE_INVOICES: DatasetContract(
        kind=DatasetKind.PURCHASE_INVOICES,
        display_name="Purchase Invoices",
        sheet_name="Purchase invoices",
        category="transactional",
        header_row=1,
        expected_columns=(
            "Vendor invoice no",
            "Invoice date",
            "Vendor ID",
            "Vendor name (as on bill)",
            "Vendor GSTIN",
            "Bill to",
            "Category",
            "Description",
            "Taxable value",
            "GST rate",
            "CGST",
            "SGST",
            "IGST",
            "Invoice total",
            "Due date",
            "Amount paid",
            "Balance due",
            "Payment status",
            "Payment ref",
        ),
        required_columns=(
            "Vendor invoice no",
            "Invoice date",
            "Vendor ID",
            "Vendor name (as on bill)",
            "Bill to",
            "Category",
            "Taxable value",
            "GST rate",
            "Invoice total",
            "Due date",
            "Payment status",
        ),
    ),
    DatasetKind.VENDOR_PAYABLES: DatasetContract(
        kind=DatasetKind.VENDOR_PAYABLES,
        display_name="Vendor Payables",
        sheet_name="Vendor payables",
        category="derived",
        header_row=3,
        expected_columns=(
            "Vendor ID",
            "Vendor name",
            "Category",
            "Credit days",
            "No. of bills",
            "Invoiced",
            "Paid",
            "Outstanding",
            "Not yet due",
            "Overdue 1-30 days",
            "Overdue 31-60 days",
            "Overdue 61-90 days",
            "Overdue 90+ days",
        ),
        required_columns=("Vendor ID", "Vendor name", "No. of bills", "Invoiced", "Paid", "Outstanding"),
    ),
    DatasetKind.PETTY_CASH: DatasetContract(
        kind=DatasetKind.PETTY_CASH,
        display_name="Petty Cash",
        sheet_name="Petty cash",
        category="transactional",
        header_row=1,
        expected_columns=(
            "Date",
            "Outlet",
            "Item",
            "Paid to",
            "Amount",
            "Bill available",
            "Paid by (cashier)",
        ),
        required_columns=("Date", "Outlet", "Item", "Amount", "Bill available", "Paid by (cashier)"),
    ),
    DatasetKind.CASH_UPI_VARIANCE: DatasetContract(
        kind=DatasetKind.CASH_UPI_VARIANCE,
        display_name="Cash / UPI Variance",
        sheet_name="Cash-UPI variance",
        category="reconciliation",
        header_row=1,
        expected_columns=(
            "Date",
            "Outlet",
            "Cashier",
            "Cash as per POS",
            "UPI as per POS",
            "Cash counted at closing",
            "UPI as per payment app report",
            "Cash difference",
            "UPI difference",
            "Net difference",
            "Cashier remarks",
        ),
        required_columns=(
            "Date",
            "Outlet",
            "Cashier",
            "Cash as per POS",
            "UPI as per POS",
            "Cash counted at closing",
            "UPI as per payment app report",
            "Cash difference",
            "UPI difference",
            "Net difference",
        ),
    ),
    DatasetKind.BANK_ACCOUNTS: DatasetContract(
        kind=DatasetKind.BANK_ACCOUNTS,
        display_name="Bank Accounts",
        sheet_name="Bank accounts",
        category="master",
        header_row=1,
        expected_columns=(
            "Account",
            "Bank",
            "Branch",
            "Account no",
            "IFSC",
            "Type",
            "Used for",
            "Opening balance 1 Sep 2026",
        ),
        required_columns=("Account", "Bank", "Type"),
    ),
    DatasetKind.BANK_STATEMENT: DatasetContract(
        kind=DatasetKind.BANK_STATEMENT,
        display_name="Bank Transactions",
        sheet_name="Bank statement",
        category="transactional",
        header_row=1,
        expected_columns=(
            "Txn date",
            "Value date",
            "Narration",
            "Ref no",
            "Withdrawal (Dr)",
            "Deposit (Cr)",
            "Balance",
        ),
        required_columns=("Txn date", "Value date", "Narration", "Balance"),
    ),
}

EXPLICIT_DATASET_ALIASES: dict[str, DatasetKind] = {
    "outlets": DatasetKind.OUTLETS,
    "outlet master": DatasetKind.OUTLETS,
    "daily sales": DatasetKind.DAILY_SALES,
    "daily_sales": DatasetKind.DAILY_SALES,
    "catering invoices": DatasetKind.CATERING_INVOICES,
    "catering_invoices": DatasetKind.CATERING_INVOICES,
    "aggregator payouts": DatasetKind.AGGREGATOR_PAYOUTS,
    "aggregator_payouts": DatasetKind.AGGREGATOR_PAYOUTS,
    "vendors": DatasetKind.VENDORS,
    "vendor master": DatasetKind.VENDORS,
    "purchase invoices": DatasetKind.PURCHASE_INVOICES,
    "purchase_invoices": DatasetKind.PURCHASE_INVOICES,
    "vendor payables": DatasetKind.VENDOR_PAYABLES,
    "vendor_payables": DatasetKind.VENDOR_PAYABLES,
    "petty cash": DatasetKind.PETTY_CASH,
    "petty_cash": DatasetKind.PETTY_CASH,
    "cash / upi variance": DatasetKind.CASH_UPI_VARIANCE,
    "cash-upi variance": DatasetKind.CASH_UPI_VARIANCE,
    "cash_upi_variance": DatasetKind.CASH_UPI_VARIANCE,
    "bank accounts": DatasetKind.BANK_ACCOUNTS,
    "bank_accounts": DatasetKind.BANK_ACCOUNTS,
    "bank transactions": DatasetKind.BANK_STATEMENT,
    "bank statement": DatasetKind.BANK_STATEMENT,
    "bank_statement": DatasetKind.BANK_STATEMENT,
}


def resolve_explicit_dataset_type(dataset_type: str) -> DatasetKind | None:
    """Resolve user-supplied dataset_type; returns None for 'Auto-detect'."""
    cleaned = (dataset_type or "").strip()
    if not cleaned or cleaned.lower() in {"auto-detect", "auto", "autodetect"}:
        return None
    kind = EXPLICIT_DATASET_ALIASES.get(cleaned.lower())
    if kind is None:
        raise DatasetDetectionError(
            f"Unsupported dataset_type '{dataset_type}'. Choose 'Auto-detect' or a supported dataset name.",
            details={"dataset_type": dataset_type},
        )
    return kind


def detect_dataset_from_headers(headers: list[str], *, source_name: str = "") -> DatasetKind:
    """Deterministically identify a dataset from exact header signatures; fail if ambiguous."""
    cleaned_headers = [str(h).strip() for h in headers if h is not None and str(h).strip()]
    header_set = set(cleaned_headers)
    if not header_set:
        raise DatasetDetectionError(
            f"Cannot detect dataset for '{source_name}': header row is empty.",
            details={"headers": cleaned_headers},
        )

    matches: list[DatasetKind] = []
    exact_matches: list[DatasetKind] = []
    for kind, contract in DATASET_CONTRACTS.items():
        if not contract.required_columns:
            continue
        if cleaned_headers == list(contract.expected_columns):
            exact_matches.append(kind)
        if set(contract.required_columns).issubset(header_set):
            matches.append(kind)

    if len(exact_matches) == 1:
        return exact_matches[0]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise DatasetDetectionError(
            f"Ambiguous CSV headers in '{source_name}': matches {[m.value for m in matches]}. "
            "Please select the dataset type explicitly.",
            details={"headers": cleaned_headers, "candidates": [m.value for m in matches]},
        )

    raise DatasetDetectionError(
        f"Unrecognized headers in '{source_name}'. Please select the dataset type explicitly or check column names.",
        details={"headers": cleaned_headers},
    )


def validate_headers_for_dataset(
    headers: list[str],
    kind: DatasetKind,
    *,
    source_name: str = "",
) -> list[str]:
    """Validate that required columns exist and return any unknown extra headers."""
    contract = DATASET_CONTRACTS[kind]
    if not contract.expected_columns:
        return []
    cleaned = [str(h).strip() for h in headers if h is not None and str(h).strip()]
    header_set = set(cleaned)
    missing = [col for col in contract.required_columns if col not in header_set]
    if missing:
        raise DatasetDetectionError(
            f"Source '{source_name}' is missing required columns for '{contract.display_name}': {missing}.",
            details={"dataset": kind.value, "missing_columns": missing, "found_columns": cleaned},
        )
    unknown = [col for col in cleaned if col not in set(contract.expected_columns)]
    return unknown
