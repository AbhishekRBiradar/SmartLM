from datetime import date, timedelta
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy.orm import Session, joinedload
from app.clock import get_now, get_today
from app.config import settings
from app.models import CVInspection, CustomerContact, HubOperation, Recommendation, Shipment, ShipmentPiece
from app.services.aging import evaluate_shipment_aging
from app.services.audit import record_audit
from app.services.dispatch import apply_hard_hold, release_hard_hold
from app.services.ml_predictor import (
    explain_prediction_shap,
    get_delivery_model,
    predict_delivery_probability,
)
from app.services.rto_predictor import get_rto_model, predict_shipment_rto
from app.services.shipment_queries import get_scanned_counts_map
from app.services.shipment_rules import (
    evaluate_availability_and_segment,
    next_receiving_date,
)
from app.services.state_machine import ACTIVE_HUB_STATES, DISPATCHED_STATES, transition_shipment


def _cross_warehouse_map(db: Session, shipments: list[Shipment]) -> dict[str, list[str]]:
    """Detect missing pieces or order siblings located at another warehouse for each shipment."""
    if not shipments:
        return {}
    ship_ids = [s.shipment_id for s in shipments]
    order_ids = list({s.order_id for s in shipments if s.order_id})
    hub = db.query(HubOperation).first()
    default_hub = hub.hub_id if hub else "HUB-BLR-01"

    pieces = db.query(ShipmentPiece).filter(ShipmentPiece.shipment_id.in_(ship_ids)).all()
    siblings: list[Shipment] = []
    if order_ids:
        siblings = db.query(Shipment).filter(Shipment.order_id.in_(order_ids)).all()

    by_ship_wh: dict[str, set[str]] = {}
    ship_hub = {
        s.shipment_id: (getattr(s, "current_hub_id", None) or default_hub).strip()
        for s in shipments
    }
    for p in pieces:
        p_wh = (getattr(p, "current_warehouse", None) or "").strip()
        base_wh = ship_hub.get(p.shipment_id, default_hub)
        if p.scan_status != "scanned" and p_wh and p_wh.lower() != base_wh.lower():
            by_ship_wh.setdefault(p.shipment_id, set()).add(p_wh)

    sib_by_order: dict[str, list[Shipment]] = {}
    for sib in siblings:
        sib_by_order.setdefault(sib.order_id, []).append(sib)

    for s in shipments:
        base_wh = ship_hub.get(s.shipment_id, default_hub)
        for sib in sib_by_order.get(s.order_id, []):
            if sib.shipment_id == s.shipment_id or sib.lifecycle_state not in ACTIVE_HUB_STATES:
                continue
            sib_wh = (getattr(sib, "current_hub_id", None) or default_hub).strip()
            if sib_wh.lower() != base_wh.lower():
                by_ship_wh.setdefault(s.shipment_id, set()).add(sib_wh)

    return {sid: sorted(whs) for sid, whs in by_ship_wh.items() if whs}


def _compute_urgency(hub_age: int, sla_deadline: date, today: date, days_early: int, state: str, cod: bool, damaged: bool = False, rto_tier: str = "low") -> str:
    if damaged or today >= sla_deadline or hub_age >= settings.max_hold_days:
        return "critical"
    if hub_age >= 3 or (sla_deadline - today).days <= 1 or state == "DISPATCH_BLOCKED" or rto_tier == "high":
        return "high"
    if days_early > 0 or cod or rto_tier == "elevated":
        return "medium"
    return "low"


def _latest_cv_map(db: Session, shipment_ids: list[str]) -> dict[str, CVInspection]:
    if not shipment_ids:
        return {}
    rows = (
        db.query(CVInspection)
        .filter(CVInspection.shipment_id.in_(shipment_ids))
        .order_by(CVInspection.inspected_at.desc())
        .all()
    )
    out: dict[str, CVInspection] = {}
    for r in rows:
        if r.shipment_id not in out:
            out[r.shipment_id] = r
    return out


