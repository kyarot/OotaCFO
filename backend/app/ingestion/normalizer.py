"""Deterministic normalization rules for dates, currency, identifiers, outlets, and vendors."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

MONEY_QUANT = Decimal("0.01")
RATE_QUANT = Decimal("0.0001")
_EXCEL_EPOCH = date(1899, 12, 30)

OUTLET_SPELLING_ALIASES: dict[str, str] = {
    "koramangala": "BLR01",
    "kormangala": "BLR01",
    "indiranagar": "BLR02",
    "indira nagar": "BLR02",
    "hsr layout": "BLR03",
    "whitefield": "BLR04",
    "jayanagar": "BLR05",
    "jp nagar": "BLR06",
    "malleshwaram": "BLR07",
    "malleswaram": "BLR07",
    "electronic city": "BLR08",
    "central kitchen": "CK",
}

COST_CENTER_ALIASES: dict[str, tuple[str, str, str]] = {
    # normalized lowercase -> (cost_center_code, parent_outlet_code, cost_center_type)
    "central kitchen - bommasandra": ("CK", "CK", "central_kitchen"),
    "central kitchen": ("CK", "CK", "central_kitchen"),
    "ck": ("CK", "CK", "central_kitchen"),
    "staff canteen (ck)": ("CK_CANTEEN", "CK", "staff_canteen"),
    "staff canteen": ("CK_CANTEEN", "CK", "staff_canteen"),
}

_SWIGGY_UTR_RE = re.compile(r"(UTIB[A-Za-z0-9]+|HDFC[A-Za-z0-9]+|[A-Z]{4}\d{8,})")
_UPI_MID_RE = re.compile(r"UPI SETTLEMENT MID\s+([A-Z0-9]+)")
_CARD_MID_RE = re.compile(r"MERCHANT SETTL\s+([A-Z0-9]+)")
_BESCOM_OUTLET_RE = re.compile(r"BILLPAY-BESCOM-([A-Z0-9]+)-")
_CASH_DEP_CODE_RE = re.compile(r"CASH DEP .*?-\s*(BLR\d+|CK)\b")
_CASH_DEP_BY_RE = re.compile(r"CASH DEPOSIT BY\s+([A-Za-z]+)")
_RENT_OUTLET_RE = re.compile(r"SI-RENT-([A-Za-z0-9]+)")


@dataclass(frozen=True)
class ParsedDateResult:
    """Normalized date value plus exact rule and ambiguity/quarantine metadata."""

    value: date | None
    raw_text: str
    parsing_rule: str
    validation_status: str = "valid"
    is_ambiguous_slash: bool = False
    error: str | None = None


def clean_str(value: Any) -> str | None:
    """Trim whitespace and convert blank strings to None."""
    if value is None:
        return None
    s = str(value).strip()
    return s if s != "" else None


def normalize_identifier(value: Any) -> str | None:
    """Preserve identifiers as strings with leading zeros intact."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return str(value)
    s = str(value).strip()
    return s if s != "" else None


def normalize_invoice_number(value: Any) -> str:
    """Produce a normalized uppercase/collapsed comparison key while preserving raw bill numbers."""
    raw = normalize_identifier(value) or ""
    return re.sub(r"\s+", "", raw).upper()


def parse_int_strict(value: Any, *, field_name: str = "integer") -> tuple[int | None, str | None]:
    """Parse integer values safely (including Excel float integers like 50.0)."""
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return None, None
    if isinstance(value, bool):
        return None, f"Invalid boolean for integer field '{field_name}'."
    if isinstance(value, int):
        return value, None
    if isinstance(value, float):
        if not value.is_integer():
            return None, f"Non-integer value {value!r} for '{field_name}'."
        return int(value), None
    try:
        dec = Decimal(str(value).replace(",", "").strip())
        if dec != dec.to_integral_value():
            return None, f"Non-integer value {value!r} for '{field_name}'."
        return int(dec), None
    except (InvalidOperation, ValueError):
        return None, f"Cannot parse integer from {value!r} for '{field_name}'."


def parse_decimal(
    value: Any,
    *,
    quant: Decimal = MONEY_QUANT,
    field_name: str = "amount",
) -> tuple[Decimal | None, str | None]:
    """Parse monetary or rate strings/numbers strictly into Decimal without float arithmetic."""
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return None, None
    if isinstance(value, bool):
        return None, f"Invalid boolean for numeric field '{field_name}'."
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, float):
        dec = Decimal(str(value))
    else:
        cleaned = str(value).strip()
        for sym in ("₹", "INR", "Rs.", "Rs", ","):
            cleaned = cleaned.replace(sym, "")
        cleaned = cleaned.strip()
        if not cleaned:
            return None, None
        try:
            dec = Decimal(cleaned)
        except InvalidOperation:
            return None, f"Invalid numeric value {value!r} for '{field_name}'."

    if not dec.is_finite():
        return None, f"Non-finite numeric value {value!r} for '{field_name}'."
    return dec.quantize(quant, rounding=ROUND_HALF_UP), None


