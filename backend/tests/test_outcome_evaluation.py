from datetime import date, timedelta
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.clock import get_now
from app.database import get_db, init_db
from app.main import app
from app.models import (
    BoxScan,
    Customer,
    DeliveryAttempt,
    DispatchBatch,
    HubOperation,
    Shipment,
    ShipmentPiece,
    SupervisorAuditLog,
)
from app.services.damage_cv import make_sample_parcel_png_b64


@pytest.fixture()
def eval_client(tmp_path):
    db_file = tmp_path / "outcome_eval.db"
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
                name="Bengaluru Evaluation Hub",
                max_capacity_units=250,
                congestion_threshold=0.85,
            )
        )
        cust_b2b = Customer(
            customer_id="CUST-EVAL-B2B",
            name="Kaveri Industrial Dock",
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
        cust_b2c = Customer(
            customer_id="CUST-EVAL-B2C",
            name="Asha Menon",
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
        cust_cod = Customer(
            customer_id="CUST-EVAL-COD",
            name="Vikram Sethi",
            customer_type="B2BR",
            pincode="560066",
            address_type="commercial",
            receiving_days=[0, 1, 2, 3, 4, 5],
            accepts_early_delivery="unknown",
            preferred_time_window="morning",
            sunday_delivery_allowed=False,
            accepts_heavy_deliveries=False,
            persona="cod_refuser",
        )
        db.add_all([cust_b2b, cust_b2c, cust_cod])
        db.flush()

        # 50 chronological historical shipments (DELIVERED + RTO)
        for i in range(50):
            p_date = today - timedelta(days=80 - i)
            if i % 4 == 0:
                c = cust_cod
                pay = "cod"
                cod_amt = 3600
                outcome_final = "RTO" if i % 8 == 0 else "DELIVERED"
                st_type = "heavy"
                sz = "bulky"
                wt = 21.0
            elif i % 4 == 1:
                c = cust_b2b
                pay = "prepaid"
                cod_amt = 0
                outcome_final = "RTO" if i % 12 == 1 else "DELIVERED"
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
                wt = 1.2

            hs = Shipment(
                shipment_id=f"HEVAL-{i:03d}",
                master_awb=f"HEVAL-AWB-{i:03d}",
                order_id=f"ORD-HEV-{i:03d}",
                customer_id=c.customer_id,
                promised_date=p_date,
                sla_deadline=p_date + timedelta(days=1),
                hub_arrival_date=p_date - timedelta(days=2 if i % 2 == 0 else 0),
                shipment_type=st_type,
                payment_mode=pay,
                cod_amount=cod_amt,
                order_value=max(800, cod_amt),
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
                            attempt_id=f"ATTEV-{i}-{k}",
                            shipment_id=hs.shipment_id,
                            attempt_date=att_d,
                            day_of_week=att_d.weekday(),
                            outcome="refused" if pay == "cod" else "customer_unavailable",
                            failure_reason="refused" if pay == "cod" else "customer_unavailable",
                        )
                    )
            else:
                # Simulate realistic closed-day unavailable failure on Sat/Sun for Mon-Fri B2B before eventual Monday success
                if c.customer_id == cust_b2b.customer_id and p_date.weekday() in {5, 6}:
                    db.add(
                        DeliveryAttempt(
                            attempt_id=f"ATTEV-{i}-0",
                            shipment_id=hs.shipment_id,
                            attempt_date=p_date,
                            day_of_week=p_date.weekday(),
                            outcome="customer_unavailable",
                            failure_reason="customer_unavailable",
                        )
                    )
                    mon_date = p_date + timedelta(days=(7 - p_date.weekday()))
                    db.add(
                        DeliveryAttempt(
                            attempt_id=f"ATTEV-{i}-1",
                            shipment_id=hs.shipment_id,
                            attempt_date=mon_date,
                            day_of_week=mon_date.weekday(),
                            outcome="success",
                        )
                    )
                else:
                    db.add(
                        DeliveryAttempt(
                            attempt_id=f"ATTEV-{i}-0",
                            shipment_id=hs.shipment_id,
                            attempt_date=p_date,
                            day_of_week=p_date.weekday(),
                            outcome="success",
                        )
                    )

        batch = DispatchBatch(
            batch_id="BATCH-EVAL-01",
            hub_id="HUB-BLR-01",
            dispatch_date=today,
            cut_off_time="09:00",
            status="open",
            validation_status="pending",
            default_rider_id="RIDER-BLR-09",
            bag_seal_no="SEAL-EVAL-09",
        )
        db.add(batch)
        db.flush()

        # Active MPS incomplete shipment staged in batch
        mps = Shipment(
            shipment_id="ACT-MPS-01",
            master_awb="SLM-MPS-01",
            order_id="ORD-MPS-01",
            customer_id=cust_b2c.customer_id,
            promised_date=today,
            sla_deadline=today + timedelta(days=2),
            hub_arrival_date=today - timedelta(days=1),
            shipment_type="standard",
            payment_mode="prepaid",
            cod_amount=0,
            order_value=3200,
            shipment_size="medium",
            weight_kg=6.0,
            expected_box_count=2,
            lifecycle_state="DISPATCH_BLOCKED",
            dispatch_batch_id=batch.batch_id,
        )
        # Active early arrival to non-consenting B2B
        early_b2b = Shipment(
            shipment_id="ACT-EARLY-B2B",
            master_awb="SLM-EARLY-B2B",
            order_id="ORD-EARLY-B2B",
            customer_id=cust_b2b.customer_id,
            promised_date=today + timedelta(days=3),
            sla_deadline=today + timedelta(days=4),
            hub_arrival_date=today - timedelta(days=1),
            shipment_type="standard",
            payment_mode="prepaid",
            cod_amount=0,
            order_value=2400,
            shipment_size="medium",
            weight_kg=4.0,
            expected_box_count=1,
            lifecycle_state="AT_HUB",
        )
        # Active aged SLA-critical COD parcel where naive hold would risk SLA breach
        aged_cod = Shipment(
            shipment_id="ACT-AGED-COD",
            master_awb="SLM-AGED-COD",
            order_id="ORD-AGED-COD",
            customer_id=cust_cod.customer_id,
            promised_date=today + timedelta(days=2),
            sla_deadline=today,
            hub_arrival_date=today - timedelta(days=6),
            shipment_type="standard",
            payment_mode="cod",
            cod_amount=2900,
            order_value=2900,
            shipment_size="medium",
            weight_kg=3.0,
            expected_box_count=1,
            lifecycle_state="AT_HUB",
        )
        # Active healthy parcel ready for dock CV inspection
        cv_clean = Shipment(
            shipment_id="ACT-CV-TARGET",
            master_awb="SLM-CV-TARGET",
            order_id="ORD-CV-TARGET",
            customer_id=cust_b2c.customer_id,
            promised_date=today,
            sla_deadline=today + timedelta(days=2),
            hub_arrival_date=today,
            shipment_type="standard",
            payment_mode="prepaid",
            cod_amount=0,
            order_value=1400,
            shipment_size="small",
            weight_kg=1.1,
            expected_box_count=1,
            lifecycle_state="AT_HUB",
        )
        db.add_all([mps, early_b2b, aged_cod, cv_clean])
        db.flush()

        db.add_all(
            [
                ShipmentPiece(
                    piece_id="PC-MPS-1",
                    shipment_id=mps.shipment_id,
                    child_awb="SLM-MPS-01-B1",
                    piece_number=1,
                    scan_status="scanned",
                ),
                ShipmentPiece(
                    piece_id="PC-MPS-2",
                    shipment_id=mps.shipment_id,
                    child_awb="SLM-MPS-01-B2",
                    piece_number=2,
                    scan_status="unscanned",
                ),
                ShipmentPiece(
                    piece_id="PC-EB2B-1",
                    shipment_id=early_b2b.shipment_id,
                    child_awb="SLM-EARLY-B2B-B1",
                    piece_number=1,
                    scan_status="scanned",
                ),
                ShipmentPiece(
                    piece_id="PC-AGED-1",
                    shipment_id=aged_cod.shipment_id,
                    child_awb="SLM-AGED-COD-B1",
                    piece_number=1,
                    scan_status="scanned",
                ),
                ShipmentPiece(
                    piece_id="PC-CV-1",
                    shipment_id=cv_clean.shipment_id,
                    child_awb="SLM-CV-TARGET-B1",
                    piece_number=1,
                    scan_status="scanned",
                ),
            ]
        )
        db.add(
            BoxScan(
                scan_id="SCAN-EVAL-FOREIGN",
                dispatch_batch_id=batch.batch_id,
                shipment_id=None,
                barcode="FOREIGN-999-B1",
                scan_time=get_now(),
                scan_outcome="foreign",
                scanned_by="scanner.dock",
                resolved=False,
            )
        )
        db.add(
            SupervisorAuditLog(
                audit_id="AUD-EVAL-BLOCK-1",
                actor="supervisor.ops",
                supervisor_action="BATCH_CLOSURE_BLOCKED",
                batch_id=batch.batch_id,
                override_reason="Missing piece SLM-MPS-01-B2",
                timestamp=get_now(),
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
            json={"username": "supervisor.ops", "password": "supervisor123"},
        ).json()["access_token"]
        tc.headers.update({"Authorization": f"Bearer {tok}"})
        yield tc
    app.dependency_overrides.clear()
    test_engine.dispose()


def test_outcome_scorecard_requires_auth_and_evaluates_all_six_areas(eval_client: TestClient):
    # Trigger one real damaged PNG dock inspection to verify live CV dock tally
    cv_resp = eval_client.post(
        "/advanced/cv/inspect",
        json={
            "shipment_id": "ACT-CV-TARGET",
            "filename": "wet_corner.png",
            "image_base64": make_sample_parcel_png_b64(damaged=True, seed=21),
            "auto_hold_if_damaged": True,
        },
    )
    assert cv_resp.status_code == 201, cv_resp.text

    # Unauthenticated request rejected cleanly
    unauth = TestClient(app)
    assert unauth.get("/evaluation/scorecard").status_code == 401

    resp = eval_client.get("/evaluation/scorecard?mode=hybrid")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["scorer_mode"] == "hybrid"
    counts = data["methodology"]["dataset_counts"]
    assert counts["historical_completed_shipments"] == 50
    assert counts["historical_holdout_shipments"] == 10
    assert counts["active_hub_shipments"] == 4
    assert counts["dock_cv_inspections"] == 1

    modules = {m["key"]: m for m in data["modules"]}
    assert list(modules.keys()) == [
        "premature_delivery",
        "customer_availability",
        "rto_prevention",
        "damage_intelligence",
        "multi_piece_integrity",
        "aging_sla_balance",
    ]

    # Area 01: Premature delivery
    m1 = modules["premature_delivery"]
    assert m1["evidence_type"] == "COUNTERFACTUAL_POLICY_REPLAY"
    assert m1["sample_size"] > 0

    # Area 02: Availability confusion matrix sums exactly to sample size
    m2 = modules["customer_availability"]
    assert m2["evidence_type"] == "HISTORICAL_LABELED_OUTCOMES"
    cm2 = m2["confusion_matrix"]
    assert cm2 is not None
    assert cm2["tp"] + cm2["fp"] + cm2["tn"] + cm2["fn"] == m2["sample_size"]

    # Area 03: RTO chronological holdout zero-leak confusion matrix sums cleanly
    m3 = modules["rto_prevention"]
    assert m3["evidence_type"] == "HISTORICAL_LABELED_OUTCOMES"
    cm3 = m3["confusion_matrix"]
    assert cm3 is not None
    assert cm3["tp"] + cm3["fp"] + cm3["tn"] + cm3["fn"] == counts["historical_holdout_shipments"]

    # Area 04: Damage reports precision, recall, and explicit False-Negative Rate
    m4 = modules["damage_intelligence"]
    assert m4["evidence_type"] == "CONTROLLED_CV_BENCHMARK"
    assert "FNR" in m4["headline_smartlm_value"]
    assert any("False-Negative Rate" in r["metric"] for r in m4["comparison_rows"])
    assert m4["confusion_matrix"] is not None
    assert "1 DAMAGED_HOLD" in m4["comparison_rows"][3]["smartlm"]

    # Area 05: Multi-piece mismatch catches incomplete load + foreign anomaly + batch block
    m5 = modules["multi_piece_integrity"]
    assert m5["evidence_type"] == "OBSERVED_HUB_GATES"
    assert "1 incomplete" in m5["headline_smartlm_value"]
    assert "1 caught" in m5["comparison_rows"][2]["smartlm"]

    # Area 06: Aging & SLA balance detects risky naive holds without blind SLA breach
    m6 = modules["aging_sla_balance"]
    assert "0 blind holds" in m6["comparison_rows"][1]["smartlm"]

    # Rule-only mode also runs cleanly without crashing
    rule_resp = eval_client.get("/evaluation/scorecard?mode=rule")
    assert rule_resp.status_code == 200
    assert rule_resp.json()["scorer_mode"] == "rule"


def test_outcome_scorecard_empty_database_safe(tmp_path):
    db_file = tmp_path / "empty_eval.db"
    test_engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    TestingSession = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, future=True)
    init_db(test_engine)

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
            json={"username": "scanner.dock", "password": "scanner123"},
        ).json()["access_token"]
        resp = tc.get(
            "/evaluation/scorecard",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert len(body["modules"]) == 6
        assert body["methodology"]["dataset_counts"]["historical_completed_shipments"] == 0
    app.dependency_overrides.clear()
    test_engine.dispose()
