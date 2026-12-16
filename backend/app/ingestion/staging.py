"""Dataset normalization, staging orchestration, Pandera/financial checks, and quarantine."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from app.ingestion.dataset_detector import DatasetKind
from app.ingestion.lineage import compute_row_fingerprint, to_json_safe
from app.ingestion.normalizer import (
    MONEY_QUANT,
    OutletLookupIndex,
    RATE_QUANT,
    clean_str,
    compute_petty_cash_fingerprint,
    normalize_identifier,
    normalize_invoice_number,
    parse_bank_narration_metadata,
    parse_business_date,
    parse_decimal,
    parse_int_strict,
    parse_yes_no_bool,
    resolve_gstin_status,
    resolve_purchase_invoice_date,
)
from app.ingestion.validators import (
    ValidationFinding,
    collect_data_quality_findings,
    validate_cross_sheet_relationships,
    validate_financial_records,
    validate_structural_records,
)
from app.ingestion.workbook_reader import ParsedDataset, ParsedRow

_BANK_ACCOUNT_TYPE_MAP: dict[str, tuple[str, str]] = {
    "current account": ("MAIN_HDFC_4521", "bank_current"),
    "payment gateway": ("UPI_PAYTM_GW", "payment_gateway"),
    "card acquiring": ("CARD_HDFC_POS", "card_acquirer"),
    "cash in hand": ("OUTLET_CASH_HAND", "cash_in_hand"),
}


@dataclass
class StagedRow:
    """One staged row holding raw, normalized, lineage, and row-level quarantine state."""

    dataset_kind: DatasetKind
    source_sheet: str
    source_row_number: int
    raw_payload: dict[str, Any]
    normalized_payload: dict[str, Any]
    transforms: list[str]
    fingerprint: str
    errors: list[ValidationFinding] = field(default_factory=list)
    warnings: list[ValidationFinding] = field(default_factory=list)

    @property
    def is_accepted(self) -> bool:
        return not any(f.severity in ("ERROR", "FATAL") for f in self.errors)


@dataclass
class StagedDataset:
    """Staging summary and rows for one worksheet or CSV file."""

    dataset_kind: DatasetKind
    source_sheet: str
    category: str
    headers: list[str]
    unknown_columns: list[str]
    rows: list[StagedRow] = field(default_factory=list)
    snapshots: list[dict[str, Any]] = field(default_factory=list)
    findings: list[ValidationFinding] = field(default_factory=list)

    @property
    def total_rows(self) -> int:
        if self.dataset_kind in (DatasetKind.README, DatasetKind.SUMMARY):
            return len(self.snapshots)
        if self.dataset_kind == DatasetKind.VENDOR_PAYABLES:
            return sum(1 for s in self.snapshots if s.get("snapshot_type") == "vendor_payables_line")
        return len(self.rows)

    @property
    def accepted_rows(self) -> int:
        if self.dataset_kind in (DatasetKind.README, DatasetKind.SUMMARY, DatasetKind.VENDOR_PAYABLES):
            return self.total_rows
        return sum(1 for r in self.rows if r.is_accepted)

    @property
    def rejected_rows(self) -> int:
        if self.dataset_kind in (DatasetKind.README, DatasetKind.SUMMARY, DatasetKind.VENDOR_PAYABLES):
            return 0
        return sum(1 for r in self.rows if not r.is_accepted)


@dataclass
class StagingBatchResult:
    """Complete staged result across all worksheets/files prior to canonical commit."""

    datasets: list[StagedDataset] = field(default_factory=list)
    unknown_sheets: list[str] = field(default_factory=list)
    findings: list[ValidationFinding] = field(default_factory=list)
    reconciliation_summary: dict[str, Any] = field(default_factory=dict)
    outlet_index: OutletLookupIndex = field(default_factory=OutletLookupIndex)
    vendors_by_id: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def has_fatal(self) -> bool:
        return any(f.severity == "FATAL" for f in self.findings)

    @property
    def error_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "ERROR")

    @property
    def warning_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "WARNING")

    @property
    def info_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "INFO")

    @property
    def total_canonical_rows(self) -> int:
        return sum(
            len(d.rows)
            for d in self.datasets
            if d.dataset_kind not in (DatasetKind.README, DatasetKind.SUMMARY, DatasetKind.VENDOR_PAYABLES)
        )

    @property
    def accepted_canonical_rows(self) -> int:
        return sum(
            d.accepted_rows
            for d in self.datasets
            if d.dataset_kind not in (DatasetKind.README, DatasetKind.SUMMARY, DatasetKind.VENDOR_PAYABLES)
        )

    @property
    def rejected_canonical_rows(self) -> int:
        return sum(
            d.rejected_rows
            for d in self.datasets
            if d.dataset_kind not in (DatasetKind.README, DatasetKind.SUMMARY, DatasetKind.VENDOR_PAYABLES)
        )


def _err(sheet: str, row_num: int, field_name: str, code: str, desc: str, raw_val: Any = None) -> ValidationFinding:
    return ValidationFinding(
        severity="ERROR",
        error_code=code,
        source_sheet=sheet,
        source_row_number=row_num,
        field_name=field_name,
        description=desc,
        raw_value=None if raw_val is None else str(raw_val),
    )


def _parse_money_field(
    raw: dict[str, Any],
    col: str,
    *,
    sheet: str,
    row_num: int,
    required: bool,
    errors: list[ValidationFinding],
    default: Decimal | None = None,
) -> Decimal | None:
    val = raw.get(col)
    dec, err = parse_decimal(val, quant=MONEY_QUANT, field_name=col)
    if err:
        errors.append(_err(sheet, row_num, col, "invalid_decimal", err, val))
        return None
    if dec is None:
        if required:
            errors.append(_err(sheet, row_num, col, "missing_required_amount", f"Missing required amount '{col}'."))
            return None
        return default
    return dec


def _parse_int_field(
    raw: dict[str, Any],
    col: str,
    *,
    sheet: str,
    row_num: int,
    required: bool,
    errors: list[ValidationFinding],
) -> int | None:
    val = raw.get(col)
    iv, err = parse_int_strict(val, field_name=col)
    if err:
        errors.append(_err(sheet, row_num, col, "invalid_integer", err, val))
        return None
    if iv is None and required:
        errors.append(_err(sheet, row_num, col, "missing_required_integer", f"Missing required integer '{col}'."))
    return iv


def _normalize_row(
    parsed_row: ParsedRow,
    *,
    outlet_index: OutletLookupIndex,
    vendors_by_id: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], list[str], list[ValidationFinding]]:
    kind = parsed_row.dataset_kind
    raw = parsed_row.raw_payload
    sheet = parsed_row.source_sheet
    row_num = parsed_row.source_row_number
    errors: list[ValidationFinding] = []
    transforms: list[str] = []
    norm: dict[str, Any] = {"_source_sheet": sheet, "_source_row_number": row_num}

    if kind == DatasetKind.OUTLETS:
        code = normalize_identifier(raw.get("Outlet code"))
        name = clean_str(raw.get("Outlet"))
        fmt = clean_str(raw.get("Format"))
        seats = _parse_int_field(raw, "Seats", sheet=sheet, row_num=row_num, required=False, errors=errors)
        cashiers_raw = clean_str(raw.get("Cashiers"))
        cashier_list = [c.strip() for c in cashiers_raw.split(",") if c.strip()] if cashiers_raw else []
        if not code:
            errors.append(_err(sheet, row_num, "Outlet code", "missing_outlet_code", "Missing Outlet code."))
        if not name:
            errors.append(_err(sheet, row_num, "Outlet", "missing_outlet_name", "Missing Outlet name."))
        if not fmt:
            errors.append(_err(sheet, row_num, "Format", "missing_outlet_format", "Missing Outlet Format."))
        norm.update(
            {
                "outlet_code": code,
                "outlet_name": name,
                "address": clean_str(raw.get("Address")),
                "outlet_format": fmt,
                "is_central_kitchen": bool(code and code.upper() == "CK"),
                "seats": seats,
                "swiggy_restaurant_id": normalize_identifier(raw.get("Swiggy restaurant ID")),
                "zomato_restaurant_id": normalize_identifier(raw.get("Zomato restaurant ID")),
                "upi_mid": normalize_identifier(raw.get("UPI MID")),
                "card_mid": normalize_identifier(raw.get("Card MID")),
                "outlet_manager": clean_str(raw.get("Outlet manager")),
                "cashiers_raw": cashiers_raw,
                "cashier_names": cashier_list,
                "pos_system": clean_str(raw.get("POS")),
            }
        )

    elif kind == DatasetKind.VENDORS:
        vid = normalize_identifier(raw.get("Vendor ID"))
        vname = clean_str(raw.get("Vendor name"))
        cat = clean_str(raw.get("Category"))
        st = clean_str(raw.get("Status"))
        cdays = _parse_int_field(raw, "Credit days", sheet=sheet, row_num=row_num, required=True, errors=errors)
        onb_raw = raw.get("Onboarded on")
        onb_date = None
        if onb_raw is not None and str(onb_raw).strip() != "":
            onb_res = parse_business_date(onb_raw)
            if onb_res.value is None:
                errors.append(_err(sheet, row_num, "Onboarded on", "invalid_date", onb_res.error or "Invalid date", onb_raw))
            else:
                onb_date = onb_res.value
        norm.update(
            {
                "vendor_id": vid,
                "vendor_name": vname,
                "category": cat,
                "status": st,
                "gstin": clean_str(raw.get("GSTIN")),
                "area": clean_str(raw.get("Area")),
                "credit_days": cdays,
                "contact_person": clean_str(raw.get("Contact person")),
                "phone_masked": normalize_identifier(raw.get("Phone")),
                "bank_name": clean_str(raw.get("Bank")),
                "account_no_masked": normalize_identifier(raw.get("Account no")),
                "onboarded_on": onb_date,
            }
        )

    elif kind == DatasetKind.BANK_ACCOUNTS:
        acc_name = clean_str(raw.get("Account"))
        raw_type = clean_str(raw.get("Type")) or ""
        mapped = _BANK_ACCOUNT_TYPE_MAP.get(raw_type.lower())
        if not mapped:
            errors.append(_err(sheet, row_num, "Type", "unknown_account_type", f"Unknown bank account type {raw_type!r}.", raw_type))
            acc_code, acc_type = (acc_name or "UNKNOWN").upper()[:64], "unknown"
        else:
            acc_code, acc_type = mapped
        ob = _parse_money_field(
            raw, "Opening balance 1 Sep 2026", sheet=sheet, row_num=row_num, required=False, errors=errors, default=None
        )
        norm.update(
            {
                "account_code": acc_code,
                "account_name": acc_name,
                "account_type": acc_type,
                "institution_name": clean_str(raw.get("Bank")),
                "branch_or_scope": clean_str(raw.get("Branch")),
                "account_number_masked": normalize_identifier(raw.get("Account no")),
                "ifsc_masked": clean_str(raw.get("IFSC")),
                "used_for": clean_str(raw.get("Used for")),
                "opening_balance": ob,
            }
        )

    elif kind == DatasetKind.DAILY_SALES:
        d_res = parse_business_date(raw.get("Date"))
        if d_res.value is None:
            errors.append(_err(sheet, row_num, "Date", "invalid_date", d_res.error or "Invalid date", raw.get("Date")))
        ocode = normalize_identifier(raw.get("Outlet code"))
        channel = clean_str(raw.get("Channel"))
        orders = _parse_int_field(raw, "Orders", sheet=sheet, row_num=row_num, required=True, errors=errors)
        gross = _parse_money_field(raw, "Gross sales", sheet=sheet, row_num=row_num, required=True, errors=errors)
        disc = _parse_money_field(raw, "Discounts", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00"))
        loy = _parse_money_field(raw, "Loyalty redeemed", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00"))
        net = _parse_money_field(raw, "Net sales", sheet=sheet, row_num=row_num, required=True, errors=errors)
        gst = _parse_money_field(raw, "GST @5%", sheet=sheet, row_num=row_num, required=True, errors=errors)
        total = _parse_money_field(raw, "Total billed", sheet=sheet, row_num=row_num, required=True, errors=errors)
        cash = _parse_money_field(raw, "Cash", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00"))
        upi = _parse_money_field(raw, "UPI", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00"))
        card = _parse_money_field(raw, "Card", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00"))
        agg_col = _parse_money_field(
            raw, "Collected by aggregator / on credit", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00")
        )
        comm = _parse_money_field(raw, "Aggregator commission", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00"))
        gst_c = _parse_money_field(raw, "GST on commission", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00"))
        pen = _parse_money_field(raw, "Penalties", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00"))
        norm.update(
            {
                "sale_date": d_res.value,
                "outlet_code": ocode,
                "channel": channel,
                "orders_count": orders,
                "gross_sales": gross,
                "discounts": disc,
                "loyalty_redeemed": loy,
                "net_sales": net,
                "gst_rate": Decimal("0.0500"),
                "gst_amount": gst,
                "total_billed": total,
                "cash_amount": cash,
                "upi_amount": upi,
                "card_amount": card,
                "credit_or_aggregator_amount": agg_col,
                "aggregator_commission": comm,
                "gst_on_commission": gst_c,
                "penalties": pen,
                "is_catering_channel": bool(channel and channel.lower() == "catering"),
            }
        )

    elif kind == DatasetKind.CATERING_INVOICES:
        inv_res = parse_business_date(raw.get("Invoice date"))
        evt_res = parse_business_date(raw.get("Event date"))
        due_res = parse_business_date(raw.get("Due date"))
        for lbl, res in (("Invoice date", inv_res), ("Event date", evt_res), ("Due date", due_res)):
            if res.value is None:
                errors.append(_err(sheet, row_num, lbl, "invalid_date", res.error or "Invalid date", raw.get(lbl)))
        rec_on = None
        if raw.get("Received on") is not None and str(raw.get("Received on")).strip() != "":
            rec_res = parse_business_date(raw.get("Received on"))
            if rec_res.value is None:
                errors.append(_err(sheet, row_num, "Received on", "invalid_date", rec_res.error or "Invalid date", raw.get("Received on")))
            else:
                rec_on = rec_res.value

        raw_outlet = clean_str(raw.get("Billed by outlet"))
        outlet_code, o_trans = outlet_index.resolve_outlet_code(raw_outlet)
        transforms.extend(o_trans)
        if not outlet_code:
            errors.append(_err(sheet, row_num, "Billed by outlet", "unknown_outlet", f"Unknown outlet '{raw_outlet}'.", raw_outlet))

        norm.update(
            {
                "invoice_no": normalize_identifier(raw.get("Invoice no")),
                "invoice_date": inv_res.value,
                "event_date": evt_res.value,
                "client_name": clean_str(raw.get("Client")),
                "outlet_code": outlet_code,
                "billed_by_outlet_raw": raw_outlet,
                "pax": _parse_int_field(raw, "Pax", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "rate_per_plate": _parse_money_field(raw, "Rate per plate", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "gross_amount": _parse_money_field(raw, "Gross", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "discount_amount": _parse_money_field(raw, "Discount", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00")),
                "net_amount": _parse_money_field(raw, "Net", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "gst_rate": Decimal("0.0500"),
                "gst_amount": _parse_money_field(raw, "GST @5%", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "invoice_total": _parse_money_field(raw, "Invoice total", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "credit_days": _parse_int_field(raw, "Credit days", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "due_date": due_res.value,
                "amount_received": _parse_money_field(raw, "Amount received", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00")),
                "received_on": rec_on,
                "balance_due": _parse_money_field(raw, "Balance", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "status": clean_str(raw.get("Status")),
            }
        )

    elif kind == DatasetKind.AGGREGATOR_PAYOUTS:
        p_from = parse_business_date(raw.get("Period from"))
        p_to = parse_business_date(raw.get("Period to"))
        p_dt = parse_business_date(raw.get("Payout date"))
        for lbl, res in (("Period from", p_from), ("Period to", p_to), ("Payout date", p_dt)):
            if res.value is None:
                errors.append(_err(sheet, row_num, lbl, "invalid_date", res.error or "Invalid date", raw.get(lbl)))

        agg = clean_str(raw.get("Aggregator"))
        rest_id = normalize_identifier(raw.get("Restaurant ID"))
        outlet_code: str | None = None
        if agg == "Swiggy" and rest_id:
            outlet_code = outlet_index.swiggy_id_to_code.get(rest_id)
        elif agg == "Zomato" and rest_id:
            outlet_code = outlet_index.zomato_id_to_code.get(rest_id)

        comm_rate = Decimal("0.2200") if agg == "Swiggy" else (Decimal("0.2000") if agg == "Zomato" else None)
        norm.update(
            {
                "settlement_id": normalize_identifier(raw.get("Settlement ID")),
                "aggregator": agg,
                "restaurant_id": rest_id,
                "outlet_code": outlet_code,
                "period_from": p_from.value,
                "period_to": p_to.value,
                "orders_count": _parse_int_field(raw, "Orders", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "net_order_value": _parse_money_field(raw, "Net order value", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "commission_rate": comm_rate,
                "commission": _parse_money_field(raw, "Commission", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "gst_on_commission": _parse_money_field(raw, "GST on commission (18%)", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "penalties": _parse_money_field(raw, "Penalties", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00")),
                "ads_promotions": _parse_money_field(raw, "Ads / promotions", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00")),
                "tds_194o": _parse_money_field(raw, "TDS 194-O", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00")),
                "payout_expected": _parse_money_field(raw, "Payout expected", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "payout_date": p_dt.value,
                "amount_received": _parse_money_field(raw, "Amount received", sheet=sheet, row_num=row_num, required=False, errors=errors, default=None),
                "utr": normalize_identifier(raw.get("UTR")),
                "difference": _parse_money_field(raw, "Difference", sheet=sheet, row_num=row_num, required=False, errors=errors, default=None),
                "status": clean_str(raw.get("Status")),
                "remarks": clean_str(raw.get("Remarks")),
            }
        )

    elif kind == DatasetKind.PURCHASE_INVOICES:
        vid = normalize_identifier(raw.get("Vendor ID"))
        vendor_rec = vendors_by_id.get(vid or "")
        due_res = parse_business_date(raw.get("Due date"))
        if due_res.value is None:
            errors.append(_err(sheet, row_num, "Due date", "invalid_date", due_res.error or "Invalid due date", raw.get("Due date")))

        inv_date_res = resolve_purchase_invoice_date(
            raw.get("Invoice date"),
            due_date=due_res.value,
            vendor_credit_days=vendor_rec.get("credit_days") if vendor_rec else None,
        )
        if inv_date_res.validation_status in ("invalid", "quarantined_mismatch"):
            errors.append(
                _err(
                    sheet,
                    row_num,
                    "Invoice date",
                    f"invoice_date_{inv_date_res.validation_status}",
                    inv_date_res.error or "Purchase invoice date validation failed.",
                    inv_date_res.raw_text,
                )
            )
        transforms.append(f"invoice_date:{inv_date_res.parsing_rule}->{inv_date_res.validation_status}")

        raw_gstin, master_gstin, gstin_status = resolve_gstin_status(
            clean_str(raw.get("Vendor GSTIN")),
            vendor_rec.get("gstin") if vendor_rec else None,
        )

        bill_to_raw = clean_str(raw.get("Bill to"))
        cc_code, parent_code, cc_type, cc_trans = outlet_index.resolve_cost_center(bill_to_raw)
        transforms.extend(cc_trans)
        if not cc_code:
            errors.append(_err(sheet, row_num, "Bill to", "unknown_cost_center", f"Unmapped Bill to '{bill_to_raw}'.", bill_to_raw))

        gst_rate, gr_err = parse_decimal(raw.get("GST rate"), quant=RATE_QUANT, field_name="GST rate")
        if gr_err or gst_rate is None:
            errors.append(_err(sheet, row_num, "GST rate", "invalid_rate", gr_err or "Missing GST rate.", raw.get("GST rate")))

        inv_no = normalize_identifier(raw.get("Vendor invoice no"))
        norm.update(
            {
                "vendor_invoice_no": inv_no,
                "normalized_vendor_invoice_no": normalize_invoice_number(inv_no),
                "raw_invoice_date": inv_date_res.raw_text or str(raw.get("Invoice date") or ""),
                "invoice_date": inv_date_res.value,
                "date_parsing_rule": inv_date_res.parsing_rule,
                "date_validation_status": inv_date_res.validation_status,
                "vendor_id": vid,
                "vendor_name_as_on_bill": clean_str(raw.get("Vendor name (as on bill)")),
                "raw_vendor_gstin": raw_gstin,
                "master_reference_gstin": master_gstin,
                "gstin_resolution_status": gstin_status,
                "bill_to_raw": bill_to_raw,
                "cost_center_code": cc_code,
                "parent_outlet_code": parent_code,
                "cost_center_type": cc_type,
                "category": clean_str(raw.get("Category")),
                "description": clean_str(raw.get("Description")),
                "taxable_value": _parse_money_field(raw, "Taxable value", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "gst_rate": gst_rate,
                "cgst": _parse_money_field(raw, "CGST", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00")),
                "sgst": _parse_money_field(raw, "SGST", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00")),
                "igst": _parse_money_field(raw, "IGST", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00")),
                "invoice_total": _parse_money_field(raw, "Invoice total", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "due_date": due_res.value,
                "amount_paid": _parse_money_field(raw, "Amount paid", sheet=sheet, row_num=row_num, required=False, errors=errors, default=Decimal("0.00")),
                "balance_due": _parse_money_field(raw, "Balance due", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "payment_status": clean_str(raw.get("Payment status")),
                "source_payment_ref": normalize_identifier(raw.get("Payment ref")),
            }
        )

    elif kind == DatasetKind.PETTY_CASH:
        d_res = parse_business_date(raw.get("Date"))
        if d_res.value is None:
            errors.append(_err(sheet, row_num, "Date", "invalid_date", d_res.error or "Invalid date", raw.get("Date")))
        outlet_raw = clean_str(raw.get("Outlet"))
        outlet_code, o_trans = outlet_index.resolve_outlet_code(outlet_raw)
        transforms.extend(o_trans)
        if not outlet_code:
            errors.append(_err(sheet, row_num, "Outlet", "unknown_outlet", f"Unknown outlet '{outlet_raw}'.", outlet_raw))

        bill_bool, b_err = parse_yes_no_bool(raw.get("Bill available"))
        if b_err:
            errors.append(_err(sheet, row_num, "Bill available", "invalid_boolean", b_err, raw.get("Bill available")))

        amt = _parse_money_field(raw, "Amount", sheet=sheet, row_num=row_num, required=True, errors=errors)
        item = clean_str(raw.get("Item"))
        cashier = clean_str(raw.get("Paid by (cashier)"))
        fp = (
            compute_petty_cash_fingerprint(
                txn_date=d_res.value,
                outlet_code=outlet_code,
                item=item,
                amount=amt,
                paid_by_cashier=cashier,
            )
            if d_res.value and outlet_code and item and amt and cashier
            else None
        )
        norm.update(
            {
                "txn_date": d_res.value,
                "outlet_code": outlet_code,
                "outlet_raw": outlet_raw,
                "item": item,
                "paid_to": clean_str(raw.get("Paid to")),
                "amount": amt,
                "bill_available": bill_bool,
                "paid_by_cashier": cashier,
                "duplicate_fingerprint": fp,
            }
        )

    elif kind == DatasetKind.CASH_UPI_VARIANCE:
        d_res = parse_business_date(raw.get("Date"))
        if d_res.value is None:
            errors.append(_err(sheet, row_num, "Date", "invalid_date", d_res.error or "Invalid date", raw.get("Date")))
        outlet_raw = clean_str(raw.get("Outlet"))
        outlet_code, o_trans = outlet_index.resolve_outlet_code(outlet_raw)
        transforms.extend(o_trans)
        if not outlet_code:
            errors.append(_err(sheet, row_num, "Outlet", "unknown_outlet", f"Unknown outlet '{outlet_raw}'.", outlet_raw))

        remarks = clean_str(raw.get("Cashier remarks"))
        norm.update(
            {
                "business_date": d_res.value,
                "outlet_code": outlet_code,
                "outlet_raw": outlet_raw,
                "cashier": clean_str(raw.get("Cashier")),
                "cash_per_pos": _parse_money_field(raw, "Cash as per POS", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "upi_per_pos": _parse_money_field(raw, "UPI as per POS", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "cash_counted": _parse_money_field(raw, "Cash counted at closing", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "upi_per_app_report": _parse_money_field(raw, "UPI as per payment app report", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "cash_difference": _parse_money_field(raw, "Cash difference", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "upi_difference": _parse_money_field(raw, "UPI difference", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "net_difference": _parse_money_field(raw, "Net difference", sheet=sheet, row_num=row_num, required=True, errors=errors),
                "cashier_remarks": remarks,
            }
        )

    elif kind == DatasetKind.BANK_STATEMENT:
        tx_res = parse_business_date(raw.get("Txn date"))
        val_res = parse_business_date(raw.get("Value date"))
        if tx_res.value is None:
            errors.append(_err(sheet, row_num, "Txn date", "invalid_date", tx_res.error or "Invalid date", raw.get("Txn date")))
        if val_res.value is None:
            errors.append(_err(sheet, row_num, "Value date", "invalid_date", val_res.error or "Invalid date", raw.get("Value date")))

        narration = clean_str(raw.get("Narration")) or ""
        ref_no = normalize_identifier(raw.get("Ref no"))
        dr = _parse_money_field(raw, "Withdrawal (Dr)", sheet=sheet, row_num=row_num, required=False, errors=errors, default=None)
        cr = _parse_money_field(raw, "Deposit (Cr)", sheet=sheet, row_num=row_num, required=False, errors=errors, default=None)
        bal = _parse_money_field(raw, "Balance", sheet=sheet, row_num=row_num, required=True, errors=errors)
        meta = parse_bank_narration_metadata(narration, outlet_index=outlet_index)
        is_opening = meta["txn_category"] == "opening_balance" and ref_no is None and dr is None and cr is None
        if is_opening:
            transforms.append("classified_bank_opening_balance_snapshot")
        norm.update(
            {
                "txn_date": tx_res.value,
                "value_date": val_res.value,
                "narration": narration,
                "ref_no": ref_no,
                "withdrawal_dr": dr,
                "deposit_cr": cr,
                "balance": bal,
                "txn_category": meta["txn_category"],
                "extracted_utr": meta["extracted_utr"],
                "extracted_mid": meta["extracted_mid"],
                "outlet_code": meta["outlet_code"],
                "_is_opening_balance": is_opening,
            }
        )

    norm["_transforms"] = transforms
    return norm, transforms, errors


_PROCESS_PRIORITY: dict[DatasetKind, int] = {
    DatasetKind.README: 0,
    DatasetKind.OUTLETS: 1,
    DatasetKind.VENDORS: 2,
    DatasetKind.BANK_ACCOUNTS: 3,
    DatasetKind.DAILY_SALES: 4,
    DatasetKind.CATERING_INVOICES: 5,
    DatasetKind.BANK_STATEMENT: 6,
    DatasetKind.AGGREGATOR_PAYOUTS: 7,
    DatasetKind.PURCHASE_INVOICES: 8,
    DatasetKind.PETTY_CASH: 9,
    DatasetKind.CASH_UPI_VARIANCE: 10,
    DatasetKind.VENDOR_PAYABLES: 11,
    DatasetKind.SUMMARY: 12,
}


_CANONICAL_SHEET_BY_KIND: dict[str, DatasetKind] = {
    "Readme": DatasetKind.README,
    "Summary": DatasetKind.SUMMARY,
    "Outlets": DatasetKind.OUTLETS,
    "Daily sales": DatasetKind.DAILY_SALES,
    "Catering invoices": DatasetKind.CATERING_INVOICES,
    "Aggregator payouts": DatasetKind.AGGREGATOR_PAYOUTS,
    "Vendors": DatasetKind.VENDORS,
    "Purchase invoices": DatasetKind.PURCHASE_INVOICES,
    "Vendor payables": DatasetKind.VENDOR_PAYABLES,
    "Petty cash": DatasetKind.PETTY_CASH,
    "Cash-UPI variance": DatasetKind.CASH_UPI_VARIANCE,
    "Bank accounts": DatasetKind.BANK_ACCOUNTS,
    "Bank statement": DatasetKind.BANK_STATEMENT,
}


def stage_parsed_datasets(
    parsed_datasets: list[ParsedDataset],
    *,
    unknown_sheets: list[str] | None = None,
    existing_outlets: OutletLookupIndex | None = None,
    existing_vendors: dict[str, dict[str, Any]] | None = None,
    existing_account_codes: set[str] | None = None,
) -> StagingBatchResult:
    """Normalize, structurally validate (Pandera), and cross-check all parsed datasets."""
    result = StagingBatchResult(unknown_sheets=list(unknown_sheets or []))
    known_accounts: set[str] = set(existing_account_codes or set())
    has_db_context = existing_account_codes is not None
    if existing_outlets is not None:
        result.outlet_index = existing_outlets
    if existing_vendors is not None:
        result.vendors_by_id = dict(existing_vendors)

    for sheet_name in result.unknown_sheets:
        result.findings.append(
            ValidationFinding(
                severity="ERROR",
                error_code="unknown_worksheet",
                source_sheet=sheet_name,
                source_row_number=None,
                field_name=None,
                description=f"Unrecognized worksheet '{sheet_name}' cannot be silently skipped.",
            )
        )

    ordered = sorted(parsed_datasets, key=lambda d: _PROCESS_PRIORITY.get(d.dataset_kind, 99))
    normalized_by_kind: dict[DatasetKind, list[dict[str, Any]]] = defaultdict(list)
    snapshots_by_kind: dict[DatasetKind, list[dict[str, Any]]] = defaultdict(list)

    for ds in ordered:
        kind = ds.dataset_kind
        category = (
            "documentation"
            if kind == DatasetKind.README
            else ("derived" if kind in (DatasetKind.SUMMARY, DatasetKind.VENDOR_PAYABLES) else "canonical")
        )
        staged_ds = StagedDataset(
            dataset_kind=kind,
            source_sheet=ds.source_sheet,
            category=category,
            headers=ds.headers,
            unknown_columns=ds.unknown_columns,
            snapshots=list(ds.snapshots),
        )
        snapshots_by_kind[kind].extend(ds.snapshots)

        if ds.unknown_columns:
            staged_ds.findings.append(
                ValidationFinding(
                    severity="WARNING",
                    error_code="unexpected_columns_present",
                    source_sheet=ds.source_sheet,
                    source_row_number=None,
                    field_name=None,
                    description=f"Unexpected extra columns observed: {ds.unknown_columns}",
                )
            )

        # Preserve derived/documentation rows in raw_import_rows without forcing canonical entity checks
        if kind in (DatasetKind.README, DatasetKind.SUMMARY, DatasetKind.VENDOR_PAYABLES):
            for pr in ds.rows:
                staged_ds.rows.append(
                    StagedRow(
                        dataset_kind=kind,
                        source_sheet=pr.source_sheet,
                        source_row_number=pr.source_row_number,
                        raw_payload=pr.raw_payload,
                        normalized_payload=pr.raw_payload,
                        transforms=["derived_snapshot_only"],
                        fingerprint=compute_row_fingerprint(kind, pr.raw_payload),
                    )
                )
            result.datasets.append(staged_ds)
            continue

        norm_records: list[dict[str, Any]] = []
        staged_rows: list[StagedRow] = []

        for pr in ds.rows:
            norm, transforms, row_errors = _normalize_row(
                pr,
                outlet_index=result.outlet_index,
                vendors_by_id=result.vendors_by_id,
            )
            norm_records.append(norm)
            sr = StagedRow(
                dataset_kind=kind,
                source_sheet=pr.source_sheet,
                source_row_number=pr.source_row_number,
                raw_payload=pr.raw_payload,
                normalized_payload=to_json_safe(norm),
                transforms=transforms,
                fingerprint=compute_row_fingerprint(kind, norm),
                errors=list(row_errors),
            )
            staged_rows.append(sr)

            if kind == DatasetKind.OUTLETS and not row_errors and norm.get("outlet_code"):
                result.outlet_index.register_outlet(
                    outlet_code=norm["outlet_code"],
                    outlet_name=norm["outlet_name"],
                    swiggy_id=norm.get("swiggy_restaurant_id"),
                    zomato_id=norm.get("zomato_restaurant_id"),
                    upi_mid=norm.get("upi_mid"),
                    card_mid=norm.get("card_mid"),
                    cashiers=norm.get("cashier_names"),
                )
            elif kind == DatasetKind.VENDORS and not row_errors and norm.get("vendor_id"):
                result.vendors_by_id[norm["vendor_id"]] = norm
            elif kind == DatasetKind.BANK_ACCOUNTS and not row_errors and norm.get("account_code"):
                known_accounts.add(norm["account_code"])

            if has_db_context and kind == DatasetKind.DAILY_SALES and not sr.errors:
                ocode = norm.get("outlet_code")
                if not ocode or ocode.strip().upper() not in result.outlet_index.code_to_name:
                    sr.errors.append(
                        _err(
                            ds.source_sheet,
                            pr.source_row_number,
                            "Outlet code",
                            "unknown_outlet",
                            f"Unknown outlet code '{ocode}'. Upload Outlets CSV first if master outlets are not imported yet.",
                            ocode,
                        )
                    )
            if has_db_context and kind == DatasetKind.PURCHASE_INVOICES and not sr.errors:
                vid = norm.get("vendor_id")
                if not vid or vid not in result.vendors_by_id:
                    sr.errors.append(
                        _err(
                            ds.source_sheet,
                            pr.source_row_number,
                            "Vendor ID",
                            "purchase_unknown_vendor_id",
                            f"Vendor ID '{vid}' does not exist in Vendors master. Upload Vendor Master CSV first.",
                            vid,
                        )
                    )

        if has_db_context and kind == DatasetKind.BANK_STATEMENT and "MAIN_HDFC_4521" not in known_accounts:
            staged_ds.findings.append(
                ValidationFinding(
                    severity="ERROR",
                    error_code="missing_master_bank_account",
                    source_sheet=ds.source_sheet,
                    source_row_number=None,
                    field_name="Account",
                    description="Bank statement requires Bank accounts master ('MAIN_HDFC_4521'). Upload Bank accounts CSV first.",
                )
            )

        # Run Pandera structural checks & deterministic Decimal financial checks on rows that parsed cleanly
        valid_for_pandera = [rec for rec, sr in zip(norm_records, staged_rows) if sr.is_accepted]
        pandera_findings = validate_structural_records(kind, valid_for_pandera, source_sheet=ds.source_sheet)
        fin_findings = validate_financial_records(kind, valid_for_pandera, source_sheet=ds.source_sheet)

        row_map = {sr.source_row_number: sr for sr in staged_rows}
        for f in pandera_findings + fin_findings:
            if f.source_row_number and f.source_row_number in row_map:
                row_map[f.source_row_number].errors.append(f)
            else:
                staged_ds.findings.append(f)

        for sr in staged_rows:
            staged_ds.findings.extend(sr.errors)

        staged_ds.rows = staged_rows
        normalized_by_kind[kind].extend(
            [rec for rec, sr in zip(norm_records, staged_rows) if sr.is_accepted]
        )
        result.datasets.append(staged_ds)

    # Cross-sheet relationship & data-quality checks across all staged datasets
    rel_findings, recon_summary = validate_cross_sheet_relationships(
        normalized_by_kind=normalized_by_kind,
        snapshots_by_kind=snapshots_by_kind,
        outlet_index=result.outlet_index,
        vendors_by_id=result.vendors_by_id,
    )
    dq_findings = collect_data_quality_findings(
        normalized_by_kind=normalized_by_kind,
        vendors_by_id=result.vendors_by_id,
    )
    result.reconciliation_summary = recon_summary

    ds_by_sheet = {d.source_sheet: d for d in result.datasets}
    ds_by_kind = {d.dataset_kind: d for d in result.datasets}
    for f in rel_findings + dq_findings:
        target_ds = ds_by_sheet.get(f.source_sheet)
        if target_ds is None:
            mapped_kind = _CANONICAL_SHEET_BY_KIND.get(f.source_sheet)
            if mapped_kind is not None:
                target_ds = ds_by_kind.get(mapped_kind)
        if target_ds is not None:
            target_ds.findings.append(f)
            if f.severity in ("ERROR", "FATAL") and f.source_row_number:
                for sr in target_ds.rows:
                    if sr.source_row_number == f.source_row_number:
                        sr.errors.append(f)
                        break
        else:
            result.findings.append(f)

    for d in result.datasets:
        result.findings.extend(d.findings)

    return result
