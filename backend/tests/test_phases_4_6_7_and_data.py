import base64
import struct
import zlib
from datetime import date, timedelta
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import get_db, init_db
from app.main import app
from app.models import Customer, DeliveryAttempt, HubOperation, Shipment, ShipmentPiece
from scripts import generate_data


def _make_1x1_png_b64() -> str:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", 2, 3, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\xff\x00\x00\xff\x00\x00" * 3)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


@pytest.fixture()
def client(tmp_path):
    db_file = tmp_path / "phase467_test.db"
    test_engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    TestingSession = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, future=True)
    init_db(test_engine)

    today = date(2025, 8, 9)  # Saturday
    with TestingSession() as db:
        db.add(
            HubOperation(
                hub_id="HUB-BLR-01",
                name="Bengaluru Test Hub",
                max_capacity_units=100,
                congestion_threshold=0.85,
            )
        )
        b2b = Customer(
            customer_id="CUST-B2B-X",
            name="B2B Office",
            customer_type="B2B",
            pincode="560037",
            address_type="commercial",
            receiving_days=[0, 1, 2, 3, 4],
            accepts_early_delivery="no",
            preferred_time_window="business_hours",
            persona="b2b_weekday_office",
        )
        b2c = Customer(
            customer_id="CUST-B2C-X",
            name="Home Consignee",
            customer_type="B2C",
            pincode="560001",
            address_type="residential",
            receiving_days=[0, 1, 2, 3, 4, 5, 6],
            accepts_early_delivery="yes",
            preferred_time_window="any",
            persona="reliable_home",
        )
        db.add_all([b2b, b2c])
        db.flush()

        for i in range(40):
            c = b2b if i % 2 == 0 else b2c
            p_date = today - timedelta(days=20 + i)
            s = Shipment(
                shipment_id=f"H467-{i}",
                master_awb=f"HAWB467-{i}",
                order_id=f"ORDH467-{i}",
                customer_id=c.customer_id,
                promised_date=p_date,
                sla_deadline=p_date + timedelta(days=1),
                hub_arrival_date=p_date,
                payment_mode="prepaid",
                order_value=1200,
                shipment_size="small",
                weight_kg=1.0,
                expected_box_count=1,
                lifecycle_state="DELIVERED",
            )
            db.add(s)
            db.flush()
            wd = 5 if (c is b2b and i % 4 == 0) else 1
            outcome = "success" if wd in c.receiving_days else "customer_unavailable"
            db.add(
                DeliveryAttempt(
                    attempt_id=f"A467-{i}",
                    shipment_id=s.shipment_id,
                    attempt_date=p_date,
                    day_of_week=wd,
                    outcome=outcome,
                )
            )

        aged = Shipment(
            shipment_id="AGED-TEST",
            master_awb="SLM-AGED-TEST",
            order_id="ORD-AGED-TEST",
            customer_id=b2c.customer_id,
            promised_date=today - timedelta(days=2),
            sla_deadline=today - timedelta(days=1),
            hub_arrival_date=today - timedelta(days=7),
            payment_mode="cod",
            cod_amount=1500,
            order_value=1500,
            shipment_size="bulky",
            weight_kg=22.0,
            expected_box_count=1,
            lifecycle_state="AT_HUB",
        )
        sat_b2b = Shipment(
            shipment_id="B2B-SAT-TEST",
            master_awb="SLM-B2B-TEST",
            order_id="ORD-B2B-TEST",
            customer_id=b2b.customer_id,
            promised_date=today,
            sla_deadline=today + timedelta(days=2),
            hub_arrival_date=today,
            payment_mode="prepaid",
            order_value=2200,
            shipment_size="medium",
            weight_kg=3.0,
            expected_box_count=1,
            lifecycle_state="AT_HUB",
        )
        db.add_all([aged, sat_b2b])
        db.flush()
        db.add_all(
            [
                ShipmentPiece(
                    piece_id="PC-AGED-1",
                    shipment_id=aged.shipment_id,
                    child_awb="SLM-AGED-TEST-B1",
                    piece_number=1,
                    scan_status="unscanned",
                ),
                ShipmentPiece(
                    piece_id="PC-B2B-1",
                    shipment_id=sat_b2b.shipment_id,
                    child_awb="SLM-B2B-TEST-B1",
                    piece_number=1,
                    scan_status="scanned",
                ),
            ]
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


def test_phase4_aging_queue_phase6_shap_and_phase7_advanced(client: TestClient):
    # Phase 4 Aging Queue
    aging = client.get("/aging/queue").json()
    assert aging["summary"]["escalation_count"] >= 1
    assert aging["items"][0]["shipment_id"] == "AGED-TEST"
    assert aging["items"][0]["aging_tier"] == "critical"
    assert aging["items"][0]["sla_pressure"] == "breached"
    assert aging["items"][0]["hold_headroom_days"] == 0

    # Phase 6 Exact Linear SHAP
    client.post("/analytics/train")
    shap = client.get("/analytics/shap/B2B-SAT-TEST").json()
    phi_sum = sum(c["shap_log_odds"] for c in shap["contributions"])
    assert abs((shap["base_log_odds"] + phi_sum) - shap["total_log_odds"]) < 1e-2
    rec_contrib = next(c for c in shap["contributions"] if c["feature"] == "is_receiving_day")
    assert rec_contrib["feature_value"] == 0.0
    assert rec_contrib["shap_log_odds"] < 0

    # Phase 7 Congestion & 7-Day Forecast
    adv = client.get("/advanced/overview").json()
    assert len(adv["forecast_7d"]) == 7
    assert adv["occupied_units_estimated"] == 9  # bulky(7) + medium(2)

    # Phase 7 CV Inspection with PNG header parsing + auto Hard Hold
    cv_resp = client.post(
        "/advanced/cv/inspect",
        json={
            "shipment_id": "B2B-SAT-TEST",
            "filename": "capture.png",
            "image_base64": _make_1x1_png_b64(),
            "simulated_condition": "damaged",
            "auto_hold_if_damaged": True,
            "actor": "cv.ops",
        },
    )
    assert cv_resp.status_code == 201, cv_resp.text
    cv_data = cv_resp.json()
    assert cv_data["image_format"] == "png"
    assert cv_data["width_px"] == 2
    assert cv_data["height_px"] == 3
    assert cv_data["condition_grade"] == "DAMAGED_HOLD"
    assert cv_data["auto_held"] is True
    assert cv_data["resulting_state"] == "HELD"


def test_generator_historical_delivery_outcome_consistency(tmp_path, monkeypatch):
    gen_db = tmp_path / "gen_verify.db"
    gen_engine = create_engine(f"sqlite:///{gen_db}", future=True)
    GenSession = sessionmaker(bind=gen_engine, autoflush=False, autocommit=False, future=True)

    monkeypatch.setattr(generate_data, "engine", gen_engine)
    monkeypatch.setattr(generate_data, "SessionLocal", GenSession)
    monkeypatch.setattr(generate_data.settings, "synthetic_customer_count", 40)
    monkeypatch.setattr(generate_data.settings, "synthetic_historical_shipments", 100)
    monkeypatch.setattr(generate_data.settings, "synthetic_active_shipments", 20)

    generate_data.generate()

    with GenSession() as db:
        hist = db.query(Shipment).filter(Shipment.shipment_id.like("HIST-%")).all()
        assert len(hist) == 100
        for s in hist:
            outcomes = [a.outcome for a in s.attempts]
            assert len(outcomes) >= 1
            if s.lifecycle_state == "DELIVERED":
                assert "success" in outcomes
            elif s.lifecycle_state == "RTO":
                assert "success" not in outcomes
            else:
                pytest.fail(f"Unexpected historical state: {s.lifecycle_state}")
    gen_engine.dispose()
