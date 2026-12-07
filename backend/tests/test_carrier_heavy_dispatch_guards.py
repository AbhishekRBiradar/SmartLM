"""Tests for universal multi-carrier adapters, heavy dispatch blocking, vehicle utilization, Address A->B reroute, and cross-warehouse checks."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.clock import get_today
from app.database import get_db, init_db
from app.main import app
from app.models import Customer, HubOperation, Shipment


@pytest.fixture()
def guard_env(tmp_path):
    db_file = tmp_path / "carrier_heavy_guards.db"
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
                max_capacity_units=180,
                congestion_threshold=0.85,
            )
        )
        db.add(
            Customer(
                customer_id="CUST-HVY-1",
                name="Rohan Mehta",
                customer_type="B2C",
                pincode="560001",
                address_type="residential",
                receiving_days=[0, 1, 2, 3, 4, 5, 6],
                accepts_early_delivery="yes",
                preferred_time_window="any",
                accepts_heavy_deliveries=True,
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
        yield tc, TestingSession
    app.dependency_overrides.clear()
    test_engine.dispose()


def _login(tc: TestClient, username: str, password: str) -> dict[str, str]:
    resp = tc.post("/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_multi_carrier_adapters_across_major_indian_and_global_carriers(guard_env) -> None:
    tc, TestingSession = guard_env
    sup_hdrs = _login(tc, "supervisor.ops", "supervisor123")

    carriers_resp = tc.get("/integrations/carriers", headers=sup_hdrs)
    assert carriers_resp.status_code == 200
    codes = {c["code"] for c in carriers_resp.json()["carriers"]}
    assert {"delhivery", "amazon", "ekart", "bluedart", "fedex", "safexpress", "generic"}.issubset(codes)

    # 1. Amazon Logistics / ATS export
    amz_csv = (
        "Shipment Id,Scannable Id,Customer Name,Destination Pincode,Fulfillment Center,"
        "Delivery Station,Promise Date,Package Weight,Cash Collect,Payment Method\n"
        "AMZ-9001,AMZ-9001-S1,Kavya Iyer,560037,HUB-BLR-01,HUB-BLR-01,2025-08-09,2.4,1200,COD\n"
    )
    amz_res = tc.post(
        "/integrations/sheets/import",
        headers=sup_hdrs,
        json={"filename": "amazon_ats_dispatch.csv", "csv_text": amz_csv},
    )
    assert amz_res.status_code == 200, amz_res.text
    assert amz_res.json()["detected_carrier"] == "amazon"

    # 2. Ekart export
    ekart_csv = (
        "Vendor Tracking ID,Merchant Ref No,Consignee,PIN,Current Hub,Mother Hub,No of Boxes,Collectable Amount\n"
        "EKT-5501-B1,ORD-EKT-1,Dev Sharma,560048,HUB-BLR-01,HUB-BLR-01,1,0\n"
    )
    ekart_res = tc.post(
        "/integrations/sheets/import",
        headers=sup_hdrs,
        json={"filename": "ekart_hub.csv", "csv_text": ekart_csv},
    )
    assert ekart_res.status_code == 200, ekart_res.text
    assert ekart_res.json()["detected_carrier"] == "ekart"

    # 3. Blue Dart export
    bd_csv = (
        "AWB No,Ref No,Consignee Name,Dest Pin,Origin Area,Dest Hub,Pay Mode,Collectable Value,Actual Weight,Pieces\n"
        "BD-7701,ORD-BD-7,Vikram Nair,560102,HUB-BLR-01,HUB-BLR-01,PPD,0,3.1,1\n"
    )
    bd_res = tc.post(
        "/integrations/sheets/import",
        headers=sup_hdrs,
        json={"filename": "bluedart_manifest.csv", "csv_text": bd_csv},
    )
    assert bd_res.status_code == 200, bd_res.text
    assert bd_res.json()["detected_carrier"] == "bluedart"

    # 4. Safexpress PTL heavy export ("To Pay" + "GCN No")
    sfx_csv = (
        "GCN No,Child Docket,Order ID,Consignee,PIN,Booking Branch,Current Branch,No Of Pkgs,Payment Basis,COD Amt,Actual Weight\n"
        "SFX-8801,SFX-8801-B1,ORD-SFX-1,Omega Machineries,560066,HUB-BLR-01,HUB-BLR-01,1,To Pay,4800,28.5\n"
    )
    sfx_res = tc.post(
        "/integrations/sheets/import",
        headers=sup_hdrs,
        json={"filename": "safexpress_ptl.csv", "csv_text": sfx_csv},
    )
    assert sfx_res.status_code == 200, sfx_res.text
    assert sfx_res.json()["detected_carrier"] == "safexpress"

    # 5. FedEx multi-piece export with 2 boxes at Bengaluru and 1 box stuck at Mumbai sort facility
    fdx_csv = (
        "Master Tracking Number,Tracking Number,Package Count,Recipient Name,Recipient Postal Code,Current Facility,Weight\n"
        "FDX-3301,FDX-3301-P1,3,Arjun Rao,560001,HUB-BLR-01,18.0\n"
        "FDX-3301,FDX-3301-P2,3,Arjun Rao,560001,HUB-BLR-01,18.0\n"
        "FDX-3301,FDX-3301-P3,3,Arjun Rao,560001,MUM-SORT-GW,18.0\n"
    )
    fdx_res = tc.post(
        "/integrations/sheets/import",
        headers=sup_hdrs,
        json={"filename": "fedex_mps.csv", "csv_text": fdx_csv},
    )
    assert fdx_res.status_code == 200, fdx_res.text
    assert fdx_res.json()["detected_carrier"] == "fedex"

    with TestingSession() as db:
        amz_s = db.query(Shipment).filter(Shipment.master_awb == "AMZ-9001").one()
        sfx_s = db.query(Shipment).filter(Shipment.master_awb == "SFX-8801").one()
        fdx_s = db.query(Shipment).filter(Shipment.master_awb == "FDX-3301").one()
        assert amz_s.carrier_code == "amazon"
        assert sfx_s.carrier_code == "safexpress"
        assert sfx_s.payment_mode == "cod"
        assert sfx_s.shipment_type == "heavy"
        assert fdx_s.carrier_code == "fedex"
        assert {p.current_warehouse for p in fdx_s.pieces} == {"HUB-BLR-01", "MUM-SORT-GW"}

    # Stateless /v1/evaluate handles arbitrary carrier tag cleanly
    eval_resp = tc.post(
        "/integrations/v1/evaluate",
        headers=sup_hdrs,
        json={
            "mode": "hybrid",
            "carrier": "fedex",
            "shipments": [
                {
                    "master_awb": "FDX-API-1",
                    "carrier_code": "fedex",
                    "payment_mode": "cod",
                    "cod_amount": 3500,
                    "weight_kg": 22.0,
                    "shipment_size": "bulky",
                    "shipment_type": "heavy",
                }
            ],
        },
    )
    assert eval_resp.status_code == 200
    dec = eval_resp.json()["decisions"][0]
    assert dec["action"] == "CONFIRM_CUSTOMER"
    assert dec["evidence"]["carrier_code"] == "fedex"
    assert "Heavy base-layer load" in dec["evidence"]["vehicle_handling_note"]


def test_unconfirmed_heavy_dispatch_gate_and_vehicle_utilization(guard_env) -> None:
    tc, _ = guard_env
    sup_hdrs = _login(tc, "supervisor.ops", "supervisor123")
    today = get_today()

    # Heavy shipment NOT yet confirmed by customer
    hvy = tc.post(
        "/shipments",
        headers=sup_hdrs,
        json={
            "master_awb": "SLM-HVY-BLK",
            "order_id": "ORD-HVY-BLK",
            "customer_id": "CUST-HVY-1",
            "promised_date": today.isoformat(),
            "shipment_type": "heavy",
            "payment_mode": "cod",
            "cod_amount": 3200,
            "shipment_size": "bulky",
            "weight_kg": 28.0,
            "expected_box_count": 1,
            "carrier_code": "safexpress",
        },
    ).json()
    hvy_sid = hvy["shipment_id"]

    # Medium 20kg extra load to test vehicle capacity exceedance on a bike_ev (45kg limit)
    std_heavy_ish = tc.post(
        "/shipments",
        headers=sup_hdrs,
        json={
            "master_awb": "SLM-WT-20",
            "order_id": "ORD-WT-20",
            "customer_id": "CUST-HVY-1",
            "promised_date": today.isoformat(),
            "shipment_type": "standard",
            "payment_mode": "prepaid",
            "shipment_size": "large",
            "weight_kg": 22.0,
            "expected_box_count": 1,
        },
    ).json()

    tc.post("/batches", headers=sup_hdrs, json={"batch_id": "BATCH-HVY", "vehicle_type": "bike_ev"})
    tc.post("/batches/BATCH-HVY/assign", headers=sup_hdrs, json={"shipment_ids": [hvy_sid, std_heavy_ish["shipment_id"]]})
    tc.post("/batches/BATCH-HVY/scan", headers=sup_hdrs, json={"barcode": "SLM-HVY-BLK-B1"})
    tc.post("/batches/BATCH-HVY/scan", headers=sup_hdrs, json={"barcode": "SLM-WT-20-B1"})

    detail = tc.get("/batches/BATCH-HVY", headers=sup_hdrs).json()
    assert detail["vehicle_type"] == "bike_ev"
    assert detail["loaded_weight_kg"] == 50.0
    assert detail["vehicle_overloaded"] is True
    assert detail["unconfirmed_heavy_count"] == 2
    assert detail["displaced_standard_parcel_estimate"] > 0
    assert detail["can_close"] is False
    assert len(detail["handling_advisories"]) >= 1

    # Attempt closure without customer confirmation -> blocked 409
    blocked_close = tc.post("/batches/BATCH-HVY/close", headers=sup_hdrs, json={})
    assert blocked_close.status_code == 409

    # Upgrade vehicle to mini_truck (1500kg / 95 units) and record customer confirmations via P2.3 signed links
    tc.patch("/batches/BATCH-HVY/manifest", headers=sup_hdrs, json={"vehicle_type": "mini_truck"})
    for sid in (hvy_sid, std_heavy_ish["shipment_id"]):
        link = tc.post("/contacts/confirm-links", headers=sup_hdrs, json={"shipment_id": sid}).json()
        tc.post(f"/contacts/confirm/{link['confirmation_token']}", json={"preference": "accept_early"})

    cleared_detail = tc.get("/batches/BATCH-HVY", headers=sup_hdrs).json()
    assert cleared_detail["vehicle_overloaded"] is False
    assert cleared_detail["unconfirmed_heavy_count"] == 0
    assert cleared_detail["can_close"] is True

    ok_close = tc.post("/batches/BATCH-HVY/close", headers=sup_hdrs, json={})
    assert ok_close.status_code == 200
    assert ok_close.json()["status"] == "closed"


def test_address_change_a_to_b_blocks_dispatch_until_supervisor_resolution(guard_env) -> None:
    tc, _ = guard_env
    sup_hdrs = _login(tc, "supervisor.ops", "supervisor123")
    today = get_today()

    ship = tc.post(
        "/shipments",
        headers=sup_hdrs,
        json={
            "master_awb": "AMZ-ADDR-1",
            "order_id": "ORD-ADDR-1",
            "customer_id": "CUST-HVY-1",
            "promised_date": today.isoformat(),
            "payment_mode": "cod",
            "cod_amount": 990,
            "expected_box_count": 1,
            "carrier_code": "amazon",
        },
    ).json()
    sid = ship["shipment_id"]

    tc.post("/batches", headers=sup_hdrs, json={"batch_id": "BATCH-ADDR"})
    tc.post("/batches/BATCH-ADDR/assign", headers=sup_hdrs, json={"shipment_ids": [sid]})
    tc.post("/batches/BATCH-ADDR/scan", headers=sup_hdrs, json={"barcode": "AMZ-ADDR-1-B1"})

    # Customer submits Address B request before route departs
    link = tc.post("/contacts/confirm-links", headers=sup_hdrs, json={"shipment_id": sid}).json()
    sub = tc.post(
        f"/contacts/confirm/{link['confirmation_token']}",
        json={
            "preference": "change_address",
            "requested_address": "Suite 12, Whitefield Tech Park",
            "requested_pincode": "560066",
        },
    )
    assert sub.status_code == 200, sub.text
    sdata = sub.json()
    assert sdata["recorded_response"] == "address_change"
    assert sdata["address_change_status"] == "pending_reroute"
    assert sdata["decision_engine_action"] == "VERIFY_ADDRESS"
    assert sdata["hard_gate_active"] is True

    # Batch closure MUST hard-block while Address B reroute is unresolved
    b_detail = tc.get("/batches/BATCH-ADDR", headers=sup_hdrs).json()
    assert b_detail["address_change_count"] == 1
    assert b_detail["can_close"] is False
    assert tc.post("/batches/BATCH-ADDR/close", headers=sup_hdrs, json={"force_override": True, "override_reason": "try bypass"}).status_code == 409

    # Supervisor approves Address B reroute -> PIN updated, block clears, batch closes cleanly
    res_addr = tc.post(
        f"/shipments/{sid}/resolve-address",
        headers=sup_hdrs,
        json={"action": "approve_reroute", "reason": "Confirmed same-city PIN 560066 zone with rider"},
    )
    assert res_addr.status_code == 200, res_addr.text
    assert res_addr.json()["customer"]["pincode"] == "560066"
    assert res_addr.json()["address_change_status"] == "verified"

    assert tc.post("/batches/BATCH-ADDR/close", headers=sup_hdrs, json={}).status_code == 200


def test_cross_warehouse_boxes_order_consolidation_and_auto_confirm_links(guard_env) -> None:
    tc, _ = guard_env
    sup_hdrs = _login(tc, "supervisor.ops", "supervisor123")
    today = get_today()

    # Order ORD-CONSOL-3 split into 3 shipments: 2 at HUB-BLR-01, 1 sitting in WAREHOUSE-B
    s1 = tc.post(
        "/shipments",
        headers=sup_hdrs,
        json={
            "master_awb": "EKT-ORD3-1",
            "order_id": "ORD-CONSOL-3",
            "customer_id": "CUST-HVY-1",
            "promised_date": today.isoformat(),
            "expected_box_count": 1,
            "carrier_code": "ekart",
            "current_hub_id": "HUB-BLR-01",
        },
    ).json()
    s2 = tc.post(
        "/shipments",
        headers=sup_hdrs,
        json={
            "master_awb": "EKT-ORD3-2",
            "order_id": "ORD-CONSOL-3",
            "customer_id": "CUST-HVY-1",
            "promised_date": today.isoformat(),
            "expected_box_count": 1,
            "carrier_code": "ekart",
            "current_hub_id": "HUB-BLR-01",
        },
    ).json()
    _s3_other_wh = tc.post(
        "/shipments",
        headers=sup_hdrs,
        json={
            "master_awb": "EKT-ORD3-3",
            "order_id": "ORD-CONSOL-3",
            "customer_id": "CUST-HVY-1",
            "promised_date": (today + timedelta(days=2)).isoformat(),
            "expected_box_count": 1,
            "weight_kg": 18.0,
            "shipment_type": "heavy",
            "shipment_size": "bulky",
            "carrier_code": "ekart",
            "current_hub_id": "WAREHOUSE-B",
        },
    ).json()

    # Decision engine immediately sees 3rd shipment in WAREHOUSE-B -> RESOLVE_PIECES
    flow = tc.get(f"/shipments/{s1['shipment_id']}/decision-flow", headers=sup_hdrs).json()
    assert flow["action"] == "RESOLVE_PIECES"
    assert "CROSS_WAREHOUSE_CONSOLIDATION_PENDING" in flow["reason_codes"]
    assert flow["evidence"]["cross_hub_warehouses"] == ["WAREHOUSE-B"]

    # Batch validation surfaces cross_hub_order_alerts and blocks silent closure
    tc.post("/batches", headers=sup_hdrs, json={"batch_id": "BATCH-CONS"})
    tc.post("/batches/BATCH-CONS/assign", headers=sup_hdrs, json={"shipment_ids": [s1["shipment_id"], s2["shipment_id"]]})
    tc.post("/batches/BATCH-CONS/scan", headers=sup_hdrs, json={"barcode": "EKT-ORD3-1-B1"})
    tc.post("/batches/BATCH-CONS/scan", headers=sup_hdrs, json={"barcode": "EKT-ORD3-2-B1"})

    cons_detail = tc.get("/batches/BATCH-CONS", headers=sup_hdrs).json()
    assert cons_detail["cross_hub_alert_count"] == 2
    assert tc.post("/batches/BATCH-CONS/close", headers=sup_hdrs, json={}).status_code == 409

    # Auto-trigger confirmation links creates links cleanly for heavy unconfirmed shipments without manual per-call setup
    auto_resp = tc.post(
        "/contacts/auto-trigger-links",
        headers=sup_hdrs,
        json={"channel": "whatsapp", "include_heavy": True, "limit": 10},
    )
    assert auto_resp.status_code == 200, auto_resp.text
    assert auto_resp.json()["issued_count"] >= 1

    # Verify ML + RTO feature specs include updated heavy / confirmation / address signals cleanly
    ov = tc.get("/analytics/overview", headers=sup_hdrs).json()
    ml_feats = {f["feature"] for f in ov["model"]["feature_importance"]}
    rto_feats = {f["feature"] for f in ov["rto_model"]["feature_importance"]}
    assert "is_heavy" in ml_feats
    assert "prior_confirm_rate" in ml_feats
    assert "customer_no_response_rate" in rto_feats
    assert "address_change_pending" in rto_feats
