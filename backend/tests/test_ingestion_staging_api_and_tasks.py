"""Tests for FK-ordered staging commit, lineage, duplicate/conflict protection, Celery, and Admin API."""

from __future__ import annotations

import io
import json
import uuid
from decimal import Decimal
from typing import Any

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
    FinancialAccount,
    FinancialAccountBalanceSnapshot,
    ImportBatch,
    ImportErrorRecord,
    Outlet,
    PurchaseInvoice,
    RawImportRow,
    SourceSnapshot,
    Tenant,
    Vendor,
    VendorPaymentAllocation,
)
from app.tasks import ingestion as ingestion_tasks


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


def test_celery_worker_pipeline_and_retry_idempotency(monkeypatch) -> None:
    factory = _sqlite_session_factory()
    tenant_id = uuid.uuid4()
    wb_bytes = _make_workbook_bytes()

    with factory() as sess:
        sess.add(Tenant(id=tenant_id, code="celery-tenant", name="Celery Tenant"))
        sess.commit()

    class FakeStorage:
        bucket = "financial-imports"

        def download_raw_file(self, *, object_path: str) -> bytes:
            return wb_bytes

    from app.ingestion.file_validator import compute_sha256
    from app.models import ImportFile

    with factory() as sess:
        batch = ImportBatch(tenant_id=tenant_id, status="queued", current_stage="queued", dataset_type="Auto-detect", mode="workbook")
        sess.add(batch)
        sess.flush()
        sess.add(
            ImportFile(
                tenant_id=tenant_id,
                import_batch_id=batch.id,
                original_filename="pack.xlsx",
                file_extension=".xlsx",
                file_size_bytes=len(wb_bytes),
                file_sha256=compute_sha256(wb_bytes),
                storage_bucket="financial-imports",
                storage_path=f"{tenant_id}/{batch.id}/pack.xlsx",
                status="uploaded",
            )
        )
        sess.commit()
        batch_id = batch.id

    res = ingestion_tasks._run_ingestion_pipeline(
        tenant_id_str=str(tenant_id),
        batch_id_str=str(batch_id),
        mode="workbook",
        dataset_type="Auto-detect",
        settings=Settings(_env_file=None, app_env="test"),
        session_factory=factory,
        storage=FakeStorage(),  # type: ignore[arg-type]
    )
    assert res["status"] == "completed"

    # Re-running same completed batch (Celery retry) skips idempotently
    retry_res = ingestion_tasks._run_ingestion_pipeline(
        tenant_id_str=str(tenant_id),
        batch_id_str=str(batch_id),
        mode="workbook",
        dataset_type="Auto-detect",
        settings=Settings(_env_file=None, app_env="test"),
        session_factory=factory,
        storage=FakeStorage(),  # type: ignore[arg-type]
    )
    assert retry_res["idempotent_skip"] is True


def test_admin_import_api_auth_redis_fail_closed_async_dispatch_and_history(monkeypatch) -> None:
    factory = _sqlite_session_factory()
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    with factory() as sess:
        sess.add_all([
            Tenant(id=tenant_a, code="tenant-a", name="Tenant A"),
            Tenant(id=tenant_b, code="tenant-b", name="Tenant B"),
        ])
        sess.commit()

    # 1. Fail-closed when REDIS_URL is unconfigured
    no_redis_settings = Settings(_env_file=None, app_env="test", admin_api_key="super-secret-admin-key")
    app_no_redis = create_app(no_redis_settings)
    app_no_redis.state.db_session_factory = factory
    wb_bytes = _make_workbook_bytes()

    with TestClient(app_no_redis) as client:
        # Missing auth -> 401
        r401 = client.post("/api/v1/admin/import", files=[("files", ("pack.xlsx", wb_bytes, "application/octet-stream"))])
        assert r401.status_code == 401

        # Wrong key -> 403
        r403 = client.post(
            "/api/v1/admin/import",
            headers={"Authorization": "Bearer wrong-key", "X-Tenant-ID": str(tenant_a)},
            files=[("files", ("pack.xlsx", wb_bytes, "application/octet-stream"))],
        )
        assert r403.status_code == 403

        # Valid auth but missing REDIS_URL -> 503 ConfigurationError (no fake queuing!)
        r503 = client.post(
            "/api/v1/admin/import",
            headers={"Authorization": "Bearer super-secret-admin-key", "X-Tenant-ID": str(tenant_a)},
            files=[("files", ("pack.xlsx", wb_bytes, "application/octet-stream"))],
        )
        assert r503.status_code == 503
        assert r503.json()["error"]["code"] == "configuration_error"

    # 2. Full async 202 dispatch + status polling + history pagination + tenant isolation
    dispatched: list[tuple[str, str]] = []
    monkeypatch.setattr(
        ingestion_tasks.ingest_workbook,
        "delay",
        lambda **kw: dispatched.append((kw["tenant_id"], kw["batch_id"])),
    )

    class MockStorage:
        def upload_raw_file(self, **kw: Any) -> StoredFileObject:
            from datetime import datetime, timezone

            return StoredFileObject(
                bucket="financial-imports",
                path=f"{kw['tenant_id']}/{kw['import_batch_id']}/{kw['safe_filename']}",
                sha256=kw["sha256"],
                size_bytes=len(kw["content"]),
                uploaded_at=datetime.now(timezone.utc),
            )

    cfg = Settings(
        _env_file=None,
        app_env="test",
        admin_api_key="super-secret-admin-key",
        redis_url="redis://localhost:6379/0",
    )
    app = create_app(cfg)
    app.state.db_session_factory = factory
    app.state.file_storage = MockStorage()

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/admin/import",
            headers={"Authorization": "Bearer super-secret-admin-key", "X-Tenant-ID": str(tenant_a)},
            files=[("files", ("pack.xlsx", wb_bytes, "application/octet-stream"))],
            data={"dataset_type": "Auto-detect", "mode": "workbook"},
        )
        assert resp.status_code == 202
        body = resp.json()
        assert body["status"] == "queued"
        batch_id = body["batch_id"]
        assert body["status_url"] == f"/api/v1/admin/imports/{batch_id}"
        assert dispatched == [(str(tenant_a), batch_id)]

        # Tenant A can inspect status & history
        st_a = client.get(
            f"/api/v1/admin/imports/{batch_id}",
            headers={"Authorization": "Bearer super-secret-admin-key", "X-Tenant-ID": str(tenant_a)},
        )
        assert st_a.status_code == 200
        assert st_a.json()["current_stage"] == "queued"

        hist_a = client.get(
            "/api/v1/admin/imports?limit=10&offset=0",
            headers={"Authorization": "Bearer super-secret-admin-key", "X-Tenant-ID": str(tenant_a)},
        )
        assert hist_a.status_code == 200
        assert hist_a.json()["total"] == 1

        # Tenant B cannot see Tenant A's batch
        st_b = client.get(
            f"/api/v1/admin/imports/{batch_id}",
            headers={"Authorization": "Bearer super-secret-admin-key", "X-Tenant-ID": str(tenant_b)},
        )
        assert st_b.status_code == 404


