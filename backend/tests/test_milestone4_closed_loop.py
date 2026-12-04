import csv
import io
from datetime import date, timedelta
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import get_db, init_db
from app.main import app
from app.models import (
    Customer,
    DeliveryAttempt,
    HubOperation,
    Recommendation,
    Shipment,
    ShipmentPiece,
    SupervisorAuditLog,
)
from app.services.xlsx_parser import parse_xlsx_rows


@pytest.fixture()
def m4_client(tmp_path):
    db_file = tmp_path / "m4_closed_loop.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False}, future=True)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    init_db(engine)

    today = date(2025, 8, 9)  # Saturday
    with Session() as db:
        db.add(HubOperation(hub_id="HUB-BLR-01", name="Closed Loop Hub", max_capacity_units=200, congestion_threshold=0.85))
        c_b2bc = Customer(
            customer_id="CUST-M4-B2BC",
            name="Apex Dock Ltd",
            customer_type="B2BC",
            pincode="560037",
            address_type="commercial",
            receiving_days=[0, 1, 2, 3, 4],
            accepts_early_delivery="no",
            preferred_time_window="business_hours",
            sunday_delivery_allowed=False,
            accepts_heavy_deliveries=True,
            persona="b2bc_corporate_dock",
        )
        c_b2c = Customer(
            customer_id="CUST-M4-B2C",
            name="Divya Sharma",
            customer_type="B2C",
            pincode="560001",
            address_type="residential",
            receiving_days=[0, 1, 2, 3, 4, 5, 6],
            accepts_early_delivery="yes",
            preferred_time_window="any",
            sunday_delivery_allowed=True,
            accepts_heavy_deliveries=True,
            persona="reliable_home",
        )
        db.add_all([c_b2bc, c_b2c])
        db.flush()

        s_early = Shipment(
            shipment_id="M4-ACT-1",
            master_awb="SLM-M4-001",
            order_id="ORD-M4-1",
            customer_id=c_b2bc.customer_id,
            promised_date=today + timedelta(days=2),
            sla_deadline=today + timedelta(days=3),
            hub_arrival_date=today,
            payment_mode="cod",
            cod_amount=2600,
            order_value=2600,
            shipment_size="medium",
            weight_kg=5.0,
            expected_box_count=1,
            lifecycle_state="AT_HUB",
        )
        s_ready = Shipment(
            shipment_id="M4-ACT-2",
            master_awb="SLM-M4-002",
            order_id="ORD-M4-2",
            customer_id=c_b2c.customer_id,
            promised_date=today,
            sla_deadline=today + timedelta(days=2),
            hub_arrival_date=today,
            payment_mode="prepaid",
            cod_amount=0,
            order_value=1400,
            shipment_size="small",
            weight_kg=1.2,
            expected_box_count=1,
            lifecycle_state="CUSTOMER_CONFIRMED",
            confirmed_delivery_date=today,
        )
        db.add_all([s_early, s_ready])
        db.flush()
        for s in (s_early, s_ready):
            db.add(
                ShipmentPiece(
                    piece_id=f"PC-{s.shipment_id}",
                    shipment_id=s.shipment_id,
                    child_awb=f"{s.master_awb}-B1",
                    piece_number=1,
                    scan_status="scanned",
                )
            )
        db.commit()

    def override_get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as tc:
        sup_tok = tc.post("/auth/login", json={"username": "supervisor.ops", "password": "supervisor123"}).json()["access_token"]
        scan_tok = tc.post("/auth/login", json={"username": "scanner.dock", "password": "scanner123"}).json()["access_token"]
        yield tc, {"Authorization": f"Bearer {sup_tok}"}, {"Authorization": f"Bearer {scan_tok}"}, Session
    app.dependency_overrides.clear()
    engine.dispose()