def _evaluate_shipment_core(
    s: Shipment,
    *,
    today: date,
    scanned: int,
    contact: CustomerContact | None,
    latest_cv: CVInspection | None,
    congested: bool,
    mode: str,
    delivery_model=None,
    rto_model=None,
    cross_hub_warehouses: list[str] | None = None,
) -> dict:
    """Unified SmartLM decision flow enforcing hard constraints before availability and ML risk."""
    c = s.customer
    avail = evaluate_availability_and_segment(s, c, today)
    aging = evaluate_shipment_aging(s, today)
    hub_age = aging["hub_age_days"]
    days_early = avail["days_early"]
    max_hold_date = today + timedelta(days=settings.max_hold_days)

    use_ml = mode == "hybrid" and delivery_model is not None and rto_model is not None
    if use_ml:
        prob = predict_delivery_probability(delivery_model, s, c, today)
        shap_info = explain_prediction_shap(delivery_model, s, c, today)
        rto_info = predict_shipment_rto(rto_model, s, c, today)
        rto_prob = rto_info["rto_probability"]
        rto_tier = rto_info["risk_tier"]
    else:
        prob = None
        shap_info = None
        rto_info = None
        rto_prob = None
        rto_tier = "rule_only"

    incomplete_pieces = scanned < s.expected_box_count and not s.split_authorized
    multi_partial_or_batched = incomplete_pieces and (
        s.dispatch_batch_id is not None
        or (s.expected_box_count > 1 and scanned > 0)
        or s.lifecycle_state == "DISPATCH_BLOCKED"
    )
    damaged_hold = bool(latest_cv and latest_cv.condition_grade == "DAMAGED_HOLD")
    minor_scuff_critical = bool(
        latest_cv
        and latest_cv.condition_grade == "MINOR_SCUFF"
        and (s.shipment_type in {"fragile", "heavy"} or avail["is_heavy"])
    )

    reasons: list[str] = []
    human_reasons: list[str] = []
    hold_until: date | None = None
    action = "DISPATCH_TODAY"

    # STAGE 1: Hard operational safety & SLA constraints (cannot be bypassed by ML or preferences)
    addr_change_status = getattr(s, "address_change_status", "none") or "none"
    req_addr = getattr(s, "requested_address", None)
    req_pin = getattr(s, "requested_pincode", None)
    other_whs = list(cross_hub_warehouses or [])

    if s.lifecycle_state == "HELD" and s.hold_until and s.hold_until > today and hub_age < settings.max_hold_days and today < s.sla_deadline:
        action = "MAINTAIN_HOLD"
        hold_until = s.hold_until
        reasons.append("CURRENTLY_ON_HARD_HOLD")
        human_reasons.append(f"Currently placed on Hard Hold until {s.hold_until.isoformat()}")
    elif damaged_hold:
        action = "INSPECT_DAMAGE"
        reasons.append("CV_DAMAGED_HOLD_BLOCKED")
        human_reasons.append(
            f"Damage inspection flagged {latest_cv.condition_grade} ({latest_cv.cv_integrity_score}/100) — inspect and keep off dock"
        )
    elif addr_change_status in {"pending_reroute", "hub_transfer_required"}:
        action = "VERIFY_ADDRESS"
        reasons.append(f"ADDRESS_CHANGE_{addr_change_status.upper()}")
        dest_hint = f"{req_addr or 'Address B'} ({req_pin})" if req_pin else (req_addr or "Address B")
        human_reasons.append(
            f"Customer requested delivery at alternate address [{dest_hint}] — verify reroute/hub zone before FE departs"
        )
    elif hub_age >= settings.max_hold_days or today > s.sla_deadline:
        action = "ESCALATE_AGING"
        if hub_age >= settings.max_hold_days:
            reasons.append(f"AGED_{hub_age}D_EXCEEDS_MAX_HOLD")
            human_reasons.append(f"Aged {hub_age}d at hub (reached {settings.max_hold_days}d max hold limit)")
        if today > s.sla_deadline:
            reasons.append(f"PAST_SLA_{(today - s.sla_deadline).days}D")
            human_reasons.append(f"Past internal SLA by {(today - s.sla_deadline).days}d")
    elif other_whs or multi_partial_or_batched:
        action = "RESOLVE_PIECES"
        if other_whs:
            reasons.append("CROSS_WAREHOUSE_CONSOLIDATION_PENDING")
            human_reasons.append(
                f"Order incomplete at {getattr(s, 'current_hub_id', 'HUB-BLR-01')} — remaining box/sibling in {', '.join(other_whs)}"
            )
        if incomplete_pieces:
            reasons.append(f"MISSING_PIECES_{scanned}_OF_{s.expected_box_count}")
            human_reasons.append(f"Missing child scans ({scanned}/{s.expected_box_count} scanned)")
        if s.dispatch_batch_id:
            reasons.append(f"BLOCKING_{s.dispatch_batch_id}")
    elif minor_scuff_critical:
        action = "INSPECT_DAMAGE"
        reasons.append("CV_MINOR_SCUFF_VERIFY")
        human_reasons.append(f"Surface scuff flagged ({latest_cv.cv_integrity_score}/100) on fragile/heavy parcel — verify before OFD")

    # STAGE 2: Customer confirmation schedule, B2B/B2C segment & heavy-shipment policy
    elif (
        s.lifecycle_state == "CUSTOMER_RESCHEDULED"
        and s.hold_until
        and s.hold_until > today
        and hub_age < settings.max_hold_days
        and today < s.sla_deadline
    ):
        hold_until = min(s.hold_until, max_hold_date, s.sla_deadline)
        action = "HOLD_EARLY" if days_early > 0 else "MAINTAIN_HOLD"
        reasons.append("CUSTOMER_RESCHEDULED_DATE")
        human_reasons.append(f"Customer requested delivery on {hold_until.isoformat()}")
    elif (
        contact is not None
        and contact.response == "rescheduled"
        and contact.requested_date is not None
        and (contact.requested_date > max_hold_date or contact.requested_date > s.sla_deadline)
        and s.lifecycle_state != "CUSTOMER_CONFIRMED"
    ):
        action = "CONFIRM_CUSTOMER"
        reasons.append("RESCHEDULE_EXCEEDS_SLA_OR_MAX_HOLD")
        human_reasons.append(
            f"Requested date {contact.requested_date.isoformat()} exceeds SLA/max hold ceiling — supervisor resolution required"
        )
    elif not avail["receives_today"]:
        next_rec = next_receiving_date(c, today, settings.max_hold_days)
        reasons.append("NON_RECEIVING_WEEKDAY")
        if avail["is_business"]:
            reasons.append("B2B_CLOSED_TODAY")
        human_reasons.extend(avail["notes"])
        if next_rec and next_rec <= s.sla_deadline:
            action = "HOLD_WEEKEND_B2B"
            hold_until = next_rec
        else:
            action = "CONFIRM_CUSTOMER"
            reasons.append("SLA_REQUIRES_CONFIRMATION")
            human_reasons.append("Hold until next receiving day would violate SLA — confirm alternate handoff")
    elif avail["is_heavy"] and s.lifecycle_state != "CUSTOMER_CONFIRMED":
        action = "CONFIRM_CUSTOMER"
        reasons.append("HEAVY_CONFIRMATION_REQUIRED")
        human_reasons.extend(avail["notes"])
    elif days_early > 0:
        reasons.append(f"EARLY_ARRIVAL_{days_early}D")
        early_confirmed = (
            s.lifecycle_state == "CUSTOMER_CONFIRMED"
            and (s.confirmed_delivery_date is None or s.confirmed_delivery_date <= today)
        )
        early_declined = (
            (contact is not None and contact.response == "declined_early")
            or c.accepts_early_delivery == "no"
        )
        if early_declined:
            reasons.append("CUSTOMER_DECLINES_EARLY")
            human_reasons.append(f"Arrived {days_early}d early; customer declined early drops")
            if s.promised_date <= max_hold_date and s.promised_date <= s.sla_deadline:
                action = "HOLD_EARLY"
                hold_until = s.promised_date
            else:
                action = "CONFIRM_CUSTOMER"
                reasons.append("MAX_HOLD_CONSTRAINED")
        elif early_confirmed:
            action = "DISPATCH_TODAY"
            reasons.append("EARLY_DELIVERY_CUSTOMER_CONFIRMED")
            human_reasons.append(f"Arrived {days_early}d early and customer explicitly confirmed early delivery")
        elif c.accepts_early_delivery == "yes" and (not use_ml or (prob is not None and prob >= 0.70)) and rto_tier != "high":
            action = "DISPATCH_TODAY"
            reasons.append("EARLY_DELIVERY_ACCEPTED")
            human_reasons.append(f"Arrived {days_early}d early and customer accepts early delivery")
        else:
            action = "CONFIRM_CUSTOMER"
            hold_until = min(s.promised_date, max_hold_date)
            reasons.append("EARLY_CONSENT_UNCONFIRMED")
            human_reasons.append(f"Arrived {days_early}d early with unconfirmed slot consent")

    # STAGE 3: Dedicated ML Attempt + Shipment RTO Risk gating (Hybrid mode only)
    elif use_ml and rto_tier == "high" and s.lifecycle_state != "CUSTOMER_CONFIRMED":
        action = "CONFIRM_CUSTOMER"
        reasons.append(f"HIGH_RTO_RISK_{int(round((rto_prob or 0.0) * 100))}PCT")
        if rto_info:
            human_reasons.extend(rto_info["risk_factors"][:2])
    elif s.payment_mode == "cod" and s.lifecycle_state != "CUSTOMER_CONFIRMED" and ((use_ml and ((prob or 0) < 0.72 or (rto_prob or 0) >= 0.30)) or s.cod_amount >= 2500):
        action = "CONFIRM_CUSTOMER"
        reasons.append(f"COD_CONFIRMATION_NEEDED_{s.cod_amount}")
        human_reasons.append(f"COD Rs. {s.cod_amount} requires delivery readiness confirmation")
    elif use_ml and (prob is not None and prob < 0.55) and s.lifecycle_state != "CUSTOMER_CONFIRMED":
        action = "CONFIRM_CUSTOMER"
        reasons.append(f"LOW_ML_PROB_{int(round(prob * 100))}PCT")
        human_reasons.append(f"Predicted single-attempt success {round(prob * 100)}% below dispatch threshold")
    else:
        action = "DISPATCH_TODAY"
        reasons.append("RECEIVING_DAY_MATCH")
        human_reasons.append(f"{avail['customer_segment']} receiving schedule open today with verified prerequisites")

    if s.lifecycle_state == "CUSTOMER_CONFIRMED":
        reasons.append("CUSTOMER_CONFIRMED")
    if contact and contact.response == "no_response":
        reasons.append("PRIOR_CONTACT_NO_RESPONSE")
    if s.split_authorized:
        reasons.append("SPLIT_DISPATCH_AUTHORIZED")
    if congested and action == "DISPATCH_TODAY":
        reasons.append("HUB_CONGESTION_CLEAR_LOAD")
    if today == s.sla_deadline and action != "ESCALATE_AGING":
        reasons.append("SLA_DUE_TODAY_EXPEDITE")
        human_reasons.append("SLA deadline is today — prioritize same-day resolution/dispatch")

    if use_ml and prob is not None and rto_prob is not None:
        reasons.append(f"ML_PROB_{int(round(prob * 100))}PCT")
        reasons.append(f"RTO_RISK_{int(round(rto_prob * 100))}PCT")
        if shap_info:
            top_driver = next((d for d in shap_info["contributions"] if abs(d["shap_log_odds"]) > 0.08), None)
            if top_driver:
                sign = "+" if top_driver["prob_delta_pct"] >= 0 else ""
                human_reasons.append(f"SHAP driver: {top_driver['label']} ({sign}{top_driver['prob_delta_pct']}%)")
        if rto_info and rto_info["risk_factors"] and action != "CONFIRM_CUSTOMER":
            human_reasons.append(rto_info["risk_factors"][0])

    # Readiness score (ML-free in rule mode, blended in hybrid mode)
    if use_ml and prob is not None and rto_prob is not None:
        score = prob * 42.0 + (1.0 - rto_prob) * 20.0
    else:
        score = 54.0 if s.payment_mode == "prepaid" else 42.0
    if avail["receives_today"]:
        score += 14.0
    if not incomplete_pieces:
        score += 12.0
    elif scanned > 0:
        score += 5.0
    if s.lifecycle_state == "CUSTOMER_CONFIRMED":
        score += 12.0
    if avail["is_heavy"] and s.lifecycle_state != "CUSTOMER_CONFIRMED":
        score -= 12.0
    if days_early > 0 and c.accepts_early_delivery == "no":
        score -= 18.0
    if s.lifecycle_state == "DISPATCH_BLOCKED":
        score -= 20.0
    if s.lifecycle_state == "HELD":
        score -= 15.0
    if damaged_hold:
        score = min(score, 22.0)
    elif minor_scuff_critical:
        score -= 16.0
    if action == "ESCALATE_AGING":
        score = min(score, 48.0)
    readiness = int(max(5, min(99, round(score))))

    urgency = _compute_urgency(
        hub_age,
        s.sla_deadline,
        today,
        days_early,
        s.lifecycle_state,
        s.payment_mode == "cod",
        damaged=damaged_hold,
        rto_tier=rto_tier,
    )

    step_label = {
        "DISPATCH_TODAY": "Dispatch now",
        "CONFIRM_CUSTOMER": "Contact & confirm customer",
        "HOLD_WEEKEND_B2B": f"Hold until {hold_until.isoformat() if hold_until else 'next receiving day'}",
        "HOLD_EARLY": f"Hold until {hold_until.isoformat() if hold_until else s.promised_date.isoformat()}",
        "MAINTAIN_HOLD": f"Maintain Hard Hold until {hold_until.isoformat() if hold_until else 'release'}",
        "RESOLVE_PIECES": "Resolve missing box scans / cross-warehouse consolidation before dispatch",
        "VERIFY_ADDRESS": "Verify alternate Address B & hold/reroute before FE departs",
        "INSPECT_DAMAGE": "Inspect parcel condition / apply damage Hard Hold",
        "ESCALATE_AGING": "Escalate aged/SLA-critical shipment immediately",
    }.get(action, action)
    why_line = "; ".join(dict.fromkeys(human_reasons)) if human_reasons else "Operational rules satisfied"
    decision_summary = f"{step_label} — {why_line}"

    vehicle_handling = (
        "Heavy base-layer load (confirm customer & verify lift/helper before batching)"
        if avail["is_heavy"]
        else "Fragile top-layer load (do not stack; require dock CV inspection)"
        if s.shipment_type in {"fragile", "high_value"}
        else "Standard parcel load"
    )

    evidence = {
        "mode": mode,
        "carrier_code": getattr(s, "carrier_code", "generic") or "generic",
        "current_hub_id": getattr(s, "current_hub_id", "HUB-BLR-01") or "HUB-BLR-01",
        "vehicle_handling_note": vehicle_handling,
        "address_change": {
            "status": addr_change_status,
            "requested_address": req_addr,
            "requested_pincode": req_pin,
        },
        "cross_hub_warehouses": other_whs,
        "availability": avail,
        "customer_confirmation": {
            "latest_channel": contact.channel if contact else None,
            "latest_response": contact.response if contact else None,
            "requested_date": contact.requested_date.isoformat() if (contact and contact.requested_date) else None,
            "confirmed_state": s.lifecycle_state == "CUSTOMER_CONFIRMED",
        },
        "rto_prediction": {
            "rto_probability_pct": round(rto_prob * 100.0, 1) if rto_prob is not None else None,
            "risk_tier": rto_tier,
            "risk_factors": rto_info["risk_factors"] if rto_info else [],
            "preventive_actions": rto_info["preventive_actions"] if rto_info else [],
        },
        "damage_inspection": {
            "inspected": latest_cv is not None,
            "condition_grade": latest_cv.condition_grade if latest_cv else "NOT_INSPECTED",
            "cv_integrity_score": latest_cv.cv_integrity_score if latest_cv else None,
            "analysis_mode": getattr(latest_cv, "analysis_mode", None) if latest_cv else None,
            "damage_probability": getattr(latest_cv, "damage_probability", None) if latest_cv else None,
            "detected_flags": (latest_cv.detected_flags or []) if latest_cv else [],
        },
        "aging_sla": aging,
        "dispatch_integrity": {
            "pieces_scanned": scanned,
            "pieces_expected": s.expected_box_count,
            "split_authorized": bool(s.split_authorized),
            "batch_id": s.dispatch_batch_id,
        },
        "hub_congested": congested,
    }

    return {
        "readiness_score": readiness,
        "urgency": urgency,
        "predicted_probability": prob,
        "rto_probability": rto_prob,
        "rto_risk_tier": rto_tier,
        "action": action,
        "reason_codes": reasons,
        "decision_summary": decision_summary,
        "evidence": evidence,
        "hold_until": hold_until,
        "aging_category": aging["aging_category"],
        "scorer_type": "rule" if mode == "rule" else "hybrid_ml",
    }


