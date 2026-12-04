from datetime import date, timedelta
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import init_db
from app.models import Customer, DeliveryAttempt, HubOperation, Shipment, ShipmentPiece
from app.services.damage_cv import get_vision_damage_model
from app.services.ml_predictor import _extract_features, train_delivery_model
from app.services.recommendations import evaluate_shipment_pipeline


def test_ml_features_all_b2b_segments_sunday_override_and_zero_leak(tmp_path):
    db_file = tmp_path / "m3_ml.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False}, future=True)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    init_db(engine)

    today = date(2025, 8, 9)  # Saturday
    sunday_wd = 6
    with Session() as db:
        db.add(HubOperation(hub_id="HUB-BLR-01", name="Test Hub", max_capacity_units=200, congestion_threshold=0.85))
        b2bc = Customer(
            customer_id="CUST-M3-B2BC",
            name="Industrial Dock",
            customer_type="B2BC",
            pincode="560037",
            address_type="commercial",
            receiving_days=[0, 1, 2, 3, 4],
            accepts_early_delivery="no",
            preferred_time_window="business_hours",
            sunday_delivery_allowed=True,
            accepts_heavy_deliveries=True,
            persona="b2bc_corporate_dock",
        )
        b2c = Customer(
            customer_id="CUST-M3-B2C",
            name="Home Customer",
            customer_type="B2C",
            pincode="560001",
            address_type="residential",
            receiving_days=[0, 1, 2, 3, 4, 5, 6],
            accepts_early_delivery="yes",
            preferred_time_window="any",
            sunday_delivery_allowed=False,
            accepts_heavy_deliveries=True,
            persona="reliable_home",
        )
        unseen_test_cust = Customer(
            customer_id="CUST-M3-UNSEEN",
            name="Late Arrival Only",
            customer_type="B2BR",
            pincode="560999",
            address_type="commercial",
            receiving_days=[0, 1, 2, 3, 4, 5],
            accepts_early_delivery="no",
            preferred_time_window="morning",
            sunday_delivery_allowed=False,
            accepts_heavy_deliveries=True,
            persona="b2br_retail_shop",
        )
        db.add_all([b2bc, b2c, unseen_test_cust])
        db.flush()

        # Verify feature vector handles B2BC/B2BR as business and obeys sunday_delivery_allowed toggle
        dummy_ship = Shipment(
            shipment_id="S-DUMMY",
            master_awb="AWB-DUMMY",
            order_id="ORD-D",
            customer_id=b2bc.customer_id,
            promised_date=today,
            sla_deadline=today + timedelta(days=1),
            hub_arrival_date=today,
            payment_mode="prepaid",
            order_value=1000,
            shipment_size="small",
            weight_kg=1.0,
            expected_box_count=1,
            lifecycle_state="AT_HUB",
        )
        vec_b2bc_sun = _extract_features(dummy_ship, b2bc, sunday_wd, 0.8, 0.8)
        vec_b2c_sun_blocked = _extract_features(dummy_ship, b2c, sunday_wd, 0.8, 0.8)
        vec_b2br = _extract_features(dummy_ship, unseen_test_cust, 1, 0.8, 0.8)
        assert vec_b2bc_sun[0] == 1.0  # sunday_delivery_allowed=True adds Sunday
        assert vec_b2bc_sun[1] == 1.0  # B2BC recognized as business segment
        assert vec_b2c_sun_blocked[0] == 0.0  # sunday_delivery_allowed=False blocks Sunday
        assert vec_b2c_sun_blocked[1] == 0.0  # B2C not business
        assert vec_b2br[1] == 1.0  # B2BR recognized as business segment

        # Seed 36 chronological attempts: earliest 30 on b2bc/b2c, latest 6 on unseen_test_cust
        for i in range(36):
            c = unseen_test_cust if i >= 30 else (b2bc if i % 2 == 0 else b2c)
            d = today - timedelta(days=60 - i)
            sh = Shipment(
                shipment_id=f"HM3-{i}",
                master_awb=f"HM3-AWB-{i}",
                order_id=f"OM3-{i}",
                customer_id=c.customer_id,
                promised_date=d,
                sla_deadline=d + timedelta(days=1),
                hub_arrival_date=d,
                payment_mode="prepaid",
                order_value=1000,
                shipment_size="small",
                weight_kg=1.0,
                expected_box_count=1,
                lifecycle_state="DELIVERED",
            )
            db.add(sh)
            db.flush()
            db.add(
                DeliveryAttempt(
                    attempt_id=f"AM3-{i:03d}",
                    shipment_id=sh.shipment_id,
                    attempt_date=d,
                    day_of_week=d.weekday(),
                    outcome="success" if i % 3 != 0 else "customer_unavailable",
                )
            )
        db.commit()

        model = train_delivery_model(db)
        assert model.mode == "logistic_regression"
        # Latest 20% test split customers/pincodes must NOT leak into training priors!
        assert "CUST-M3-UNSEEN" not in model.customer_rates
        assert "560999" not in model.pincode_rates

    engine.dispose()


