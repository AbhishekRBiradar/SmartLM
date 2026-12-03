from datetime import date
from sqlalchemy.orm import Session, joinedload
from app.clock import get_today
from app.config import settings
from app.models import Shipment
from app.services.shipment_queries import get_scanned_counts_map
from app.services.state_machine import ACTIVE_HUB_STATES


def evaluate_shipment_aging(s: Shipment, today: date) -> dict:
    """Compute Phase 4 deterministic aging tier, SLA pressure, hold headroom, and priority score."""
    hub_age = max(0, (today - s.hub_arrival_date).days)
    sla_remaining = (s.sla_deadline - today).days
    hold_headroom = max(0, settings.max_hold_days - hub_age)

    if sla_remaining < 0:
        sla_pressure = "breached"
    elif sla_remaining == 0:
        sla_pressure = "critical"
    elif sla_remaining == 1:
        sla_pressure = "elevated"
    else:
        sla_pressure = "normal"

    if hub_age >= settings.max_hold_days or sla_remaining < 0:
        aging_tier = "critical"
        aging_category = "critical"
    elif hub_age >= 3:
        aging_tier = "warning"
        aging_category = "warning"
    elif hub_age >= 1:
        aging_tier = "watch"
        aging_category = "watch"
    else:
        aging_tier = "fresh"
        aging_category = "none"

    escalation_required = hub_age >= settings.max_hold_days or sla_remaining <= 0

    # Priority score 0..100 (higher = must move/escalate sooner)
    score = 15.0
    if sla_remaining < 0:
        score += 42.0 + min(18.0, abs(sla_remaining) * 6.0)
    elif sla_remaining == 0:
        score += 36.0
    elif sla_remaining == 1:
        score += 24.0
    else:
        score += max(0.0, 14.0 - sla_remaining * 2.5)

    score += min(28.0, hub_age * 4.5)
    if s.lifecycle_state == "DISPATCH_BLOCKED":
        score += 10.0
    if s.payment_mode == "cod" or s.order_value >= 5000:
        score += 4.0

    priority_score = int(max(5, min(100, round(score))))

    parts: list[str] = [f"{hub_age}d at hub"]
    if hold_headroom == 0:
        parts.append(f"max hold ({settings.max_hold_days}d) exhausted")
    else:
        parts.append(f"{hold_headroom}d hold headroom")
    if sla_remaining < 0:
        parts.append(f"SLA breached by {abs(sla_remaining)}d")
    elif sla_remaining == 0:
        parts.append("SLA due today")
    else:
        parts.append(f"SLA in {sla_remaining}d")

    return {
        "hub_age_days": hub_age,
        "sla_days_remaining": sla_remaining,
        "sla_pressure": sla_pressure,
        "aging_tier": aging_tier,
        "aging_category": aging_category,
        "hold_headroom_days": hold_headroom,
        "escalation_required": escalation_required,
        "priority_score": priority_score,
        "aging_rule_summary": " · ".join(parts),
    }


def get_aging_priority_queue(
    db: Session,
    *,
    aging_tier: str | None = None,
    sla_pressure: str | None = None,
    limit: int = 200,
) -> dict:
    """Rank active hub shipments by Phase 4 SLA pressure and aging priority."""
    today = get_today()
    rows = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer))
        .filter(Shipment.lifecycle_state.in_(ACTIVE_HUB_STATES))
        .all()
    )
    scanned_map = get_scanned_counts_map(db, [s.shipment_id for s in rows])

    tier_counts = {"fresh": 0, "watch": 0, "warning": 0, "critical": 0}
    pressure_counts = {"normal": 0, "elevated": 0, "critical": 0, "breached": 0}
    escalation_count = 0
    items: list[dict] = []

    for s in rows:
        metrics = evaluate_shipment_aging(s, today)
        tier_counts[metrics["aging_tier"]] += 1
        pressure_counts[metrics["sla_pressure"]] += 1
        if metrics["escalation_required"]:
            escalation_count += 1

        if aging_tier and metrics["aging_tier"] != aging_tier.lower():
            continue
        if sla_pressure and metrics["sla_pressure"] != sla_pressure.lower():
            continue

        items.append(
            {
                "shipment_id": s.shipment_id,
                "master_awb": s.master_awb,
                "customer_name": s.customer.name if s.customer else "",
                "customer_type": s.customer.customer_type if s.customer else "",
                "pincode": s.customer.pincode if s.customer else "",
                "lifecycle_state": s.lifecycle_state,
                "payment_mode": s.payment_mode,
                "order_value": s.order_value,
                "hub_arrival_date": s.hub_arrival_date,
                "promised_date": s.promised_date,
                "sla_deadline": s.sla_deadline,
                "hold_until": s.hold_until,
                "pieces_scanned": scanned_map.get(s.shipment_id, 0),
                "pieces_expected": s.expected_box_count,
                **metrics,
            }
        )

    items.sort(
        key=lambda x: (-x["priority_score"], x["sla_days_remaining"], -x["hub_age_days"])
    )

    return {
        "summary": {
            "business_date": today,
            "total_active": len(rows),
            "escalation_count": escalation_count,
            "max_hold_days": settings.max_hold_days,
            "sla_grace_days": settings.sla_grace_days,
            "tier_counts": tier_counts,
            "pressure_counts": pressure_counts,
        },
        "items": items[:limit],
    }