def evaluate_shipment_pipeline(db: Session, shipment_id: str, *, mode: str = "hybrid") -> dict:
    """Evaluate and return the complete 6-step intelligence decision flow for a single shipment."""
    clean_mode = "rule" if mode.strip().lower() == "rule" else "hybrid"
    s = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer), joinedload(Shipment.attempts))
        .filter(Shipment.shipment_id == shipment_id)
        .first()
    )
    if not s or not s.customer:
        raise HTTPException(status_code=404, detail="Shipment not found")

    today = get_today()
    scanned = get_scanned_counts_map(db, [s.shipment_id]).get(s.shipment_id, 0)
    contact = (
        db.query(CustomerContact)
        .filter(CustomerContact.shipment_id == s.shipment_id)
        .order_by(CustomerContact.contact_time.desc())
        .first()
    )
    latest_cv = (
        db.query(CVInspection)
        .filter(CVInspection.shipment_id == s.shipment_id)
        .order_by(CVInspection.inspected_at.desc())
        .first()
    )
    hub = db.query(HubOperation).first()
    active = db.query(Shipment).filter(Shipment.lifecycle_state.in_(ACTIVE_HUB_STATES)).all()
    size_units = {"small": 1, "medium": 2, "large": 4, "bulky": 7}
    occupied = sum(size_units.get(x.shipment_size, 1) for x in active)
    congested = (occupied / hub.max_capacity_units >= settings.congestion_threshold) if (hub and hub.max_capacity_units) else False

    delivery_model = get_delivery_model(db) if clean_mode == "hybrid" else None
    rto_model = get_rto_model(db) if clean_mode == "hybrid" else None

    cross_wh_map = _cross_warehouse_map(db, [s])
    result = _evaluate_shipment_core(
        s,
        today=today,
        scanned=scanned,
        contact=contact,
        latest_cv=latest_cv,
        congested=congested,
        mode=clean_mode,
        delivery_model=delivery_model,
        rto_model=rto_model,
        cross_hub_warehouses=cross_wh_map.get(s.shipment_id),
    )
    return {
        "shipment_id": s.shipment_id,
        "master_awb": s.master_awb,
        "lifecycle_state": s.lifecycle_state,
        **result,
    }


