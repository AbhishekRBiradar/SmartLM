from datetime import date, timedelta
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import get_db, init_db
from app.main import app
from app.models import Customer, DeliveryAttempt, HubOperation, Shipment, ShipmentPiece
from app.services.damage_cv import make_sample_parcel_png_b64


@pytest.fixture()
def e2e_client(tmp_path):
    db_file = tmp_path / "step2_e2e.db"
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
                name="Bengaluru E2E Hub",
                max_capacity_units=200,
                congestion_threshold=0.85,
            )
        )
        cust_b2bc = Customer(
            customer_id="CUST-E2E-B2BC",
            name="Apex Industrial Dock",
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
        cust_b2brc = Customer(
            customer_id="CUST-E2E-B2BRC",
            name="South Regional Consolidator",
            customer_type="B2BRC",
            pincode="560001",
            address_type="warehouse",
            receiving_days=[0, 1, 2, 3, 4, 5, 6],
            accepts_early_delivery="yes",
            preferred_time_window="business_hours",
            sunday_delivery_allowed=True,
            accepts_heavy_deliveries=True,
            persona="b2brc_regional_hub",
        )
        cust_b2c = Customer(
            customer_id="CUST-E2E-B2C",
            name="Kiran Nair",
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
        cust_cod_rto = Customer(
            customer_id="CUST-E2E-COD",
            name="COD Refuser Customer",
            customer_type="B2BR",
            pincode="560066",
            address_type="commercial",
            receiving_days=[0, 1, 2, 3, 4, 5],
            accepts_early_delivery="no",
            preferred_time_window="morning",
            sunday_delivery_allowed=False,
            accepts_heavy_deliveries=False,
            persona="cod_refuser",
        )
        db.add_all([cust_b2bc, cust_b2brc, cust_b2c, cust_cod_rto])
        db.flush()

        # Historical completed shipments (DELIVERED + RTO) across chronological dates for separate RTO training
        for i in range(60):
            p_date = today - timedelta(days=90 - i)
            if i % 3 == 0:
                c = cust_cod_rto
                pay = "cod"
                cod_amt = 3500
                outcome_final = "RTO" if i % 6 == 0 else "DELIVERED"
                st_type = "heavy"
                sz = "bulky"
                wt = 22.0
            elif i % 3 == 1:
                c = cust_b2bc
                pay = "prepaid"
                cod_amt = 0
                outcome_final = "RTO" if i % 9 == 1 else "DELIVERED"
                st_type = "standard"
                sz = "medium"
                wt = 4.0
            else:
                c = cust_b2c
                pay = "prepaid"
                cod_amt = 0
                outcome_final = "DELIVERED"
                st_type = "standard"
                sz = "small"
                wt = 1.0

            hs = Shipment(
                shipment_id=f"HE2E-{i:03d}",
                master_awb=f"HE2E-AWB-{i:03d}",
                order_id=f"ORDH-{i:03d}",
                customer_id=c.customer_id,
                promised_date=p_date,
                sla_deadline=p_date + timedelta(days=1),
                hub_arrival_date=p_date - timedelta(days=1),
                shipment_type=st_type,
                payment_mode=pay,
                cod_amount=cod_amt,
                order_value=max(1000, cod_amt),
                shipment_size=sz,
                weight_kg=wt,
                expected_box_count=1,
                lifecycle_state=outcome_final,
            )
            db.add(hs)
            db.flush()
            if outcome_final == "RTO":
                for k in range(3):
                    att_d = p_date + timedelta(days=k)
                    db.add(
                        DeliveryAttempt(
                            attempt_id=f"ATTE2E-{i}-{k}",
                            shipment_id=hs.shipment_id,
                            attempt_date=att_d,
                            day_of_week=att_d.weekday(),
                            outcome="refused" if pay == "cod" else "customer_unavailable",
                            failure_reason="refused" if pay == "cod" else "customer_unavailable",
                        )
                    )
            else:
                db.add(
                    DeliveryAttempt(
                        attempt_id=f"ATTE2E-{i}-0",
                        shipment_id=hs.shipment_id,
                        attempt_date=p_date,
                        day_of_week=p_date.weekday(),
                        outcome="success",
                    )
                )

        # Active Scenario 1: SLM-HEAVY-2041 (B2BC, heavy 26.5 kg, Mon-Fri only, 1 prior failure)
        heavy_load = Shipment(
            shipment_id="SLM-HEAVY-2041",
            master_awb="SLM-HEAVY-2041",
            order_id="ORD-HEAVY-2041",
            customer_id=cust_b2bc.customer_id,
            promised_date=today + timedelta(days=3),
            sla_deadline=today + timedelta(days=4),
            hub_arrival_date=today - timedelta(days=2),
            shipment_type="heavy",
            payment_mode="cod",
            cod_amount=4100,
            order_value=14500,
            shipment_size="bulky",
            weight_kg=26.5,
            expected_box_count=1,
            lifecycle_state="AT_HUB",
        )
        # Active Scenario 2: B2BRC customer open Saturday/Sunday, heavy load unconfirmed -> must request confirmation before OFD!
        heavy_b2brc = Shipment(
            shipment_id="E2E-HVY-B2BRC",
            master_awb="SLM-HVY-B2BRC",
            order_id="ORD-HVY-B2BRC",
            customer_id=cust_b2brc.customer_id,
            promised_date=today,
            sla_deadline=today + timedelta(days=1),
            hub_arrival_date=today,
            shipment_type="heavy",
            payment_mode="prepaid",
            cod_amount=0,
            order_value=8000,
            shipment_size="bulky",
            weight_kg=19.0,
            expected_box_count=1,
            lifecycle_state="AT_HUB",
        )
        # Active Scenario 3: Confirmed B2C early parcel -> DISPATCH_TODAY (until damaged CV hold blocks it!)
        clean_b2c = Shipment(
            shipment_id="E2E-B2C-CLEAN",
            master_awb="SLM-B2C-CLEAN",
            order_id="ORD-B2C-CLEAN",
            customer_id=cust_b2c.customer_id,
            promised_date=today,
            sla_deadline=today + timedelta(days=2),
            hub_arrival_date=today,
            shipment_type="standard",
            payment_mode="prepaid",
            cod_amount=0,
            order_value=1200,
            shipment_size="small",
            weight_kg=0.9,
            expected_box_count=1,
            lifecycle_state="CUSTOMER_CONFIRMED",
            confirmed_delivery_date=today,
        )
        # Active Scenario 4: Aged SLA-breached B2BC even though Saturday is closed -> must ESCALATE_AGING (hard SLA constraint > preference!)
        aged_b2bc = Shipment(
            shipment_id="E2E-SLA-BREACH",
            master_awb="SLM-SLA-BREACH",
            order_id="ORD-SLA-BREACH",
            customer_id=cust_b2bc.customer_id,
            promised_date=today - timedelta(days=2),
            sla_deadline=today - timedelta(days=1),
            hub_arrival_date=today - timedelta(days=6),
            shipment_type="standard",
            payment_mode="prepaid",
            cod_amount=0,
            order_value=1800,
            shipment_size="medium",
            weight_kg=3.0,
            expected_box_count=1,
            lifecycle_state="AT_HUB",
        )
        # Active Scenario 5: High RTO risk COD B2BR open today with 2 prior refused attempts
        rto_risk = Shipment(
            shipment_id="E2E-RTO-HIGH",
            master_awb="SLM-RTO-HIGH",
            order_id="ORD-RTO-HIGH",
            customer_id=cust_cod_rto.customer_id,
            promised_date=today,
            sla_deadline=today + timedelta(days=2),
            hub_arrival_date=today - timedelta(days=1),
            shipment_type="fragile",
            payment_mode="cod",
            cod_amount=4200,
            order_value=4200,
            shipment_size="medium",
            weight_kg=4.5,
            expected_box_count=1,
            lifecycle_state="AT_HUB",
        )
        db.add_all([heavy_load, heavy_b2brc, clean_b2c, aged_b2bc, rto_risk])
        db.flush()

        for s in [heavy_load, heavy_b2brc, clean_b2c, aged_b2bc, rto_risk]:
            db.add(
                ShipmentPiece(
                    piece_id=f"PC-{s.shipment_id}",
                    shipment_id=s.shipment_id,
                    child_awb=f"{s.master_awb}-B1",
                    piece_number=1,
                    scan_status="scanned",
                )
            )
        db.add(
            DeliveryAttempt(
                attempt_id="ATT-HVY-2041-1",
                shipment_id="SLM-HEAVY-2041",
                attempt_date=today - timedelta(days=1),
                day_of_week=(today - timedelta(days=1)).weekday(),
                outcome="customer_unavailable",
                failure_reason="customer_unavailable",
            )
        )
        for idx in range(2):
            db.add(
                DeliveryAttempt(
                    attempt_id=f"ATT-RTO-HIGH-{idx}",
                    shipment_id="E2E-RTO-HIGH",
                    attempt_date=today - timedelta(days=2 - idx),
                    day_of_week=(today - timedelta(days=2 - idx)).weekday(),
                    outcome="refused",
                    failure_reason="refused",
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


def test_dedicated_rto_model_and_pixel_vision_classifier_e2e(e2e_client: TestClient):
    ov = e2e_client.post("/analytics/train").json()

    # 1. Verify Delivery + Dedicated Shipment-Level RTO metrics including precision & recall
    assert "precision" in ov["model"] and "recall" in ov["model"]
    rto = ov["rto_model"]
    assert rto is not None
    assert rto["mode"] == "shipment_rto_logistic_regression"
    assert rto["validation_strategy"] == "chronological_80_20_zero_leak"
    assert rto["test_samples"] >= 10
    assert rto["roc_auc"] >= 0.65
    assert 0.0 <= rto["precision"] <= 1.0
    assert 0.0 <= rto["recall"] <= 1.0

    # High-risk COD + 2 refusals must score noticeably higher RTO risk than clean prepaid B2C
    rto_high = e2e_client.get("/analytics/rto/E2E-RTO-HIGH").json()
    rto_low = e2e_client.get("/analytics/rto/E2E-B2C-CLEAN").json()
    assert rto_high["risk_tier"] == "high"
    assert rto_high["rto_probability"] > rto_low["rto_probability"]
    assert len(rto_high["risk_factors"]) >= 1
    assert len(rto_high["preventive_actions"]) >= 1

    # 2. Verify real PNG pixel decoding + trained visual damage classifier vs pixel heuristic baseline
    cv_metrics = e2e_client.get("/advanced/cv/metrics").json()
    assert cv_metrics["baseline_metrics"]["accuracy"] >= 65.0
    assert cv_metrics["trained_metrics"]["accuracy"] >= 75.0
    assert cv_metrics["trained_metrics"]["roc_auc"] >= 0.75

    # Inspect real undamaged 32x32 PNG (zero manual flags, zero simulated_condition) -> must PASS
    clean_png = make_sample_parcel_png_b64(damaged=False, seed=11)
    cv_clean = e2e_client.post(
        "/advanced/cv/inspect",
        json={
            "shipment_id": "SLM-HEAVY-2041",
            "filename": "clean_box.png",
            "image_base64": clean_png,
            "auto_hold_if_damaged": True,
        },
    )
    assert cv_clean.status_code == 201, cv_clean.text
    c_body = cv_clean.json()
    assert c_body["analysis_mode"] == "trained_vision_model"
    assert c_body["condition_grade"] == "PASS"
    assert c_body["pixel_features"] is not None
    assert c_body["auto_held"] is False

    # Inspect real damaged 32x32 PNG on E2E-B2C-CLEAN -> DAMAGED_HOLD + auto Hard Hold!
    damaged_png = make_sample_parcel_png_b64(damaged=True, seed=21)
    cv_dmg = e2e_client.post(
        "/advanced/cv/inspect",
        json={
            "shipment_id": "E2E-B2C-CLEAN",
            "filename": "wet_crushed_box.png",
            "image_base64": damaged_png,
            "auto_hold_if_damaged": True,
        },
    )
    assert cv_dmg.status_code == 201, cv_dmg.text
    d_body = cv_dmg.json()
    assert d_body["analysis_mode"] == "trained_vision_model"
    assert d_body["damage_probability"] >= 0.50
    assert d_body["condition_grade"] == "DAMAGED_HOLD"
    assert d_body["auto_held"] is True
    assert d_body["resulting_state"] == "HELD"


def test_unified_decision_flow_heavy_rule_vs_hybrid_and_constraints(e2e_client: TestClient):
    # 1. Pure Rule Mode (No ML): must still enforce B2BC, heavy confirmation, and hard SLA escalation
    rule_recs = e2e_client.post("/recommendations/generate?mode=rule", json={"mode": "rule"}).json()
    by_id_rule = {r["shipment_id"]: r for r in rule_recs}

    assert by_id_rule["SLM-HEAVY-2041"]["scorer_type"] == "rule"
    assert by_id_rule["SLM-HEAVY-2041"]["predicted_probability"] is None
    assert by_id_rule["SLM-HEAVY-2041"]["rto_probability"] is None
    # Saturday closed for B2BC Mon-Fri customer with SLA deadline today+4 >= Mon (today+2)
    assert by_id_rule["SLM-HEAVY-2041"]["action"] == "HOLD_WEEKEND_B2B"
    # Heavy B2BRC open on Saturday still requires confirmation before OFD in rule mode
    assert by_id_rule["E2E-HVY-B2BRC"]["action"] == "CONFIRM_CUSTOMER"
    assert "HEAVY_CONFIRMATION_REQUIRED" in by_id_rule["E2E-HVY-B2BRC"]["reason_codes"]
    # SLA breached B2BC MUST escalate even though customer doesn't receive Saturday (hard constraint > schedule!)
    assert by_id_rule["E2E-SLA-BREACH"]["action"] == "ESCALATE_AGING"

    # 2. Hybrid Mode + Unified Decision Flow on SLM-HEAVY-2041
    flow = e2e_client.get("/shipments/SLM-HEAVY-2041/decision-flow?mode=hybrid").json()
    assert flow["scorer_type"] == "hybrid_ml"
    assert flow["evidence"]["availability"]["customer_segment"] == "B2BC"
    assert flow["evidence"]["availability"]["is_heavy"] is True
    assert flow["evidence"]["rto_prediction"]["prior_failed_attempts"] if "prior_failed_attempts" in flow["evidence"]["rto_prediction"] else flow["rto_probability"] > 0
    assert flow["evidence"]["aging_sla"]["hold_headroom_days"] > 0
    assert flow["decision_summary"]

    # 3. Configurable receiving schedule & Sunday availability: enable Saturday+Sunday for CUST-E2E-B2BC
    sched = e2e_client.patch(
        "/customers/CUST-E2E-B2BC/schedule",
        json={
            "receiving_days": [0, 1, 2, 3, 4, 5],
            "sunday_delivery_allowed": True,
            "accepts_early_delivery": "yes",
        },
    )
    assert sched.status_code == 200
    assert 6 in sched.json()["receiving_days"]

    # Now B2BC customer receives today (Sat), so heavy load moves from HOLD_WEEKEND_B2B -> CONFIRM_CUSTOMER
    flow_after_sched = e2e_client.get("/shipments/SLM-HEAVY-2041/decision-flow?mode=hybrid").json()
    assert flow_after_sched["evidence"]["availability"]["receives_today"] is True
    assert flow_after_sched["action"] == "CONFIRM_CUSTOMER"

    # 4. Customer confirmation transitions heavy load to CUSTOMER_CONFIRMED -> ready for dispatch once RTO confirmed
    sim_ok = e2e_client.post(
        "/contacts/simulate",
        json={"shipment_id": "SLM-HEAVY-2041", "channel": "whatsapp", "forced_response": "confirmed"},
    )
    assert sim_ok.status_code == 201
    assert sim_ok.json()["lifecycle_state"] == "CUSTOMER_CONFIRMED"

    # 5. Hard Damage Constraint beats Customer Confirmed preference!
    damaged_png = make_sample_parcel_png_b64(damaged=True, seed=31)
    cv_heavy = e2e_client.post(
        "/advanced/cv/inspect",
        json={
            "shipment_id": "E2E-B2C-CLEAN",
            "filename": "damaged_confirmed_parcel.png",
            "image_base64": damaged_png,
            "auto_hold_if_damaged": False,  # Test unified scorer even if auto-hold wasn't toggled
        },
    )
    assert cv_heavy.status_code == 201
    dmg_flow = e2e_client.get("/shipments/E2E-B2C-CLEAN/decision-flow?mode=hybrid").json()
    assert dmg_flow["action"] == "INSPECT_DAMAGE"
    assert dmg_flow["readiness_score"] <= 25
