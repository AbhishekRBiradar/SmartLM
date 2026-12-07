"""P2.3: Signed, expiring single-use customer confirmation links and replay-protected webhooks."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException, status
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.clock import get_now, get_today
from app.config import settings
from app.models import (
    Customer,
    CustomerConfirmationToken,
    CustomerContact,
    Shipment,
    WebhookDeliveryReceipt,
)
from app.schemas import CustomerWebhookPayload
from app.services.api_keys import normalize_utc_naive, utc_now_naive
from app.services.audit import record_audit
from app.services.recommendations import evaluate_active_shipments_snapshot, refresh_shipment_recommendation
from app.services.shipment_rules import is_heavy_shipment
from app.services.state_machine import DISPATCHED_STATES, transition_shipment

ALLOWED_CONFIRMATION_CHANNELS: frozenset[str] = frozenset({"whatsapp", "sms", "ivr", "web", "email", "webhook"})

_PREFERENCE_ALIASES: dict[str, str] = {
    "accept_early": "accept_early",
    "accept": "accept_early",
    "accepted": "accept_early",
    "confirm": "accept_early",
    "confirmed": "accept_early",
    "keep_promised": "keep_promised",
    "keep_original": "keep_promised",
    "decline": "keep_promised",
    "declined": "keep_promised",
    "decline_early": "keep_promised",
    "declined_early": "keep_promised",
    "reschedule": "reschedule",
    "rescheduled": "reschedule",
    "alternate_date": "reschedule",
    "another_date": "reschedule",
    "change_address": "change_address",
    "address_change": "change_address",
    "alternate_address": "change_address",
    "update_address": "change_address",
    "different_address": "change_address",
}

HARD_GATE_ACTIONS: frozenset[str] = frozenset(
    {
        "MAINTAIN_HOLD",
        "INSPECT_DAMAGE",
        "RESOLVE_PIECES",
        "VERIFY_ADDRESS",
        "ESCALATE_AGING",
        "HOLD_WEEKEND_B2B",
    }
)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def _sha256_hex(raw: str | bytes) -> str:
    data = raw.encode("utf-8") if isinstance(raw, str) else raw
    return hashlib.sha256(data).hexdigest()


def normalize_customer_preference(raw_pref: str) -> str:
    clean = (raw_pref or "").strip().lower().replace("-", "_").replace(" ", "_")
    canonical = _PREFERENCE_ALIASES.get(clean)
    if not canonical:
        raise HTTPException(
            status_code=400,
            detail="Invalid preference; use accept_early (accept), keep_promised (decline), or reschedule",
        )
    return canonical


def _sign_confirmation_claims(claims: dict) -> str:
    payload_b64 = _b64url_encode(
        json.dumps(claims, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    sig = hmac.new(
        settings.confirmation_signing_key,
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{payload_b64}.{_b64url_encode(sig)}"


def verify_confirmation_token_signature(token: str) -> dict:
    """Verify HMAC signature and claim envelope of a signed confirmation link token."""
    clean = (token or "").strip()
    parts = clean.split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Malformed confirmation link token")

    payload_b64, sig_b64 = parts
    expected_sig = hmac.new(
        settings.confirmation_signing_key,
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).digest()
    try:
        actual_sig = _b64url_decode(sig_b64)
        claims = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid confirmation link token")

    if not hmac.compare_digest(actual_sig, expected_sig) or claims.get("typ") != "cust_confirm":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid confirmation link signature")

    exp_ts = int(claims.get("exp", 0))
    if exp_ts < int(time.time()):
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Confirmation link has expired")
    return claims


def _load_active_token_record(db: Session, token: str) -> tuple[CustomerConfirmationToken, dict]:
    claims = verify_confirmation_token_signature(token)
    jti = claims.get("jti")
    row = (
        db.query(CustomerConfirmationToken)
        .filter(CustomerConfirmationToken.token_id == jti)
        .first()
    )
    if not row:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unknown confirmation link token")

    candidate_hash = _sha256_hex(token.strip())
    if not hmac.compare_digest(candidate_hash, row.token_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Confirmation link hash mismatch")
    if row.revoked_at is not None:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Confirmation link has been revoked")
    if row.used_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Confirmation link has already been used")
    if normalize_utc_naive(row.expires_at) <= utc_now_naive():
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Confirmation link has expired")
    return row, claims


def create_confirmation_link(
    db: Session,
    *,
    shipment_id: str,
    channel: str = "whatsapp",
    actor: str,
    ttl_hours: int | None = None,
    proposed_early_date: date | None = None,
    base_url: str | None = None,
    revoke_previous: bool = False,
) -> dict:
    """Issue a signed, time-limited, single-use confirmation token for a shipment without storing raw token."""
    clean_channel = (channel or "whatsapp").strip().lower()
    if clean_channel not in ALLOWED_CONFIRMATION_CHANNELS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid channel '{channel}'; allowed: {', '.join(sorted(ALLOWED_CONFIRMATION_CHANNELS))}",
        )

    shipment = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer))
        .filter(
            (Shipment.shipment_id == shipment_id.strip())
            | (Shipment.master_awb == shipment_id.strip().upper())
        )
        .first()
    )
    if not shipment:
        raise HTTPException(status_code=404, detail="Shipment not found")
    if shipment.lifecycle_state in DISPATCHED_STATES:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot generate confirmation link for {shipment.master_awb} in state {shipment.lifecycle_state}",
        )

    today = get_today()
    early_date = proposed_early_date or today
    if early_date < today:
        raise HTTPException(status_code=400, detail="proposed_early_date cannot be in the past")

    hours = ttl_hours if ttl_hours is not None else settings.confirmation_token_ttl_hours
    now_utc = utc_now_naive()
    expires_at = now_utc + timedelta(hours=hours)
    now_epoch = int(datetime.now(timezone.utc).timestamp())
    exp_epoch = now_epoch + hours * 3600

    token_id = f"CTK-{uuid4().hex[:10].upper()}"
    allowed_prefs = ["accept_early", "keep_promised", "reschedule", "change_address"]
    raw_token = _sign_confirmation_claims(
        {
            "typ": "cust_confirm",
            "jti": token_id,
            "sid": shipment.shipment_id,
            "awb": shipment.master_awb,
            "ch": clean_channel,
            "iat": now_epoch,
            "exp": exp_epoch,
        }
    )

    if revoke_previous:
        prior_unused = (
            db.query(CustomerConfirmationToken)
            .filter(
                CustomerConfirmationToken.shipment_id == shipment.shipment_id,
                CustomerConfirmationToken.used_at.is_(None),
                CustomerConfirmationToken.revoked_at.is_(None),
            )
            .all()
        )
        for prev in prior_unused:
            prev.revoked_at = now_utc

    token_row = CustomerConfirmationToken(
        token_id=token_id,
        shipment_id=shipment.shipment_id,
        token_hash=_sha256_hex(raw_token),
        channel=clean_channel,
        proposed_early_date=early_date,
        allowed_preferences=allowed_prefs,
        created_by=actor,
        created_at=now_utc,
        expires_at=expires_at,
    )
    db.add(token_row)

    record_audit(
        db,
        actor=actor,
        supervisor_action="CUSTOMER_CONFIRMATION_LINK_ISSUED",
        shipment_id=shipment.shipment_id,
        details={
            "token_id": token_id,
            "channel": clean_channel,
            "proposed_early_date": early_date.isoformat(),
            "expires_at": expires_at.isoformat(),
        },
    )
    db.commit()
    db.refresh(token_row)

    resolved_base = (base_url or settings.public_base_url or "").strip().rstrip("/")
    confirmation_url = f"{resolved_base}/confirm/{raw_token}" if resolved_base else f"/confirm/{raw_token}"

    return {
        "token_id": token_row.token_id,
        "shipment_id": shipment.shipment_id,
        "master_awb": shipment.master_awb,
        "channel": token_row.channel,
        "proposed_early_date": token_row.proposed_early_date,
        "allowed_preferences": allowed_prefs,
        "expires_at": token_row.expires_at,
        "confirmation_token": raw_token,
        "confirmation_url": confirmation_url,
    }


def get_confirmation_prompt(db: Session, token: str) -> dict:
    """Return PII-minimized delivery confirmation options for a valid, unused signed link."""
    token_row, _ = _load_active_token_record(db, token)
    shipment = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer))
        .filter(Shipment.shipment_id == token_row.shipment_id)
        .first()
    )
    if not shipment or not shipment.customer:
        raise HTTPException(status_code=404, detail="Shipment not found")
    if shipment.lifecycle_state in DISPATCHED_STATES:
        raise HTTPException(
            status_code=409,
            detail=f"Shipment {shipment.master_awb} is already in {shipment.lifecycle_state}",
        )

    today = get_today()
    days_early = max(0, (shipment.promised_date - today).days)
    raw_name = (shipment.customer.name or "").strip()
    first_name = raw_name.split()[0] if raw_name else "Customer"
    max_resched = min(shipment.sla_deadline, today + timedelta(days=settings.max_hold_days))
    if max_resched < today:
        max_resched = today

    return {
        "token_id": token_row.token_id,
        "master_awb": shipment.master_awb,
        "customer_first_name": first_name,
        "channel": token_row.channel,
        "hub_arrival_date": shipment.hub_arrival_date,
        "promised_date": shipment.promised_date,
        "days_early": days_early,
        "is_early_arrival": days_early > 0,
        "is_heavy": is_heavy_shipment(shipment),
        "payment_mode": shipment.payment_mode,
        "cod_amount": shipment.cod_amount,
        "lifecycle_state": shipment.lifecycle_state,
        "proposed_early_date": token_row.proposed_early_date or today,
        "max_reschedule_date": max_resched,
        "sla_deadline": shipment.sla_deadline,
        "allowed_preferences": list(
            token_row.allowed_preferences or ["accept_early", "keep_promised", "reschedule", "change_address"]
        ),
        "expires_at": token_row.expires_at,
        "status": "pending",
    }


def apply_customer_confirmation_response(
    db: Session,
    shipment: Shipment,
    *,
    preference: str,
    requested_date: date | None = None,
    requested_address: str | None = None,
    requested_pincode: str | None = None,
    proposed_early_date: date | None = None,
    channel: str,
    actor: str,
    note: str | None = None,
    source: str,
    extra_audit_details: dict | None = None,
) -> dict:
    """Record customer preference or Address A->B request into SmartLM's decision engine without bypassing hard gates."""
    if shipment.lifecycle_state in DISPATCHED_STATES:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot record customer response for {shipment.master_awb} in terminal/dispatched state {shipment.lifecycle_state}",
        )

    clean_pref = normalize_customer_preference(preference)
    clean_channel = (channel or "whatsapp").strip().lower()
    if clean_channel not in ALLOWED_CONFIRMATION_CHANNELS:
        clean_channel = "webhook"

    today = get_today()
    max_hold_limit = today + timedelta(days=settings.max_hold_days)
    hard_locked = shipment.lifecycle_state in {"HELD", "DISPATCH_BLOCKED"}

    clean_req_addr: str | None = None
    clean_req_pin: str | None = None

    if clean_pref == "change_address":
        clean_req_addr = (requested_address or "").strip()
        if len(clean_req_addr) < 5:
            raise HTTPException(
                status_code=400,
                detail="requested_address (at least 5 characters) is required when preference is 'change_address'",
            )
        pin_digits = re.sub(r"\D", "", requested_pincode or "")
        if requested_pincode and len(pin_digits) < 4:
            raise HTTPException(status_code=400, detail="requested_pincode must contain a valid postal/pin code")
        clean_req_pin = pin_digits[:12] if pin_digits else None
        recorded_response = "address_change"
        effective_req_date = requested_date
    elif clean_pref == "reschedule":
        if requested_date is None:
            raise HTTPException(
                status_code=400,
                detail="requested_date is required when preference is 'reschedule'",
            )
        if requested_date < today:
            raise HTTPException(status_code=400, detail="requested_date cannot be in the past")
        recorded_response = "rescheduled"
        effective_req_date = requested_date
    elif clean_pref == "keep_promised":
        recorded_response = "declined_early"
        effective_req_date = requested_date or shipment.promised_date
    else:
        effective_req_date = requested_date or proposed_early_date or today
        if effective_req_date < today:
            raise HTTPException(status_code=400, detail="requested_date cannot be in the past")
        recorded_response = "confirmed"

    contact = CustomerContact(
        contact_id=f"CNT-{uuid4().hex[:10].upper()}",
        shipment_id=shipment.shipment_id,
        contact_time=get_now(),
        channel=clean_channel,
        response=recorded_response,
        requested_date=effective_req_date,
    )
    db.add(contact)
    db.flush()

    note_clean = note.strip() if note and note.strip() else None
    audit_details = {
        "source": source,
        "channel": clean_channel,
        "preference": clean_pref,
        "recorded_response": recorded_response,
        "requested_date": effective_req_date.isoformat() if effective_req_date else None,
        "requested_pincode": clean_req_pin,
        "hard_locked_before": hard_locked,
    }
    if extra_audit_details:
        audit_details.update(extra_audit_details)

    if clean_pref == "change_address":
        orig_pin = (shipment.customer.pincode if shipment.customer else "") or ""
        addr_status = (
            "hub_transfer_required"
            if (clean_req_pin and orig_pin and clean_req_pin[:3] != orig_pin[:3])
            else "pending_reroute"
        )
        shipment.confirmed_delivery_date = None
        shipment.requested_address = clean_req_addr
        shipment.requested_pincode = clean_req_pin
        shipment.address_change_status = addr_status
        audit_details["address_change_status"] = addr_status
        if not hard_locked and shipment.lifecycle_state in {
            "AT_HUB",
            "CUSTOMER_CONFIRMED",
            "CUSTOMER_RESCHEDULED",
        }:
            transition_shipment(
                db,
                shipment,
                "AWAITING_CONFIRMATION",
                actor=actor,
                reason=note_clean
                or f"Customer requested delivery at alternate Address B ({clean_req_pin or 'same PIN'}) via {source}",
                action="CUSTOMER_ADDRESS_CHANGE_REQUESTED",
                details=audit_details,
            )
        else:
            record_audit(
                db,
                actor=actor,
                supervisor_action="CUSTOMER_ADDRESS_CHANGE_REQUESTED",
                shipment_id=shipment.shipment_id,
                override_reason=note_clean
                or f"Customer requested Address B ({clean_req_pin or 'same PIN'}) via {source}",
                details=audit_details,
            )
    elif clean_pref == "accept_early":
        shipment.confirmed_delivery_date = effective_req_date
        if not hard_locked and shipment.lifecycle_state in {"AT_HUB", "AWAITING_CONFIRMATION", "CUSTOMER_RESCHEDULED"}:
            transition_shipment(
                db,
                shipment,
                "CUSTOMER_CONFIRMED",
                actor=actor,
                reason=note_clean or f"Customer accepted early delivery via {source} for {effective_req_date.isoformat()}",
                action="CUSTOMER_CONFIRMATION_RECEIVED",
                details=audit_details,
            )
        else:
            record_audit(
                db,
                actor=actor,
                supervisor_action="CUSTOMER_CONFIRMATION_RECEIVED",
                shipment_id=shipment.shipment_id,
                override_reason=note_clean or f"Customer accepted delivery via {source}; existing hub/safety gate retained",
                details=audit_details,
            )
    elif clean_pref == "keep_promised":
        shipment.confirmed_delivery_date = None
        bounded_hold = min(max(shipment.promised_date, today), max_hold_limit, max(shipment.sla_deadline, today))
        if not hard_locked:
            if bounded_hold > today and shipment.lifecycle_state in {"AT_HUB", "AWAITING_CONFIRMATION", "CUSTOMER_CONFIRMED"}:
                shipment.hold_until = bounded_hold
                transition_shipment(
                    db,
                    shipment,
                    "CUSTOMER_RESCHEDULED",
                    actor=actor,
                    reason=note_clean or f"Customer kept original delivery date ({shipment.promised_date.isoformat()}) via {source}",
                    action="CUSTOMER_CONFIRMATION_RECEIVED",
                    details=audit_details,
                )
            elif shipment.lifecycle_state in {"AT_HUB", "CUSTOMER_CONFIRMED"}:
                transition_shipment(
                    db,
                    shipment,
                    "AWAITING_CONFIRMATION",
                    actor=actor,
                    reason=note_clean or f"Customer declined early delivery via {source}",
                    action="CUSTOMER_CONFIRMATION_RECEIVED",
                    details=audit_details,
                )
            else:
                record_audit(
                    db,
                    actor=actor,
                    supervisor_action="CUSTOMER_CONFIRMATION_RECEIVED",
                    shipment_id=shipment.shipment_id,
                    override_reason=note_clean or f"Customer kept promised date via {source}",
                    details=audit_details,
                )
        else:
            record_audit(
                db,
                actor=actor,
                supervisor_action="CUSTOMER_CONFIRMATION_RECEIVED",
                shipment_id=shipment.shipment_id,
                override_reason=note_clean or f"Customer kept promised date via {source}; existing hold/block retained",
                details=audit_details,
            )
    else:  # reschedule
        shipment.confirmed_delivery_date = None
        exceeds_bounds = effective_req_date > max_hold_limit or effective_req_date > shipment.sla_deadline
        if not hard_locked:
            if exceeds_bounds:
                shipment.hold_until = None
                if shipment.lifecycle_state in {"AT_HUB", "CUSTOMER_CONFIRMED", "CUSTOMER_RESCHEDULED"}:
                    transition_shipment(
                        db,
                        shipment,
                        "AWAITING_CONFIRMATION",
                        actor=actor,
                        reason=note_clean or f"Customer requested {effective_req_date.isoformat()} exceeding SLA/max-hold ceiling via {source}",
                        action="CUSTOMER_CONFIRMATION_RECEIVED",
                        details=audit_details,
                    )
                else:
                    record_audit(
                        db,
                        actor=actor,
                        supervisor_action="CUSTOMER_CONFIRMATION_RECEIVED",
                        shipment_id=shipment.shipment_id,
                        override_reason=note_clean or f"Customer requested {effective_req_date.isoformat()} exceeding SLA/max hold",
                        details=audit_details,
                    )
            else:
                shipment.hold_until = effective_req_date if effective_req_date > today else None
                target_state = "CUSTOMER_CONFIRMED" if effective_req_date == today else "CUSTOMER_RESCHEDULED"
                if effective_req_date == today:
                    shipment.confirmed_delivery_date = today
                if shipment.lifecycle_state != target_state and shipment.lifecycle_state in {
                    "AT_HUB",
                    "AWAITING_CONFIRMATION",
                    "CUSTOMER_CONFIRMED",
                    "CUSTOMER_RESCHEDULED",
                }:
                    transition_shipment(
                        db,
                        shipment,
                        target_state,
                        actor=actor,
                        reason=note_clean or f"Customer rescheduled delivery to {effective_req_date.isoformat()} via {source}",
                        action="CUSTOMER_CONFIRMATION_RECEIVED",
                        details=audit_details,
                    )
                else:
                    record_audit(
                        db,
                        actor=actor,
                        supervisor_action="CUSTOMER_CONFIRMATION_RECEIVED",
                        shipment_id=shipment.shipment_id,
                        override_reason=note_clean or f"Customer rescheduled delivery to {effective_req_date.isoformat()} via {source}",
                        details=audit_details,
                    )
        else:
            record_audit(
                db,
                actor=actor,
                supervisor_action="CUSTOMER_CONFIRMATION_RECEIVED",
                shipment_id=shipment.shipment_id,
                override_reason=note_clean or f"Customer rescheduled to {effective_req_date.isoformat()} via {source}; existing hold/block retained",
                details=audit_details,
            )

    db.flush()
    eval_out = refresh_shipment_recommendation(db, shipment, mode="hybrid")
    hard_gate_active = eval_out["action"] in HARD_GATE_ACTIONS or hard_locked

    if hard_gate_active:
        msg = (
            f"Preference recorded; SmartLM decision engine retains operational gate "
            f"({eval_out['action']}) prior to dispatch authorization."
        )
    elif clean_pref == "change_address":
        msg = (
            f"Address change recorded ({shipment.address_change_status}); "
            f"hub operations notified before route dispatch."
        )
    elif clean_pref == "accept_early":
        msg = "Thank you — your preference is recorded for today's SmartLM dispatch evaluation."
    elif clean_pref == "keep_promised":
        msg = f"Preference recorded — SmartLM scheduled hold toward original date ({shipment.promised_date.isoformat()})."
    else:
        msg = f"Alternate date ({effective_req_date.isoformat()}) recorded for SmartLM review."

    return {
        "status": "recorded",
        "shipment_id": shipment.shipment_id,
        "master_awb": shipment.master_awb,
        "contact_id": contact.contact_id,
        "channel": clean_channel,
        "preference": clean_pref,
        "recorded_response": recorded_response,
        "requested_date": effective_req_date,
        "requested_address": getattr(shipment, "requested_address", None),
        "requested_pincode": getattr(shipment, "requested_pincode", None),
        "address_change_status": getattr(shipment, "address_change_status", "none") or "none",
        "shipment_state": shipment.lifecycle_state,
        "decision_engine_action": eval_out["action"],
        "hard_gate_active": hard_gate_active,
        "message": msg,
    }


