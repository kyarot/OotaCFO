"""Tests for synchronous FastAPI ingestion API, staging commits, dry-run isolation, rollback, and auth."""

from __future__ import annotations

import io
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import openpyxl
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.database.base import Base
from app.ingestion.file_storage import StoredFileObject, SupabaseFileStorage
from app.ingestion.import_service import commit_staged_import, parse_and_stage_uploads
from app.main import create_app
from app.models import (
    CostCenter,
    DailySale,
    FinancialAccountBalanceSnapshot,
    ImportBatch,
    ImportErrorRecord,
    ImportFile,
    Outlet,
    PurchaseInvoice,
    RawImportRow,
    SourceSnapshot,
    Tenant,
    VendorPaymentAllocation,
)


def _sqlite_session_factory() -> sessionmaker[Session]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_conn: Any, _: Any) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


def _make_workbook_bytes(*, extra_outlet_name: str = "Koramangala", break_sales: bool = False) -> bytes:
    wb = openpyxl.Workbook()
    ws_out = wb.active
    ws_out.title = "Outlets"
    ws_out.append(["Outlet code", "Outlet", "Address", "Format", "Seats", "Swiggy restaurant ID", "Zomato restaurant ID", "UPI MID", "Card MID", "Outlet manager", "Cashiers", "POS"])
    ws_out.append(["BLR01", extra_outlet_name, "80 Ft Rd", "Casual dining", 90, "412305", "18904103", "PTM7710400", "38800120", "Prakash", "Manju, Lokesh", "Petpooja"])
    ws_out.append(["CK", "Central Kitchen", "Bommasandra", "Central kitchen + staff canteen", None, None, None, None, None, "Suresh", None, None])

    ws_ven = wb.create_sheet("Vendors")
    ws_ven.append(["Vendor ID", "Vendor name", "Category", "Status", "GSTIN", "Area", "Credit days", "Contact person", "Phone", "Bank", "Account no", "Onboarded on"])
    ws_ven.append(["V001", "Manjunatha Fruits & Vegetables Enterprises", "Vegetables & Fruits", "Active", None, "KR Market", 7, "Ramesh", "98XXXXX111", "HDFC", "XXXX1234", "2024-01-01"])

    ws_ba = wb.create_sheet("Bank accounts")
    ws_ba.append(["Account", "Bank", "Branch", "Account no", "IFSC", "Type", "Used for", "Opening balance 1 Sep 2026"])
    ws_ba.append(["Main operating account", "HDFC Bank", "Koramangala", "XXXXXXXX4521", "HDFC0XXXXXX", "Current account", "All receipts and payments", 4500000.0])

    ws_bs = wb.create_sheet("Bank statement")
    ws_bs.append(["Txn date", "Value date", "Narration", "Ref no", "Withdrawal (Dr)", "Deposit (Cr)", "Balance"])
    ws_bs.append(["2026-09-01", "2026-09-01", "OPENING BALANCE", None, None, None, 4500000.0])
    ws_bs.append(["2026-09-08", "2026-09-08", "NEFT DR-MANJUNATHA-INV1", "N260908001", 10000.0, None, 4490000.0])

    ws_ds = wb.create_sheet("Daily sales")
    ws_ds.append(["Date", "Day", "Month", "Outlet code", "Outlet", "Channel", "Orders", "Gross sales", "Discounts", "Loyalty redeemed", "Net sales", "GST @5%", "Total billed", "Cash", "UPI", "Card", "Collected by aggregator / on credit", "Aggregator commission", "GST on commission", "Penalties"])
    total_billed = 9999.0 if break_sales else 1050.0
    ws_ds.append(["2026-09-01", "Tue", "Sep-2026", "BLR01", extra_outlet_name, "Dine-in", 2, 1000.0, 0.0, 0.0, 1000.0, 50.0, total_billed, total_billed, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])

    ws_pi = wb.create_sheet("Purchase invoices")
    ws_pi.append(["Vendor invoice no", "Invoice date", "Vendor ID", "Vendor name (as on bill)", "Vendor GSTIN", "Bill to", "Category", "Description", "Taxable value", "GST rate", "CGST", "SGST", "IGST", "Invoice total", "Due date", "Amount paid", "Balance due", "Payment status", "Payment ref"])
    ws_pi.append(["INV-001", "01/09/26", "V001", "Manjunatha Fruits & Veg", None, "Staff Canteen (CK)", "Vegetables & Fruits", "Veg", 10000.0, 0.0, 0.0, 0.0, 0.0, 10000.0, "2026-09-08", 10000.0, 0.0, "Paid", "N260908001"])

    ws_vp = wb.create_sheet("Vendor payables")
    ws_vp.append(["As of", "2026-11-30"])
    ws_vp.append([])
    ws_vp.append(["Vendor ID", "Vendor name", "Category", "Credit days", "No. of bills", "Invoiced", "Paid", "Outstanding", "Not yet due", "Overdue 1-30 days", "Overdue 31-60 days", "Overdue 61-90 days", "Overdue 90+ days"])
    ws_vp.append(["V001", "Manjunatha Fruits & Vegetables Enterprises", "Vegetables & Fruits", 7, 1, 10000, 10000, 0, 0, 0, 0, 0, 0])

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