def test_storage_ensure_private_bucket_and_non_committing_dry_run_dispatch(monkeypatch) -> None:
    import httpx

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
                json={
                    "id": "financial-imports",
                    "name": "financial-imports",
                    "public": False,
                    "file_size_limit": 26214400,
                    "allowed_mime_types": ["text/csv"],
                },
            )
        if request.method == "POST" and request.url.path.endswith("/storage/v1/bucket"):
            bucket_created["flag"] = True
            return httpx.Response(200, json={"name": "financial-imports"})
        return httpx.Response(404)

    client_mock = httpx.Client(transport=httpx.MockTransport(handler))
    storage = SupabaseFileStorage(
        Settings(
            _env_file=None,
            supabase_url="https://example.supabase.co",
            supabase_secret_key="sb_secret_test",
        ),
        http_client=client_mock,
    )
    info = storage.ensure_private_bucket()
    assert info["exists"] is True
    assert info["private"] is True
    assert any(m == "POST" and b and b.get("public") is False for m, _, b in calls)

    # Worker probe task succeeds without fail_once
    probe_res = ingestion_tasks.worker_readiness_probe()
    assert probe_res["ok"] is True
    assert probe_res["queue"] == "ingestion"

    # Dry-run endpoint dispatches validate_import without committing canonical rows
    factory = _sqlite_session_factory()
    tenant_id = uuid.uuid4()
    with factory() as sess:
        sess.add(Tenant(id=tenant_id, code="dry-run-api", name="Dry Run API Tenant"))
        sess.commit()

    dispatched_val: list[dict[str, Any]] = []
    monkeypatch.setattr(ingestion_tasks.validate_import, "delay", lambda **kw: dispatched_val.append(kw))

    class StubStorage:
        bucket = "financial-imports"

        def upload_raw_file(self, **kw: Any) -> StoredFileObject:
            from datetime import datetime, timezone

            return StoredFileObject(
                bucket="financial-imports",
                path=f"{kw['tenant_id']}/{kw['import_batch_id']}/{kw['safe_filename']}",
                sha256=kw["sha256"],
                size_bytes=len(kw["content"]),
                uploaded_at=datetime.now(timezone.utc),
            )

    cfg = Settings(_env_file=None, app_env="test", admin_api_key="adm-key", redis_url="redis://localhost:6379/0")
    app = create_app(cfg)
    app.state.db_session_factory = factory
    app.state.file_storage = StubStorage()

    csv_bytes = (
        b"Outlet code,Outlet,Address,Format,Seats\n"
        b"BLR01,Koramangala,Road,QSR,40\n"
    )
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/admin/import",
            headers={"Authorization": "Bearer adm-key", "X-Tenant-ID": str(tenant_id)},
            files=[("files", ("outlets.csv", csv_bytes, "text/csv"))],
            data={"dataset_type": "Outlets", "mode": "csv", "dry_run": "true"},
        )
        assert res.status_code == 202
        assert len(dispatched_val) == 1
        assert dispatched_val[0]["mode"] == "csv"

    with factory() as sess:
        assert len(sess.scalars(select(RawImportRow)).all()) == 0
        assert len(sess.scalars(select(Outlet)).all()) == 0