def refresh_shipment_recommendation(
    db: Session,
    shipment: Shipment,
    *,
    mode: str = "hybrid",
) -> dict:
    """Re-run the SmartLM decision engine for one shipment and replace any stale pending recommendation."""
    eval_out = evaluate_shipment_pipeline(db, shipment.shipment_id, mode=mode)
    db.query(Recommendation).filter(
        Recommendation.shipment_id == shipment.shipment_id,
        Recommendation.status == "pending",
    ).delete(synchronize_session=False)
    rec = Recommendation(
        recommendation_id=f"REC-{uuid4().hex[:10].upper()}",
        shipment_id=shipment.shipment_id,
        created_at=get_now(),
        readiness_score=eval_out["readiness_score"],
        urgency=eval_out["urgency"],
        predicted_probability=eval_out["predicted_probability"],
        rto_probability=eval_out["rto_probability"],
        rto_risk_tier=eval_out["rto_risk_tier"],
        action=eval_out["action"],
        reason_codes=eval_out["reason_codes"],
        decision_summary=eval_out["decision_summary"],
        evidence=eval_out["evidence"],
        hold_until=eval_out["hold_until"],
        aging_category=eval_out["aging_category"],
        scorer_type=eval_out["scorer_type"],
        status="pending",
    )
    db.add(rec)
    db.flush()
    return eval_out