def parse_business_date(value: Any) -> ParsedDateResult:
    """Deterministically parse Excel dates and Indian text dates without silent US MM/DD guessing."""
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return ParsedDateResult(value=None, raw_text="", parsing_rule="missing", validation_status="invalid", error="Missing date value.")

    if isinstance(value, datetime):
        return ParsedDateResult(value=value.date(), raw_text=value.isoformat(), parsing_rule="excel_datetime")
    if isinstance(value, date):
        return ParsedDateResult(value=value, raw_text=value.isoformat(), parsing_rule="native_date")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if 1 <= float(value) <= 100000:
            parsed = _EXCEL_EPOCH + timedelta(days=int(value))
            return ParsedDateResult(value=parsed, raw_text=str(value), parsing_rule="excel_serial")
        return ParsedDateResult(value=None, raw_text=str(value), parsing_rule="invalid_serial", validation_status="invalid", error=f"Out-of-range Excel serial date {value!r}.")

    raw = str(value).strip()

    # ISO format: YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS
    if re.match(r"^\d{4}-\d{2}-\d{2}", raw):
        try:
            return ParsedDateResult(value=date.fromisoformat(raw[:10]), raw_text=raw, parsing_rule="iso_date")
        except ValueError:
            return ParsedDateResult(value=None, raw_text=raw, parsing_rule="invalid_iso", validation_status="invalid", error=f"Invalid ISO date {raw!r}.")

    # DD-MM-YYYY
    if re.match(r"^\d{2}-\d{2}-\d{4}$", raw):
        try:
            return ParsedDateResult(value=datetime.strptime(raw, "%d-%m-%Y").date(), raw_text=raw, parsing_rule="strptime:%d-%m-%Y")
        except ValueError:
            return ParsedDateResult(value=None, raw_text=raw, parsing_rule="invalid_dmy_dash", validation_status="invalid", error=f"Invalid DD-MM-YYYY date {raw!r}.")

    # DD/MM/YYYY
    if re.match(r"^\d{2}/\d{2}/\d{4}$", raw):
        try:
            return ParsedDateResult(value=datetime.strptime(raw, "%d/%m/%Y").date(), raw_text=raw, parsing_rule="strptime:%d/%m/%Y")
        except ValueError:
            return ParsedDateResult(value=None, raw_text=raw, parsing_rule="invalid_dmy_slash4", validation_status="invalid", error=f"Invalid DD/MM/YYYY date {raw!r}.")

    # DD/MM/YY (flagged if both parts <= 12 so caller cross-checks credit days/due date)
    m_slash2 = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2})$", raw)
    if m_slash2:
        first, second = int(m_slash2.group(1)), int(m_slash2.group(2))
        try:
            parsed = datetime.strptime(raw, "%d/%m/%y").date()
            is_ambiguous = first <= 12 and second <= 12
            return ParsedDateResult(
                value=parsed,
                raw_text=raw,
                parsing_rule="strptime:%d/%m/%y",
                is_ambiguous_slash=is_ambiguous,
            )
        except ValueError:
            return ParsedDateResult(value=None, raw_text=raw, parsing_rule="invalid_dmy_slash2", validation_status="invalid", error=f"Invalid DD/MM/YY date {raw!r}.")

    # DD Mon YYYY (e.g. '04 Sep 2026')
    for fmt in ("%d %b %Y", "%d %B %Y"):
        try:
            return ParsedDateResult(value=datetime.strptime(raw, fmt).date(), raw_text=raw, parsing_rule=f"strptime:{fmt}")
        except ValueError:
            continue

    return ParsedDateResult(value=None, raw_text=raw, parsing_rule="unrecognized_format", validation_status="invalid", error=f"Unrecognized date format {raw!r}.")


