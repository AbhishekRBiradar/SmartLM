from datetime import date
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.database import get_db, init_db
from app.main import app
from app.models import Customer, HubOperation


@pytest.fixture()
def client(tmp_path):
    db_file = tmp_path / "phase2_test.db"
    test_engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    TestingSession = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, future=True)
    init_db(test_engine)

    with TestingSession() as db:
        db.add(
            HubOperation(
                hub_id="HUB-TEST-01",
                name="Test Hub",
                max_capacity_units=100,
                congestion_threshold=0.85,
            )
        )
        db.add(
            Customer(
                customer_id="CUST-T1",
                name="Aarav Rao",
                customer_type="B2C",
                pincode="560001",
                address_type="residential",
                receiving_days=[0, 1, 2, 3, 4, 5, 6],
                accepts_early_delivery="yes",
                preferred_time_window="any",
                persona="reliable_home",
            )
        )
        db.commit()

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as tc:
        tok = tc.post(
            "/auth/login",
            json={"username": "admin.ops", "password": "admin123"},
        ).json()["access_token"]
        tc.headers.update({"Authorization": f"Bearer {tok}"})
        yield tc
    app.dependency_overrides.clear()
    test_engine.dispose()


def _create_shipment(client: TestClient, master_awb: str, boxes: int = 2) -> dict:
    resp = client.post(
        "/shipments",
        json={
            "master_awb": master_awb,
            "order_id": f"ORD-{master_awb}",
            "customer_id": "CUST-T1",
            "promised_date": date(2025, 8, 9).isoformat(),
            "payment_mode": "prepaid",
            "expected_box_count": boxes,
            "actor": "test.supervisor",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_master_awb_and_child_piece_management(client: TestClient):
    s = _create_shipment(client, "SLM-P2-100", boxes=2)
    sid = s["shipment_id"]
    assert s["expected_box_count"] == 2
    assert [p["child_awb"] for p in s["pieces"]] == ["SLM-P2-100-B1", "SLM-P2-100-B2"]

    add_resp = client.post(f"/shipments/{sid}/pieces", json={"actor": "test.supervisor"})
    assert add_resp.status_code == 201
    assert add_resp.json()["child_awb"] == "SLM-P2-100-B3"

    sync_resp = client.put(
        f"/shipments/{sid}/expected-boxes",
        json={"expected_box_count": 4, "actor": "test.supervisor"},
    )
    assert sync_resp.status_code == 200
    assert len(sync_resp.json()) == 4

    last_piece_id = sync_resp.json()[-1]["piece_id"]
    del_resp = client.delete(f"/shipments/{sid}/pieces/{last_piece_id}?actor=test.supervisor")
    assert del_resp.status_code == 204

    detail = client.get(f"/shipments/{sid}").json()
    assert detail["expected_box_count"] == 3
    assert len(detail["pieces"]) == 3


def test_barcode_anomaly_detection_and_closure_validation(client: TestClient):
    s1 = _create_shipment(client, "SLM-P2-201", boxes=2)
    s2 = _create_shipment(client, "SLM-P2-202", boxes=1)

    batch = client.post("/batches", json={"batch_id": "BATCH-T1", "actor": "test.supervisor"})
    assert batch.status_code == 201

    assign = client.post(
        "/batches/BATCH-T1/assign",
        json={"shipment_ids": [s1["shipment_id"]], "actor": "test.supervisor"},
    )
    assert assign.status_code == 200
    assert assign.json()["missing_piece_count"] == 2

    # Matched scan
    r1 = client.post("/batches/BATCH-T1/scan", json={"barcode": "SLM-P2-201-B1", "actor": "scanner"})
    assert r1.status_code == 200
    assert r1.json()["scan_outcome"] == "matched"

    # Duplicate scan
    r_dup = client.post("/batches/BATCH-T1/scan", json={"barcode": "SLM-P2-201-B1", "actor": "scanner"})
    assert r_dup.status_code == 200
    assert r_dup.json()["scan_outcome"] == "duplicate"

    # Excess scan: extra box on manifested shipment + unassigned shipment box
    r_exc1 = client.post("/batches/BATCH-T1/scan", json={"barcode": "SLM-P2-201-B99", "actor": "scanner"})
    assert r_exc1.status_code == 200
    assert r_exc1.json()["scan_outcome"] == "excess"

    r_exc2 = client.post("/batches/BATCH-T1/scan", json={"barcode": s2["pieces"][0]["child_awb"], "actor": "scanner"})
    assert r_exc2.status_code == 200
    assert r_exc2.json()["scan_outcome"] == "excess"

    # Foreign scan
    r_for = client.post("/batches/BATCH-T1/scan", json={"barcode": "FOREIGN-XYZ-777", "actor": "scanner"})
    assert r_for.status_code == 200
    assert r_for.json()["scan_outcome"] == "foreign"
    assert r_for.json()["shipment_id"] is None

    # Closure blocked because B2 is missing (even with force_override)
    blocked_close = client.post(
        "/batches/BATCH-T1/close",
        json={"actor": "test.supervisor", "force_override": True, "override_reason": "Try bypass"},
    )
    assert blocked_close.status_code == 409

    detail_after_fail = client.get(f"/shipments/{s1['shipment_id']}").json()
    assert detail_after_fail["lifecycle_state"] == "DISPATCH_BLOCKED"

    # Scan remaining piece, resolve excess/foreign anomalies, and close batch
    r2 = client.post("/batches/BATCH-T1/scan", json={"barcode": "SLM-P2-201-B2", "actor": "scanner"})
    assert r2.json()["scan_outcome"] == "matched"

    # Still blocked until excess/foreign scans are resolved or overridden
    still_blocked = client.post("/batches/BATCH-T1/close", json={"actor": "test.supervisor"})
    assert still_blocked.status_code == 409

    for sc in [r_exc1.json(), r_exc2.json(), r_for.json()]:
        res = client.post(
            f"/batches/BATCH-T1/scans/{sc['scan_id']}/resolve",
            json={"actor": "test.supervisor", "reason": "Confirmed mis-sort removed from dock"},
        )
        assert res.status_code == 200
        assert res.json()["resolved"] is True

    closed = client.post("/batches/BATCH-T1/close", json={"actor": "test.supervisor"})
    assert closed.status_code == 200
    assert closed.json()["status"] == "closed"
    assert closed.json()["validation_status"] == "passed"
    assert client.get(f"/shipments/{s1['shipment_id']}").json()["lifecycle_state"] == "DISPATCHED"


def test_hard_hold_authorized_split_and_state_machine(client: TestClient):
    s_hold = _create_shipment(client, "SLM-P2-301", boxes=2)
    s_split = _create_shipment(client, "SLM-P2-302", boxes=2)

    # State machine must block invalid transitions and incomplete READY_FOR_DISPATCH
    bad_transition = client.post(
        f"/shipments/{s_hold['shipment_id']}/transition",
        json={"target_state": "READY_FOR_DISPATCH", "actor": "test.supervisor"},
    )
    assert bad_transition.status_code == 409

    bad_skip = client.post(
        f"/shipments/{s_hold['shipment_id']}/transition",
        json={"target_state": "DELIVERED", "actor": "test.supervisor"},
    )
    assert bad_skip.status_code == 409

    client.post("/batches", json={"batch_id": "BATCH-T2", "actor": "test.supervisor"})
    client.post(
        "/batches/BATCH-T2/assign",
        json={
            "shipment_ids": [s_hold["shipment_id"], s_split["shipment_id"]],
            "actor": "test.supervisor",
        },
    )

    # Split dispatch rejected with 0 scanned pieces
    zero_split = client.post(
        f"/shipments/{s_split['shipment_id']}/split-dispatch",
        json={"actor": "test.supervisor", "override_reason": "Cannot split zero"},
    )
    assert zero_split.status_code == 409

    # Scan 1 of 2 pieces on s_split, then authorize split dispatch
    client.post("/batches/BATCH-T2/scan", json={"barcode": "SLM-P2-302-B1", "actor": "scanner"})
    ok_split = client.post(
        f"/shipments/{s_split['shipment_id']}/split-dispatch",
        json={"actor": "test.supervisor", "override_reason": "Customer requested box 1 urgently"},
    )
    assert ok_split.status_code == 200
    assert ok_split.json()["lifecycle_state"] == "READY_FOR_DISPATCH"
    assert ok_split.json()["split_authorized"] is True

    # Place s_hold on Hard Hold -> detaches from BATCH-T2 and allows closure
    bad_hold_days = client.post(
        f"/shipments/{s_hold['shipment_id']}/hard-hold",
        json={"actor": "test.supervisor", "reason": "Too long", "hold_days": 10},
    )
    assert bad_hold_days.status_code == 400

    ok_hold = client.post(
        f"/shipments/{s_hold['shipment_id']}/hard-hold",
        json={"actor": "test.supervisor", "reason": "Box 2 damaged at dock", "hold_days": 2},
    )
    assert ok_hold.status_code == 200
    assert ok_hold.json()["lifecycle_state"] == "HELD"
    assert ok_hold.json()["dispatch_batch_id"] is None

    # Held shipment cannot be assigned back to batch before releasing hold
    assign_held = client.post(
        "/batches/BATCH-T2/assign",
        json={"shipment_ids": [s_hold["shipment_id"]], "actor": "test.supervisor"},
    )
    assert assign_held.status_code == 409

    # Close BATCH-T2 -> s_split transitions to SPLIT_DISPATCHED
    closed = client.post("/batches/BATCH-T2/close", json={"actor": "test.supervisor"})
    assert closed.status_code == 200
    assert client.get(f"/shipments/{s_split['shipment_id']}").json()["lifecycle_state"] == "SPLIT_DISPATCHED"

    # Release hold -> AT_HUB
    released = client.post(
        f"/shipments/{s_hold['shipment_id']}/release-hold",
        json={"actor": "test.supervisor", "reason": "Replacement box arrived", "target_state": "AT_HUB"},
    )
    assert released.status_code == 200
    assert released.json()["lifecycle_state"] == "AT_HUB"

    # Verify audit trail captured all major operational actions
    audits = client.get("/audit-logs?limit=100").json()
    actions = {a["supervisor_action"] for a in audits}
    assert {
        "MASTER_AWB_CREATED",
        "AUTHORIZED_SPLIT_DISPATCH",
        "HARD_HOLD",
        "RELEASE_HOLD",
        "BATCH_CLOSED",
    }.issubset(actions)


def test_sqlite_legacy_schema_migration(tmp_path):
    legacy_db = tmp_path / "legacy_phase1.db"
    legacy_engine = create_engine(f"sqlite:///{legacy_db}", future=True)
    with legacy_engine.begin() as conn:
        conn.execute(text("CREATE TABLE shipments (shipment_id VARCHAR(36) PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE box_scans (scan_id VARCHAR(36) PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE supervisor_audit_logs (audit_id VARCHAR(36) PRIMARY KEY)"))

    init_db(legacy_engine)

    with legacy_engine.begin() as conn:
        shipment_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(shipments)")).fetchall()}
        scan_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(box_scans)")).fetchall()}
        audit_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(supervisor_audit_logs)")).fetchall()}

    assert {"hold_reason", "split_authorized", "split_dispatched_boxes"}.issubset(shipment_cols)
    assert {"scan_outcome", "anomaly_note", "resolved"}.issubset(scan_cols)
    assert {"from_state", "to_state", "details"}.issubset(audit_cols)
    legacy_engine.dispose()
