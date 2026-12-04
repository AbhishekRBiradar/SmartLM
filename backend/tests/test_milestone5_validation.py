from datetime import date, timedelta
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import get_db, init_db
from app.main import app
from app.models import Customer, DeliveryAttempt, HubOperation, Shipment, ShipmentPiece
from app.services.damage_cv import make_sample_parcel_jpg_b64


@pytest.fixture()
def m5_client(tmp_path):
    db_file = tmp_path / "m5_validation.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False}, future=True)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    init_db(engine)

    today = date(2025, 8, 9)
    with Session() as db:
        db.add(HubOperation(hub_id="HUB-BLR-01", name="Validation Hub", max_capacity_units=200, congestion_threshold=0.85))
        cust = Customer(
            customer_id="CUST-M5-1",
            name="Synthetic Shopper",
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
        db.add(cust)
        db.flush()

        # Seed 2 synthetic shipments (1 historical DELIVERED, 1 active)
        s_syn_hist = Shipment(
            shipment_id="M5-SYN-HIST",
            master_awb="SYN-HIST-01",
            order_id="ORD-SH-1",
            customer_id=cust.customer_id,
            promised_date=today - timedelta(days=5),
            sla_deadline=today - timedelta(days=4),
            hub_arrival_date=today - timedelta(days=5),
            payment_mode="prepaid",
            order_value=1000,
            shipment_size="small",
            weight_kg=1.0,
            expected_box_count=1,
            lifecycle_state="DELIVERED",
            external_source=None,
        )
        s_syn_act_dmg = Shipment(
            shipment_id="M5-SYN-DMG",
            master_awb="SYN-DMG-01",
            order_id="ORD-SD-1",
            customer_id=cust.customer_id,
            promised_date=today,
            sla_deadline=today + timedelta(days=1),
            hub_arrival_date=today,
            payment_mode="prepaid",
            order_value=1500,
            shipment_size="medium",
            weight_kg=2.5,
            expected_box_count=1,
            lifecycle_state="AT_HUB",
            external_source=None,
        )
        s_syn_act_clean = Shipment(
            shipment_id="M5-SYN-CLEAN",
            master_awb="SYN-CLEAN-01",
            order_id="ORD-SC-1",
            customer_id=cust.customer_id,
            promised_date=today,
            sla_deadline=today + timedelta(days=1),
            hub_arrival_date=today,
            payment_mode="prepaid",
            order_value=1200,
            shipment_size="small",
            weight_kg=1.0,
            expected_box_count=1,
            lifecycle_state="AT_HUB",
            external_source=None,
        )
        db.add_all([s_syn_hist, s_syn_act_dmg, s_syn_act_clean])
        db.flush()
        db.add(
            DeliveryAttempt(
                attempt_id="ATT-M5-SH",
                shipment_id=s_syn_hist.shipment_id,
                attempt_date=today - timedelta(days=5),
                day_of_week=(today - timedelta(days=5)).weekday(),
                outcome="success",
            )
        )
        for s in (s_syn_act_dmg, s_syn_act_clean):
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
        yield tc, {"Authorization": f"Bearer {sup_tok}"}, {"Authorization": f"Bearer {scan_tok}"}
    app.dependency_overrides.clear()
    engine.dispose()


def test_jpeg_decode_cv_verification_fnr_and_source_cohort_isolation(m5_client):
    tc, sup_h, scan_h = m5_client

    # 1. Upload real baseline JPEG damaged & clean parcel images -> decoder must extract 32x32 RGB pixels!
    jpg_dmg = make_sample_parcel_jpg_b64(damaged=True, seed=21)
    r_dmg = tc.post(
        "/advanced/cv/inspect",
        json={
            "shipment_id": "M5-SYN-DMG",
            "filename": "dock_photo_damaged.jpg",
            "image_base64": jpg_dmg,
            "auto_hold_if_damaged": True,
        },
        headers=scan_h,
    )
    assert r_dmg.status_code == 201, r_dmg.text
    d_body = r_dmg.json()
    assert d_body["image_format"] == "jpeg"
    assert d_body["width_px"] == 32 and d_body["height_px"] == 32
    assert d_body["analysis_mode"] == "trained_vision_model"
    assert d_body["pixel_features"] is not None
    assert d_body["condition_grade"] == "DAMAGED_HOLD"
    assert d_body["auto_held"] is True

    jpg_clean = make_sample_parcel_jpg_b64(damaged=False, seed=11)
    r_clean = tc.post(
        "/advanced/cv/inspect",
        json={
            "shipment_id": "M5-SYN-CLEAN",
            "filename": "dock_photo_clean.jpeg",
            "image_base64": jpg_clean,
            "auto_hold_if_damaged": True,
        },
        headers=scan_h,
    )
    assert r_clean.status_code == 201, r_clean.text
    c_body = r_clean.json()
    assert c_body["image_format"] == "jpeg"
    assert c_body["width_px"] == 32 and c_body["height_px"] == 32
    assert c_body["analysis_mode"] == "trained_vision_model"
    assert c_body["condition_grade"] == "PASS"

    # 2. Verify live ground-truth damage outcomes (scanner rejected, supervisor accepted)
    assert (
        tc.post(
            f"/advanced/cv/inspections/{d_body['inspection_id']}/verify",
            json={"verified_damaged": True},
            headers=scan_h,
        ).status_code
        == 403
    )
    v1 = tc.post(
        f"/advanced/cv/inspections/{d_body['inspection_id']}/verify",
        json={"verified_damaged": True, "notes": "Confirmed wet crush corner"},
        headers=sup_h,
    )
    assert v1.status_code == 200 and v1.json()["verified_damaged"] is True
    v2 = tc.post(
        f"/advanced/cv/inspections/{c_body['inspection_id']}/verify",
        json={"verified_damaged": False},
        headers=sup_h,
    )
    assert v2.status_code == 200 and v2.json()["verified_damaged"] is False

    # 3. Import external carrier sheet rows + external RTO outcome -> isolated cleanly under source=external
    csv_ext = (
        "AWB,Master AWB,Consignee,Zip,Promise Date,Arrival Date,Segment,Payment Mode,COD Amount,Weight (kg),Status\n"
        "EXT-COHORT-1,EXT-COHORT-1,Apex Plant,560037,2025-08-05,2025-08-04,B2BC,cod,3800,19.0,AT_HUB\n"
        "EXT-COHORT-2,EXT-COHORT-2,Rohan Das,560001,2025-08-09,2025-08-09,B2C,prepaid,0,2.0,AT_HUB\n"
    )
    imp = tc.post(
        "/integrations/sheets/import",
        json={"filename": "carrier_batch.csv", "csv_text": csv_ext},
        headers=sup_h,
    )
    assert imp.status_code == 200, imp.text

    # Close EXT-COHORT-1 to RTO with a prior failed attempt + terminal RTO attempt
    tc.post(
        "/integrations/v1/outcomes",
        json={
            "outcomes": [
                {"master_awb": "EXT-COHORT-1", "attempt_outcome": "refused", "attempt_date": "2025-08-05"},
                {
                    "master_awb": "EXT-COHORT-1",
                    "attempt_outcome": "refused",
                    "attempt_date": "2025-08-06",
                    "terminal_state": "RTO",
                },
            ]
        },
        headers=sup_h,
    )

    # 4. Validation report scoped strictly to external cohort vs synthetic cohort
    rep_ext = tc.get("/evaluation/validation-report?source=external", headers=scan_h)
    assert rep_ext.status_code == 200, rep_ext.text
    ext_json = rep_ext.json()
    assert ext_json["source_cohort"] == "external"
    assert ext_json["workstream_a_schema_audit"]["total_shipments"] == 2
    assert ext_json["workstream_a_schema_audit"]["completed_shipments"] == 1
    assert "sheet_csv" in ext_json["workstream_a_schema_audit"]["source_breakdown"]
    assert "synthetic" not in ext_json["workstream_a_schema_audit"]["source_breakdown"]
    assert ext_json["workstream_b_rto_validation"]["feasibility"]["rto_with_prior_failed_attempts"] == 1

    rep_syn = tc.get("/evaluation/validation-report?source=synthetic", headers=scan_h)
    assert rep_syn.status_code == 200, rep_syn.text
    syn_json = rep_syn.json()
    assert syn_json["source_cohort"] == "synthetic"
    assert syn_json["workstream_a_schema_audit"]["total_shipments"] == 3
    live_cv = syn_json["workstream_c_damage_validation"]["live_dock_summary"]
    assert live_cv["format_counts"].get("jpeg") == 2
    assert live_cv["live_metrics"]["verified_count"] == 2
    assert live_cv["live_metrics"]["precision"] == 1.0
    assert live_cv["live_metrics"]["recall"] == 1.0
    assert live_cv["live_metrics"]["false_negative_rate"] == 0.0