def test_cv_fnr_low_and_sla_due_today_protected(tmp_path):
    v_model = get_vision_damage_model()
    assert "false_negative_rate" in v_model.baseline_metrics
    assert "false_negative_rate" in v_model.trained_metrics
    assert v_model.trained_metrics["false_negative_rate"] <= v_model.baseline_metrics["false_negative_rate"]
    assert v_model.trained_metrics["false_negative_rate"] <= 0.15

    db_file = tmp_path / "m3_sla.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False}, future=True)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    init_db(engine)

    today = date(2025, 8, 9)  # Saturday
    with Session() as db:
        db.add(HubOperation(hub_id="HUB-BLR-01", name="SLA Hub", max_capacity_units=200, congestion_threshold=0.85))
        b2c = Customer(
            customer_id="CUST-SLA-C",
            name="SLA Test User",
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
        db.add(b2c)
        db.flush()

        # Previously HELD parcel whose hold_until is tomorrow BUT sla_deadline is TODAY -> must NOT MAINTAIN_HOLD!
        held_due_today = Shipment(
            shipment_id="SLA-HELD-TODAY",
            master_awb="SLM-HELD-TODAY",
            order_id="ORD-SLA-1",
            customer_id=b2c.customer_id,
            promised_date=today,
            sla_deadline=today,
            hub_arrival_date=today - timedelta(days=2),
            payment_mode="prepaid",
            order_value=1200,
            shipment_size="small",
            weight_kg=1.0,
            expected_box_count=1,
            lifecycle_state="HELD",
            hold_until=today + timedelta(days=2),
        )
        # Healthy shipment due today -> stays DISPATCH_TODAY with SLA_DUE_TODAY_EXPEDITE flag & critical urgency
        ready_due_today = Shipment(
            shipment_id="SLA-READY-TODAY",
            master_awb="SLM-READY-TODAY",
            order_id="ORD-SLA-2",
            customer_id=b2c.customer_id,
            promised_date=today,
            sla_deadline=today,
            hub_arrival_date=today,
            payment_mode="prepaid",
            order_value=1200,
            shipment_size="small",
            weight_kg=1.0,
            expected_box_count=1,
            lifecycle_state="AT_HUB",
        )
        db.add_all([held_due_today, ready_due_today])
        db.flush()
        for s in (held_due_today, ready_due_today):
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

        flow_held = evaluate_shipment_pipeline(db, "SLA-HELD-TODAY", mode="hybrid")
        assert flow_held["action"] != "MAINTAIN_HOLD"
        assert flow_held["urgency"] == "critical"
        assert "SLA_DUE_TODAY_EXPEDITE" in flow_held["reason_codes"]

        flow_ready = evaluate_shipment_pipeline(db, "SLA-READY-TODAY", mode="hybrid")
        assert flow_ready["action"] == "DISPATCH_TODAY"
        assert flow_ready["urgency"] == "critical"
        assert "SLA_DUE_TODAY_EXPEDITE" in flow_ready["reason_codes"]

    engine.dispose()