def submit_confirmation_link(
    db: Session,
    token: str,
    *,
    preference: str,
    requested_date: date | None = None,
    requested_address: str | None = None,
    requested_pincode: str | None = None,
    note: str | None = None,
) -> dict:
    """Verify single-use signed confirmation link, record preference, and trigger engine evaluation."""
    token_row, _ = _load_active_token_record(db, token)
    shipment = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer))
        .filter(Shipment.shipment_id == token_row.shipment_id)
        .first()
    )
    if not shipment or not shipment.customer:
        raise HTTPException(status_code=404, detail="Shipment not found")

    result = apply_customer_confirmation_response(
        db,
        shipment,
        preference=preference,
        requested_date=requested_date,
        requested_address=requested_address,
        requested_pincode=requested_pincode,
        proposed_early_date=token_row.proposed_early_date,
        channel=token_row.channel,
        actor=f"customer_link:{token_row.token_id}",
        note=note,
        source="confirmation_link",
        extra_audit_details={"token_id": token_row.token_id},
    )

    token_row.used_at = utc_now_naive()
    token_row.response_choice = result["preference"]
    token_row.requested_date = result["requested_date"]
    db.commit()
    return result


def auto_issue_confirmation_links(
    db: Session,
    *,
    channel: str = "whatsapp",
    ttl_hours: int | None = None,
    limit: int = 25,
    include_heavy: bool = True,
    include_high_rto: bool = True,
    include_early: bool = True,
    base_url: str | None = None,
    actor: str = "auto_scheduler",
) -> dict:
    """Automatically generate confirmation links for active unconfirmed heavy, high-RTO, and unconfirmed early shipments."""
    today = get_today()
    now_utc = utc_now_naive()
    snapshots = evaluate_active_shipments_snapshot(db, mode="hybrid")

    active_token_ship_ids = {
        row[0]
        for row in db.query(CustomerConfirmationToken.shipment_id)
        .filter(
            CustomerConfirmationToken.used_at.is_(None),
            CustomerConfirmationToken.revoked_at.is_(None),
            CustomerConfirmationToken.expires_at > now_utc,
        )
        .all()
    }

    issued: list[dict] = []
    skipped = 0
    for s, ev in snapshots:
        if len(issued) >= limit:
            break
        if s.lifecycle_state in {"HELD", "CUSTOMER_CONFIRMED", *DISPATCHED_STATES}:
            skipped += 1
            continue
        if s.shipment_id in active_token_ship_ids:
            skipped += 1
            continue

        heavy_flag = include_heavy and is_heavy_shipment(s)
        high_rto_flag = include_high_rto and ev.get("rto_risk_tier") == "high"
        early_flag = (
            include_early
            and s.promised_date > today
            and s.customer is not None
            and s.customer.accepts_early_delivery == "unknown"
        )
        if not (heavy_flag or high_rto_flag or early_flag) and ev.get("action") != "CONFIRM_CUSTOMER":
            continue

        link = create_confirmation_link(
            db,
            shipment_id=s.shipment_id,
            channel=channel,
            actor=actor,
            ttl_hours=ttl_hours,
            base_url=base_url,
            revoke_previous=False,
        )
        issued.append(link)

    return {
        "issued_count": len(issued),
        "skipped_count": skipped,
        "links": issued,
    }


