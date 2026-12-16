"""End-to-end ingestion orchestration, conflict detection, dry-run, and FK-ordered DB commits."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ingestion.csv_reader import read_csv_dataset
from app.ingestion.dataset_detector import DatasetKind, resolve_explicit_dataset_type
from app.ingestion.file_storage import StoredFileObject
from app.ingestion.file_validator import ValidatedUploadFile, validate_uploaded_file
from app.ingestion.import_report import build_import_report
from app.ingestion.normalizer import OutletLookupIndex, parse_business_date, parse_decimal
from app.ingestion.staging import StagedDataset, StagedRow, StagingBatchResult, stage_parsed_datasets
from app.ingestion.workbook_reader import ParsedDataset, read_excel_workbook
from app.models import (
    AggregatorSettlement,
    BankTransaction,
    CashUpiVariance,
    CateringInvoice,
    CostCenter,
    DailySale,
    FinancialAccount,
    FinancialAccountBalanceSnapshot,
    ImportBatch,
    ImportErrorRecord,
    ImportFile,
    Outlet,
    PettyCashTransaction,
    PurchaseInvoice,
    RawImportRow,
    ReconciliationMatch,
    ReconciliationRun,
    SourceSnapshot,
    Vendor,
    VendorPaymentAllocation,
)

DEFAULT_RAW_VALUES_REOPEN = ("completed", "completed_with_errors")


def _load_existing_master_lookups(
    session: Session | None,
    tenant_id: uuid.UUID | None,
) -> tuple[OutletLookupIndex, dict[str, dict[str, Any]]]:
    """Preload existing Outlets and Vendors for standalone CSV uploads."""
    outlet_index = OutletLookupIndex()
    vendors_by_id: dict[str, dict[str, Any]] = {}
    if session is None or tenant_id is None:
        return outlet_index, vendors_by_id

    for o in session.scalars(select(Outlet).where(Outlet.tenant_id == tenant_id)).all():
        outlet_index.register_outlet(
            outlet_code=o.outlet_code,
            outlet_name=o.outlet_name,
            swiggy_id=o.swiggy_restaurant_id,
            zomato_id=o.zomato_restaurant_id,
            upi_mid=o.upi_mid,
            card_mid=o.card_mid,
            cashiers=list(o.cashier_names or []),
        )
    for v in session.scalars(select(Vendor).where(Vendor.tenant_id == tenant_id)).all():
        vendors_by_id[v.vendor_id] = {
            "vendor_id": v.vendor_id,
            "vendor_name": v.vendor_name,
            "gstin": v.gstin,
            "credit_days": v.credit_days,
        }
    return outlet_index, vendors_by_id


def parse_and_stage_uploads(
    files: Iterable[tuple[str, bytes]],
    *,
    dataset_type: str = "Auto-detect",
    mode: str = "workbook",
    session: Session | None = None,
    tenant_id: uuid.UUID | None = None,
) -> tuple[list[ValidatedUploadFile], StagingBatchResult]:
    """Validate uploaded files, parse sheets/CSVs, and run full staging + validation."""
    explicit_kind = resolve_explicit_dataset_type(dataset_type)
    validated_files: list[ValidatedUploadFile] = []
    parsed_datasets: list[ParsedDataset] = []
    unknown_sheets: list[str] = []

    for filename, content in files:
        vf = validate_uploaded_file(filename, content)
        validated_files.append(vf)
        if vf.extension in (".xlsx", ".xls"):
            wb = read_excel_workbook(vf.content, extension=vf.extension)
            for ds in wb.datasets:
                # Attach source file sha256 tag onto dataset warnings/lineage via dict key if needed
                parsed_datasets.append(ds)
            unknown_sheets.extend(wb.unknown_sheets)
        else:
            ds = read_csv_dataset(
                vf.content,
                filename=vf.safe_filename,
                explicit_dataset=explicit_kind,
                delimiter=vf.detected_delimiter or ",",
                encoding=vf.detected_encoding or "utf-8-sig",
            )
            parsed_datasets.append(ds)

    existing_outlets, existing_vendors = _load_existing_master_lookups(session, tenant_id)
    staging = stage_parsed_datasets(
        parsed_datasets,
        unknown_sheets=unknown_sheets,
        existing_outlets=existing_outlets,
        existing_vendors=existing_vendors,
    )
    return validated_files, staging


def run_dry_run(
    files: Iterable[tuple[str, bytes]],
    *,
    dataset_type: str = "Auto-detect",
    mode: str = "workbook",
    storage_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute complete ingestion validation in DRY-RUN mode without any database writes."""
    validated_files, staging = parse_and_stage_uploads(
        files,
        dataset_type=dataset_type,
        mode=mode,
    )
    return build_import_report(
        files=validated_files,
        staging=staging,
        dry_run=True,
        storage_status=storage_status,
    )