class _StubStorage:
    bucket = "financial-imports"

    def __init__(self) -> None:
        self._objects: dict[str, bytes] = {}

    def upload_raw_file(self, **kw: Any) -> StoredFileObject:
        path = f"{kw['tenant_id']}/{kw['import_batch_id']}/{kw['safe_filename']}"
        self._objects[path] = kw["content"]
        return StoredFileObject(
            bucket="financial-imports",
            path=path,
            sha256=kw["sha256"],
            size_bytes=len(kw["content"]),
            uploaded_at=datetime.now(timezone.utc),
        )

    def download_raw_file(self, *, object_path: str) -> bytes:
        if object_path not in self._objects:
            raise KeyError(f"Missing stub object {object_path}")
        return self._objects[object_path]


def test_fk_ordered_commit_lineage_cost_centers_duplicate_and_conflict() -> None:
    factory = _sqlite_session_factory()
    tenant_id = uuid.uuid4()
    wb_bytes = _make_workbook_bytes()

    with factory() as sess:
        sess.add(Tenant(id=tenant_id, code="namma-oota", name="Namma Oota Test"))
        sess.commit()

    # 1. Valid commit persists masters, cost centers (including Staff Canteen), snapshots, and 1-to-1 allocation
    vfs, staging = parse_and_stage_uploads([("pack.xlsx", wb_bytes)])
    with factory() as sess:
        batch = ImportBatch(tenant_id=tenant_id, status="processing", current_stage="committing", dataset_type="Auto-detect", mode="workbook")
        sess.add(batch)
        sess.flush()
        stored = {vfs[0].safe_filename: StoredFileObject(bucket="financial-imports", path=f"{tenant_id}/{batch.id}/pack.xlsx", sha256=vfs[0].sha256, size_bytes=vfs[0].size_bytes, uploaded_at=batch.created_at)}
        res = commit_staged_import(sess, tenant_id=tenant_id, batch=batch, validated_files=vfs, stored_objects=stored, staging=staging)
        sess.commit()

        assert res["status"] == "completed"
        assert len(sess.scalars(select(Outlet)).all()) == 2
        ccs = sess.scalars(select(CostCenter)).all()
        assert {c.cost_center_code for c in ccs} == {"BLR01", "CK", "CK_CANTEEN"}
        assert len(sess.scalars(select(FinancialAccountBalanceSnapshot)).all()) == 1
        assert len(sess.scalars(select(DailySale)).all()) == 1
        assert len(sess.scalars(select(PurchaseInvoice)).all()) == 1
        allocs = sess.scalars(select(VendorPaymentAllocation)).all()
        assert len(allocs) == 1 and allocs[0].matching_status == "confirmed"
        assert len(sess.scalars(select(SourceSnapshot)).all()) == 1
        assert len(sess.scalars(select(RawImportRow)).all()) == 9

    # 2. Exact SHA-256 reimport is skipped without duplicating canonical records
    vfs_dup, staging_dup = parse_and_stage_uploads([("pack.xlsx", wb_bytes)])
    with factory() as sess:
        batch2 = ImportBatch(tenant_id=tenant_id, status="processing", current_stage="validating", dataset_type="Auto-detect", mode="workbook")
        sess.add(batch2)
        sess.flush()
        res2 = commit_staged_import(sess, tenant_id=tenant_id, batch=batch2, validated_files=vfs_dup, stored_objects={}, staging=staging_dup)
        sess.commit()
        assert res2["status"] == "duplicate_skipped"
        assert len(sess.scalars(select(DailySale)).all()) == 1

    # 3. Modified workbook with new SHA-256 colliding on natural keys enters requires_review without overwriting
    wb_mod = _make_workbook_bytes(extra_outlet_name="Koramangala Updated")
    vfs_mod, staging_mod = parse_and_stage_uploads([("pack_v2.xlsx", wb_mod)])
    with factory() as sess:
        batch3 = ImportBatch(tenant_id=tenant_id, status="processing", current_stage="validating", dataset_type="Auto-detect", mode="workbook")
        sess.add(batch3)
        sess.flush()
        res3 = commit_staged_import(sess, tenant_id=tenant_id, batch=batch3, validated_files=vfs_mod, stored_objects={}, staging=staging_mod)
        sess.commit()
        assert res3["status"] == "requires_review"
        assert sess.scalars(select(Outlet).where(Outlet.outlet_code == "BLR01")).one().outlet_name == "Koramangala"