def verify_and_process_customer_webhook(
    db: Session,
    *,
    raw_body: bytes,
    timestamp_header: str | None,
    delivery_id_header: str | None,
    signature_header: str | None,
) -> dict:
    """Verify HMAC signature + timestamp freshness + unique delivery receipt before parsing or updating SmartLM."""
    ts_str = (timestamp_header or "").strip()
    delivery_id = (delivery_id_header or "").strip()
    sig_str = (signature_header or "").strip()

    if not ts_str or not delivery_id or not sig_str:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing required webhook security headers (X-SmartLM-Timestamp, X-SmartLM-Delivery-Id, X-SmartLM-Signature)",
        )
    if len(delivery_id) > 120:
        raise HTTPException(status_code=400, detail="X-SmartLM-Delivery-Id exceeds maximum length")

    try:
        ts_int = int(ts_str)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid X-SmartLM-Timestamp header")

    now_epoch = int(time.time())
    if abs(now_epoch - ts_int) > settings.webhook_replay_window_seconds:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Webhook timestamp outside anti-replay tolerance window",
        )

    signed_bytes = f"{ts_str}.{delivery_id}.".encode("utf-8") + raw_body
    expected_hex = hmac.new(
        settings.effective_webhook_secret.encode("utf-8"),
        signed_bytes,
        hashlib.sha256,
    ).hexdigest()
    expected_sig = f"sha256={expected_hex}"
    if not hmac.compare_digest(sig_str.lower(), expected_sig):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid webhook HMAC signature",
        )

    existing_receipt = (
        db.query(WebhookDeliveryReceipt)
        .filter(WebhookDeliveryReceipt.delivery_id == delivery_id)
        .first()
    )
    if existing_receipt:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate webhook delivery rejected (replay detected)",
        )

    try:
        parsed_payload = CustomerWebhookPayload.model_validate_json(raw_body)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid webhook JSON payload: {exc.errors()}")

    shipment = None
    if parsed_payload.shipment_id:
        shipment = (
            db.query(Shipment)
            .options(joinedload(Shipment.customer))
            .filter(Shipment.shipment_id == parsed_payload.shipment_id.strip())
            .first()
        )
    elif parsed_payload.master_awb:
        shipment = (
            db.query(Shipment)
            .options(joinedload(Shipment.customer))
            .filter(Shipment.master_awb == parsed_payload.master_awb.strip().upper())
            .first()
        )
    else:
        raise HTTPException(status_code=400, detail="Either master_awb or shipment_id is required")

    if not shipment or not shipment.customer:
        raise HTTPException(status_code=404, detail="Shipment not found")

    receipt = WebhookDeliveryReceipt(
        delivery_id=delivery_id,
        source=parsed_payload.channel or "webhook",
        event_type="customer_response",
        shipment_id=shipment.shipment_id,
        payload_hash=_sha256_hex(raw_body),
        event_timestamp=ts_int,
        received_at=utc_now_naive(),
    )
    db.add(receipt)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate webhook delivery rejected (replay detected)",
        )

    result = apply_customer_confirmation_response(
        db,
        shipment,
        preference=parsed_payload.preference,
        requested_date=parsed_payload.requested_date,
        requested_address=parsed_payload.requested_address,
        requested_pincode=parsed_payload.requested_pincode,
        channel=parsed_payload.channel,
        actor=f"webhook:{delivery_id}"[:120],
        note=parsed_payload.note,
        source="webhook",
        extra_audit_details={
            "delivery_id": delivery_id,
            "external_event_id": parsed_payload.external_event_id,
        },
    )
    db.commit()
    return {
        **result,
        "delivery_id": delivery_id,
        "replay_protected": True,
    }
