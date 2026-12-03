import random
from datetime import date, timedelta
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy.orm import Session, joinedload
from app.clock import get_now, get_today
from app.config import settings
from app.models import Customer, CustomerContact, Shipment
from app.services.audit import record_audit
from app.services.dispatch import apply_hard_hold
from app.services.shipment_rules import effective_receiving_days, is_business_customer, is_heavy_shipment
from app.services.state_machine import ACTIVE_HUB_STATES, DISPATCHED_STATES, transition_shipment

VALID_CHANNELS = {"whatsapp", "ivr", "sms"}
VALID_RESPONSES = {"confirmed", "rescheduled", "declined_early", "no_response"}


def _next_valid_day(receiving_days: list[int], start: date, max_days: int) -> date:
    if not receiving_days:
        return start + timedelta(days=1)
    for offset in range(1, max_days + 1):
        candidate = start + timedelta(days=offset)
        if candidate.weekday() in receiving_days:
            return candidate
    return start + timedelta(days=1)


def _choose_simulated_response(
    shipment: Shipment,
    customer: Customer,
    today: date,
    existing_count: int,
) -> tuple[str, date | None]:
    rec_days = effective_receiving_days(customer)
    days_early = max(0, (shipment.promised_date - today).days)
    seed_val = f"{shipment.shipment_id}:{existing_count}:{settings.random_seed}"
    rng = random.Random(seed_val)

    # Operational rules from persona, B2B/B2BC/B2BR/B2BRC & heavy shipment policy
    if today.weekday() not in rec_days:
        return "rescheduled", _next_valid_day(rec_days, today, settings.max_hold_days)

    if days_early > 0 and customer.accepts_early_delivery == "no":
        return "declined_early", min(shipment.promised_date, today + timedelta(days=settings.max_hold_days))

    heavy = is_heavy_shipment(shipment)
    if heavy and not bool(getattr(customer, "accepts_heavy_deliveries", True)):
        return "rescheduled", _next_valid_day(rec_days, today, settings.max_hold_days)

    persona = (customer.persona or "").lower()
    if persona in {"reliable_home", "early_accepter", "b2b_open_sunday", "b2brc_regional_hub"}:
        choice = rng.choices(["confirmed", "rescheduled", "no_response"], [0.80, 0.12, 0.08])[0]
    elif persona in {"b2br_retail_shop", "b2bc_corporate_dock"} or is_business_customer(customer):
        probs = [0.55, 0.30, 0.15] if heavy else [0.72, 0.18, 0.10]
        choice = rng.choices(["confirmed", "rescheduled", "no_response"], probs)[0]
    elif persona == "cod_refuser" and shipment.payment_mode == "cod":
        choice = rng.choices(["no_response", "rescheduled", "confirmed"], [0.45, 0.35, 0.20])[0]
    elif persona in {"working_professional", "frequently_absent"}:
        choice = rng.choices(["confirmed", "rescheduled", "no_response"], [0.45, 0.35, 0.20])[0]
    else:
        choice = rng.choices(["confirmed", "rescheduled", "no_response"], [0.65, 0.20, 0.15])[0]

    if choice == "confirmed":
        return "confirmed", today if days_early == 0 or customer.accepts_early_delivery == "yes" else shipment.promised_date
    if choice == "rescheduled":
        return "rescheduled", _next_valid_day(rec_days, today, settings.max_hold_days)
    return "no_response", None