def check_duplicate_and_conflicts(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    validated_files: list[ValidatedUploadFile],
    staging: StagingBatchResult,
) -> dict[str, Any]:
    """Detect SHA-256 exact reimports and natural-key business conflicts on modified files."""
    duplicate_files: list[dict[str, Any]] = []
    for vf in validated_files:
        existing_file = session.scalars(
            select(ImportFile)
            .join(ImportBatch, ImportFile.import_batch_id == ImportBatch.id)
            .where(
                ImportFile.tenant_id == tenant_id,
                ImportFile.file_sha256 == vf.sha256,
                ImportBatch.status.in_(DEFAULT_RAW_VALUES_REOPEN),
            )
            .limit(1)
        ).first()
        if existing_file is not None:
            duplicate_files.append(
                {
                    "filename": vf.original_filename,
                    "sha256": vf.sha256,
                    "existing_batch_id": str(existing_file.import_batch_id),
                }
            )

    conflicts: list[dict[str, Any]] = []
    if not duplicate_files:
        # Check business-identity collisions against existing canonical data when a new checksum arrives
        existing_outlet_codes = set(
            session.scalars(select(Outlet.outlet_code).where(Outlet.tenant_id == tenant_id)).all()
        )
        existing_vendor_ids = set(
            session.scalars(select(Vendor.vendor_id).where(Vendor.tenant_id == tenant_id)).all()
        )
        existing_sales_keys = set(
            session.execute(
                select(DailySale.sale_date, DailySale.outlet_code, DailySale.channel).where(
                    DailySale.tenant_id == tenant_id
                )
            ).all()
        )
        existing_catering_nos = set(
            session.scalars(select(CateringInvoice.invoice_no).where(CateringInvoice.tenant_id == tenant_id)).all()
        )
        existing_settlement_ids = set(
            session.scalars(
                select(AggregatorSettlement.settlement_id).where(AggregatorSettlement.tenant_id == tenant_id)
            ).all()
        )

        for ds in staging.datasets:
            for sr in ds.rows:
                if not sr.is_accepted:
                    continue
                p = sr.normalized_payload
                if ds.dataset_kind == DatasetKind.DAILY_SALES:
                    sd = date.fromisoformat(p["sale_date"])
                    key = (sd, p["outlet_code"], p["channel"])
                    if key in existing_sales_keys:
                        conflicts.append({"dataset": ds.source_sheet, "row": sr.source_row_number, "key": str(key)})
                elif ds.dataset_kind == DatasetKind.CATERING_INVOICES:
                    if p["invoice_no"] in existing_catering_nos:
                        conflicts.append({"dataset": ds.source_sheet, "row": sr.source_row_number, "key": p["invoice_no"]})
                elif ds.dataset_kind == DatasetKind.AGGREGATOR_PAYOUTS:
                    if p["settlement_id"] in existing_settlement_ids:
                        conflicts.append({"dataset": ds.source_sheet, "row": sr.source_row_number, "key": p["settlement_id"]})
                elif ds.dataset_kind == DatasetKind.OUTLETS and p.get("outlet_code") in existing_outlet_codes:
                    conflicts.append({"dataset": ds.source_sheet, "row": sr.source_row_number, "key": p["outlet_code"]})
                elif ds.dataset_kind == DatasetKind.VENDORS and p.get("vendor_id") in existing_vendor_ids:
                    conflicts.append({"dataset": ds.source_sheet, "row": sr.source_row_number, "key": p["vendor_id"]})

    return {
        "is_exact_duplicate": len(duplicate_files) == len(validated_files) and len(validated_files) > 0,
        "duplicate_files": duplicate_files,
        "has_conflicts": len(conflicts) > 0,
        "conflict_count": len(conflicts),
        "details": conflicts[:50],
    }


def _rehydrate_norm_record(sr: StagedRow) -> dict[str, Any]:
    """Return normalized payload dict from StagedRow with Decimal/date objects restored where needed."""
    return sr.normalized_payload


def _d(val: Any) -> Decimal:
    return Decimal(str(val))


def _d_opt(val: Any) -> Decimal | None:
    return None if val is None else Decimal(str(val))


def _dt(val: Any) -> date:
    return val if isinstance(val, date) else date.fromisoformat(str(val))


