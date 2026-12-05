from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session
from app.models import Shipment, ShipmentPiece
from app.services.audit import record_audit

ACTIVE_HUB_STATES: tuple[str, ...] = (
    "AT_HUB",
    "AWAITING_CONFIRMATION",
    "CUSTOMER_CONFIRMED",
    "CUSTOMER_RESCHEDULED",
    "HELD",
    "READY_FOR_DISPATCH",
    "DISPATCH_BLOCKED",
)

ALL_STATES: tuple[str, ...] = ACTIVE_HUB_STATES + (
    "DISPATCHED",
    "SPLIT_DISPATCHED",
    "DELIVERED",
)

DISPATCHED_STATES: set[str] = {"DISPATCHED", "SPLIT_DISPATCHED", "DELIVERED"}

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "AT_HUB": {
        "AWAITING_CONFIRMATION",
        "CUSTOMER_CONFIRMED",
        "CUSTOMER_RESCHEDULED",
        "HELD",
        "READY_FOR_DISPATCH",
        "DISPATCH_BLOCKED",
    },
    "AWAITING_CONFIRMATION": {
        "AT_HUB",
        "CUSTOMER_CONFIRMED",
        "CUSTOMER_RESCHEDULED",
        "HELD",
        "DISPATCH_BLOCKED",
    },
    "CUSTOMER_CONFIRMED": {
        "AWAITING_CONFIRMATION",
        "CUSTOMER_RESCHEDULED",
        "HELD",
        "READY_FOR_DISPATCH",
        "DISPATCH_BLOCKED",
    },
    "CUSTOMER_RESCHEDULED": {
        "AT_HUB",
        "AWAITING_CONFIRMATION",
        "CUSTOMER_CONFIRMED",
        "HELD",
        "READY_FOR_DISPATCH",
        "DISPATCH_BLOCKED",
    },
    "HELD": {
        "AT_HUB",
        "CUSTOMER_CONFIRMED",
        "CUSTOMER_RESCHEDULED",
        "DISPATCH_BLOCKED",
    },
    "DISPATCH_BLOCKED": {
        "AT_HUB",
        "CUSTOMER_CONFIRMED",
        "HELD",
        "READY_FOR_DISPATCH",
    },
    "READY_FOR_DISPATCH": {
        "AT_HUB",
        "HELD",
        "DISPATCH_BLOCKED",
        "DISPATCHED",
        "SPLIT_DISPATCHED",
    },
    "DISPATCHED": {
        "AT_HUB",
        "DELIVERED",
    },
    "SPLIT_DISPATCHED": {
        "AT_HUB",
        "HELD",
        "DELIVERED",
    },
    "DELIVERED": set(),
}


def get_allowed_transitions(state: str) -> list[str]:
    """Return sorted allowed next states for a given lifecycle state."""
    return sorted(ALLOWED_TRANSITIONS.get(state, set()))


def count_scanned_pieces(db: Session, shipment_id: str) -> int:
    """Count pieces marked scanned for a shipment."""
    return int(
        db.query(func.count(ShipmentPiece.piece_id))
        .filter(
            ShipmentPiece.shipment_id == shipment_id,
            ShipmentPiece.scan_status == "scanned",
        )
        .scalar()
        or 0
    )


def transition_shipment(
    db: Session,
    shipment: Shipment,
    target_state: str,
    *,
    actor: str,
    reason: str | None = None,
    action: str = "STATE_TRANSITION",
    allow_noop: bool = False,
    batch_id: str | None = None,
    details: dict | None = None,
) -> Shipment:
    """Enforce shipment lifecycle state machine and operational integrity preconditions."""
    target = target_state.strip().upper()
    if target not in ALL_STATES:
        raise HTTPException(status_code=400, detail=f"Unknown lifecycle state '{target}'")

    current = shipment.lifecycle_state
    if current == target:
        if allow_noop:
            return shipment
        raise HTTPException(
            status_code=409,
            detail=f"Shipment {shipment.master_awb} is already in state {target}",
        )

    allowed = ALLOWED_TRANSITIONS.get(current, set())
    if target not in allowed:
        raise HTTPException(
            status_code=409,
            detail=f"Transition {current} -> {target} is not permitted for {shipment.master_awb}",
        )

    scanned = count_scanned_pieces(db, shipment.shipment_id)

    if target == "READY_FOR_DISPATCH":
        if shipment.expected_box_count < 1:
            raise HTTPException(
                status_code=409,
                detail=f"Shipment {shipment.master_awb} has no expected boxes configured",
            )
        if scanned < shipment.expected_box_count and not shipment.split_authorized:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Cannot mark {shipment.master_awb} READY_FOR_DISPATCH: "
                    f"only {scanned}/{shipment.expected_box_count} pieces scanned "
                    f"(use Hard Hold or Authorized Split Dispatch)"
                ),
            )

    if target == "DISPATCHED":
        if shipment.dispatch_batch_id is None:
            raise HTTPException(
                status_code=409,
                detail=f"Shipment {shipment.master_awb} must belong to a dispatch batch",
            )
        if shipment.split_authorized:
            raise HTTPException(
                status_code=409,
                detail=f"Split-authorized shipment {shipment.master_awb} must transition to SPLIT_DISPATCHED",
            )
        if scanned < shipment.expected_box_count:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Cannot dispatch {shipment.master_awb}: "
                    f"missing pieces ({scanned}/{shipment.expected_box_count} scanned)"
                ),
            )

    if target == "SPLIT_DISPATCHED":
        if shipment.dispatch_batch_id is None:
            raise HTTPException(
                status_code=409,
                detail=f"Shipment {shipment.master_awb} must belong to a dispatch batch",
            )
        if not shipment.split_authorized:
            raise HTTPException(
                status_code=409,
                detail=f"Shipment {shipment.master_awb} requires supervisor split authorization",
            )
        if scanned <= 0 or scanned >= shipment.expected_box_count:
            raise HTTPException(
                status_code=409,
                detail=f"Split dispatch requires partial scanned pieces (got {scanned}/{shipment.expected_box_count})",
            )

    if target == "HELD" and not (reason and reason.strip()) and not shipment.hold_reason:
        raise HTTPException(
            status_code=400,
            detail="A reason is required to place a shipment into HELD",
        )

    if current == "HELD" and target != "HELD":
        shipment.hold_until = None
        shipment.hold_reason = None

    shipment.lifecycle_state = target
    db.flush()

    record_audit(
        db,
        actor=actor,
        supervisor_action=action,
        shipment_id=shipment.shipment_id,
        batch_id=batch_id or shipment.dispatch_batch_id,
        override_reason=reason,
        from_state=current,
        to_state=target,
        details=details,
    )
    return shipment