def simulate_customer_contact(
    db: Session,
    shipment: Shipment,
    *,
    channel: str = "whatsapp",
    actor: str = "customer_sim",
    forced_response: str | None = None,
    requested_date: date | None = None,
) -> CustomerContact:
    """Simulate customer outreach via WhatsApp/IVR/SMS and enforce resulting state transitions."""
    clean_channel = channel.strip().lower()
    if clean_channel not in VALID_CHANNELS:
        raise HTTPException(status_code=400, detail=f"Invalid channel '{channel}'; use whatsapp, ivr, or sms")
    if shipment.lifecycle_state in DISPATCHED_STATES:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot contact customer for {shipment.master_awb} in state {shipment.lifecycle_state}",
        )

    customer = shipment.customer or db.query(Customer).filter(Customer.customer_id == shipment.customer_id).first()
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found")

    today = get_today()
    existing_count = db.query(CustomerContact).filter(CustomerContact.shipment_id == shipment.shipment_id).count()

    if forced_response:
        response = forced_response.strip().lower()
        if response not in VALID_RESPONSES:
            raise HTTPException(status_code=400, detail=f"Invalid response '{response}'")
        if requested_date is not None:
            req_date = requested_date
        elif response == "confirmed":
            req_date = today
        elif response in {"rescheduled", "declined_early"}:
            rec_days = customer.receiving_days if isinstance(customer.receiving_days, list) else [0, 1, 2, 3, 4, 5, 6]
            req_date = _next_valid_day(rec_days, today, settings.max_hold_days)
        else:
            req_date = None
    else:
        response, req_date = _choose_simulated_response(shipment, customer, today, existing_count)

    contact = CustomerContact(
        contact_id=f"CNT-{uuid4().hex[:10].upper()}",
        shipment_id=shipment.shipment_id,
        contact_time=get_now(),
        channel=clean_channel,
        response=response,
        requested_date=req_date,
    )
    db.add(contact)
    db.flush()

    if response == "confirmed":
        shipment.confirmed_delivery_date = req_date or today
        if shipment.lifecycle_state in {"AT_HUB", "AWAITING_CONFIRMATION", "CUSTOMER_RESCHEDULED", "HELD"}:
            transition_shipment(
                db,
                shipment,
                "CUSTOMER_CONFIRMED",
                actor=actor,
                reason=f"Customer confirmed via {clean_channel} for {shipment.confirmed_delivery_date}",
                action="CUSTOMER_CONTACT_SIMULATED",
                details={"channel": clean_channel, "response": response},
            )
        else:
            record_audit(
                db,
                actor=actor,
                supervisor_action="CUSTOMER_CONTACT_SIMULATED",
                shipment_id=shipment.shipment_id,
                override_reason=f"Customer confirmed via {clean_channel}",
                details={"channel": clean_channel, "response": response},
            )
    elif response == "rescheduled":
        shipment.hold_until = req_date
        if shipment.lifecycle_state in {"AT_HUB", "AWAITING_CONFIRMATION", "CUSTOMER_CONFIRMED", "HELD"}:
            transition_shipment(
                db,
                shipment,
                "CUSTOMER_RESCHEDULED",
                actor=actor,
                reason=f"Customer rescheduled via {clean_channel} to {req_date}",
                action="CUSTOMER_CONTACT_SIMULATED",
                details={"channel": clean_channel, "response": response, "requested_date": req_date.isoformat() if req_date else None},
            )
        else:
            record_audit(
                db,
                actor=actor,
                supervisor_action="CUSTOMER_CONTACT_SIMULATED",
                shipment_id=shipment.shipment_id,
                override_reason=f"Customer rescheduled to {req_date}",
                details={"channel": clean_channel, "response": response},
            )
    elif response == "declined_early":
        target_hold = req_date or min(shipment.promised_date, today + timedelta(days=settings.max_hold_days))
        apply_hard_hold(
            db,
            shipment,
            actor=actor,
            reason=f"Customer declined early delivery via {clean_channel}",
            hold_until=min(max(target_hold, today), today + timedelta(days=settings.max_hold_days)),
        )
    else:
        if shipment.lifecycle_state == "AT_HUB":
            transition_shipment(
                db,
                shipment,
                "AWAITING_CONFIRMATION",
                actor=actor,
                reason=f"No response on {clean_channel} outreach",
                action="CUSTOMER_CONTACT_SIMULATED",
                details={"channel": clean_channel, "response": response},
            )
        else:
            record_audit(
                db,
                actor=actor,
                supervisor_action="CUSTOMER_CONTACT_SIMULATED",
                shipment_id=shipment.shipment_id,
                override_reason=f"No response on {clean_channel} outreach",
                details={"channel": clean_channel, "response": response},
            )

    db.commit()
    db.refresh(contact)
    return contact


def simulate_batch_contacts(
    db: Session,
    *,
    channel: str = "whatsapp",
    actor: str = "customer_sim",
    limit: int = 15,
) -> list[CustomerContact]:
    """Simulate outreach for unconfirmed active hub shipments (early, COD, or awaiting confirmation)."""
    targets = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer))
        .filter(
            Shipment.lifecycle_state.in_(["AT_HUB", "AWAITING_CONFIRMATION", "DISPATCH_BLOCKED"]),
        )
        .order_by(Shipment.promised_date.asc(), Shipment.shipment_id.asc())
        .limit(limit)
        .all()
    )
    results: list[CustomerContact] = []
    for s in targets:
        if s.lifecycle_state in ACTIVE_HUB_STATES and s.lifecycle_state not in DISPATCHED_STATES:
            results.append(simulate_customer_contact(db, s, channel=channel, actor=actor))
    return results


def list_contacts(
    db: Session,
    *,
    shipment_id: str | None = None,
    channel: str | None = None,
    response: str | None = None,
    limit: int = 100,
) -> list[dict]:
    """List customer contact history joined with shipment Master AWB & customer info."""
    q = (
        db.query(CustomerContact, Shipment)
        .join(Shipment, CustomerContact.shipment_id == Shipment.shipment_id)
        .options(joinedload(Shipment.customer))
    )
    if shipment_id:
        q = q.filter(CustomerContact.shipment_id == shipment_id)
    if channel:
        q = q.filter(CustomerContact.channel == channel.strip().lower())
    if response:
        q = q.filter(CustomerContact.response == response.strip().lower())

    rows = (
        q.order_by(CustomerContact.contact_time.desc(), CustomerContact.contact_id.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "contact_id": c.contact_id,
            "shipment_id": c.shipment_id,
            "master_awb": s.master_awb,
            "customer_name": s.customer.name if s.customer else "",
            "lifecycle_state": s.lifecycle_state,
            "contact_time": c.contact_time,
            "channel": c.channel,
            "response": c.response,
            "requested_date": c.requested_date,
        }
        for c, s in rows
    ]
