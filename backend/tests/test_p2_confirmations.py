"""P2.3 tests: signed single-use customer confirmation links, replay-protected webhooks, and hard-gate preservation."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.clock import get_today
from app.config import settings
from app.database import get_db, init_db
from app.main import app
from app.models import (
    Customer,
    CustomerConfirmationToken,
    CustomerContact,
    HubOperation,
    WebhookDeliveryReceipt,
)
from app.services.api_keys import utc_now_naive
from app.services.confirmations import _sign_confirmation_claims


@pytest.fixture()
def p23_env(tmp_path):
    db_file = tmp_path / "p2_confirmations.db"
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
                customer_id="CUST-P23-B2C",
                name="Priya Deshmukh",
                customer_type="B2C",
                pincode="560001",
                address_type="residential",
                receiving_days=[0, 1, 2, 3, 4, 5, 6],
                accepts_early_delivery="unknown",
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


def _create_early_heavy_shipment(tc: TestClient, sup_hdrs: dict[str, str], *, awb: str, boxes: int = 1) -> dict:
    today = get_today()
    resp = tc.post(
        "/shipments",
        headers=sup_hdrs,
        json={
            "master_awb": awb,
            "order_id": f"ORD-{awb}",
            "customer_id": "CUST-P23-B2C",
            "promised_date": (today + timedelta(days=3)).isoformat(),
            "hub_arrival_date": today.isoformat(),
            "sla_deadline": (today + timedelta(days=4)).isoformat(),
            "shipment_type": "heavy",
            "payment_mode": "cod",
            "cod_amount": 4200,
            "order_value": 14800,
            "shipment_size": "bulky",
            "weight_kg": 26.5,
            "expected_box_count": boxes,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _sign_webhook(body_bytes: bytes, *, ts: int, delivery_id: str, secret: str | None = None) -> dict[str, str]:
    key = (secret or settings.effective_webhook_secret).encode("utf-8")
    signed = f"{ts}.{delivery_id}.".encode("utf-8") + body_bytes
    sig = hmac.new(key, signed, hashlib.sha256).hexdigest()
    return {
        "Content-Type": "application/json",
        "X-SmartLM-Timestamp": str(ts),
        "X-SmartLM-Delivery-Id": delivery_id,
        "X-SmartLM-Signature": f"sha256={sig}",
    }


def test_confirmation_link_issuance_security_and_pii_minimization(p23_env) -> None:
    tc, TestingSession = p23_env
    adm_hdrs = _login(tc, "admin.ops", "admin123")
    sup_hdrs = _login(tc, "supervisor.ops", "supervisor123")
    scan_hdrs = _login(tc, "scanner.dock", "scanner123")

    ship = _create_early_heavy_shipment(tc, sup_hdrs, awb="SLM-HEAVY-2041")
    sid = ship["shipment_id"]

    # Scanner role cannot issue confirmation links (403)
    assert (
        tc.post("/contacts/confirm-links", headers=scan_hdrs, json={"shipment_id": sid}).status_code
        == 403
    )

    # Scoped M2M key with confirmations:write CAN issue signed confirmation links
    m2m_key = tc.post(
        "/auth/api-keys",
        headers=adm_hdrs,
        json={"name": "Notif Bot", "scopes": ["confirmations:write"]},
    ).json()
    issued = tc.post(
        "/contacts/confirm-links",
        headers={"X-API-Key": m2m_key["api_key"]},
        json={"shipment_id": sid, "channel": "whatsapp", "base_url": "https://hub.smartlm.test"},
    )
    assert issued.status_code == 201, issued.text
    assert issued.headers.get("cache-control") == "no-store"
    link_data = issued.json()
    raw_token = link_data["confirmation_token"]
    token_id = link_data["token_id"]
    assert link_data["confirmation_url"] == f"https://hub.smartlm.test/confirm/{raw_token}"

    # Database and audit logs must store SHA-256 hash only, never raw confirmation token
    with TestingSession() as db:
        row = db.query(CustomerConfirmationToken).filter(CustomerConfirmationToken.token_id == token_id).one()
        assert row.token_hash == hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        assert row.token_hash != raw_token

    logs_blob = json.dumps(tc.get("/audit-logs?limit=20", headers=adm_hdrs).json())
    assert raw_token not in logs_blob

    # Public GET preview returns PII-minimized info only
    preview = tc.get(f"/contacts/confirm/{raw_token}")
    assert preview.status_code == 200, preview.text
    pdata = preview.json()
    assert pdata["master_awb"] == "SLM-HEAVY-2041"
    assert pdata["customer_first_name"] == "Priya"
    assert "Deshmukh" not in json.dumps(pdata)
    assert "560001" not in json.dumps(pdata)
    assert pdata["is_early_arrival"] is True
    assert pdata["is_heavy"] is True
    assert pdata["allowed_preferences"] == ["accept_early", "keep_promised", "reschedule", "change_address"]

    # Tampered token rejected -> 401
    tampered = raw_token[:-4] + ("abcd" if not raw_token.endswith("abcd") else "wxyz")
    assert tc.get(f"/contacts/confirm/{tampered}").status_code == 401
    assert tc.post(f"/contacts/confirm/{tampered}", json={"preference": "accept_early"}).status_code == 401

    # Expired signature envelope rejected -> 410 Gone
    expired_sig_token = _sign_confirmation_claims(
        {
            "typ": "cust_confirm",
            "jti": token_id,
            "sid": sid,
            "awb": "SLM-HEAVY-2041",
            "iat": int(time.time()) - 7200,
            "exp": int(time.time()) - 60,
        }
    )
    assert tc.get(f"/contacts/confirm/{expired_sig_token}").status_code == 410

    # DB expiration also returns 410 Gone
    second_link = tc.post("/contacts/confirm-links", headers=sup_hdrs, json={"shipment_id": sid}).json()
    with TestingSession() as db:
        exp_row = (
            db.query(CustomerConfirmationToken)
            .filter(CustomerConfirmationToken.token_id == second_link["token_id"])
            .one()
        )
        exp_row.expires_at = utc_now_naive() - timedelta(seconds=10)
        db.commit()
    assert tc.get(f"/contacts/confirm/{second_link['confirmation_token']}").status_code == 410

    # Submit once -> 200; replay same single-use link -> 409 Conflict
    sub1 = tc.post(f"/contacts/confirm/{raw_token}", json={"preference": "accept_early"})
    assert sub1.status_code == 200, sub1.text
    assert tc.get(f"/contacts/confirm/{raw_token}").status_code == 409
    assert tc.post(f"/contacts/confirm/{raw_token}", json={"preference": "keep_promised"}).status_code == 409


def test_customer_preferences_update_decision_engine_and_respect_hard_gates(p23_env) -> None:
    tc, _ = p23_env
    sup_hdrs = _login(tc, "supervisor.ops", "supervisor123")
    today = get_today()

    # 1. Accept early delivery updates decision engine from CONFIRM_CUSTOMER -> DISPATCH_TODAY (NOT auto-DISPATCHED)
    s1 = _create_early_heavy_shipment(tc, sup_hdrs, awb="SLM-LINK-ACCEPT")
    flow_before = tc.get(f"/shipments/{s1['shipment_id']}/decision-flow", headers=sup_hdrs).json()
    assert flow_before["action"] == "CONFIRM_CUSTOMER"

    link1 = tc.post("/contacts/confirm-links", headers=sup_hdrs, json={"shipment_id": s1["shipment_id"]}).json()
    res1 = tc.post(f"/contacts/confirm/{link1['confirmation_token']}", json={"preference": "accept_early"}).json()
    assert res1["recorded_response"] == "confirmed"
    assert res1["shipment_state"] == "CUSTOMER_CONFIRMED"  # Input state, never auto-DISPATCHED / READY_FOR_DISPATCH
    assert res1["decision_engine_action"] == "DISPATCH_TODAY"
    assert res1["hard_gate_active"] is False

    # 2. Keep original date (decline early) puts parcel into CUSTOMER_RESCHEDULED + HOLD_EARLY toward promised_date
    link2 = tc.post("/contacts/confirm-links", headers=sup_hdrs, json={"shipment_id": s1["shipment_id"]}).json()
    res2 = tc.post(f"/contacts/confirm/{link2['confirmation_token']}", json={"preference": "keep_promised"}).json()
    assert res2["recorded_response"] == "declined_early"
    assert res2["shipment_state"] == "CUSTOMER_RESCHEDULED"
    assert res2["decision_engine_action"] == "HOLD_EARLY"

    # 3. Alternate date within SLA updates hold_until; alternate date exceeding SLA triggers supervisor gate (not auto-hold past SLA)
    alt_valid = (today + timedelta(days=2)).isoformat()
    link3 = tc.post("/contacts/confirm-links", headers=sup_hdrs, json={"shipment_id": s1["shipment_id"]}).json()
    assert tc.post(f"/contacts/confirm/{link3['confirmation_token']}", json={"preference": "reschedule"}).status_code == 400
    assert (
        tc.post(
            f"/contacts/confirm/{link3['confirmation_token']}",
            json={"preference": "reschedule", "requested_date": (today - timedelta(days=1)).isoformat()},
        ).status_code
        == 400
    )
    res3 = tc.post(
        f"/contacts/confirm/{link3['confirmation_token']}",
        json={"preference": "reschedule", "requested_date": alt_valid},
    ).json()
    assert res3["recorded_response"] == "rescheduled"
    assert res3["requested_date"] == alt_valid
    assert res3["decision_engine_action"] == "HOLD_EARLY"

    far_future = (today + timedelta(days=12)).isoformat()
    link4 = tc.post("/contacts/confirm-links", headers=sup_hdrs, json={"shipment_id": s1["shipment_id"]}).json()
    res4 = tc.post(
        f"/contacts/confirm/{link4['confirmation_token']}",
        json={"preference": "reschedule", "requested_date": far_future},
    ).json()
    assert res4["recorded_response"] == "rescheduled"
    assert res4["requested_date"] == far_future
    assert res4["shipment_state"] == "AWAITING_CONFIRMATION"
    assert res4["decision_engine_action"] == "CONFIRM_CUSTOMER"

    # Verify full contact history recorded chronologically
    contacts = tc.get(f"/contacts?shipment_id={s1['shipment_id']}", headers=sup_hdrs).json()
    assert len(contacts) == 4

    # 4. Customer confirmation NEVER bypasses Hard Hold, CV damage, or Incomplete MPS box gates!
    # 4a) CV Damaged Hold shipment:
    s_dmg = _create_early_heavy_shipment(tc, sup_hdrs, awb="SLM-DMG-GATE")
    cv_resp = tc.post(
        "/advanced/cv/inspect",
        headers=sup_hdrs,
        json={"shipment_id": s_dmg["shipment_id"], "simulated_condition": "damaged", "auto_hold_if_damaged": True},
    )
    assert cv_resp.status_code == 201
    assert cv_resp.json()["resulting_state"] == "HELD"

    dmg_link = tc.post("/contacts/confirm-links", headers=sup_hdrs, json={"shipment_id": s_dmg["shipment_id"]}).json()
    dmg_submit = tc.post(f"/contacts/confirm/{dmg_link['confirmation_token']}", json={"preference": "accept_early"}).json()
    assert dmg_submit["recorded_response"] == "confirmed"
    assert dmg_submit["shipment_state"] == "HELD"
    assert dmg_submit["decision_engine_action"] in {"MAINTAIN_HOLD", "INSPECT_DAMAGE"}
    assert dmg_submit["hard_gate_active"] is True

    # 4b) Incomplete Multi-Piece (MPS) shipment assigned to batch:
    s_mps = _create_early_heavy_shipment(tc, sup_hdrs, awb="SLM-MPS-GATE", boxes=2)
    tc.post("/batches", headers=sup_hdrs, json={"batch_id": "BATCH-P23"})
    tc.post("/batches/BATCH-P23/assign", headers=sup_hdrs, json={"shipment_ids": [s_mps["shipment_id"]]})
    tc.post("/batches/BATCH-P23/scan", headers=sup_hdrs, json={"barcode": "SLM-MPS-GATE-B1"})

    mps_link = tc.post("/contacts/confirm-links", headers=sup_hdrs, json={"shipment_id": s_mps["shipment_id"]}).json()
    mps_submit = tc.post(f"/contacts/confirm/{mps_link['confirmation_token']}", json={"preference": "accept_early"}).json()
    assert mps_submit["recorded_response"] == "confirmed"
    assert mps_submit["decision_engine_action"] == "RESOLVE_PIECES"
    assert mps_submit["hard_gate_active"] is True


def test_webhook_verification_replay_protection_and_history_recording(p23_env) -> None:
    tc, TestingSession = p23_env
    sup_hdrs = _login(tc, "supervisor.ops", "supervisor123")
    ship = _create_early_heavy_shipment(tc, sup_hdrs, awb="SLM-HOOK-300")
    sid = ship["shipment_id"]
    now_ts = int(time.time())

    payload_dict = {
        "master_awb": "SLM-HOOK-300",
        "channel": "whatsapp",
        "preference": "accept_early",
        "note": "WhatsApp quick-reply button pressed",
        "external_event_id": "wa-evt-8812",
    }
    raw_body = json.dumps(payload_dict, separators=(",", ":")).encode("utf-8")

    # Missing security headers -> 401
    assert tc.post("/integrations/v1/webhooks/customer-response", content=raw_body).status_code == 401

    # Expired timestamp outside replay tolerance window -> 401
    stale_ts = now_ts - 900
    assert (
        tc.post(
            "/integrations/v1/webhooks/customer-response",
            content=raw_body,
            headers=_sign_webhook(raw_body, ts=stale_ts, delivery_id="deliv-stale-1"),
        ).status_code
        == 401
    )

    # Wrong HMAC signature -> 401 (no receipt or contact written)
    assert (
        tc.post(
            "/integrations/v1/webhooks/customer-response",
            content=raw_body,
            headers=_sign_webhook(raw_body, ts=now_ts, delivery_id="deliv-bad-sig", secret="wrong-webhook-secret"),
        ).status_code
        == 401
    )
    with TestingSession() as db:
        assert db.query(WebhookDeliveryReceipt).count() == 0
        assert db.query(CustomerContact).filter(CustomerContact.shipment_id == sid).count() == 0

    # Valid signed webhook -> 200, creates receipt, records contact + audit log, updates engine
    good_hdrs = _sign_webhook(raw_body, ts=now_ts, delivery_id="deliv-valid-101")
    ok_resp = tc.post("/integrations/v1/webhooks/customer-response", content=raw_body, headers=good_hdrs)
    assert ok_resp.status_code == 200, ok_resp.text
    ok_data = ok_resp.json()
    assert ok_data["delivery_id"] == "deliv-valid-101"
    assert ok_data["replay_protected"] is True
    assert ok_data["recorded_response"] == "confirmed"
    assert ok_data["shipment_state"] == "CUSTOMER_CONFIRMED"
    assert ok_data["decision_engine_action"] == "DISPATCH_TODAY"

    # Replaying identical delivery_id -> 409 Conflict (replay rejected, no duplicate CustomerContact)
    replay_resp = tc.post("/integrations/v1/webhooks/customer-response", content=raw_body, headers=good_hdrs)
    assert replay_resp.status_code == 409
    assert "replay" in replay_resp.json()["detail"].lower()

    with TestingSession() as db:
        assert db.query(WebhookDeliveryReceipt).filter(WebhookDeliveryReceipt.delivery_id == "deliv-valid-101").count() == 1
        assert db.query(CustomerContact).filter(CustomerContact.shipment_id == sid).count() == 1
