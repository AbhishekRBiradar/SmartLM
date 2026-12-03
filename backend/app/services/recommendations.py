from datetime import date, timedelta
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy.orm import Session, joinedload
from app.clock import get_now, get_today
from app.config import settings
from app.models import CustomerContact, HubOperation, Recommendation, Shipment
from app.services.aging import evaluate_shipment_aging
from app.services.audit import record_audit
from app.services.dispatch import apply_hard_hold, release_hard_hold
from app.services.ml_predictor import get_delivery_model, predict_delivery_probability
from app.services.shipment_queries import get_scanned_counts_map
from app.services.state_machine import ACTIVE_HUB_STATES, DISPATCHED_STATES, transition_shipment


def _next_receiving_date(receiving_days: list[int], start: date, max_days: int) -> date | None:
    if not receiving_days:
        return None
    for offset in range(1, max_days + 1):
        candidate = start + timedelta(days=offset)
        if candidate.weekday() in receiving_days:
            return candidate
    return None


def _compute_aging_category(hub_age: int, sla_deadline: date, today: date) -> str:
    if hub_age >= settings.max_hold_days or today > sla_deadline:
        return "critical"
    if hub_age >= 3:
        return "warning"
    if hub_age >= 1:
        return "watch"
    return "none"


def _compute_urgency(hub_age: int, sla_deadline: date, today: date, days_early: int, state: str, cod: bool) -> str:
    if today >= sla_deadline or hub_age >= settings.max_hold_days:
        return "critical"
    if hub_age >= 3 or (sla_deadline - today).days <= 1 or state == "DISPATCH_BLOCKED":
        return "high"
    if days_early > 0 or cod:
        return "medium"
    return "low"


