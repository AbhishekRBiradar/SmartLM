from datetime import date, timedelta
from app.config import settings
from app.models import Customer, Shipment

BUSINESS_TYPES: frozenset[str] = frozenset({"B2B", "B2BC", "B2BR", "B2BRC"})
ALL_SEGMENTS: tuple[str, ...] = ("B2C", "B2B", "B2BC", "B2BR", "B2BRC")

HEAVY_WEIGHT_KG: float = 15.0


def is_business_customer(customer: Customer | None) -> bool:
    """Return True if customer segment represents a commercial/B2B entity."""
    if not customer:
        return False
    return (customer.customer_type or "").upper() in BUSINESS_TYPES


def is_heavy_shipment(shipment: Shipment) -> bool:
    """Return True when shipment requires heavy-freight handling/confirmation."""
    return (
        (shipment.shipment_type or "").lower() == "heavy"
        or (shipment.shipment_size or "").lower() == "bulky"
        or float(shipment.weight_kg or 0.0) >= HEAVY_WEIGHT_KG
    )


def effective_receiving_days(customer: Customer | None) -> list[int]:
    """Return customer weekday schedule factoring explicit Sunday availability toggle."""
    if not customer:
        return [0, 1, 2, 3, 4, 5, 6]
    base = list(customer.receiving_days) if isinstance(customer.receiving_days, list) else [0, 1, 2, 3, 4, 5, 6]
    days = sorted({int(d) for d in base if 0 <= int(d) <= 6})
    sunday_flag = getattr(customer, "sunday_delivery_allowed", None)
    if sunday_flag is True and 6 not in days:
        days.append(6)
    elif sunday_flag is False and 6 in days:
        days = [d for d in days if d != 6]
    return days


def next_receiving_date(customer: Customer | None, start: date, max_days: int) -> date | None:
    """Return next eligible customer receiving date within hold horizon."""
    days = effective_receiving_days(customer)
    if not days:
        return None
    for offset in range(1, max_days + 1):
        cand = start + timedelta(days=offset)
        if cand.weekday() in days:
            return cand
    return None


def evaluate_availability_and_segment(shipment: Shipment, customer: Customer, today: date) -> dict:
    """Evaluate B2B/B2C/B2BC/B2BR/B2BRC receiving schedule and heavy-freight eligibility."""
    days = effective_receiving_days(customer)
    is_biz = is_business_customer(customer)
    heavy = is_heavy_shipment(shipment)
    segment = (customer.customer_type or "B2C").upper()
    receives_today = today.weekday() in days
    days_early = max(0, (shipment.promised_date - today).days)
    next_rec = next_receiving_date(customer, today, settings.max_hold_days)

    reasons: list[str] = []
    if not receives_today:
        if today.weekday() == 6 and not bool(getattr(customer, "sunday_delivery_allowed", False)):
            reasons.append(f"{segment} account does not receive Sunday deliveries")
        else:
            reasons.append(f"{segment} customer receiving schedule closed on {today.strftime('%A')}")

    if heavy:
        reasons.append(f"Heavy load ({shipment.weight_kg:.1f} kg, {shipment.shipment_size}) requires confirmation before OFD")
        if not bool(getattr(customer, "accepts_heavy_deliveries", True)):
            reasons.append(f"{segment} profile requires specialized heavy dock coordination")

    if days_early > 0 and customer.accepts_early_delivery == "no":
        reasons.append(f"Arrived {days_early}d early and customer declines early delivery")
    elif days_early > 0 and segment in {"B2BC", "B2BRC"} and customer.accepts_early_delivery != "yes":
        reasons.append(f"{segment} appointment slot requires pre-confirmation for early arrival")

    return {
        "customer_segment": segment,
        "is_business": is_biz,
        "is_heavy": heavy,
        "weight_kg": float(shipment.weight_kg or 0.0),
        "receives_today": receives_today,
        "sunday_delivery_allowed": 6 in days,
        "accepts_heavy_deliveries": bool(getattr(customer, "accepts_heavy_deliveries", True)),
        "effective_receiving_days": days,
        "days_early": days_early,
        "next_receiving_date": next_rec.isoformat() if next_rec else None,
        "heavy_confirmed": shipment.lifecycle_state == "CUSTOMER_CONFIRMED",
        "requires_confirmation": (
            heavy and shipment.lifecycle_state != "CUSTOMER_CONFIRMED"
        ) or (
            days_early > 0 and customer.accepts_early_delivery != "yes"
        ),
        "notes": reasons,
    }
