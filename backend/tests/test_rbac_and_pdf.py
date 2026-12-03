from datetime import date
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import get_db, init_db
from app.main import app
from app.models import Customer, HubOperation


@pytest.fixture()
def auth_env(tmp_path):
    db_file = tmp_path / "rbac_pdf_test.db"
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
                hub_id="HUB-BLR-01",
                name="Bengaluru Central Hub",
                max_capacity_units=120,
                congestion_threshold=0.85,
            )
        )
        db.add(
            Customer(
                customer_id="CUST-RBAC-1",
                name="Priya Nair",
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
        yield tc
    app.dependency_overrides.clear()
    test_engine.dispose()


def _login(tc: TestClient, username: str, password: str) -> dict[str, str]:
    resp = tc.post("/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_rbac_enforcement_and_token_attribution(auth_env: TestClient):
    # Public health check stays open
    assert auth_env.get("/health").status_code == 200

    # Protected routes reject unauthenticated or tampered tokens with 401
    assert auth_env.get("/dashboard/summary").status_code == 401
    assert auth_env.get("/shipments").status_code == 401
    assert auth_env.get("/batches").status_code == 401
    assert (
        auth_env.get(
            "/shipments",
            headers={"Authorization": "Bearer invalid.token.signature"},
        ).status_code
        == 401
    )

    sup_hdrs = _login(auth_env, "supervisor.ops", "supervisor123")
    scan_hdrs = _login(auth_env, "scanner.dock", "scanner123")
    adm_hdrs = _login(auth_env, "admin.ops", "admin123")

    assert auth_env.get("/auth/me", headers=scan_hdrs).json()["role"] == "scanner"
    assert auth_env.get("/auth/me", headers=sup_hdrs).json()["role"] == "supervisor"

    # Scanner role blocked (403) from supervisor/admin actions
    denied_create = auth_env.post(
        "/shipments",
        headers=scan_hdrs,
        json={
            "master_awb": "SLM-DENY-1",
            "order_id": "ORD-DENY-1",
            "customer_id": "CUST-RBAC-1",
            "promised_date": date(2025, 8, 9).isoformat(),
            "payment_mode": "prepaid",
            "expected_box_count": 2,
        },
    )
    assert denied_create.status_code == 403

    # Supervisor creates shipment & batch even if client sends spoofed actor string
    s_resp = auth_env.post(
        "/shipments",
        headers=sup_hdrs,
        json={
            "master_awb": "SLM-RBAC-100",
            "order_id": "ORD-RBAC-100",
            "customer_id": "CUST-RBAC-1",
            "promised_date": date(2025, 8, 9).isoformat(),
            "payment_mode": "cod",
            "cod_amount": 1250,
            "expected_box_count": 2,
            "actor": "spoofed.actor",
        },
    )
    assert s_resp.status_code == 201, s_resp.text
    sid = s_resp.json()["shipment_id"]

    b_resp = auth_env.post(
        "/batches",
        headers=sup_hdrs,
        json={"batch_id": "BATCH-RBAC", "default_rider_id": "RIDER-99", "bag_seal_no": "SEAL-99"},
    )
    assert b_resp.status_code == 201
    auth_env.post(
        "/batches/BATCH-RBAC/assign",
        headers=sup_hdrs,
        json={"shipment_ids": [sid]},
    )

    # Scanner IS allowed to scan dock barcodes, attributed to scanner.dock
    scan_ok = auth_env.post(
        "/batches/BATCH-RBAC/scan",
        headers=scan_hdrs,
        json={"barcode": "SLM-RBAC-100-B1", "actor": "spoofed.scanner"},
    )
    assert scan_ok.status_code == 200
    assert scan_ok.json()["scanned_by"] == "scanner.dock"

    # Scanner is blocked from split-dispatch and batch closure (403)
    assert (
        auth_env.post(
            f"/shipments/{sid}/split-dispatch",
            headers=scan_hdrs,
            json={"override_reason": "Try scanner split"},
        ).status_code
        == 403
    )
    assert (
        auth_env.post(
            "/batches/BATCH-RBAC/close",
            headers=scan_hdrs,
            json={},
        ).status_code
        == 403
    )

    # Supervisor is blocked from admin-only ML training and user list (403)
    assert auth_env.get("/auth/users", headers=sup_hdrs).status_code == 403
    assert auth_env.post("/analytics/train", headers=sup_hdrs).status_code == 403

    # Admin can manage users and verify spoofed actor wasn't persisted in audit logs
    new_u = auth_env.post(
        "/auth/users",
        headers=adm_hdrs,
        json={
            "username": "night.sup",
            "full_name": "Night Shift Supervisor",
            "role": "supervisor",
            "password": "nightpass123",
        },
    )
    assert new_u.status_code == 201
    night_hdrs = _login(auth_env, "night.sup", "nightpass123")
    assert auth_env.get("/auth/me", headers=night_hdrs).json()["username"] == "night.sup"

    logs = auth_env.get(f"/audit-logs?shipment_id={sid}", headers=adm_hdrs).json()
    actors = {row["actor"] for row in logs}
    assert "spoofed.actor" not in actors
    assert "supervisor.ops" in actors


def test_pdf_manifest_grouped_by_rider_and_bag_seal_and_labels(auth_env: TestClient):
    sup_hdrs = _login(auth_env, "supervisor.ops", "supervisor123")

    s1 = auth_env.post(
        "/shipments",
        headers=sup_hdrs,
        json={
            "master_awb": "SLM-PDF-001",
            "order_id": "ORD-PDF-001",
            "customer_id": "CUST-RBAC-1",
            "promised_date": date(2025, 8, 9).isoformat(),
            "payment_mode": "cod",
            "cod_amount": 950,
            "expected_box_count": 2,
        },
    ).json()
    s2 = auth_env.post(
        "/shipments",
        headers=sup_hdrs,
        json={
            "master_awb": "SLM-PDF-002",
            "order_id": "ORD-PDF-002",
            "customer_id": "CUST-RBAC-1",
            "promised_date": date(2025, 8, 9).isoformat(),
            "payment_mode": "prepaid",
            "expected_box_count": 1,
        },
    ).json()

    auth_env.post(
        "/batches",
        headers=sup_hdrs,
        json={"batch_id": "BATCH-PDF", "default_rider_id": "RIDER-DEF", "bag_seal_no": "SEAL-DEF"},
    )
    auth_env.post(
        "/batches/BATCH-PDF/assign",
        headers=sup_hdrs,
        json={"shipment_ids": [s1["shipment_id"], s2["shipment_id"]]},
    )

    patch_resp = auth_env.patch(
        "/batches/BATCH-PDF/manifest",
        headers=sup_hdrs,
        json={
            "default_rider_id": "RIDER-X1",
            "bag_seal_no": "SEAL-901",
            "shipment_updates": [
                {
                    "shipment_id": s1["shipment_id"],
                    "assigned_rider": "RIDER-X1",
                    "bag_seal_no": "SEAL-901",
                },
                {
                    "shipment_id": s2["shipment_id"],
                    "assigned_rider": "RIDER-X2",
                    "bag_seal_no": "SEAL-902",
                },
            ],
        },
    )
    assert patch_resp.status_code == 200, patch_resp.text
    detail = patch_resp.json()
    assert detail["default_rider_id"] == "RIDER-X1"
    assert detail["bag_seal_no"] == "SEAL-901"

    manifest_pdf = auth_env.get("/batches/BATCH-PDF/manifest.pdf", headers=sup_hdrs)
    assert manifest_pdf.status_code == 200
    assert manifest_pdf.headers["content-type"].startswith("application/pdf")
    body = manifest_pdf.content
    assert body.startswith(b"%PDF-1.4")
    assert b"%%EOF" in body
    assert b"RIDER-X1" in body
    assert b"SEAL-901" in body
    assert b"RIDER-X2" in body
    assert b"SEAL-902" in body
    assert b"SLM-PDF-001" in body
    assert b"SLM-PDF-002" in body

    batch_labels = auth_env.get("/batches/BATCH-PDF/labels.pdf", headers=sup_hdrs)
    assert batch_labels.status_code == 200
    assert batch_labels.content.startswith(b"%PDF-1.4")
    assert b"/Count 3" in batch_labels.content  # 2 pieces + 1 piece = 3 label pages
    assert b"SLM-PDF-001-B1" in batch_labels.content
    assert b"SLM-PDF-001-B2" in batch_labels.content
    assert b"BOX 2/2" in batch_labels.content

    single_label = auth_env.get(f"/shipments/{s1['shipment_id']}/label.pdf", headers=sup_hdrs)
    assert single_label.status_code == 200
    assert single_label.content.startswith(b"%PDF-1.4")
    assert b"/Count 2" in single_label.content