def score_active_shipments(db: Session, *, actor: str = "decision_engine") -> list[Recommendation]:
    """Run hybrid ML + operational rule scoring across all active hub shipments."""
    today = get_today()
    now = get_now()
    model = get_delivery_model(db)

    shipments = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer))
        .filter(Shipment.lifecycle_state.in_(ACTIVE_HUB_STATES))
        .order_by(Shipment.promised_date.asc(), Shipment.shipment_id.asc())
        .all()
    )
    if not shipments:
        return []

    shipment_ids = [s.shipment_id for s in shipments]
    scanned_map = get_scanned_counts_map(db, shipment_ids)

    # Fetch latest contact per shipment
    contacts = (
        db.query(CustomerContact)
        .filter(CustomerContact.shipment_id.in_(shipment_ids))
        .order_by(CustomerContact.contact_time.desc())
        .all()
    )
    latest_contact: dict[str, CustomerContact] = {}
    for c in contacts:
        if c.shipment_id not in latest_contact:
            latest_contact[c.shipment_id] = c

    hub = db.query(HubOperation).first()
    size_units = {"small": 1, "medium": 2, "large": 4, "bulky": 7}
    occupied = sum(size_units.get(s.shipment_size, 1) for s in shipments)
    occupancy_ratio = (occupied / hub.max_capacity_units) if hub and hub.max_capacity_units else 0.0
    congested = occupancy_ratio >= settings.congestion_threshold

    # Expire older pending recommendations for active shipments before storing fresh batch
    db.query(Recommendation).filter(
        Recommendation.shipment_id.in_(shipment_ids),
        Recommendation.status == "pending",
    ).delete(synchronize_session=False)

    created: list[Recommendation] = []
    max_hold_date = today + timedelta(days=settings.max_hold_days)

    for s in shipments:
        c = s.customer
        rec_days = c.receiving_days if isinstance(c.receiving_days, list) else [0, 1, 2, 3, 4, 5, 6]
        scanned = scanned_map.get(s.shipment_id, 0)
        aging = evaluate_shipment_aging(s, today)
        hub_age = aging["hub_age_days"]
        days_early = max(0, (s.promised_date - today).days)
        prob = predict_delivery_probability(model, s, c, today)
        contact = latest_contact.get(s.shipment_id)
        aging_cat = aging["aging_category"]
        urgency = _compute_urgency(hub_age, s.sla_deadline, today, days_early, s.lifecycle_state, s.payment_mode == "cod")

        reasons: list[str] = []
        hold_until: date | None = None
        action = "DISPATCH_TODAY"

        incomplete_pieces = scanned < s.expected_box_count and not s.split_authorized
        multi_partial_or_batched = incomplete_pieces and (
            s.dispatch_batch_id is not None or (s.expected_box_count > 1 and scanned > 0) or s.lifecycle_state == "DISPATCH_BLOCKED"
        )

        if s.lifecycle_state == "HELD" and s.hold_until and s.hold_until > today and hub_age < settings.max_hold_days:
            action = "MAINTAIN_HOLD"
            hold_until = s.hold_until
            reasons.append("CURRENTLY_ON_HARD_HOLD")
        elif hub_age >= settings.max_hold_days or today > s.sla_deadline:
            action = "ESCALATE_AGING"
            if hub_age >= settings.max_hold_days:
                reasons.append(f"AGED_{hub_age}D_EXCEEDS_MAX_HOLD")
            if today > s.sla_deadline:
                reasons.append(f"PAST_SLA_{(today - s.sla_deadline).days}D")
        elif multi_partial_or_batched:
            action = "RESOLVE_PIECES"
            reasons.append(f"MISSING_PIECES_{scanned}_OF_{s.expected_box_count}")
            if s.dispatch_batch_id:
                reasons.append(f"BLOCKING_{s.dispatch_batch_id}")
        elif today.weekday() not in rec_days:
            next_rec = _next_receiving_date(rec_days, today, settings.max_hold_days)
            reasons.append("NON_RECEIVING_WEEKDAY")
            if c.customer_type == "B2B":
                reasons.append("B2B_CLOSED_TODAY")
            if next_rec and next_rec <= s.sla_deadline:
                action = "HOLD_WEEKEND_B2B"
                hold_until = next_rec
            else:
                action = "CONFIRM_CUSTOMER"
                reasons.append("SLA_REQUIRES_CONFIRMATION")
        elif days_early > 0:
            reasons.append(f"EARLY_ARRIVAL_{days_early}D")
            if c.accepts_early_delivery == "no" or (contact and contact.response == "declined_early"):
                action = "HOLD_EARLY"
                hold_until = min(s.promised_date, max_hold_date)
                reasons.append("CUSTOMER_DECLINES_EARLY")
            elif s.lifecycle_state == "CUSTOMER_CONFIRMED" or (
                c.accepts_early_delivery == "yes" and s.payment_mode == "prepaid" and prob >= 0.72
            ):
                action = "DISPATCH_TODAY"
                reasons.append("EARLY_DELIVERY_ELIGIBLE")
            else:
                action = "CONFIRM_CUSTOMER"
                hold_until = min(s.promised_date, max_hold_date)
                reasons.append("EARLY_CONSENT_UNCONFIRMED")
        elif s.payment_mode == "cod" and s.lifecycle_state != "CUSTOMER_CONFIRMED" and (prob < 0.72 or s.cod_amount >= 2500):
            action = "CONFIRM_CUSTOMER"
            reasons.append(f"COD_CONFIRMATION_NEEDED_{s.cod_amount}")
        elif prob < 0.55 and s.lifecycle_state != "CUSTOMER_CONFIRMED":
            action = "CONFIRM_CUSTOMER"
            reasons.append(f"LOW_ML_PROB_{int(round(prob * 100))}PCT")
        else:
            action = "DISPATCH_TODAY"
            reasons.append("RECEIVING_DAY_MATCH")

        if s.lifecycle_state == "CUSTOMER_CONFIRMED":
            reasons.append("CUSTOMER_CONFIRMED")
        if contact and contact.response == "no_response":
            reasons.append("PRIOR_CONTACT_NO_RESPONSE")
        if s.split_authorized:
            reasons.append("SPLIT_DISPATCH_AUTHORIZED")
        if congested and action == "DISPATCH_TODAY":
            reasons.append("HUB_CONGESTION_CLEAR_LOAD")
        reasons.append(f"ML_PROB_{int(round(prob * 100))}PCT")

        # Readiness score 0..100
        score = prob * 55.0
        if today.weekday() in rec_days:
            score += 18.0
        if not incomplete_pieces:
            score += 15.0
        elif scanned > 0:
            score += 6.0
        if s.lifecycle_state == "CUSTOMER_CONFIRMED":
            score += 12.0
        if days_early > 0 and c.accepts_early_delivery == "no":
            score -= 22.0
        if s.lifecycle_state == "DISPATCH_BLOCKED":
            score -= 20.0
        if s.lifecycle_state == "HELD":
            score -= 15.0
        if action == "ESCALATE_AGING":
            score = min(score, 48.0)
        readiness = int(max(5, min(99, round(score))))

        rec = Recommendation(
            recommendation_id=f"REC-{uuid4().hex[:10].upper()}",
            shipment_id=s.shipment_id,
            created_at=now,
            readiness_score=readiness,
            urgency=urgency,
            predicted_probability=prob,
            action=action,
            reason_codes=reasons,
            hold_until=hold_until,
            aging_category=aging_cat,
            scorer_type="hybrid_ml",
            status="pending",
        )
        db.add(rec)
        created.append(rec)

    record_audit(
        db,
        actor=actor,
        supervisor_action="RECOMMENDATIONS_GENERATED",
        details={"count": len(created), "model_mode": model.mode, "roc_auc": model.roc_auc},
    )
    db.commit()
    for r in created:
        db.refresh(r)
    return created