def test_decision_sheet_export_csv_and_xlsx_and_outcome_feedback_loop(m4_client):
    tc, sup_h, scan_h, Session = m4_client

    # Generate pending recommendations so closing by outcome also tests status cleanup
    gen = tc.post("/recommendations/generate?mode=hybrid", json={"mode": "hybrid"}, headers=sup_h)
    assert gen.status_code == 200

    # 1. Decision Sheet CSV & XLSX export contain actionable recommendations & summaries
    csv_resp = tc.get("/integrations/sheets/decisions.csv?mode=hybrid", headers=scan_h)
    assert csv_resp.status_code == 200
    csv_rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
    by_awb_csv = {r["Master AWB"]: r for r in csv_rows}
    assert by_awb_csv["SLM-M4-001"]["Recommended Action"] == "HOLD_WEEKEND_B2B"
    assert by_awb_csv["SLM-M4-002"]["Recommended Action"] == "DISPATCH_TODAY"

    xlsx_resp = tc.get("/integrations/sheets/decisions.xlsx?mode=hybrid", headers=scan_h)
    assert xlsx_resp.status_code == 200
    assert xlsx_resp.content[:4] == b"PK\x03\x04"
    xlsx_rows = parse_xlsx_rows(xlsx_resp.content)
    by_awb_xlsx = {r["Master AWB"]: r for r in xlsx_rows}
    assert len(xlsx_rows) == 2
    assert by_awb_xlsx["SLM-M4-001"]["Recommended Action"] == "HOLD_WEEKEND_B2B"
    assert by_awb_xlsx["SLM-M4-002"]["Recommended Action"] == "DISPATCH_TODAY"

    # 2. Scanner role cannot mutate ground-truth outcomes
    forb = tc.post(
        "/integrations/v1/outcomes",
        json={"outcomes": [{"master_awb": "SLM-M4-002", "attempt_outcome": "success"}]},
        headers=scan_h,
    )
    assert forb.status_code == 403

    # 3. Supervisor posts real EOD outcomes: SLM-M4-002 delivered, SLM-M4-001 unavailable attempt, UNKNOWN ignored cleanly
    out_resp = tc.post(
        "/integrations/v1/outcomes",
        json={
            "outcomes": [
                {"master_awb": "SLM-M4-002", "attempt_outcome": "success", "attempt_date": "2025-08-09"},
                {
                    "master_awb": "SLM-M4-001",
                    "attempt_outcome": "customer_unavailable",
                    "attempt_date": "2025-08-09",
                },
                {"master_awb": "MISSING-999", "attempt_outcome": "refused"},
            ]
        },
        headers=sup_h,
    )
    assert out_resp.status_code == 200, out_resp.text
    o_body = out_resp.json()
    assert o_body["attempts_logged"] == 2
    assert o_body["marked_delivered"] == 1
    assert o_body["marked_rto"] == 0
    assert o_body["not_found_awbs"] == ["MISSING-999"]
    assert set(o_body["updated_awbs"]) == {"SLM-M4-002", "SLM-M4-001"}

    # Verify DB closed SLM-M4-002 to DELIVERED, updated Recommendation status, and elevated SLM-M4-001 failure history
    with Session() as db:
        s2 = db.query(Shipment).filter(Shipment.master_awb == "SLM-M4-002").first()
        assert s2 is not None and s2.lifecycle_state == "DELIVERED"
        rec2 = db.query(Recommendation).filter(Recommendation.shipment_id == s2.shipment_id).first()
        assert rec2 is not None and rec2.status == "closed_by_outcome"
        assert db.query(DeliveryAttempt).filter(DeliveryAttempt.shipment_id == "M4-ACT-1").count() == 1
        assert db.query(SupervisorAuditLog).filter(SupervisorAuditLog.supervisor_action == "EXTERNAL_OUTCOME_SYNC").count() == 2

    # Scorecard reflects newly completed delivered shipment automatically!
    sc = tc.get("/evaluation/scorecard", headers=scan_h)
    assert sc.status_code == 200
    assert sc.json()["methodology"]["dataset_counts"]["historical_completed_shipments"] == 1