def test_fail_closed_quarantines_invalid_batch_without_canonical_writes() -> None:
    factory = _sqlite_session_factory()
    tenant_id = uuid.uuid4()
    bad_bytes = _make_workbook_bytes(break_sales=True)

    with factory() as sess:
        sess.add(Tenant(id=tenant_id, code="fail-closed", name="Fail Closed Tenant"))
        sess.commit()

    vfs, staging = parse_and_stage_uploads([("bad.xlsx", bad_bytes)])
    with factory() as sess:
        batch = ImportBatch(tenant_id=tenant_id, status="processing", current_stage="validating", dataset_type="Auto-detect", mode="workbook")
        sess.add(batch)
        sess.flush()
        res = commit_staged_import(sess, tenant_id=tenant_id, batch=batch, validated_files=vfs, stored_objects={}, staging=staging)
        sess.commit()

        assert res["status"] == "failed"
        assert len(sess.scalars(select(DailySale)).all()) == 0
        assert len(sess.scalars(select(Outlet)).all()) == 0
        assert len(sess.scalars(select(ImportErrorRecord)).all()) >= 1
        assert any(r.validation_status == "rejected" for r in sess.scalars(select(RawImportRow)).all())


def test_synchronous_import_api_auth_dry_run_isolation_csv_and_history() -> None:
    factory = _sqlite_session_factory()
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    with factory() as sess:
        sess.add_all([
            Tenant(id=tenant_a, code="tenant-a", name="Tenant A"),
            Tenant(id=tenant_b, code="tenant-b", name="Tenant B"),
        ])
        sess.commit()

    wb_bytes = _make_workbook_bytes()

    # 1. Fail-closed when ADMIN_API_KEY is unset (503)
    app_no_key = create_app(Settings(_env_file=None, app_env="test"))
    app_no_key.state.db_session_factory = factory
    with TestClient(app_no_key) as c0:
        assert c0.post(
            "/api/v1/admin/import",
            headers={"Authorization": "Bearer any", "X-Tenant-ID": str(tenant_a)},
            files=[("files", ("pack.xlsx", wb_bytes, "application/octet-stream"))],
        ).status_code == 503

    cfg = Settings(_env_file=None, app_env="test", admin_api_key="super-secret-admin-key")
    app = create_app(cfg)
    app.state.db_session_factory = factory
    app.state.file_storage = _StubStorage()

    with TestClient(app) as client:
        # Auth errors (401 / 403)
        assert client.post("/api/v1/admin/import", files=[("files", ("pack.xlsx", wb_bytes, "application/octet-stream"))]).status_code == 401
        assert client.post(
            "/api/v1/admin/import",
            headers={"Authorization": "Bearer wrong-key", "X-Tenant-ID": str(tenant_a)},
            files=[("files", ("pack.xlsx", wb_bytes, "application/octet-stream"))],
        ).status_code == 403

        # Invalid file rejection (400)
        assert client.post(
            "/api/v1/admin/import",
            headers={"Authorization": "Bearer super-secret-admin-key", "X-Tenant-ID": str(tenant_a)},
            files=[("files", ("bad.exe", b"MZ...", "application/octet-stream"))],
        ).status_code == 400

        # Synchronous dry-run workbook validation returns 200 OK with full report & zero canonical/raw writes
        r_dry = client.post(
            "/api/v1/admin/import",
            headers={"Authorization": "Bearer super-secret-admin-key", "X-Tenant-ID": str(tenant_a)},
            files=[("files", ("pack.xlsx", wb_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
            data={"dataset_type": "Auto-detect", "mode": "workbook", "dry_run": "true"},
        )
        assert r_dry.status_code == 200
        dry_body = r_dry.json()
        assert dry_body["status"] == "dry_run_completed"
        assert dry_body["dry_run"] is True
        assert dry_body["total_rows"] == 8  # 2 outlets + 1 vendor + 1 bank acct + 2 bank stmt + 1 daily sale + 1 purchase
        assert dry_body["rejected_rows"] == 0
        batch_id = dry_body["batch_id"]

        with factory() as sess:
            assert len(sess.scalars(select(ImportBatch)).all()) == 1
            assert len(sess.scalars(select(ImportFile)).all()) == 1
            assert len(sess.scalars(select(RawImportRow)).all()) == 0
            assert len(sess.scalars(select(DailySale)).all()) == 0
            assert len(sess.scalars(select(Outlet)).all()) == 0

        # CSV upload in dry-run mode
        csv_bytes = (
            b"Outlet code,Outlet,Address,Format,Seats\n"
            b"BLR01,Koramangala,Road,QSR,40\n"
        )
        r_csv = client.post(
            "/api/v1/admin/import",
            headers={"Authorization": "Bearer super-secret-admin-key", "X-Tenant-ID": str(tenant_a)},
            files=[("files", ("outlets.csv", csv_bytes, "text/csv"))],
            data={"dataset_type": "Auto-detect", "mode": "csv", "dry_run": "true"},
        )
        assert r_csv.status_code == 200
        assert r_csv.json()["datasets"][0]["dataset_kind"] == "outlets"

        # Synchronous live commit (dry_run=false) on test SQLite DB + duplicate SHA-256 detection
        r_commit = client.post(
            "/api/v1/admin/import",
            headers={"Authorization": "Bearer super-secret-admin-key", "X-Tenant-ID": str(tenant_a)},
            files=[("files", ("pack.xlsx", wb_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
            data={"dataset_type": "Auto-detect", "mode": "workbook", "dry_run": "false"},
        )
        assert r_commit.status_code == 200
        assert r_commit.json()["status"] == "completed"
        assert r_commit.json()["dry_run"] is False

        r_dup = client.post(
            "/api/v1/admin/import",
            headers={"Authorization": "Bearer super-secret-admin-key", "X-Tenant-ID": str(tenant_a)},
            files=[("files", ("pack.xlsx", wb_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
            data={"dataset_type": "Auto-detect", "mode": "workbook", "dry_run": "false"},
        )
        assert r_dup.status_code == 200
        assert r_dup.json()["status"] == "duplicate"

        # Tenant A inspects status & paginated history
        st_a = client.get(
            f"/api/v1/admin/imports/{batch_id}",
            headers={"Authorization": "Bearer super-secret-admin-key", "X-Tenant-ID": str(tenant_a)},
        )
        assert st_a.status_code == 200
        assert st_a.json()["status"] == "dry_run_completed"

        hist_a = client.get(
            "/api/v1/admin/imports?limit=2&offset=0",
            headers={"Authorization": "Bearer super-secret-admin-key", "X-Tenant-ID": str(tenant_a)},
        )
        assert hist_a.status_code == 200
        assert hist_a.json()["total"] == 3
        assert len(hist_a.json()["items"]) == 2

        # Tenant B cannot see Tenant A's batch or history
        assert client.get(
            f"/api/v1/admin/imports/{batch_id}",
            headers={"Authorization": "Bearer super-secret-admin-key", "X-Tenant-ID": str(tenant_b)},
        ).status_code == 404
        assert client.get(
            "/api/v1/admin/imports",
            headers={"Authorization": "Bearer super-secret-admin-key", "X-Tenant-ID": str(tenant_b)},
        ).json()["total"] == 0


def test_failed_database_transaction_rolls_back_atomically(monkeypatch) -> None:
    factory = _sqlite_session_factory()
    tenant_id = uuid.uuid4()
    with factory() as sess:
        sess.add(Tenant(id=tenant_id, code="tx-rollback", name="Rollback Tenant"))
        sess.commit()

    def _boom(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("Simulated DB commit failure")

    monkeypatch.setattr("app.api.admin_imports.commit_staged_import", _boom)

    cfg = Settings(_env_file=None, app_env="test", admin_api_key="adm-key")
    app = create_app(cfg)
    app.state.db_session_factory = factory
    app.state.file_storage = _StubStorage()
    wb_bytes = _make_workbook_bytes()

    with TestClient(app, raise_server_exceptions=False) as client:
        res = client.post(
            "/api/v1/admin/import",
            headers={"Authorization": "Bearer adm-key", "X-Tenant-ID": str(tenant_id)},
            files=[("files", ("pack.xlsx", wb_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
            data={"dataset_type": "Auto-detect", "mode": "workbook", "dry_run": "false"},
        )
        assert res.status_code == 500

    with factory() as sess:
        assert len(sess.scalars(select(ImportBatch)).all()) == 0
        assert len(sess.scalars(select(ImportFile)).all()) == 0
        assert len(sess.scalars(select(Outlet)).all()) == 0


def test_storage_ensure_private_bucket_and_full_13_sheet_sync_http() -> None:
    calls: list[tuple[str, str, dict[str, Any] | None]] = []
    bucket_created = {"flag": False}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, request.url.path, body))
        if request.method == "GET" and request.url.path.endswith("/bucket/financial-imports"):
            if not bucket_created["flag"]:
                return httpx.Response(400, json={"statusCode": "404", "error": "Bucket not found", "code": "NoSuchBucket"})
            return httpx.Response(
                200,
                json={"id": "financial-imports", "name": "financial-imports", "public": False, "file_size_limit": 26214400},
            )
        if request.method == "POST" and request.url.path.endswith("/storage/v1/bucket"):
            bucket_created["flag"] = True
            return httpx.Response(200, json={"name": "financial-imports"})
        return httpx.Response(404)

    storage = SupabaseFileStorage(
        Settings(_env_file=None, supabase_url="https://example.supabase.co", supabase_secret_key="sb_secret_test"),
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    info = storage.ensure_private_bucket()
    assert info["exists"] is True and info["private"] is True

    wb_path = Path(__file__).resolve().parents[1] / "data" / "source" / "restaurant_chain_dummy_data_sep_nov_2026.xlsx"
    if not wb_path.exists():
        pytest.skip("Source workbook not present in environment")

    factory = _sqlite_session_factory()
    tenant_id = uuid.uuid4()
    with factory() as sess:
        sess.add(Tenant(id=tenant_id, code="namma-sync", name="Namma Oota Sync Test"))
        sess.commit()

    app = create_app(Settings(_env_file=None, app_env="test", admin_api_key="adm-key"))
    app.state.db_session_factory = factory
    app.state.file_storage = _StubStorage()

    with TestClient(app) as client:
        res = client.post(
            "/api/v1/admin/import",
            headers={"Authorization": "Bearer adm-key", "X-Tenant-ID": str(tenant_id)},
            files=[("files", (wb_path.name, wb_path.read_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
            data={"dataset_type": "Auto-detect", "mode": "workbook", "dry_run": "true"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["dry_run"] is True
        assert body["status"] == "dry_run_completed"
        assert len(body["datasets"]) == 13
        assert body["total_rows"] == 5915
        assert body["accepted_rows"] == 5915
        assert body["rejected_rows"] == 0

    with factory() as sess:
        assert len(sess.scalars(select(RawImportRow)).all()) == 0
        assert len(sess.scalars(select(Outlet)).all()) == 0


def test_two_step_csv_upload_preview_commit_warning_ack_and_guardrails() -> None:
    factory = _sqlite_session_factory()
    tenant_id = uuid.uuid4()
    with factory() as sess:
        sess.add(Tenant(id=tenant_id, code="two-step-csv", name="Two Step CSV Tenant"))
        sess.commit()

    app = create_app(Settings(_env_file=None, app_env="test", admin_api_key="adm-secret"))
    app.state.db_session_factory = factory
    app.state.file_storage = _StubStorage()

    outlets_csv = (
        b"Outlet code,Outlet,Address,Format,Seats,Swiggy restaurant ID,Zomato restaurant ID,UPI MID,Card MID,Outlet manager,Cashiers,POS\n"
        b"BLR01,Koramangala,80 Ft Rd,Casual dining,90,412305,18904103,PTM7710400,38800120,Prakash,\"Manju, Lokesh\",Petpooja\n"
    )
    sales_csv = (
        b"Date,Day,Month,Outlet code,Outlet,Channel,Orders,Gross sales,Discounts,Loyalty redeemed,Net sales,GST @5%,Total billed,Cash,UPI,Card,Collected by aggregator / on credit,Aggregator commission,GST on commission,Penalties\n"
        b"2026-10-01,Thu,Oct-2026,BLR01,Koramangala,Dine-in,10,10000.00,0,0,10000.00,500.00,10500.00,5000.00,5500.00,0,0,0,0,0\n"
    )
    dup_header_csv = b"Outlet code,Outlet code,Address,Format,Seats\nBLR01,BLR01,Road,QSR,20\n"

    with TestClient(app) as client:
        # 1. Duplicate CSV header rejected deterministically (400)
        r_dup_hdr = client.post(
            "/api/v1/admin/import",
            headers={"Authorization": "Bearer adm-secret", "X-Tenant-ID": str(tenant_id)},
            files=[("files", ("dup.csv", dup_header_csv, "text/csv"))],
            data={"dataset_type": "Outlets", "mode": "csv", "dry_run": "true"},
        )
        assert r_dup_hdr.status_code == 400
        assert r_dup_hdr.json()["error"]["code"] == "duplicate_csv_header"

        # 2. Uploading Daily sales CSV before Outlets CSV fails cleanly in Step A with clear guidance
        r_missing_master = client.post(
            "/api/v1/admin/import",
            headers={"Authorization": "Bearer adm-secret", "X-Tenant-ID": str(tenant_id)},
            files=[("files", ("daily_sales.csv", sales_csv, "text/csv"))],
            data={"dataset_type": "Daily Sales", "mode": "csv", "dry_run": "true"},
        )
        assert r_missing_master.status_code == 200
        assert r_missing_master.json()["status"] == "dry_run_failed"
        assert r_missing_master.json()["can_commit"] is False
        assert "Outlets CSV first" in r_missing_master.json()["errors"][0]["description"]

        # 3. Step A dry-run upload of Outlets CSV returns preview rows & destination table, writes 0 canonical rows
        r_step_a = client.post(
            "/api/v1/admin/import",
            headers={"Authorization": "Bearer adm-secret", "X-Tenant-ID": str(tenant_id)},
            files=[("files", ("outlets.csv", outlets_csv, "text/csv"))],
            data={"dataset_type": "Outlets", "mode": "csv", "dry_run": "true"},
        )
        assert r_step_a.status_code == 200
        body_a = r_step_a.json()
        assert body_a["dry_run"] is True
        assert body_a["can_commit"] is True
        assert body_a["datasets"][0]["destination_table"] == "outlets (+ cost_centers)"
        assert len(body_a["datasets"][0]["preview_rows"]) == 1
        batch_outlets_id = body_a["batch_id"]

        with factory() as sess:
            assert len(sess.scalars(select(Outlet)).all()) == 0

        # 4. Step B explicit commit writes Outlets + CostCenters from private Storage & is idempotent on repeat
        r_commit = client.post(
            f"/api/v1/admin/imports/{batch_outlets_id}/commit",
            headers={"Authorization": "Bearer adm-secret", "X-Tenant-ID": str(tenant_id)},
            json={"acknowledge_warnings": False, "allow_partial": False},
        )
        assert r_commit.status_code == 200
        assert r_commit.json()["status"] == "completed"
        assert r_commit.json()["dry_run"] is False

        r_repeat = client.post(
            f"/api/v1/admin/imports/{batch_outlets_id}/commit",
            headers={"Authorization": "Bearer adm-secret", "X-Tenant-ID": str(tenant_id)},
            json={"acknowledge_warnings": False, "allow_partial": False},
        )
        assert r_repeat.status_code == 200
        assert r_repeat.json()["status"] == "duplicate"

        # 5. Now Daily sales CSV Step A succeeds & Step B streaming commit emits NDJSON progress and commits cleanly
        r_sales_a = client.post(
            "/api/v1/admin/import",
            headers={"Authorization": "Bearer adm-secret", "X-Tenant-ID": str(tenant_id)},
            files=[("files", ("daily_sales.csv", sales_csv, "text/csv"))],
            data={"dataset_type": "Daily Sales", "mode": "csv", "dry_run": "true"},
        )
        assert r_sales_a.status_code == 200 and r_sales_a.json()["can_commit"] is True
        sales_batch_id = r_sales_a.json()["batch_id"]
        r_sales_b = client.post(
            f"/api/v1/admin/imports/{sales_batch_id}/commit?stream=true",
            headers={"Authorization": "Bearer adm-secret", "X-Tenant-ID": str(tenant_id)},
            json={"acknowledge_warnings": True},
        )
        assert r_sales_b.status_code == 200
        assert "application/x-ndjson" in r_sales_b.headers["content-type"]
        stream_lines = [json.loads(line) for line in r_sales_b.text.splitlines() if line.strip()]
        assert any(ev["type"] == "progress" and ev["stage"] == "downloading" for ev in stream_lines)
        assert any(ev["type"] == "progress" and ev.get("table") == "daily_sales" for ev in stream_lines)
        assert stream_lines[-1]["type"] == "result"
        assert stream_lines[-1]["data"]["status"] == "completed"

        with factory() as sess:
            assert len(sess.scalars(select(Outlet)).all()) == 1
            assert len(sess.scalars(select(DailySale)).all()) == 1


def test_batched_commit_full_13_sheet_workbook_query_count_and_equivalence() -> None:
    wb_path = Path(__file__).resolve().parents[1] / "data" / "source" / "restaurant_chain_dummy_data_sep_nov_2026.xlsx"
    if not wb_path.exists():
        pytest.skip("Source workbook not present in environment")

    factory = _sqlite_session_factory()
    tenant_id = uuid.uuid4()
    with factory() as sess:
        sess.add(Tenant(id=tenant_id, code="full-wb-batch", name="Full Workbook Batch Test"))
        sess.commit()

    vfs, staging = parse_and_stage_uploads([(wb_path.name, wb_path.read_bytes())])
    sql_statements: list[str] = []

    with factory() as sess:
        engine = sess.get_bind()

        @event.listens_for(engine, "before_cursor_execute")
        def _count_sql(_conn: Any, _cur: Any, stmt: str, *_args: Any) -> None:
            sql_statements.append(stmt)

        try:
            batch = ImportBatch(tenant_id=tenant_id, status="processing", current_stage="committing", dataset_type="Auto-detect", mode="workbook")
            sess.add(batch)
            sess.flush()
            stored = {
                vfs[0].safe_filename: StoredFileObject(
                    bucket="financial-imports",
                    path=f"{tenant_id}/{batch.id}/{vfs[0].safe_filename}",
                    sha256=vfs[0].sha256,
                    size_bytes=vfs[0].size_bytes,
                    uploaded_at=datetime.now(timezone.utc),
                )
            }
            sql_statements.clear()
            res = commit_staged_import(
                sess,
                tenant_id=tenant_id,
                batch=batch,
                validated_files=vfs,
                stored_objects=stored,
                staging=staging,
            )
            sess.commit()
        finally:
            event.remove(engine, "before_cursor_execute", _count_sql)

        assert res["status"] == "completed"
        assert res["report"]["totals"]["accepted_canonical_rows"] == 5915
        # Batched inserts shrink ~14,000+ per-row round-trips down to under 120 SQL statements
        assert len(sql_statements) < 120
        assert len(sess.scalars(select(DailySale)).all()) == 2946
        assert len(sess.scalars(select(PurchaseInvoice)).all()) == 150
        assert len(sess.scalars(select(Outlet)).all()) == 9
        assert len(sess.scalars(select(CostCenter)).all()) == 10
        assert len(sess.scalars(select(SourceSnapshot)).all()) == 56  # 1 Readme + 4 Summary + 50 Vendor lines + 1 Total
        assert len(sess.scalars(select(RawImportRow)).all()) == 6023