def list_recommendations(
    db: Session,
    *,
    action: str | None = None,
    urgency: str | None = None,
    status: str | None = None,
    shipment_id: str | None = None,
    limit: int = 200,
) -> list[dict]:
    """Query recommendations joined with shipment & customer display summaries."""
    q = (
        db.query(Recommendation, Shipment)
        .join(Shipment, Recommendation.shipment_id == Shipment.shipment_id)
        .options(joinedload(Shipment.customer))
    )
    if action:
        q = q.filter(Recommendation.action == action.strip().upper())
    if urgency:
        q = q.filter(Recommendation.urgency == urgency.strip().lower())
    if status:
        q = q.filter(Recommendation.status == status.strip().lower())
    if shipment_id:
        q = q.filter(Recommendation.shipment_id == shipment_id)

    rows = (
        q.order_by(Recommendation.created_at.desc(), Recommendation.readiness_score.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "recommendation_id": rec.recommendation_id,
            "shipment_id": rec.shipment_id,
            "master_awb": s.master_awb,
            "customer_name": s.customer.name if s.customer else "",
            "customer_type": s.customer.customer_type if s.customer else "",
            "lifecycle_state": s.lifecycle_state,
            "payment_mode": s.payment_mode,
            "cod_amount": s.cod_amount,
            "created_at": rec.created_at,
            "readiness_score": rec.readiness_score,
            "urgency": rec.urgency,
            "predicted_probability": rec.predicted_probability,
            "action": rec.action,
            "reason_codes": rec.reason_codes or [],
            "hold_until": rec.hold_until,
            "aging_category": rec.aging_category,
            "scorer_type": rec.scorer_type,
            "status": rec.status,
            "acted_by": rec.acted_by,
        }
        for rec, s in rows
    ]


