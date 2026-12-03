from datetime import date, timedelta
import random
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import get_db, init_db
from app.main import app
from app.models import Customer, DeliveryAttempt, DispatchBatch, HubOperation, Shipment, ShipmentPiece


@pytest.fixture()
def client(tmp_path):
    db_file = tmp_path / "phase3_test.db"
    test_engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    TestingSession = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, future=True)
    init_db(test_engine)

    today = date(2025, 8, 9)  # Saturday
    rng = random.Random(42)

    with TestingSession() as db:
        db.add(
            HubOperation(
                hub_id="HUB-BLR-01",
                name="Bengaluru Test Hub",
                max_capacity_units=200,
                congestion_threshold=0.85,
            )
        )
        reliable = Customer(
            customer_id="CUST-REL",
            name="Aarav Sharma",
            customer_type="B2C",
            pincode="560001",
            address_type="residential",
            receiving_days=[0, 1, 2, 3, 4, 5, 6],
            accepts_early_delivery="yes",
            preferred_time_window="any",
            persona="reliable_home",
        )
        office = Customer(
            customer_id="CUST-B2B",
            name="Meera Iyer",
            customer_type="B2B",
            pincode="560037",
            address_type="commercial",
            receiving_days=[0, 1, 2, 3, 4],
            accepts_early_delivery="no",
            preferred_time_window="business_hours",
            persona="b2b_weekday_office",
        )
        cod_cust = Customer(
            customer_id="CUST-COD",
            name="Rohan Patel",
            customer_type="B2C",
            pincode="560048",
            address_type="residential",
            receiving_days=[0, 1, 2, 3, 4, 5, 6],
            accepts_early_delivery="unknown",
            preferred_time_window="any",
            persona="cod_refuser",
        )
        db.add_all([reliable, office, cod_cust])
        db.flush()

        # Seed 80 historical attempts so Logistic Regression trains on real contrast
        for i in range(80):
            c = [reliable, office, cod_cust][i % 3]
            pay = "cod" if c is cod_cust else "prepaid"
            p_date = today - timedelta(days=20 + i)
            s = Shipment(
                shipment_id=f"HIST-P3-{i}",
                master_awb=f"HISTAWB-P3-{i}",
                order_id=f"ORD-HP3-{i}",
                customer_id=c.customer_id,
                promised_date=p_date,
                sla_deadline=p_date + timedelta(days=1),
                hub_arrival_date=p_date,
                payment_mode=pay,
                cod_amount=1200 if pay == "cod" else 0,
                order_value=1500,
                shipment_size="small",
                weight_kg=1.0,
                expected_box_count=1,
                lifecycle_state="DELIVERED",
            )
            db.add(s)
            db.flush()
            att_day = p_date if c is not office else (p_date + timedelta(days=(5 - p_date.weekday()) % 7 if i % 2 == 0 else (0 - p_date.weekday()) % 7))
            is_rec = att_day.weekday() in c.receiving_days
            prob = 0.9 if (is_rec and pay == "prepaid") else 0.12 if not is_rec else 0.35
            outcome = "success" if rng.random() < prob else "customer_unavailable"
            db.add(
                DeliveryAttempt(
                    attempt_id=f"ATT-P3-{i}",
                    shipment_id=s.shipment_id,
                    attempt_date=att_day,
                    day_of_week=att_day.weekday(),
                    outcome=outcome,
                )
            )

        db.add(
            DispatchBatch(
                batch_id="BATCH-P3",
                hub_id="HUB-BLR-01",
                dispatch_date=today,
                cut_off_time="09:00",
                status="open",
                validation_status="pending",
            )
        )
        db.flush()

        active_specs = [
            # B2B weekday office due on Saturday
            (
                Shipment(
                    shipment_id="DEMO-B2B-SAT",
                    master_awb="SLM-B2B-SAT",
                    order_id="ORD-B2B-SAT",
                    customer_id=office.customer_id,
                    promised_date=today,
                    sla_deadline=today + timedelta(days=3),
                    hub_arrival_date=today - timedelta(days=1),
                    payment_mode="prepaid",
                    order_value=3200,
                    shipment_size="large",
                    weight_kg=10.0,
                    expected_box_count=1,
                    lifecycle_state="AT_HUB",
                ),
                ["scanned"],
            ),
            # 8-day aged past SLA
            (
                Shipment(
                    shipment_id="DEMO-AGED-8",
                    master_awb="SLM-AGED-8",
                    order_id="ORD-AGED-8",
                    customer_id=reliable.customer_id,
                    promised_date=today - timedelta(days=2),
                    sla_deadline=today - timedelta(days=1),
                    hub_arrival_date=today - timedelta(days=8),
                    payment_mode="prepaid",
                    order_value=900,
                    shipment_size="small",
                    weight_kg=1.0,
                    expected_box_count=1,
                    lifecycle_state="AT_HUB",
                ),
                ["unscanned"],
            ),
            # Multi-piece partial scan (2/3)
            (
                Shipment(
                    shipment_id="DEMO-4471",
                    master_awb="SLM-4471",
                    order_id="ORD-4471",
                    customer_id=reliable.customer_id,
                    promised_date=today + timedelta(days=3),
                    sla_deadline=today + timedelta(days=4),
                    hub_arrival_date=today - timedelta(days=1),
                    payment_mode="prepaid",
                    order_value=2800,
                    shipment_size="medium",
                    weight_kg=4.2,
                    expected_box_count=3,
                    lifecycle_state="AT_HUB",
                    dispatch_batch_id="BATCH-P3",
                ),
                ["scanned", "scanned", "unscanned"],
            ),
            # Early high-COD
            (
                Shipment(
                    shipment_id="DEMO-EARLY-COD",
                    master_awb="SLM-EARLY-COD",
                    order_id="ORD-EARLY-COD",
                    customer_id=cod_cust.customer_id,
                    promised_date=today + timedelta(days=4),
                    sla_deadline=today + timedelta(days=5),
                    hub_arrival_date=today,
                    payment_mode="cod",
                    cod_amount=3900,
                    order_value=3900,
                    shipment_size="medium",
                    weight_kg=3.5,
                    expected_box_count=1,
                    lifecycle_state="AT_HUB",
                ),
                ["unscanned"],
            ),
            # Confirmed today
            (
                Shipment(
                    shipment_id="DEMO-CONF-1",
                    master_awb="SLM-CONF-1",
                    order_id="ORD-CONF-1",
                    customer_id=reliable.customer_id,
                    promised_date=today,
                    sla_deadline=today + timedelta(days=1),
                    hub_arrival_date=today - timedelta(days=1),
                    payment_mode="prepaid",
                    order_value=1500,
                    shipment_size="small",
                    weight_kg=1.0,
                    expected_box_count=1,
                    lifecycle_state="CUSTOMER_CONFIRMED",
                    confirmed_delivery_date=today,
                ),
                ["scanned"],
            ),
        ]
        for s, piece_states in active_specs:
            db.add(s)
            db.flush()
            for idx, st in enumerate(piece_states, start=1):
                db.add(
                    ShipmentPiece(
                        piece_id=f"PC-{s.shipment_id}-{idx}",
                        shipment_id=s.shipment_id,
                        child_awb=f"{s.master_awb}-B{idx}",
                        piece_number=idx,
                        scan_status=st,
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


def test_ml_training_decision_engine_and_apply_flow(client: TestClient):
    train_resp = client.post("/analytics/train")
    assert train_resp.status_code == 200, train_resp.text
    overview = train_resp.json()
    assert overview["model"]["mode"] == "logistic_regression"
    assert overview["model"]["roc_auc"] >= 0.65
    assert len(overview["model"]["feature_importance"]) == 10
    assert len(overview["model"]["weekday_stats"]) == 7

    recs_resp = client.post("/recommendations/generate", json={"actor": "ops.lead"})
    assert recs_resp.status_code == 200, recs_resp.text
    by_id = {r["shipment_id"]: r for r in recs_resp.json()}

    assert by_id["DEMO-B2B-SAT"]["action"] == "HOLD_WEEKEND_B2B"
    assert by_id["DEMO-B2B-SAT"]["hold_until"] == "2025-08-11"
    assert by_id["DEMO-AGED-8"]["action"] == "ESCALATE_AGING"
    assert by_id["DEMO-AGED-8"]["urgency"] == "critical"
    assert by_id["DEMO-4471"]["action"] == "RESOLVE_PIECES"
    assert by_id["DEMO-EARLY-COD"]["action"] == "CONFIRM_CUSTOMER"
    assert by_id["DEMO-CONF-1"]["action"] == "DISPATCH_TODAY"
    assert by_id["DEMO-CONF-1"]["readiness_score"] >= 85

    # Accept B2B weekend hold -> puts DEMO-B2B-SAT into HELD until Monday and records recommendation_id in audit log
    apply_hold = client.post(
        f"/recommendations/{by_id['DEMO-B2B-SAT']['recommendation_id']}/apply",
        json={"actor": "ops.lead"},
    )
    assert apply_hold.status_code == 200
    assert apply_hold.json()["status"] == "accepted"
    assert apply_hold.json()["lifecycle_state"] == "HELD"

    # Override AGED-8 recommendation with required reason
    ov = client.post(
        f"/recommendations/{by_id['DEMO-AGED-8']['recommendation_id']}/apply",
        json={
            "actor": "ops.lead",
            "override_action": "DISPATCH_TODAY",
            "override_reason": "Priority route assigned for aged parcel",
        },
    )
    assert ov.status_code == 200
    assert ov.json()["status"] == "overridden"

    audits = client.get("/audit-logs?limit=50").json()
    actions = {a["supervisor_action"] for a in audits}
    assert {"RECOMMENDATIONS_GENERATED", "RECOMMENDATION_ACCEPTED", "RECOMMENDATION_OVERRIDDEN"}.issubset(actions)
    assert any(a["recommendation_id"] == by_id["DEMO-B2B-SAT"]["recommendation_id"] for a in audits)


def test_customer_contact_simulation_transitions(client: TestClient):
    # Confirm DEMO-EARLY-COD via WhatsApp
    c1 = client.post(
        "/contacts/simulate",
        json={
            "shipment_id": "DEMO-EARLY-COD",
            "channel": "whatsapp",
            "actor": "sim.bot",
            "forced_response": "confirmed",
        },
    )
    assert c1.status_code == 201, c1.text
    assert c1.json()["response"] == "confirmed"
    assert c1.json()["lifecycle_state"] == "CUSTOMER_CONFIRMED"

    # Reschedule DEMO-AGED-8 via IVR
    c2 = client.post(
        "/contacts/simulate",
        json={
            "shipment_id": "DEMO-AGED-8",
            "channel": "ivr",
            "actor": "sim.bot",
            "forced_response": "rescheduled",
        },
    )
    assert c2.status_code == 201
    assert c2.json()["lifecycle_state"] == "CUSTOMER_RESCHEDULED"

    # Batch outreach simulation
    batch_sim = client.post(
        "/contacts/simulate-batch",
        json={"channel": "sms", "actor": "sim.bot", "limit": 5},
    )
    assert batch_sim.status_code == 200
    assert len(batch_sim.json()) >= 1

    contacts = client.get("/contacts").json()
    assert len(contacts) >= 2