def resolve_purchase_invoice_date(
    raw_invoice_date: Any,
    *,
    due_date: date | None,
    vendor_credit_days: int | None,
) -> ParsedDateResult:
    """Validate invoice_date using CTO Decision D (DD/MM/YY + Due date - Credit days check)."""
    parsed = parse_business_date(raw_invoice_date)
    if parsed.value is None:
        return parsed

    if due_date is None or vendor_credit_days is None:
        if parsed.is_ambiguous_slash:
            return ParsedDateResult(
                value=None,
                raw_text=parsed.raw_text,
                parsing_rule=parsed.parsing_rule,
                validation_status="quarantined_mismatch",
                is_ambiguous_slash=True,
                error="Ambiguous DD/MM/YY slash date could not be cross-verified against Due date and Vendor Credit days.",
            )
        return parsed

    expected_delta = (due_date - parsed.value).days
    if expected_delta == vendor_credit_days:
        status = "valid_with_credit_days_match" if parsed.parsing_rule == "strptime:%d/%m/%y" else "valid"
        return ParsedDateResult(
            value=parsed.value,
            raw_text=parsed.raw_text,
            parsing_rule=parsed.parsing_rule,
            validation_status=status,
            is_ambiguous_slash=parsed.is_ambiguous_slash,
        )

    return ParsedDateResult(
        value=parsed.value,
        raw_text=parsed.raw_text,
        parsing_rule=parsed.parsing_rule,
        validation_status="quarantined_mismatch",
        is_ambiguous_slash=parsed.is_ambiguous_slash,
        error=(
            f"Date mismatch: Due date ({due_date}) - Invoice date ({parsed.value}) = "
            f"{expected_delta} days, expected vendor credit_days={vendor_credit_days}."
        ),
    )


def resolve_gstin_status(
    raw_gstin: str | None,
    master_gstin: str | None,
) -> tuple[str | None, str | None, str]:
    """Apply CTO Decision C: preserve raw_vendor_gstin verbatim without backfilling."""
    raw_clean = clean_str(raw_gstin)
    master_clean = clean_str(master_gstin)

    if raw_clean and master_clean:
        if raw_clean.upper() == master_clean.upper():
            return raw_clean, master_clean, "source_provided"
        return raw_clean, master_clean, "conflict"
    if raw_clean and not master_clean:
        return raw_clean, None, "source_provided"
    if not raw_clean and master_clean:
        return None, master_clean, "master_reference_only"
    return None, None, "missing"


@dataclass
class OutletLookupIndex:
    """In-memory lookup built from parsed/DB Outlets and CostCenters for deterministic resolution."""

    code_to_name: dict[str, str] = field(default_factory=dict)
    name_to_code: dict[str, str] = field(default_factory=dict)
    swiggy_id_to_code: dict[str, str] = field(default_factory=dict)
    zomato_id_to_code: dict[str, str] = field(default_factory=dict)
    upi_mid_to_code: dict[str, str] = field(default_factory=dict)
    card_mid_to_code: dict[str, str] = field(default_factory=dict)
    cashier_to_code: dict[str, str] = field(default_factory=dict)
    ambiguous_cashiers: set[str] = field(default_factory=set)

    def register_outlet(
        self,
        *,
        outlet_code: str,
        outlet_name: str,
        swiggy_id: str | None = None,
        zomato_id: str | None = None,
        upi_mid: str | None = None,
        card_mid: str | None = None,
        cashiers: list[str] | None = None,
    ) -> None:
        code = outlet_code.strip().upper()
        name = outlet_name.strip()
        self.code_to_name[code] = name
        self.name_to_code[name.lower()] = code
        if swiggy_id:
            self.swiggy_id_to_code[swiggy_id.strip()] = code
        if zomato_id:
            self.zomato_id_to_code[zomato_id.strip()] = code
        if upi_mid:
            self.upi_mid_to_code[upi_mid.strip().upper()] = code
        if card_mid:
            self.card_mid_to_code[card_mid.strip().upper()] = code
        for cashier in cashiers or []:
            c_key = cashier.strip().lower()
            if not c_key:
                continue
            existing = self.cashier_to_code.get(c_key)
            if existing and existing != code:
                self.ambiguous_cashiers.add(c_key)
                self.cashier_to_code.pop(c_key, None)
            elif c_key not in self.ambiguous_cashiers:
                self.cashier_to_code[c_key] = code

    def resolve_outlet_code(self, raw_ref: str | None) -> tuple[str | None, list[str]]:
        """Resolve an outlet code or name (including explicit spelling aliases) deterministically."""
        cleaned = clean_str(raw_ref)
        if not cleaned:
            return None, []
        transforms: list[str] = []
        upper = cleaned.upper()
        if upper in self.code_to_name:
            if cleaned != self.code_to_name[upper]:
                transforms.append(f"resolved_outlet_code_direct:{cleaned}->{upper}")
            return upper, transforms

        lower = cleaned.lower()
        if lower in self.name_to_code:
            return self.name_to_code[lower], transforms

        alias_code = OUTLET_SPELLING_ALIASES.get(lower)
        if alias_code and (not self.code_to_name or alias_code in self.code_to_name):
            transforms.append(f"mapped_outlet_alias:{cleaned}->{alias_code}")
            return alias_code, transforms

        return None, []

    def resolve_cost_center(self, raw_bill_to: str | None) -> tuple[str | None, str | None, str | None, list[str]]:
        """Resolve Purchase invoices 'Bill to' into (cost_center_code, parent_outlet_code, type, transforms)."""
        cleaned = clean_str(raw_bill_to)
        if not cleaned:
            return None, None, None, []
        lower = cleaned.lower()
        if lower in COST_CENTER_ALIASES:
            cc_code, parent_code, cc_type = COST_CENTER_ALIASES[lower]
            return cc_code, parent_code, cc_type, [f"mapped_cost_center:{cleaned}->{cc_code}"]

        outlet_code, transforms = self.resolve_outlet_code(cleaned)
        if outlet_code:
            cc_type = "central_kitchen" if outlet_code == "CK" else "commercial_outlet"
            return outlet_code, outlet_code, cc_type, transforms
        return None, None, None, []