def apply_recommendation(
    db: Session,
    rec: Recommendation,
    *,
    actor: str,
    override_action: str | None = None,
    override_reason: str | None = None,
) -> dict:
    """Accept or override a recommendation, executing safe backend-enforced transitions."""
    if not actor.strip():
        raise HTTPException(status_code=400, detail="actor is required")

    shipment = db.query(Shipment).filter(Shipment.shipment_id == rec.shipment_id).first()
    if not shipment:
        raise HTTPException(status_code=404, detail="Shipment not found")
    if shipment.lifecycle_state in DISPATCHED_STATES:
        raise HTTPException(
            status_code=409,
            detail=f"Shipment {shipment.master_awb} is already in {shipment.lifecycle_state}",
        )

    if override_action and override_action.strip():
        if not (override_reason and override_reason.strip()):
            raise HTTPException(status_code=400, detail="override_reason is required when overriding a recommendation")
        rec.status = "overridden"
        rec.acted_by = actor.strip()
        record_audit(
            db,
            actor=actor,
            supervisor_action="RECOMMENDATION_OVERRIDDEN",
            shipment_id=shipment.shipment_id,
            recommendation_id=rec.recommendation_id,
            override_reason=override_reason.strip(),
            details={"recommended_action": rec.action, "override_action": override_action.strip()},
        )
        db.commit()
        return {"recommendation_id": rec.recommendation_id, "status": rec.status, "lifecycle_state": shipment.lifecycle_state}

    today = get_today()
    action = rec.action
    reason = override_reason.strip() if override_reason else f"Accepted AI recommendation {rec.action}"

    if action in {"HOLD_WEEKEND_B2B", "HOLD_EARLY", "MAINTAIN_HOLD"}:
        target_hold = rec.hold_until or (today + timedelta(days=1))
        max_hold = today + timedelta(days=settings.max_hold_days)
        if target_hold < today:
            target_hold = today + timedelta(days=1)
        if target_hold > max_hold:
            target_hold = max_hold
        apply_hard_hold(db, shipment, actor=actor, reason=reason, hold_until=target_hold)
    elif action == "CONFIRM_CUSTOMER":
        if shipment.lifecycle_state == "AT_HUB":
            transition_shipment(
                db,
                shipment,
                "AWAITING_CONFIRMATION",
                actor=actor,
                reason=reason,
                action="RECOMMENDATION_ACCEPTED",
            )
    elif action == "RESOLVE_PIECES":
        if shipment.lifecycle_state in {"AT_HUB", "CUSTOMER_CONFIRMED", "CUSTOMER_RESCHEDULED"}:
            transition_shipment(
                db,
                shipment,
                "DISPATCH_BLOCKED",
                actor=actor,
                reason=reason,
                action="RECOMMENDATION_ACCEPTED",
            )
    elif action == "ESCALATE_AGING":
        if shipment.lifecycle_state == "HELD":
            release_hard_hold(db, shipment, actor=actor, reason=reason, target_state="AT_HUB")
    elif action == "DISPATCH_TODAY":
        scanned = get_scanned_counts_map(db, [shipment.shipment_id]).get(shipment.shipment_id, 0)
        if shipment.lifecycle_state == "HELD":
            release_hard_hold(db, shipment, actor=actor, reason=reason, target_state="CUSTOMER_CONFIRMED")
        if (scanned >= shipment.expected_box_count or shipment.split_authorized) and shipment.lifecycle_state in {
            "AT_HUB",
            "CUSTOMER_CONFIRMED",
            "CUSTOMER_RESCHEDULED",
            "DISPATCH_BLOCKED",
        }:
            transition_shipment(
                db,
                shipment,
                "READY_FOR_DISPATCH",
                actor=actor,
                reason=reason,
                action="RECOMMENDATION_ACCEPTED",
            )
        elif shipment.lifecycle_state in {"AT_HUB", "AWAITING_CONFIRMATION"}:
            transition_shipment(
                db,
                shipment,
                "CUSTOMER_CONFIRMED",
                actor=actor,
                reason=reason,
                action="RECOMMENDATION_ACCEPTED",
            )

    rec.status = "accepted"
    rec.acted_by = actor.strip()
    record_audit(
        db,
        actor=actor,
        supervisor_action="RECOMMENDATION_ACCEPTED",
        shipment_id=shipment.shipment_id,
        recommendation_id=rec.recommendation_id,
        override_reason=reason,
        details={"action": rec.action, "readiness_score": rec.readiness_score},
    )
    db.commit()
    db.refresh(shipment)
    return {
        "recommendation_id": rec.recommendation_id,
        "status": rec.status,
        "lifecycle_state": shipment.lifecycle_state,
    }