def evaluate_active_shipments_snapshot(
    db: Session,
    *,
    mode: str = "hybrid",
) -> list[tuple[Shipment, dict]]:
    """Run unified rule or hybrid intelligence pipeline read-only across active hub shipments."""
    clean_mode = "rule" if mode.strip().lower() == "rule" else "hybrid"
    today = get_today()

    delivery_model = get_delivery_model(db) if clean_mode == "hybrid" else None
    rto_model = get_rto_model(db) if clean_mode == "hybrid" else None

    shipments = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer), joinedload(Shipment.attempts))
        .filter(Shipment.lifecycle_state.in_(ACTIVE_HUB_STATES))
        .order_by(Shipment.promised_date.asc(), Shipment.shipment_id.asc())
        .all()
    )
    if not shipments:
        return []

    shipment_ids = [s.shipment_id for s in shipments]
    scanned_map = get_scanned_counts_map(db, shipment_ids)
    cv_map = _latest_cv_map(db, shipment_ids)
    cross_wh_map = _cross_warehouse_map(db, shipments)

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

    evaluated_rows: list[tuple[Shipment, dict]] = []
    for s in shipments:
        if not s.customer:
            continue
        evaluated = _evaluate_shipment_core(
            s,
            today=today,
            scanned=scanned_map.get(s.shipment_id, 0),
            contact=latest_contact.get(s.shipment_id),
            latest_cv=cv_map.get(s.shipment_id),
            congested=congested,
            mode=clean_mode,
            delivery_model=delivery_model,
            rto_model=rto_model,
            cross_hub_warehouses=cross_wh_map.get(s.shipment_id),
        )
        evaluated_rows.append((s, evaluated))
    return evaluated_rows


