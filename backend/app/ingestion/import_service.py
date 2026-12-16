"""End-to-end ingestion orchestration, conflict detection, dry-run, and FK-ordered DB commits."""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Iterable

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[dict[str, Any]], None]

from sqlalchemy import insert, select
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
) -> tuple[OutletLookupIndex, dict[str, dict[str, Any]], set[str] | None]:
    """Preload existing Outlets, Vendors, and FinancialAccounts for standalone CSV uploads."""
    outlet_index = OutletLookupIndex()
    vendors_by_id: dict[str, dict[str, Any]] = {}
    if session is None or tenant_id is None:
        return outlet_index, vendors_by_id, None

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
    account_codes = set(
        session.scalars(select(FinancialAccount.account_code).where(FinancialAccount.tenant_id == tenant_id)).all()
    )
    return outlet_index, vendors_by_id, account_codes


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

    existing_outlets, existing_vendors, existing_account_codes = _load_existing_master_lookups(session, tenant_id)
    staging = stage_parsed_datasets(
        parsed_datasets,
        unknown_sheets=unknown_sheets,
        existing_outlets=existing_outlets,
        existing_vendors=existing_vendors,
        existing_account_codes=existing_account_codes,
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


DEFAULT_CHUNK_SIZE = 250


def _bulk_insert_chunks(
    session: Session,
    model: type[Any],
    rows: list[dict[str, Any]],
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    on_chunk: Callable[[int, int], None] | None = None,
) -> None:
    """Insert dictionaries via single-round-trip multi-row INSERT ... VALUES (...) batches."""
    total = len(rows)
    if total == 0:
        return
    col_names = set(model.__table__.columns.keys())
    has_created = "created_at" in col_names
    has_updated = "updated_at" in col_names
    now_utc = datetime.now(timezone.utc)
    done = 0
    for start in range(0, total, chunk_size):
        chunk = rows[start : start + chunk_size]
        for row in chunk:
            row.setdefault("id", uuid.uuid4())
            if has_created:
                row.setdefault("created_at", now_utc)
            if has_updated:
                row.setdefault("updated_at", now_utc)
        session.execute(insert(model).values(chunk))
        done += len(chunk)
        if on_chunk is not None:
            on_chunk(done, total)


def _emit_progress(
    cb: ProgressCallback | None,
    *,
    stage: str,
    percent: int,
    message: str,
    table: str | None = None,
    rows_processed: int = 0,
    rows_total: int = 0,
) -> None:
    """Log commit progress to stdout and forward to optional live UI stream."""
    logger.info(
        message,
        extra={
            "stage": stage,
            "percent": percent,
            "table": table,
            "rows_processed": rows_processed,
            "rows_total": rows_total,
        },
    )
    if cb is not None:
        cb(
            {
                "type": "progress",
                "stage": stage,
                "percent": percent,
                "table": table,
                "rows_processed": rows_processed,
                "rows_total": rows_total,
                "message": message,
            }
        )


def commit_staged_import(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    batch: ImportBatch,
    validated_files: list[ValidatedUploadFile],
    stored_objects: dict[str, StoredFileObject],
    staging: StagingBatchResult,
    allow_partial: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Persist lineage, error audit records, and fail-closed canonical records in strict FK order."""
    _emit_progress(
        progress_callback,
        stage="conflict_check",
        percent=20,
        message="Checking duplicate file checksums and business-key conflicts in Supabase...",
    )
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
    existing_ifs_by_key = {
        (imp_f.file_sha256, imp_f.original_filename): imp_f
        for imp_f in session.scalars(
            select(ImportFile).where(
                ImportFile.tenant_id == tenant_id,
                ImportFile.import_batch_id == batch.id,
            )
        ).all()
    }
    for vf in validated_files:
        existing_if = existing_ifs_by_key.get((vf.sha256, vf.original_filename))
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

    # Persist immutable RawImportRow lineage in batched queries (1 prefetch + chunked multi-row INSERTs)
    total_raw_rows = sum(len(ds.rows) for ds in staging.datasets)
    _emit_progress(
        progress_callback,
        stage="staging_raw_rows",
        percent=25,
        table="raw_import_rows",
        rows_processed=0,
        rows_total=total_raw_rows,
        message=f"Writing {total_raw_rows} raw source row(s) to raw_import_rows in batched queries...",
    )
    file_sha_set = {
        file_records_by_sheet.get(ds.source_sheet, primary_file).file_sha256
        for ds in staging.datasets
    }
    existing_raw_id_map: dict[tuple[str, str, int], uuid.UUID] = {
        (r[0], r[1], r[2]): r[3]
        for r in session.execute(
            select(
                RawImportRow.source_file_sha256,
                RawImportRow.source_sheet,
                RawImportRow.source_row_number,
                RawImportRow.id,
            ).where(
                RawImportRow.tenant_id == tenant_id,
                RawImportRow.source_file_sha256.in_(file_sha_set),
            )
        ).all()
    }

    raw_id_map: dict[tuple[str, int], uuid.UUID] = {}
    new_raw_dicts: list[dict[str, Any]] = []
    for ds in staging.datasets:
        imp_file = file_records_by_sheet.get(ds.source_sheet, primary_file)
        for sr in ds.rows:
            existing_id = existing_raw_id_map.get((imp_file.file_sha256, sr.source_sheet, sr.source_row_number))
            if existing_id is None:
                existing_id = uuid.uuid4()
                existing_raw_id_map[(imp_file.file_sha256, sr.source_sheet, sr.source_row_number)] = existing_id
                new_raw_dicts.append(
                    {
                        "id": existing_id,
                        "tenant_id": tenant_id,
                        "import_batch_id": batch.id,
                        "import_file_id": imp_file.id,
                        "source_file_sha256": imp_file.file_sha256,
                        "source_sheet": sr.source_sheet,
                        "source_row_number": sr.source_row_number,
                        "raw_payload": sr.raw_payload,
                        "normalized_payload": sr.normalized_payload,
                        "transformation_metadata": {"transforms": sr.transforms},
                        "validation_status": "accepted" if sr.is_accepted else "rejected",
                        "row_fingerprint": sr.fingerprint,
                    }
                )
            raw_id_map[(sr.source_sheet, sr.source_row_number)] = existing_id

    if new_raw_dicts:
        def _on_raw_chunk(done: int, total: int) -> None:
            pct = 25 + int((done / total) * 30)
            _emit_progress(
                progress_callback,
                stage="staging_raw_rows",
                percent=pct,
                table="raw_import_rows",
                rows_processed=done,
                rows_total=total,
                message=f"Sent {done} / {total} raw lineage rows to Supabase (raw_import_rows).",
            )

        _bulk_insert_chunks(session, RawImportRow, new_raw_dicts, on_chunk=_on_raw_chunk)

    error_dicts: list[dict[str, Any]] = []
    for f in staging.findings:
        if f.severity in ("FATAL", "ERROR", "WARNING"):
            raw_id = raw_id_map.get((f.source_sheet, f.source_row_number)) if f.source_row_number else None
            imp_file = file_records_by_sheet.get(f.source_sheet, primary_file)
            error_dicts.append(
                {
                    "id": uuid.uuid4(),
                    "tenant_id": tenant_id,
                    "import_batch_id": batch.id,
                    "import_file_id": imp_file.id,
                    "raw_import_row_id": raw_id,
                    "source_sheet": f.source_sheet,
                    "source_row_number": f.source_row_number,
                    "field_name": f.field_name,
                    "error_code": f.error_code,
                    "severity": f.severity.lower(),
                    "description": f.description,
                    "raw_value": f.raw_value,
                }
            )
    _bulk_insert_chunks(session, ImportErrorRecord, error_dicts)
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
    outlet_id_by_code: dict[str, uuid.UUID] = {
        o.outlet_code: o.id for o in session.scalars(select(Outlet).where(Outlet.tenant_id == tenant_id)).all()
    }
    cost_center_id_by_code: dict[str, uuid.UUID] = {
        cc.cost_center_code: cc.id for cc in session.scalars(select(CostCenter).where(CostCenter.tenant_id == tenant_id)).all()
    }
    vendor_id_by_code: dict[str, uuid.UUID] = {
        v.vendor_id: v.id for v in session.scalars(select(Vendor).where(Vendor.tenant_id == tenant_id)).all()
    }
    account_id_by_code: dict[str, uuid.UUID] = {
        fa.account_code: fa.id
        for fa in session.scalars(select(FinancialAccount).where(FinancialAccount.tenant_id == tenant_id)).all()
    }
    bank_by_ref: dict[str, tuple[uuid.UUID, Decimal | None]] = {}
    bank_by_utr: dict[str, uuid.UUID] = {}

    ds_by_kind: dict[DatasetKind, list[StagedDataset]] = defaultdict(list)
    for ds in staging.datasets:
        ds_by_kind[ds.dataset_kind].append(ds)

    # 1. Outlets + Cost Centers (CTO Decision A: Staff Canteen under CK)
    outlet_dicts: list[dict[str, Any]] = []
    cc_dicts: list[dict[str, Any]] = []
    for ds in ds_by_kind[DatasetKind.OUTLETS]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            oid = uuid.uuid4()
            is_ck = bool(p.get("is_central_kitchen"))
            outlet_dicts.append(
                {
                    "id": oid,
                    "tenant_id": tenant_id,
                    "raw_import_row_id": raw_id_map[(sr.source_sheet, sr.source_row_number)],
                    "outlet_code": p["outlet_code"],
                    "outlet_name": p["outlet_name"],
                    "address": p.get("address"),
                    "outlet_format": p["outlet_format"],
                    "is_central_kitchen": is_ck,
                    "seats": p.get("seats"),
                    "swiggy_restaurant_id": p.get("swiggy_restaurant_id"),
                    "zomato_restaurant_id": p.get("zomato_restaurant_id"),
                    "upi_mid": p.get("upi_mid"),
                    "card_mid": p.get("card_mid"),
                    "outlet_manager": p.get("outlet_manager"),
                    "cashiers_raw": p.get("cashiers_raw"),
                    "cashier_names": p.get("cashier_names"),
                    "pos_system": p.get("pos_system"),
                }
            )
            outlet_id_by_code[p["outlet_code"]] = oid

            cc_id = uuid.uuid4()
            cc_type = "central_kitchen" if is_ck else "commercial_outlet"
            aliases = ["Central Kitchen - Bommasandra", "CK"] if is_ck else [p["outlet_name"]]
            cc_dicts.append(
                {
                    "id": cc_id,
                    "tenant_id": tenant_id,
                    "parent_outlet_id": oid,
                    "cost_center_code": p["outlet_code"],
                    "cost_center_name": p["outlet_name"],
                    "cost_center_type": cc_type,
                    "source_aliases": aliases,
                }
            )
            cost_center_id_by_code[p["outlet_code"]] = cc_id

            if is_ck and "CK_CANTEEN" not in cost_center_id_by_code:
                canteen_id = uuid.uuid4()
                cc_dicts.append(
                    {
                        "id": canteen_id,
                        "tenant_id": tenant_id,
                        "parent_outlet_id": oid,
                        "cost_center_code": "CK_CANTEEN",
                        "cost_center_name": "Staff Canteen (CK)",
                        "cost_center_type": "staff_canteen",
                        "source_aliases": ["Staff Canteen (CK)", "Staff Canteen"],
                    }
                )
                cost_center_id_by_code["CK_CANTEEN"] = canteen_id
    if outlet_dicts:
        _emit_progress(progress_callback, stage="committing_table", percent=58, table="outlets", rows_processed=0, rows_total=len(outlet_dicts), message=f"Writing {len(outlet_dicts)} row(s) to outlets & {len(cc_dicts)} cost_centers...")
        _bulk_insert_chunks(session, Outlet, outlet_dicts)
        _bulk_insert_chunks(session, CostCenter, cc_dicts)

    # 2. Vendors
    vendor_dicts: list[dict[str, Any]] = []
    for ds in ds_by_kind[DatasetKind.VENDORS]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            vid_uuid = uuid.uuid4()
            vendor_dicts.append(
                {
                    "id": vid_uuid,
                    "tenant_id": tenant_id,
                    "raw_import_row_id": raw_id_map[(sr.source_sheet, sr.source_row_number)],
                    "vendor_id": p["vendor_id"],
                    "vendor_name": p["vendor_name"],
                    "category": p["category"],
                    "status": p["status"],
                    "gstin": p.get("gstin"),
                    "area": p.get("area"),
                    "credit_days": p["credit_days"],
                    "contact_person": p.get("contact_person"),
                    "phone_masked": p.get("phone_masked"),
                    "bank_name": p.get("bank_name"),
                    "account_no_masked": p.get("account_no_masked"),
                    "onboarded_on": _dt_opt(p.get("onboarded_on")),
                }
            )
            vendor_id_by_code[p["vendor_id"]] = vid_uuid
    if vendor_dicts:
        _emit_progress(progress_callback, stage="committing_table", percent=62, table="vendors", rows_processed=0, rows_total=len(vendor_dicts), message=f"Writing {len(vendor_dicts)} row(s) to vendors...")
        _bulk_insert_chunks(session, Vendor, vendor_dicts)

    # 3. Financial accounts + Opening balance snapshots
    acct_dicts: list[dict[str, Any]] = []
    snap_bal_dicts: list[dict[str, Any]] = []
    seen_opening_keys: set[tuple[uuid.UUID, str, date]] = {
        (r[0], r[1], r[2])
        for r in session.execute(
            select(
                FinancialAccountBalanceSnapshot.financial_account_id,
                FinancialAccountBalanceSnapshot.snapshot_kind,
                FinancialAccountBalanceSnapshot.balance_date,
            ).where(FinancialAccountBalanceSnapshot.tenant_id == tenant_id)
        ).all()
    }
    for ds in ds_by_kind[DatasetKind.BANK_ACCOUNTS]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            raw_id = raw_id_map[(sr.source_sheet, sr.source_row_number)]
            acct_id = uuid.uuid4()
            acct_dicts.append(
                {
                    "id": acct_id,
                    "tenant_id": tenant_id,
                    "raw_import_row_id": raw_id,
                    "account_code": p["account_code"],
                    "account_name": p["account_name"],
                    "account_type": p["account_type"],
                    "institution_name": p["institution_name"],
                    "branch_or_scope": p.get("branch_or_scope"),
                    "account_number_masked": p.get("account_number_masked"),
                    "ifsc_masked": p.get("ifsc_masked"),
                    "used_for": p.get("used_for"),
                }
            )
            account_id_by_code[p["account_code"]] = acct_id
            if p.get("opening_balance") is not None:
                ob_key = (acct_id, "opening_balance", date(2026, 9, 1))
                seen_opening_keys.add(ob_key)
                snap_bal_dicts.append(
                    {
                        "id": uuid.uuid4(),
                        "tenant_id": tenant_id,
                        "financial_account_id": acct_id,
                        "raw_import_row_id": raw_id,
                        "snapshot_kind": "opening_balance",
                        "balance_date": date(2026, 9, 1),
                        "balance_amount": _d(p["opening_balance"]),
                        "source_label": "Bank accounts.Opening balance",
                    }
                )
    if acct_dicts:
        _emit_progress(progress_callback, stage="committing_table", percent=65, table="financial_accounts", rows_processed=0, rows_total=len(acct_dicts), message=f"Writing {len(acct_dicts)} row(s) to financial_accounts...")
        _bulk_insert_chunks(session, FinancialAccount, acct_dicts)
        _bulk_insert_chunks(session, FinancialAccountBalanceSnapshot, snap_bal_dicts)

    # 4. Bank statement (Row 2 OPENING BALANCE snapshot vs bank_transactions)
    main_acct_id = account_id_by_code.get("MAIN_HDFC_4521")
    bank_dicts: list[dict[str, Any]] = []
    extra_bal_snaps: list[dict[str, Any]] = []
    for ds in ds_by_kind[DatasetKind.BANK_STATEMENT]:
        if main_acct_id is None:
            raise ValueError(
                "Missing prerequisite FinancialAccount 'MAIN_HDFC_4521'. Upload Bank accounts CSV first."
            )
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            raw_id = raw_id_map[(sr.source_sheet, sr.source_row_number)]
            if sr.raw_payload.get("Narration") == "OPENING BALANCE" and sr.raw_payload.get("Ref no") is None:
                txn_dt = _dt(p["txn_date"])
                ob_key = (main_acct_id, "opening_balance", txn_dt)
                if ob_key not in seen_opening_keys:
                    seen_opening_keys.add(ob_key)
                    extra_bal_snaps.append(
                        {
                            "id": uuid.uuid4(),
                            "tenant_id": tenant_id,
                            "financial_account_id": main_acct_id,
                            "raw_import_row_id": raw_id,
                            "snapshot_kind": "opening_balance",
                            "balance_date": txn_dt,
                            "balance_amount": _d(p["balance"]),
                            "source_label": "Bank statement OPENING BALANCE",
                        }
                    )
                continue

            outlet_id = outlet_id_by_code.get(p["outlet_code"]) if p.get("outlet_code") else None
            btxn_id = uuid.uuid4()
            ref_no = p.get("ref_no")
            dr_amt = _d_opt(p.get("withdrawal_dr"))
            utr_val = p.get("extracted_utr")
            bank_dicts.append(
                {
                    "id": btxn_id,
                    "tenant_id": tenant_id,
                    "financial_account_id": main_acct_id,
                    "outlet_id": outlet_id,
                    "raw_import_row_id": raw_id,
                    "txn_date": _dt(p["txn_date"]),
                    "value_date": _dt(p["value_date"]),
                    "narration": p["narration"],
                    "ref_no": ref_no,
                    "withdrawal_dr": dr_amt,
                    "deposit_cr": _d_opt(p.get("deposit_cr")),
                    "balance": _d(p["balance"]),
                    "txn_category": p.get("txn_category"),
                    "extracted_utr": utr_val,
                    "extracted_mid": p.get("extracted_mid"),
                }
            )
            if ref_no:
                bank_by_ref[ref_no] = (btxn_id, dr_amt)
            if utr_val:
                bank_by_utr[utr_val] = btxn_id
    if extra_bal_snaps:
        _bulk_insert_chunks(session, FinancialAccountBalanceSnapshot, extra_bal_snaps)
    if bank_dicts:
        _bulk_insert_chunks(
            session,
            BankTransaction,
            bank_dicts,
            on_chunk=lambda done, total: _emit_progress(
                progress_callback,
                stage="committing_table",
                percent=68 + int((done / total) * 12),
                table="bank_transactions",
                rows_processed=done,
                rows_total=total,
                message=f"Sent {done} / {total} rows to Supabase (bank_transactions).",
            ),
        )

    # 5. Daily sales
    daily_dicts: list[dict[str, Any]] = []
    for ds in ds_by_kind[DatasetKind.DAILY_SALES]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            daily_dicts.append(
                {
                    "id": uuid.uuid4(),
                    "tenant_id": tenant_id,
                    "outlet_id": outlet_id_by_code[p["outlet_code"]],
                    "raw_import_row_id": raw_id_map[(sr.source_sheet, sr.source_row_number)],
                    "sale_date": _dt(p["sale_date"]),
                    "outlet_code": p["outlet_code"],
                    "channel": p["channel"],
                    "orders_count": p["orders_count"],
                    "gross_sales": _d(p["gross_sales"]),
                    "discounts": _d(p["discounts"]),
                    "loyalty_redeemed": _d(p["loyalty_redeemed"]),
                    "net_sales": _d(p["net_sales"]),
                    "gst_rate": _d(p["gst_rate"]),
                    "gst_amount": _d(p["gst_amount"]),
                    "total_billed": _d(p["total_billed"]),
                    "cash_amount": _d(p["cash_amount"]),
                    "upi_amount": _d(p["upi_amount"]),
                    "card_amount": _d(p["card_amount"]),
                    "credit_or_aggregator_amount": _d(p["credit_or_aggregator_amount"]),
                    "aggregator_commission": _d(p["aggregator_commission"]),
                    "gst_on_commission": _d(p["gst_on_commission"]),
                    "penalties": _d(p["penalties"]),
                    "is_catering_channel": bool(p["is_catering_channel"]),
                }
            )
    if daily_dicts:
        _bulk_insert_chunks(
            session,
            DailySale,
            daily_dicts,
            on_chunk=lambda done, total: _emit_progress(
                progress_callback,
                stage="committing_table",
                percent=81 + int((done / total) * 5),
                table="daily_sales",
                rows_processed=done,
                rows_total=total,
                message=f"Sent {done} / {total} rows to Supabase (daily_sales).",
            ),
        )

    # 6. Catering invoices
    catering_dicts: list[dict[str, Any]] = []
    for ds in ds_by_kind[DatasetKind.CATERING_INVOICES]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            catering_dicts.append(
                {
                    "id": uuid.uuid4(),
                    "tenant_id": tenant_id,
                    "outlet_id": outlet_id_by_code[p["outlet_code"]],
                    "raw_import_row_id": raw_id_map[(sr.source_sheet, sr.source_row_number)],
                    "invoice_no": p["invoice_no"],
                    "invoice_date": _dt(p["invoice_date"]),
                    "event_date": _dt(p["event_date"]),
                    "client_name": p["client_name"],
                    "pax": p["pax"],
                    "rate_per_plate": _d(p["rate_per_plate"]),
                    "gross_amount": _d(p["gross_amount"]),
                    "discount_amount": _d(p["discount_amount"]),
                    "net_amount": _d(p["net_amount"]),
                    "gst_rate": _d(p["gst_rate"]),
                    "gst_amount": _d(p["gst_amount"]),
                    "invoice_total": _d(p["invoice_total"]),
                    "credit_days": p["credit_days"],
                    "due_date": _dt(p["due_date"]),
                    "amount_received": _d(p["amount_received"]),
                    "received_on": _dt_opt(p.get("received_on")),
                    "balance_due": _d(p["balance_due"]),
                    "status": p["status"],
                }
            )
    if catering_dicts:
        _emit_progress(progress_callback, stage="committing_table", percent=87, table="catering_invoices", rows_processed=0, rows_total=len(catering_dicts), message=f"Writing {len(catering_dicts)} row(s) to catering_invoices...")
        _bulk_insert_chunks(session, CateringInvoice, catering_dicts)

    # 7. Aggregator settlements (link bank_transaction_id only on unambiguous UTR match)
    agg_dicts: list[dict[str, Any]] = []
    for ds in ds_by_kind[DatasetKind.AGGREGATOR_PAYOUTS]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            bank_match_id = bank_by_utr.get(p["utr"]) if p.get("utr") else None
            agg_dicts.append(
                {
                    "id": uuid.uuid4(),
                    "tenant_id": tenant_id,
                    "outlet_id": outlet_id_by_code[p["outlet_code"]],
                    "raw_import_row_id": raw_id_map[(sr.source_sheet, sr.source_row_number)],
                    "bank_transaction_id": bank_match_id,
                    "settlement_id": p["settlement_id"],
                    "aggregator": p["aggregator"],
                    "restaurant_id": p["restaurant_id"],
                    "period_from": _dt(p["period_from"]),
                    "period_to": _dt(p["period_to"]),
                    "orders_count": p["orders_count"],
                    "net_order_value": _d(p["net_order_value"]),
                    "commission_rate": _d_opt(p.get("commission_rate")),
                    "commission": _d(p["commission"]),
                    "gst_on_commission": _d(p["gst_on_commission"]),
                    "penalties": _d(p["penalties"]),
                    "ads_promotions": _d(p["ads_promotions"]),
                    "tds_194o": _d(p["tds_194o"]),
                    "payout_expected": _d(p["payout_expected"]),
                    "payout_date": _dt(p["payout_date"]),
                    "amount_received": _d_opt(p.get("amount_received")),
                    "utr": p.get("utr"),
                    "difference": _d_opt(p.get("difference")),
                    "status": p["status"],
                    "remarks": p.get("remarks"),
                }
            )
    if agg_dicts:
        _emit_progress(progress_callback, stage="committing_table", percent=89, table="aggregator_settlements", rows_processed=0, rows_total=len(agg_dicts), message=f"Writing {len(agg_dicts)} row(s) to aggregator_settlements...")
        _bulk_insert_chunks(session, AggregatorSettlement, agg_dicts)

    # 8. Purchase invoices + conservative VendorPaymentAllocations
    purchase_dicts: list[dict[str, Any]] = []
    invoices_by_ref: dict[str, list[tuple[uuid.UUID, Decimal]]] = defaultdict(list)
    for ds in ds_by_kind[DatasetKind.PURCHASE_INVOICES]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            inv_id = uuid.uuid4()
            paid_amt = _d(p["amount_paid"])
            pref = p.get("source_payment_ref")
            purchase_dicts.append(
                {
                    "id": inv_id,
                    "tenant_id": tenant_id,
                    "vendor_id": vendor_id_by_code[p["vendor_id"]],
                    "cost_center_id": cost_center_id_by_code[p["cost_center_code"]],
                    "raw_import_row_id": raw_id_map[(sr.source_sheet, sr.source_row_number)],
                    "vendor_invoice_no": p["vendor_invoice_no"],
                    "normalized_vendor_invoice_no": p["normalized_vendor_invoice_no"],
                    "raw_invoice_date": p["raw_invoice_date"],
                    "invoice_date": _dt_opt(p.get("invoice_date")),
                    "date_parsing_rule": p["date_parsing_rule"],
                    "date_validation_status": p["date_validation_status"],
                    "vendor_name_as_on_bill": p["vendor_name_as_on_bill"],
                    "raw_vendor_gstin": p.get("raw_vendor_gstin"),
                    "master_reference_gstin": p.get("master_reference_gstin"),
                    "gstin_resolution_status": p["gstin_resolution_status"],
                    "bill_to_raw": p["bill_to_raw"],
                    "category": p["category"],
                    "description": p.get("description"),
                    "taxable_value": _d(p["taxable_value"]),
                    "gst_rate": _d(p["gst_rate"]),
                    "cgst": _d(p["cgst"]),
                    "sgst": _d(p["sgst"]),
                    "igst": _d(p["igst"]),
                    "invoice_total": _d(p["invoice_total"]),
                    "due_date": _dt(p["due_date"]),
                    "amount_paid": paid_amt,
                    "balance_due": _d(p["balance_due"]),
                    "payment_status": p["payment_status"],
                    "source_payment_ref": pref,
                }
            )
            if pref:
                invoices_by_ref[pref].append((inv_id, paid_amt))

    alloc_dicts: list[dict[str, Any]] = []
    if purchase_dicts:
        _emit_progress(progress_callback, stage="committing_table", percent=92, table="purchase_invoices", rows_processed=0, rows_total=len(purchase_dicts), message=f"Writing {len(purchase_dicts)} row(s) to purchase_invoices & allocations...")
        _bulk_insert_chunks(session, PurchaseInvoice, purchase_dicts)
        now_utc = datetime.now(timezone.utc)
        for ref_no, inv_list in invoices_by_ref.items():
            bank_hit = bank_by_ref.get(ref_no)
            if bank_hit is None:
                continue
            btxn_id, withdrawal_dr = bank_hit
            if withdrawal_dr is None:
                continue
            exact_single = len(inv_list) == 1 and abs(inv_list[0][1] - withdrawal_dr) <= Decimal("0.01")
            for inv_id, inv_paid in inv_list:
                if inv_paid <= Decimal("0.00"):
                    continue
                alloc_dicts.append(
                    {
                        "id": uuid.uuid4(),
                        "tenant_id": tenant_id,
                        "bank_transaction_id": btxn_id,
                        "purchase_invoice_id": inv_id,
                        "allocated_amount": inv_paid,
                        "matching_method": "exact_payment_ref_1to1" if exact_single else "batched_payment_ref_needs_review",
                        "matching_status": "confirmed" if exact_single else "proposed_needs_review",
                        "evidence": {
                            "source_payment_ref": ref_no,
                            "bank_withdrawal_dr": str(withdrawal_dr),
                            "invoice_amount_paid": str(inv_paid),
                            "invoices_sharing_ref": len(inv_list),
                        },
                        "confirmed_by": "system_exact_ref" if exact_single else None,
                        "confirmed_at": now_utc if exact_single else None,
                    }
                )
        _bulk_insert_chunks(session, VendorPaymentAllocation, alloc_dicts)

    # 9. Petty cash + Cash-UPI variance
    petty_dicts: list[dict[str, Any]] = []
    for ds in ds_by_kind[DatasetKind.PETTY_CASH]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            petty_dicts.append(
                {
                    "id": uuid.uuid4(),
                    "tenant_id": tenant_id,
                    "outlet_id": outlet_id_by_code[p["outlet_code"]],
                    "raw_import_row_id": raw_id_map[(sr.source_sheet, sr.source_row_number)],
                    "txn_date": _dt(p["txn_date"]),
                    "outlet_raw": p["outlet_raw"],
                    "item": p["item"],
                    "paid_to": p.get("paid_to"),
                    "amount": _d(p["amount"]),
                    "bill_available": bool(p["bill_available"]),
                    "paid_by_cashier": p["paid_by_cashier"],
                    "duplicate_fingerprint": p["duplicate_fingerprint"],
                }
            )
    cu_dicts: list[dict[str, Any]] = []
    for ds in ds_by_kind[DatasetKind.CASH_UPI_VARIANCE]:
        for sr in ds.rows:
            if not sr.is_accepted:
                continue
            p = sr.normalized_payload
            cu_dicts.append(
                {
                    "id": uuid.uuid4(),
                    "tenant_id": tenant_id,
                    "outlet_id": outlet_id_by_code[p["outlet_code"]],
                    "raw_import_row_id": raw_id_map[(sr.source_sheet, sr.source_row_number)],
                    "business_date": _dt(p["business_date"]),
                    "outlet_raw": p["outlet_raw"],
                    "cashier": p["cashier"],
                    "cash_per_pos": _d(p["cash_per_pos"]),
                    "upi_per_pos": _d(p["upi_per_pos"]),
                    "cash_counted": _d(p["cash_counted"]),
                    "upi_per_app_report": _d(p["upi_per_app_report"]),
                    "cash_difference": _d(p["cash_difference"]),
                    "upi_difference": _d(p["upi_difference"]),
                    "net_difference": _d(p["net_difference"]),
                    "cashier_remarks": p.get("cashier_remarks"),
                }
            )
    if petty_dicts or cu_dicts:
        _emit_progress(progress_callback, stage="committing_table", percent=95, table="petty_cash_and_variance", message=f"Writing {len(petty_dicts)} petty cash & {len(cu_dicts)} variance row(s)...")
        _bulk_insert_chunks(session, PettyCashTransaction, petty_dicts)
        _bulk_insert_chunks(session, CashUpiVariance, cu_dicts)

    # 10. Derived snapshots (Readme, Summary, Vendor payables) — NEVER into canonical transactions
    snap_dicts: list[dict[str, Any]] = []
    for kind in (DatasetKind.README, DatasetKind.SUMMARY, DatasetKind.VENDOR_PAYABLES):
        for ds in ds_by_kind[kind]:
            imp_file = file_records_by_sheet.get(ds.source_sheet, primary_file)
            for snap in ds.snapshots:
                rnum = snap.get("source_row_number")
                raw_id = raw_id_map.get((ds.source_sheet, rnum)) if rnum else None
                as_of_raw = snap.get("as_of_date")
                as_of_dt = parse_business_date(as_of_raw).value if as_of_raw else None
                snap_dicts.append(
                    {
                        "id": uuid.uuid4(),
                        "tenant_id": tenant_id,
                        "import_batch_id": batch.id,
                        "import_file_id": imp_file.id,
                        "raw_import_row_id": raw_id,
                        "snapshot_type": snap["snapshot_type"],
                        "as_of_date": as_of_dt,
                        "entity_key": snap["entity_key"],
                        "metrics_payload": snap["metrics_payload"],
                        "formula_payload": snap.get("formula_payload"),
                    }
                )
    _bulk_insert_chunks(session, SourceSnapshot, snap_dicts)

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

    recon_dicts: list[dict[str, Any]] = []
    for f in staging.findings:
        if f.severity in ("ERROR", "WARNING"):
            raw_id = raw_id_map.get((f.source_sheet, f.source_row_number)) if f.source_row_number else None
            recon_dicts.append(
                {
                    "id": uuid.uuid4(),
                    "tenant_id": tenant_id,
                    "reconciliation_run_id": run.id,
                    "source_entity_type": f.source_sheet,
                    "source_entity_id": raw_id if raw_id else batch.id,
                    "match_status": "unmatched" if f.severity == "ERROR" else "ambiguous",
                    "evidence": f.to_dict(),
                }
            )
    _bulk_insert_chunks(session, ReconciliationMatch, recon_dicts)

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
    _emit_progress(
        progress_callback,
        stage="finalizing_commit",
        percent=98,
        message=f"Flushed all records ({batch.accepted_rows} accepted). Committing PostgreSQL transaction...",
    )

    return {"status": batch.status, "batch_id": str(batch.id), "report": report}
