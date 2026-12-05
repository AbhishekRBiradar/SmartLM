"""P2.2 tests: scoped M2M X-API-Key auth, hashing, expiration, revocation, rotation, and log hygiene."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import get_db, init_db
from app.main import app
from app.models import Customer, HubOperation, ServiceApiKey
from app.services.api_keys import utc_now_naive


@pytest.fixture()
def api_key_env(tmp_path):
    db_file = tmp_path / "p2_api_keys.db"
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
                customer_id="CUST-P22-1",
                name="Ananya Rao",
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
        yield tc, TestingSession
    app.dependency_overrides.clear()
    test_engine.dispose()


def _login(tc: TestClient, username: str, password: str) -> dict[str, str]:
    resp = tc.post("/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_key(
    tc: TestClient,
    admin_hdrs: dict[str, str],
    *,
    name: str,
    scopes: list[str],
    expires_in_days: int | None = 30,
) -> dict:
    resp = tc.post(
        "/auth/api-keys",
        headers=admin_hdrs,
        json={"name": name, "scopes": scopes, "expires_in_days": expires_in_days},
    )
    assert resp.status_code == 201, resp.text
    assert resp.headers.get("cache-control") == "no-store"
    return resp.json()


def test_api_key_lifecycle_hashing_and_non_leakage(api_key_env, caplog: pytest.LogCaptureFixture) -> None:
    tc, TestingSession = api_key_env
    caplog.set_level(logging.DEBUG)

    adm_hdrs = _login(tc, "admin.ops", "admin123")
    sup_hdrs = _login(tc, "supervisor.ops", "supervisor123")
    scan_hdrs = _login(tc, "scanner.dock", "scanner123")

    # Unauthenticated -> 401; non-admin roles -> 403
    assert tc.get("/auth/api-keys").status_code == 401
    assert tc.get("/auth/api-keys", headers=sup_hdrs).status_code == 403
    assert tc.post(
        "/auth/api-keys",
        headers=scan_hdrs,
        json={"name": "Nope", "scopes": ["evaluate:read"]},
    ).status_code == 403

    # Reject unknown or empty scopes -> 400
    assert (
        tc.post(
            "/auth/api-keys",
            headers=adm_hdrs,
            json={"name": "Bad Scope", "scopes": ["admin:all"]},
        ).status_code
        == 400
    )

    created = _create_key(
        tc,
        adm_hdrs,
        name="WMS Connector",
        scopes=["evaluate:read", "shipments:read"],
    )
    raw_key = created["api_key"]
    key_id = created["key_id"]
    assert raw_key.startswith("slm_")
    assert len(raw_key) >= 40
    assert created["key_prefix"] == raw_key[:16]

    # Database must store ONLY SHA-256 hash + prefix, never plaintext key
    with TestingSession() as db:
        row = db.query(ServiceApiKey).filter(ServiceApiKey.key_id == key_id).one()
        expected_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        assert row.key_hash == expected_hash
        assert row.key_prefix == raw_key[:16]
        assert raw_key not in {
            row.key_id,
            row.name,
            row.key_prefix,
            row.key_hash,
            row.created_by,
        }

    # Listing endpoint never exposes raw key or key_hash
    listed = tc.get("/auth/api-keys", headers=adm_hdrs)
    assert listed.status_code == 200
    listed_json = json.dumps(listed.json())
    assert raw_key not in listed_json
    assert hashlib.sha256(raw_key.encode("utf-8")).hexdigest() not in listed_json
    assert key_id in listed_json

    # An API key itself CANNOT manage or list API keys (403)
    assert tc.get("/auth/api-keys", headers={"X-API-Key": raw_key}).status_code == 403
    assert (
        tc.post(
            "/auth/api-keys",
            headers={"X-API-Key": raw_key},
            json={"name": "Self Escalate", "scopes": ["evaluate:write"]},
        ).status_code
        == 403
    )

    # Bad sentinel key returns 401 and stays out of logs
    sentinel = "slm_live_DO_NOT_LOG_SECRET_999999999"
    bad_resp = tc.post(
        "/integrations/v1/evaluate",
        headers={"X-API-Key": sentinel},
        json={"mode": "hybrid", "persist": False, "shipments": [{"master_awb": "SLM-BAD-1"}]},
    )
    assert bad_resp.status_code == 401
    assert sentinel not in bad_resp.text

    # Audit logs must never contain raw secret or hash
    logs = tc.get("/audit-logs?limit=20", headers=adm_hdrs)
    assert logs.status_code == 200
    logs_blob = json.dumps(logs.json())
    assert raw_key not in logs_blob
    assert hashlib.sha256(raw_key.encode("utf-8")).hexdigest() not in logs_blob
    assert raw_key not in caplog.text
    assert sentinel not in caplog.text


def test_api_key_scopes_authentication_and_audit_attribution(api_key_env) -> None:
    tc, _ = api_key_env
    adm_hdrs = _login(tc, "admin.ops", "admin123")
    sup_hdrs = _login(tc, "supervisor.ops", "supervisor123")

    # Seed one shipment & batch via supervisor for dock scan & hard-hold guard checks
    ship = tc.post(
        "/shipments",
        headers=sup_hdrs,
        json={
            "master_awb": "SLM-M2M-100",
            "order_id": "ORD-M2M-100",
            "customer_id": "CUST-P22-1",
            "promised_date": date(2025, 8, 9).isoformat(),
            "payment_mode": "cod",
            "cod_amount": 1200,
            "expected_box_count": 1,
        },
    ).json()
    sid = ship["shipment_id"]
    tc.post("/batches", headers=sup_hdrs, json={"batch_id": "BATCH-M2M"})
    tc.post("/batches/BATCH-M2M/assign", headers=sup_hdrs, json={"shipment_ids": [sid]})

    # 1. Read-only evaluation key: allowed persist=false + scorecard, denied persist=true/import/outcomes/scan
    eval_ro = _create_key(tc, adm_hdrs, name="TMS Eval ReadOnly", scopes=["evaluate:read"])
    ro_hdrs = {"X-API-Key": eval_ro["api_key"]}

    eval_ok = tc.post(
        "/integrations/v1/evaluate",
        headers=ro_hdrs,
        json={"mode": "hybrid", "persist": False, "shipments": [{"master_awb": "SLM-STATELESS-1"}]},
    )
    assert eval_ok.status_code == 200, eval_ok.text
    assert tc.get("/evaluation/scorecard", headers=ro_hdrs).status_code == 200

    assert (
        tc.post(
            "/integrations/v1/evaluate",
            headers=ro_hdrs,
            json={"mode": "hybrid", "persist": True, "shipments": [{"master_awb": "SLM-PERSIST-DENY"}]},
        ).status_code
        == 403
    )
    assert (
        tc.post(
            "/integrations/sheets/import",
            headers=ro_hdrs,
            json={"filename": "m2m.csv", "csv_text": "Waybill,Order ID\nSLM-X,ORD-X\n"},
        ).status_code
        == 403
    )
    assert (
        tc.post(
            "/integrations/v1/outcomes",
            headers=ro_hdrs,
            json={"outcomes": [{"master_awb": "SLM-M2M-100", "attempt_outcome": "success"}]},
        ).status_code
        == 403
    )
    assert tc.post("/batches/BATCH-M2M/scan", headers=ro_hdrs, json={"barcode": "SLM-M2M-100-B1"}).status_code == 403

    # 2. WMS write key (evaluate:write + sheets:import + outcomes:write): full integration loop + apikey audit actor
    wms_rw = _create_key(
        tc,
        adm_hdrs,
        name="WMS Full Pipeline",
        scopes=["evaluate:write", "sheets:import", "outcomes:write"],
    )
    rw_hdrs = {"X-API-Key": wms_rw["api_key"]}

    persist_ok = tc.post(
        "/integrations/v1/evaluate",
        headers=rw_hdrs,
        json={"mode": "hybrid", "persist": True, "shipments": [{"master_awb": "SLM-M2M-200"}]},
    )
    assert persist_ok.status_code == 200, persist_ok.text

    sheet_ok = tc.post(
        "/integrations/sheets/import",
        headers=rw_hdrs,
        json={
            "filename": "wms_sync.csv",
            "csv_text": "Waybill,Order ID,Client,PIN,Payment Type,COD Amount\nSLM-M2M-201,ORD-201,Asha,560001,COD,900\n",
        },
    )
    assert sheet_ok.status_code == 200, sheet_ok.text

    out_ok = tc.post(
        "/integrations/v1/outcomes",
        headers=rw_hdrs,
        json={
            "outcomes": [
                {"master_awb": "SLM-M2M-200", "attempt_outcome": "success", "terminal_state": "DELIVERED"}
            ]
        },
    )
    assert out_ok.status_code == 200, out_ok.text
    assert out_ok.json()["marked_delivered"] == 1

    # Confirm last_used_at / endpoint & apikey:<key_id> audit attribution without secret exposure
    keys_meta = {k["key_id"]: k for k in tc.get("/auth/api-keys", headers=adm_hdrs).json()}
    assert keys_meta[wms_rw["key_id"]]["last_used_at"] is not None
    assert keys_meta[wms_rw["key_id"]]["last_used_endpoint"] == "POST /integrations/v1/outcomes"

    audit_rows = tc.get("/audit-logs?limit=30", headers=adm_hdrs).json()
    assert any(
        row["actor"].startswith(f"apikey:{wms_rw['key_id']}:") for row in audit_rows
    )

    # 3. Dock scanner key (dock:scan): allowed scan + CV inspect, denied holds/overrides/splits/batch close/keys
    dock_key = _create_key(tc, adm_hdrs, name="Gate 3 Scanner", scopes=["dock:scan"])
    dock_hdrs = {"X-API-Key": dock_key["api_key"]}

    scan_resp = tc.post(
        "/batches/BATCH-M2M/scan",
        headers=dock_hdrs,
        json={"barcode": "SLM-M2M-100-B1"},
    )
    assert scan_resp.status_code == 200, scan_resp.text
    assert scan_resp.json()["scanned_by"].startswith(f"apikey:{dock_key['key_id']}:")
    assert dock_key["api_key"] not in scan_resp.json()["scanned_by"]

    cv_resp = tc.post(
        "/advanced/cv/inspect",
        headers=dock_hdrs,
        json={"shipment_id": sid, "filename": "gate3.png", "simulated_condition": "intact"},
    )
    assert cv_resp.status_code == 201, cv_resp.text
    assert cv_resp.json()["inspector"].startswith(f"apikey:{dock_key['key_id']}:")

    # Scanner key cannot override holds, authorize split dispatch, close batches, or manage keys (403)
    assert (
        tc.post(
            f"/shipments/{sid}/hard-hold",
            headers=dock_hdrs,
            json={"reason": "Attempt scanner hold"},
        ).status_code
        == 403
    )
    assert (
        tc.post(
            f"/shipments/{sid}/split-dispatch",
            headers=dock_hdrs,
            json={"override_reason": "Attempt scanner split"},
        ).status_code
        == 403
    )
    assert tc.post("/batches/BATCH-M2M/close", headers=dock_hdrs, json={}).status_code == 403
    assert tc.get("/shipments", headers=dock_hdrs).status_code == 403


def test_api_key_expiration_revocation_and_rotation(api_key_env) -> None:
    tc, TestingSession = api_key_env
    adm_hdrs = _login(tc, "admin.ops", "admin123")

    # Reject past expiration timestamp at creation
    past_iso = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    past_resp = tc.post(
        "/auth/api-keys",
        headers=adm_hdrs,
        json={"name": "Expired At Birth", "scopes": ["evaluate:read"], "expires_at": past_iso},
    )
    assert past_resp.status_code == 400

    # Immediate rotation (grace_hours=0): old key invalidated immediately, new key works
    k1 = _create_key(tc, adm_hdrs, name="ERP Rotatable", scopes=["evaluate:read", "shipments:read"])
    raw1 = k1["api_key"]
    assert tc.get("/shipments", headers={"X-API-Key": raw1}).status_code == 200

    rot_resp = tc.post(
        f"/auth/api-keys/{k1['key_id']}/rotate",
        headers=adm_hdrs,
        json={"expires_in_days": 60, "grace_hours": 0},
    )
    assert rot_resp.status_code == 200, rot_resp.text
    k2 = rot_resp.json()
    raw2 = k2["api_key"]
    assert raw2 != raw1
    assert k2["rotated_from_key_id"] == k1["key_id"]
    assert k2["scopes"] == k1["scopes"]

    old_after_rot = tc.get("/shipments", headers={"X-API-Key": raw1})
    assert old_after_rot.status_code == 401
    assert "revoked" in old_after_rot.json()["detail"].lower()
    assert tc.get("/shipments", headers={"X-API-Key": raw2}).status_code == 200

    # Grace-window rotation (grace_hours=24): both old and new keys work during overlap
    rot_grace = tc.post(
        f"/auth/api-keys/{k2['key_id']}/rotate",
        headers=adm_hdrs,
        json={"expires_in_days": 90, "grace_hours": 24},
    )
    assert rot_grace.status_code == 200, rot_grace.text
    k3 = rot_grace.json()
    raw3 = k3["api_key"]
    assert tc.get("/shipments", headers={"X-API-Key": raw2}).status_code == 200
    assert tc.get("/shipments", headers={"X-API-Key": raw3}).status_code == 200

    # Revoke k3 explicitly -> immediate 401 and duplicate revoke rejected with 409
    rev_resp = tc.post(
        f"/auth/api-keys/{k3['key_id']}/revoke",
        headers=adm_hdrs,
        json={"reason": "Decommissioned ERP node"},
    )
    assert rev_resp.status_code == 200
    assert rev_resp.json()["is_active"] is False
    assert tc.get("/shipments", headers={"X-API-Key": raw3}).status_code == 401
    assert tc.post(f"/auth/api-keys/{k3['key_id']}/revoke", headers=adm_hdrs, json={}).status_code == 409

    # Simulate natural expiration on k2 -> 401 + cannot rotate expired key (409)
    with TestingSession() as db:
        row2 = db.query(ServiceApiKey).filter(ServiceApiKey.key_id == k2["key_id"]).one()
        row2.expires_at = utc_now_naive() - timedelta(minutes=2)
        db.commit()

    exp_check = tc.get("/shipments", headers={"X-API-Key": raw2})
    assert exp_check.status_code == 401
    assert "expired" in exp_check.json()["detail"].lower()
    assert tc.post(f"/auth/api-keys/{k2['key_id']}/rotate", headers=adm_hdrs, json={}).status_code == 409