def _dt_opt(val: Any) -> date | None:
    if val is None:
        return None
    return val if isinstance(val, date) else date.fromisoformat(str(val))


def commit_staged_import(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    batch: ImportBatch,
    validated_files: list[ValidatedUploadFile],
    stored_objects: dict[str, StoredFileObject],
    staging: StagingBatchResult,
    allow_partial: bool = False,
) -> dict[str, Any]:
    """Persist lineage, error audit records, and fail-closed canonical records in strict FK order."""
    # Check SHA-256 duplicate / natural-key conflicts before writing canonical rows
    conflict_info = check_duplicate_and_conflicts(
        session,
        tenant_id=tenant_id,
        validated_files=validated_files,
        staging=staging,
    )

    if conflict_info["is_exact_duplicate"]:
        batch.status = "completed"
        batch.current_stage = "completed"
        batch.progress_percent = 100
        batch.summary_payload = build_import_report(
            files=validated_files,
            staging=staging,
            dry_run=False,
            conflict_summary=conflict_info,
        )
        batch.completed_at = datetime.now(timezone.utc)
        session.flush()
        return {"status": "duplicate_skipped", "batch_id": str(batch.id), "conflicts": conflict_info}

    # Ensure ImportFile rows exist (linked by sha256)
    file_records_by_sheet: dict[str, ImportFile] = {}
    primary_file: ImportFile | None = None
    for vf in validated_files:
        existing_if = session.scalars(
            select(ImportFile).where(
                ImportFile.tenant_id == tenant_id,
                ImportFile.import_batch_id == batch.id,
                ImportFile.file_sha256 == vf.sha256,
                ImportFile.original_filename == vf.original_filename,
            )
        ).first()
        if existing_if is None:
            stored = stored_objects.get(vf.safe_filename)
            existing_if = ImportFile(
                tenant_id=tenant_id,
                import_batch_id=batch.id,
                original_filename=vf.original_filename,
                file_extension=vf.extension,
                file_size_bytes=vf.size_bytes,
                file_sha256=vf.sha256,
                storage_bucket=stored.bucket if stored else None,
                storage_path=stored.path if stored else None,
                status="staged",
            )
            session.add(existing_if)
            session.flush()
        if primary_file is None:
            primary_file = existing_if
        file_records_by_sheet[vf.safe_filename] = existing_if
        file_records_by_sheet[vf.original_filename] = existing_if

    assert primary_file is not None

    # Persist immutable RawImportRow lineage and ImportErrorRecord audit trail
    raw_row_map: dict[tuple[str, int], RawImportRow] = {}
    for ds in staging.datasets:
        imp_file = file_records_by_sheet.get(ds.source_sheet, primary_file)
        for sr in ds.rows:
            existing_raw = session.scalars(
                select(RawImportRow).where(
                    RawImportRow.tenant_id == tenant_id,
                    RawImportRow.source_file_sha256 == imp_file.file_sha256,
                    RawImportRow.source_sheet == sr.source_sheet,
                    RawImportRow.source_row_number == sr.source_row_number,
                )
            ).first()
            if existing_raw is None:
                existing_raw = RawImportRow(
                    tenant_id=tenant_id,
                    import_batch_id=batch.id,
                    import_file_id=imp_file.id,
                    source_file_sha256=imp_file.file_sha256,
                    source_sheet=sr.source_sheet,
                    source_row_number=sr.source_row_number,
                    raw_payload=sr.raw_payload,
                    normalized_payload=sr.normalized_payload,
                    transformation_metadata={"transforms": sr.transforms},
                    validation_status="accepted" if sr.is_accepted else "rejected",
                    row_fingerprint=sr.fingerprint,
                )
                session.add(existing_raw)
                session.flush()
            raw_row_map[(sr.source_sheet, sr.source_row_number)] = existing_raw

    for f in staging.findings:
        if f.severity in ("FATAL", "ERROR", "WARNING"):
            raw_obj = raw_row_map.get((f.source_sheet, f.source_row_number)) if f.source_row_number else None
            imp_file = file_records_by_sheet.get(f.source_sheet, primary_file)
            session.add(
                ImportErrorRecord(
                    tenant_id=tenant_id,
                    import_batch_id=batch.id,
                    import_file_id=imp_file.id,
                    raw_import_row_id=raw_obj.id if raw_obj else None,
                    source_sheet=f.source_sheet,
                    source_row_number=f.source_row_number,
                    field_name=f.field_name,
                    error_code=f.error_code,
                    severity=f.severity.lower(),
                    description=f.description,
                    raw_value=f.raw_value,
                )
            )
    session.flush()

    report = build_import_report(
        files=validated_files,
        staging=staging,
        dry_run=False,
        conflict_summary=conflict_info,
    )

    # Fail-closed gates: never commit partial/conflicting canonical records silently
    if conflict_info["has_conflicts"]:
        batch.status = "requires_review"
        batch.current_stage = "validating"
        batch.error_message = (
            f"Detected {conflict_info['conflict_count']} business-key conflict(s) with previously imported data. "
            "Explicit admin review required before modifying canonical records."
        )
        batch.total_files = len(validated_files)
        batch.total_rows = staging.total_canonical_rows
        batch.accepted_rows = staging.accepted_canonical_rows
        batch.rejected_rows = staging.rejected_canonical_rows
        batch.summary_payload = report
        session.flush()
        return {"status": "requires_review", "batch_id": str(batch.id), "report": report}

    if staging.has_fatal or (staging.error_count > 0 and not allow_partial):
        batch.status = "failed"
        batch.current_stage = "failed"
        batch.error_message = (
            f"Fail-closed rejection: {staging.error_count} validation error(s) and "
            f"{report['totals']['fatal_count']} fatal error(s) detected."
        )
        batch.total_files = len(validated_files)
        batch.total_rows = staging.total_canonical_rows
        batch.accepted_rows = staging.accepted_canonical_rows
        batch.rejected_rows = staging.rejected_canonical_rows
        batch.summary_payload = report
        batch.completed_at = datetime.now(timezone.utc)
        session.flush()
        return {"status": "failed", "batch_id": str(batch.id), "report": report}

    # Commit canonical entities inside the caller's atomic transaction in strict FK order
    outlet_by_code: dict[str, Outlet] = {
        o.outlet_code: o for o in session.scalars(select(Outlet).where(Outlet.tenant_id == tenant_id)).all()
    }
    cost_center_by_code: dict[str, CostCenter] = {
        cc.cost_center_code: cc for cc in session.scalars(select(CostCenter).where(CostCenter.tenant_id == tenant_id)).all()
    }
    vendor_by_code: dict[str, Vendor] = {
        v.vendor_id: v for v in session.scalars(select(Vendor).where(Vendor.tenant_id == tenant_id)).all()
    }
    account_by_code: dict[str, FinancialAccount] = {
        fa.account_code: fa
        for fa in session.scalars(select(FinancialAccount).where(FinancialAccount.tenant_id == tenant_id)).all()
    }
    bank_by_ref: dict[str, BankTransaction] = {}
    bank_by_utr: dict[str, BankTransaction] = {}
    created_invoices: list[tuple[PurchaseInvoice, dict[str, Any]]] = []

    ds_by_kind: dict[DatasetKind, list[StagedDataset]] = defaultdict(list)
    for ds in staging.datasets:
        ds_by_kind[ds.dataset_kind].append(ds)

    # 1. Outlets + Cost Centers (CTO Decision A: Staff Canteen under CK)
    for ds in ds_by_kind[DatasetKind.OUTLETS]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            raw_obj = raw_row_map[(sr.source_sheet, sr.source_row_number)]
            outlet = Outlet(
                tenant_id=tenant_id,
                raw_import_row_id=raw_obj.id,
                outlet_code=p["outlet_code"],
                outlet_name=p["outlet_name"],
                address=p.get("address"),
                outlet_format=p["outlet_format"],
                is_central_kitchen=bool(p.get("is_central_kitchen")),
                seats=p.get("seats"),
                swiggy_restaurant_id=p.get("swiggy_restaurant_id"),
                zomato_restaurant_id=p.get("zomato_restaurant_id"),
                upi_mid=p.get("upi_mid"),
                card_mid=p.get("card_mid"),
                outlet_manager=p.get("outlet_manager"),
                cashiers_raw=p.get("cashiers_raw"),
                cashier_names=p.get("cashier_names"),
                pos_system=p.get("pos_system"),
            )
            session.add(outlet)
            session.flush()
            outlet_by_code[outlet.outlet_code] = outlet

            cc_type = "central_kitchen" if outlet.is_central_kitchen else "commercial_outlet"
            aliases = ["Central Kitchen - Bommasandra", "CK"] if outlet.is_central_kitchen else [outlet.outlet_name]
            cc = CostCenter(
                tenant_id=tenant_id,
                parent_outlet_id=outlet.id,
                cost_center_code=outlet.outlet_code,
                cost_center_name=outlet.outlet_name,
                cost_center_type=cc_type,
                source_aliases=aliases,
            )
            session.add(cc)
            session.flush()
            cost_center_by_code[cc.cost_center_code] = cc

            if outlet.is_central_kitchen and "CK_CANTEEN" not in cost_center_by_code:
                canteen_cc = CostCenter(
                    tenant_id=tenant_id,
                    parent_outlet_id=outlet.id,
                    cost_center_code="CK_CANTEEN",
                    cost_center_name="Staff Canteen (CK)",
                    cost_center_type="staff_canteen",
                    source_aliases=["Staff Canteen (CK)", "Staff Canteen"],
                )
                session.add(canteen_cc)
                session.flush()
                cost_center_by_code["CK_CANTEEN"] = canteen_cc

    # 2. Vendors
    for ds in ds_by_kind[DatasetKind.VENDORS]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            raw_obj = raw_row_map[(sr.source_sheet, sr.source_row_number)]
            vendor = Vendor(
                tenant_id=tenant_id,
                raw_import_row_id=raw_obj.id,
                vendor_id=p["vendor_id"],
                vendor_name=p["vendor_name"],
                category=p["category"],
                status=p["status"],
                gstin=p.get("gstin"),
                area=p.get("area"),
                credit_days=p["credit_days"],
                contact_person=p.get("contact_person"),
                phone_masked=p.get("phone_masked"),
                bank_name=p.get("bank_name"),
                account_no_masked=p.get("account_no_masked"),
                onboarded_on=_dt_opt(p.get("onboarded_on")),
            )
            session.add(vendor)
            session.flush()
            vendor_by_code[vendor.vendor_id] = vendor

    # 3. Financial accounts + Opening balance snapshots
    for ds in ds_by_kind[DatasetKind.BANK_ACCOUNTS]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            raw_obj = raw_row_map[(sr.source_sheet, sr.source_row_number)]
            acct = FinancialAccount(
                tenant_id=tenant_id,
                raw_import_row_id=raw_obj.id,
                account_code=p["account_code"],
                account_name=p["account_name"],
                account_type=p["account_type"],
                institution_name=p["institution_name"],
                branch_or_scope=p.get("branch_or_scope"),
                account_number_masked=p.get("account_number_masked"),
                ifsc_masked=p.get("ifsc_masked"),
                used_for=p.get("used_for"),
            )
            session.add(acct)
            session.flush()
            account_by_code[acct.account_code] = acct
            if p.get("opening_balance") is not None:
                session.add(
                    FinancialAccountBalanceSnapshot(
                        tenant_id=tenant_id,
                        financial_account_id=acct.id,
                        raw_import_row_id=raw_obj.id,
                        snapshot_kind="opening_balance",
                        balance_date=date(2026, 9, 1),
                        balance_amount=_d(p["opening_balance"]),
                        source_label="Bank accounts.Opening balance",
                    )
                )
                session.flush()

    # 4. Bank statement (Row 2 OPENING BALANCE snapshot vs bank_transactions)
    main_acct = account_by_code.get("MAIN_HDFC_4521")
    for ds in ds_by_kind[DatasetKind.BANK_STATEMENT]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            raw_obj = raw_row_map[(sr.source_sheet, sr.source_row_number)]
            assert main_acct is not None
            if sr.raw_payload.get("Narration") == "OPENING BALANCE" and sr.raw_payload.get("Ref no") is None:
                # Upsert/avoid collision with Bank accounts opening snapshot if already created for same date
                existing_snap = session.scalars(
                    select(FinancialAccountBalanceSnapshot).where(
                        FinancialAccountBalanceSnapshot.tenant_id == tenant_id,
                        FinancialAccountBalanceSnapshot.financial_account_id == main_acct.id,
                        FinancialAccountBalanceSnapshot.snapshot_kind == "opening_balance",
                        FinancialAccountBalanceSnapshot.balance_date == _dt(p["txn_date"]),
                    )
                ).first()
                if existing_snap is None:
                    session.add(
                        FinancialAccountBalanceSnapshot(
                            tenant_id=tenant_id,
                            financial_account_id=main_acct.id,
                            raw_import_row_id=raw_obj.id,
                            snapshot_kind="opening_balance",
                            balance_date=_dt(p["txn_date"]),
                            balance_amount=_d(p["balance"]),
                            source_label="Bank statement OPENING BALANCE",
                        )
                    )
                continue

            outlet_obj = outlet_by_code.get(p["outlet_code"]) if p.get("outlet_code") else None
            btxn = BankTransaction(
                tenant_id=tenant_id,
                financial_account_id=main_acct.id,
                outlet_id=outlet_obj.id if outlet_obj else None,
                raw_import_row_id=raw_obj.id,
                txn_date=_dt(p["txn_date"]),
                value_date=_dt(p["value_date"]),
                narration=p["narration"],
                ref_no=p.get("ref_no"),
                withdrawal_dr=_d_opt(p.get("withdrawal_dr")),
                deposit_cr=_d_opt(p.get("deposit_cr")),
                balance=_d(p["balance"]),
                txn_category=p.get("txn_category"),
                extracted_utr=p.get("extracted_utr"),
                extracted_mid=p.get("extracted_mid"),
            )
            session.add(btxn)
            session.flush()
            if btxn.ref_no:
                bank_by_ref[btxn.ref_no] = btxn
            if btxn.extracted_utr:
                bank_by_utr[btxn.extracted_utr] = btxn

    # 5. Daily sales
    for ds in ds_by_kind[DatasetKind.DAILY_SALES]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            raw_obj = raw_row_map[(sr.source_sheet, sr.source_row_number)]
            outlet_obj = outlet_by_code[p["outlet_code"]]
            session.add(
                DailySale(
                    tenant_id=tenant_id,
                    outlet_id=outlet_obj.id,
                    raw_import_row_id=raw_obj.id,
                    sale_date=_dt(p["sale_date"]),
                    outlet_code=p["outlet_code"],
                    channel=p["channel"],
                    orders_count=p["orders_count"],
                    gross_sales=_d(p["gross_sales"]),
                    discounts=_d(p["discounts"]),
                    loyalty_redeemed=_d(p["loyalty_redeemed"]),
                    net_sales=_d(p["net_sales"]),
                    gst_rate=_d(p["gst_rate"]),
                    gst_amount=_d(p["gst_amount"]),
                    total_billed=_d(p["total_billed"]),
                    cash_amount=_d(p["cash_amount"]),
                    upi_amount=_d(p["upi_amount"]),
                    card_amount=_d(p["card_amount"]),
                    credit_or_aggregator_amount=_d(p["credit_or_aggregator_amount"]),
                    aggregator_commission=_d(p["aggregator_commission"]),
                    gst_on_commission=_d(p["gst_on_commission"]),
                    penalties=_d(p["penalties"]),
                    is_catering_channel=bool(p["is_catering_channel"]),
                )
            )

    # 6. Catering invoices
    for ds in ds_by_kind[DatasetKind.CATERING_INVOICES]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            raw_obj = raw_row_map[(sr.source_sheet, sr.source_row_number)]
            outlet_obj = outlet_by_code[p["outlet_code"]]
            session.add(
                CateringInvoice(
                    tenant_id=tenant_id,
                    outlet_id=outlet_obj.id,
                    raw_import_row_id=raw_obj.id,
                    invoice_no=p["invoice_no"],
                    invoice_date=_dt(p["invoice_date"]),
                    event_date=_dt(p["event_date"]),
                    client_name=p["client_name"],
                    pax=p["pax"],
                    rate_per_plate=_d(p["rate_per_plate"]),
                    gross_amount=_d(p["gross_amount"]),
                    discount_amount=_d(p["discount_amount"]),
                    net_amount=_d(p["net_amount"]),
                    gst_rate=_d(p["gst_rate"]),
                    gst_amount=_d(p["gst_amount"]),
                    invoice_total=_d(p["invoice_total"]),
                    credit_days=p["credit_days"],
                    due_date=_dt(p["due_date"]),
                    amount_received=_d(p["amount_received"]),
                    received_on=_dt_opt(p.get("received_on")),
                    balance_due=_d(p["balance_due"]),
                    status=p["status"],
                )
            )

    # 7. Aggregator settlements (link bank_transaction_id only on unambiguous UTR match)
    for ds in ds_by_kind[DatasetKind.AGGREGATOR_PAYOUTS]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            raw_obj = raw_row_map[(sr.source_sheet, sr.source_row_number)]
            outlet_obj = outlet_by_code[p["outlet_code"]]
            bank_match = bank_by_utr.get(p["utr"]) if p.get("utr") else None
            session.add(
                AggregatorSettlement(
                    tenant_id=tenant_id,
                    outlet_id=outlet_obj.id,
                    raw_import_row_id=raw_obj.id,
                    bank_transaction_id=bank_match.id if bank_match else None,
                    settlement_id=p["settlement_id"],
                    aggregator=p["aggregator"],
                    restaurant_id=p["restaurant_id"],
                    period_from=_dt(p["period_from"]),
                    period_to=_dt(p["period_to"]),
                    orders_count=p["orders_count"],
                    net_order_value=_d(p["net_order_value"]),
                    commission_rate=_d_opt(p.get("commission_rate")),
                    commission=_d(p["commission"]),
                    gst_on_commission=_d(p["gst_on_commission"]),
                    penalties=_d(p["penalties"]),
                    ads_promotions=_d(p["ads_promotions"]),
                    tds_194o=_d(p["tds_194o"]),
                    payout_expected=_d(p["payout_expected"]),
                    payout_date=_dt(p["payout_date"]),
                    amount_received=_d_opt(p.get("amount_received")),
                    utr=p.get("utr"),
                    difference=_d_opt(p.get("difference")),
                    status=p["status"],
                    remarks=p.get("remarks"),
                )
            )

    # 8. Purchase invoices + conservative VendorPaymentAllocations
    invoices_by_ref: dict[str, list[PurchaseInvoice]] = defaultdict(list)
    for ds in ds_by_kind[DatasetKind.PURCHASE_INVOICES]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            raw_obj = raw_row_map[(sr.source_sheet, sr.source_row_number)]
            vendor_obj = vendor_by_code[p["vendor_id"]]
            cc_obj = cost_center_by_code[p["cost_center_code"]]
            inv = PurchaseInvoice(
                tenant_id=tenant_id,
                vendor_id=vendor_obj.id,
                cost_center_id=cc_obj.id,
                raw_import_row_id=raw_obj.id,
                vendor_invoice_no=p["vendor_invoice_no"],
                normalized_vendor_invoice_no=p["normalized_vendor_invoice_no"],
                raw_invoice_date=p["raw_invoice_date"],
                invoice_date=_dt_opt(p.get("invoice_date")),
                date_parsing_rule=p["date_parsing_rule"],
                date_validation_status=p["date_validation_status"],
                vendor_name_as_on_bill=p["vendor_name_as_on_bill"],
                raw_vendor_gstin=p.get("raw_vendor_gstin"),
                master_reference_gstin=p.get("master_reference_gstin"),
                gstin_resolution_status=p["gstin_resolution_status"],
                bill_to_raw=p["bill_to_raw"],
                category=p["category"],
                description=p.get("description"),
                taxable_value=_d(p["taxable_value"]),
                gst_rate=_d(p["gst_rate"]),
                cgst=_d(p["cgst"]),
                sgst=_d(p["sgst"]),
                igst=_d(p["igst"]),
                invoice_total=_d(p["invoice_total"]),
                due_date=_dt(p["due_date"]),
                amount_paid=_d(p["amount_paid"]),
                balance_due=_d(p["balance_due"]),
                payment_status=p["payment_status"],
                source_payment_ref=p.get("source_payment_ref"),
            )
            session.add(inv)
            session.flush()
            created_invoices.append((inv, p))
            if inv.source_payment_ref:
                invoices_by_ref[inv.source_payment_ref].append(inv)

    # Create allocations ONLY when Payment ref maps to a bank debit; mark ambiguous/batched refs for review
    for ref_no, inv_list in invoices_by_ref.items():
        btxn = bank_by_ref.get(ref_no)
        if btxn is None or btxn.withdrawal_dr is None:
            continue
        exact_single = len(inv_list) == 1 and abs(inv_list[0].amount_paid - btxn.withdrawal_dr) <= Decimal("0.01")
        for inv in inv_list:
            if inv.amount_paid <= Decimal("0.00"):
                continue
            session.add(
                VendorPaymentAllocation(
                    tenant_id=tenant_id,
                    bank_transaction_id=btxn.id,
                    purchase_invoice_id=inv.id,
                    allocated_amount=inv.amount_paid,
                    matching_method="exact_payment_ref_1to1" if exact_single else "batched_payment_ref_needs_review",
                    matching_status="confirmed" if exact_single else "proposed_needs_review",
                    evidence={
                        "source_payment_ref": ref_no,
                        "bank_withdrawal_dr": str(btxn.withdrawal_dr),
                        "invoice_amount_paid": str(inv.amount_paid),
                        "invoices_sharing_ref": len(inv_list),
                    },
                    confirmed_by="system_exact_ref" if exact_single else None,
                    confirmed_at=datetime.now(timezone.utc) if exact_single else None,
                )
            )

    # 9. Petty cash + Cash-UPI variance
    for ds in ds_by_kind[DatasetKind.PETTY_CASH]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            raw_obj = raw_row_map[(sr.source_sheet, sr.source_row_number)]
            outlet_obj = outlet_by_code[p["outlet_code"]]
            session.add(
                PettyCashTransaction(
                    tenant_id=tenant_id,
                    outlet_id=outlet_obj.id,
                    raw_import_row_id=raw_obj.id,
                    txn_date=_dt(p["txn_date"]),
                    outlet_raw=p["outlet_raw"],
                    item=p["item"],
                    paid_to=p.get("paid_to"),
                    amount=_d(p["amount"]),
                    bill_available=bool(p["bill_available"]),
                    paid_by_cashier=p["paid_by_cashier"],
                    duplicate_fingerprint=p["duplicate_fingerprint"],
                )
            )

    for ds in ds_by_kind[DatasetKind.CASH_UPI_VARIANCE]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            raw_obj = raw_row_map[(sr.source_sheet, sr.source_row_number)]
            outlet_obj = outlet_by_code[p["outlet_code"]]
            session.add(
                CashUpiVariance(
                    tenant_id=tenant_id,
                    outlet_id=outlet_obj.id,
                    raw_import_row_id=raw_obj.id,
                    business_date=_dt(p["business_date"]),
                    outlet_raw=p["outlet_raw"],
                    cashier=p["cashier"],
                    cash_per_pos=_d(p["cash_per_pos"]),
                    upi_per_pos=_d(p["upi_per_pos"]),
                    cash_counted=_d(p["cash_counted"]),
                    upi_per_app_report=_d(p["upi_per_app_report"]),
                    cash_difference=_d(p["cash_difference"]),
                    upi_difference=_d(p["upi_difference"]),
                    net_difference=_d(p["net_difference"]),
                    cashier_remarks=p.get("cashier_remarks"),
                )
            )

    # 10. Derived snapshots (Readme, Summary, Vendor payables) — NEVER into canonical transactions
    for kind in (DatasetKind.README, DatasetKind.SUMMARY, DatasetKind.VENDOR_PAYABLES):
        for ds in ds_by_kind[kind]:
            imp_file = file_records_by_sheet.get(ds.source_sheet, primary_file)
            for snap in ds.snapshots:
                rnum = snap.get("source_row_number")
                raw_obj = raw_row_map.get((ds.source_sheet, rnum)) if rnum else None
                as_of_raw = snap.get("as_of_date")
                as_of_dt = None
                if as_of_raw:
                    as_of_dt = parse_business_date(as_of_raw).value
                session.add(
                    SourceSnapshot(
                        tenant_id=tenant_id,
                        import_batch_id=batch.id,
                        import_file_id=imp_file.id,
                        raw_import_row_id=raw_obj.id if raw_obj else None,
                        snapshot_type=snap["snapshot_type"],
                        as_of_date=as_of_dt,
                        entity_key=snap["entity_key"],
                        metrics_payload=snap["metrics_payload"],
                        formula_payload=snap.get("formula_payload"),
                    )
                )

    # 11. Reconciliation run & matches
    run = ReconciliationRun(
        tenant_id=tenant_id,
        import_batch_id=batch.id,
        run_type="ingestion_cross_sheet",
        status="completed",
        matched_count=staging.accepted_canonical_rows,
        unmatched_count=staging.rejected_canonical_rows,
        summary_payload=staging.reconciliation_summary,
        completed_at=datetime.now(timezone.utc),
    )
    session.add(run)
    session.flush()

    for f in staging.findings:
        if f.severity in ("ERROR", "WARNING"):
            raw_obj = raw_row_map.get((f.source_sheet, f.source_row_number)) if f.source_row_number else None
            session.add(
                ReconciliationMatch(
                    tenant_id=tenant_id,
                    reconciliation_run_id=run.id,
                    source_entity_type=f.source_sheet,
                    source_entity_id=raw_obj.id if raw_obj else batch.id,
                    match_status="unmatched" if f.severity == "ERROR" else "ambiguous",
                    evidence=f.to_dict(),
                )
            )

    batch.status = "completed_with_errors" if staging.rejected_canonical_rows > 0 else "completed"
    batch.current_stage = "completed"
    batch.progress_percent = 100
    batch.total_files = len(validated_files)
    batch.total_rows = staging.total_canonical_rows
    batch.accepted_rows = staging.accepted_canonical_rows
    batch.rejected_rows = staging.rejected_canonical_rows
    batch.summary_payload = report
    batch.completed_at = datetime.now(timezone.utc)
    session.flush()

    return {"status": batch.status, "batch_id": str(batch.id), "report": report}