def score_active_shipments(
    db: Session,
    *,
    actor: str = "decision_engine",
    mode: str = "hybrid",
) -> list[Recommendation]:
    """Run unified rule or hybrid ML + RTO + CV + aging decision scoring across active hub shipments."""
    clean_mode = "rule" if mode.strip().lower() == "rule" else "hybrid"
    now = get_now()

    evaluated_rows = evaluate_active_shipments_snapshot(db, mode=clean_mode)
    if not evaluated_rows:
        return []

    delivery_model = get_delivery_model(db) if clean_mode == "hybrid" else None
    rto_model = get_rto_model(db) if clean_mode == "hybrid" else None

    shipment_ids = [s.shipment_id for s, _ in evaluated_rows]
    db.query(Recommendation).filter(
        Recommendation.shipment_id.in_(shipment_ids),
        Recommendation.status == "pending",
    ).delete(synchronize_session=False)

    created: list[Recommendation] = []
    for s, evaluated in evaluated_rows:
        rec = Recommendation(
            recommendation_id=f"REC-{uuid4().hex[:10].upper()}",
            shipment_id=s.shipment_id,
            created_at=now,
            readiness_score=evaluated["readiness_score"],
            urgency=evaluated["urgency"],
            predicted_probability=evaluated["predicted_probability"],
            rto_probability=evaluated["rto_probability"],
            rto_risk_tier=evaluated["rto_risk_tier"],
            action=evaluated["action"],
            reason_codes=evaluated["reason_codes"],
            decision_summary=evaluated["decision_summary"],
            evidence=evaluated["evidence"],
            hold_until=evaluated["hold_until"],
            aging_category=evaluated["aging_category"],
            scorer_type=evaluated["scorer_type"],
            status="pending",
        )
        db.add(rec)
        created.append(rec)

    record_audit(
        db,
        actor=actor,
        supervisor_action="RECOMMENDATIONS_GENERATED",
        details={
            "count": len(created),
            "scorer_mode": clean_mode,
            "delivery_roc_auc": delivery_model.roc_auc if delivery_model else None,
            "rto_roc_auc": rto_model.roc_auc if rto_model else None,
        },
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
            "rto_probability": getattr(rec, "rto_probability", None),
            "rto_risk_tier": getattr(rec, "rto_risk_tier", None),
            "action": rec.action,
            "reason_codes": rec.reason_codes or [],
            "decision_summary": getattr(rec, "decision_summary", None),
            "evidence": getattr(rec, "evidence", None),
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

    if action in {"HOLD_WEEKEND_B2B", "HOLD_EARLY", "MAINTAIN_HOLD", "INSPECT_DAMAGE"}:
        target_hold = rec.hold_until or (today + timedelta(days=2 if action == "INSPECT_DAMAGE" else 1))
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
    elif action in {"RESOLVE_PIECES", "VERIFY_ADDRESS"}:
        if shipment.lifecycle_state in {"AT_HUB", "AWAITING_CONFIRMATION", "CUSTOMER_CONFIRMED", "CUSTOMER_RESCHEDULED"}:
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