def compute_petty_cash_fingerprint(
    *,
    txn_date: date,
    outlet_code: str,
    item: str,
    amount: Decimal,
    paid_by_cashier: str,
) -> str:
    """Compute non-unique duplicate-detection fingerprint (CTO Decision E)."""
    canonical = "|".join(
        [
            txn_date.isoformat(),
            outlet_code.upper(),
            item.strip().lower(),
            f"{amount:.2f}",
            paid_by_cashier.strip().lower(),
        ]
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def parse_bank_narration_metadata(
    narration: str,
    *,
    outlet_index: OutletLookupIndex | None = None,
) -> dict[str, str | None]:
    """Extract deterministic category, UTR, MID, and outlet cues from bank narration."""
    text = (narration or "").strip()
    upper = text.upper()
    category = "other"
    extracted_utr: str | None = None
    extracted_mid: str | None = None
    outlet_code: str | None = None

    if upper == "OPENING BALANCE":
        return {"txn_category": "opening_balance", "extracted_utr": None, "extracted_mid": None, "outlet_code": None}

    if m_upi := _UPI_MID_RE.search(upper):
        category = "upi_settlement"
        extracted_mid = m_upi.group(1)
        if outlet_index:
            outlet_code = outlet_index.upi_mid_to_code.get(extracted_mid)
    elif m_card := _CARD_MID_RE.search(upper):
        category = "card_settlement"
        extracted_mid = m_card.group(1)
        if outlet_index:
            outlet_code = outlet_index.card_mid_to_code.get(extracted_mid)
    elif "SWIGGY" in upper or "ZOMATO" in upper:
        category = "aggregator_payout"
        if m_utr := _SWIGGY_UTR_RE.search(upper):
            extracted_utr = m_utr.group(1)
        if not extracted_utr and "-" in text:
            tail = text.rsplit("-", 1)[-1].strip()
            if len(tail) >= 10:
                extracted_utr = tail
    elif "CASH DEP" in upper:
        category = "cash_deposit"
        if m_code := _CASH_DEP_CODE_RE.search(upper):
            outlet_code = m_code.group(1)
        elif (m_by := _CASH_DEP_BY_RE.search(text)) and outlet_index:
            outlet_code = outlet_index.cashier_to_code.get(m_by.group(1).lower())
    elif "NO/CAT/" in upper or upper.endswith("-PMT"):
        category = "catering_receipt"
    elif "BULK SALARY" in upper or "SALARY" in upper:
        category = "salary_payout"
    elif m_bescom := _BESCOM_OUTLET_RE.search(upper):
        category = "electricity_bill"
        cand = m_bescom.group(1)
        if outlet_index and cand in outlet_index.code_to_name:
            outlet_code = cand
    elif m_rent := _RENT_OUTLET_RE.search(upper):
        category = "rent_payout"
        if outlet_index:
            cand, _ = outlet_index.resolve_outlet_code(m_rent.group(1))
            outlet_code = cand
    elif "GST CHALLAN" in upper:
        category = "gst_challan"
    elif upper.startswith("CHGS-"):
        category = "bank_charges"
    elif upper.startswith(("NEFT DR-", "IMPS DR-", "RTGS DR-")):
        category = "vendor_payment"

    return {
        "txn_category": category,
        "extracted_utr": extracted_utr,
        "extracted_mid": extracted_mid,
        "outlet_code": outlet_code,
    }


def parse_yes_no_bool(value: Any) -> tuple[bool | None, str | None]:
    """Parse Yes/No strings cleanly to bool."""
    cleaned = clean_str(value)
    if not cleaned:
        return None, "Missing Yes/No boolean value."
    low = cleaned.lower()
    if low in {"yes", "y", "true", "1"}:
        return True, None
    if low in {"no", "n", "false", "0"}:
        return False, None
    return None, f"Invalid Yes/No value {value!r}."
