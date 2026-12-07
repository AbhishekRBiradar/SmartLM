from datetime import timedelta
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session
from app.clock import get_today
from app.config import settings
from app.models import Customer, DeliveryAttempt, HubOperation, Shipment, ShipmentPiece
from app.services.audit import record_audit
from app.services.ops_metadata import build_ops_metadata
from app.services.state_machine import DISPATCHED_STATES, count_scanned_pieces


def get_scanned_counts_map(db: Session, shipment_ids: list[str]) -> dict[str, int]:
    """Fetch scanned piece counts for multiple shipments in one SQL query."""
    if not shipment_ids:
        return {}
    rows = (
        db.query(ShipmentPiece.shipment_id, func.count(ShipmentPiece.piece_id))
        .filter(
            ShipmentPiece.shipment_id.in_(shipment_ids),
            ShipmentPiece.scan_status == "scanned",
        )
        .group_by(ShipmentPiece.shipment_id)
        .all()
    )
    return {shipment_id: int(count) for shipment_id, count in rows}


def get_attempt_counts_map(db: Session, shipment_ids: list[str]) -> dict[str, int]:
    """Fetch delivery attempt counts for multiple shipments in one SQL query."""
    if not shipment_ids:
        return {}
    rows = (
        db.query(DeliveryAttempt.shipment_id, func.count(DeliveryAttempt.attempt_id))
        .filter(DeliveryAttempt.shipment_id.in_(shipment_ids))
        .group_by(DeliveryAttempt.shipment_id)
        .all()
    )
    return {shipment_id: int(count) for shipment_id, count in rows}


def shipment_metrics(db: Session, shipment: Shipment, scanned_map: dict[str, int] | None = None) -> tuple[int, int, int]:
    """Compute scanned piece count, hub age days, and early arrival days."""
    if scanned_map is not None:
        scanned = scanned_map.get(shipment.shipment_id, 0)
    else:
        scanned = count_scanned_pieces(db, shipment.shipment_id)
    age = max(0, (get_today() - shipment.hub_arrival_date).days)
    early = max(0, (shipment.promised_date - shipment.hub_arrival_date).days)
    return int(scanned), age, early


def shipment_to_list_item(
    db: Session,
    s: Shipment,
    scanned_map: dict[str, int] | None = None,
    attempt_map: dict[str, int] | None = None,
) -> dict:
    """Serialize a Shipment ORM object into the list/summary response dictionary."""
    scanned, age, early = shipment_metrics(db, s, scanned_map=scanned_map)
    att_count = attempt_map.get(s.shipment_id, 0) if attempt_map is not None else None
    ops = build_ops_metadata(s, attempt_count=att_count)
    return {
        "shipment_id": s.shipment_id,
        "master_awb": s.master_awb,
        "order_id": s.order_id,
        "promised_date": s.promised_date,
        "sla_deadline": s.sla_deadline,
        "hub_arrival_date": s.hub_arrival_date,
        "shipment_type": s.shipment_type,
        "payment_mode": s.payment_mode,
        "cod_amount": s.cod_amount,
        "order_value": s.order_value,
        "shipment_size": s.shipment_size,
        "expected_box_count": s.expected_box_count,
        "lifecycle_state": s.lifecycle_state,
        "customer_name": s.customer.name,
        "customer_type": s.customer.customer_type,
        "pincode": s.customer.pincode,
        "hub_age_days": age,
        "days_early": early,
        "pieces_scanned": scanned,
        "pieces_expected": s.expected_box_count,
        "dispatch_batch_id": s.dispatch_batch_id,
        "hold_until": s.hold_until,
        "hold_reason": s.hold_reason,
        "split_authorized": bool(s.split_authorized),
        "split_dispatched_boxes": s.split_dispatched_boxes,
        "assigned_rider": s.assigned_rider,
        "bag_seal_no": s.bag_seal_no or ((s.external_payload or {}).get("Bag seal no") if isinstance(s.external_payload, dict) else None),
        "external_source": s.external_source or "synthetic",
        "city": ops["city"],
        "region": ops["region"],
        "dispatch_center": ops["dispatch_center"],
        "in_center": ops["in_center"],
        "parent_dispatch_center": ops["parent_dispatch_center"],
        "scan_location": ops["scan_location"],
        "nsl_current_code": ops["nsl_current_code"],
        "nsl_codes": ops["nsl_codes"],
        "current_status": ops["current_status"],
        "status_type": ops["status_type"],
        "remarks": ops["remarks"],
        "mot_of_transport": ops["mot_of_transport"],
        "billing_mode": ops["billing_mode"],
        "dws_weight_g": ops["dws_weight_g"],
        "dimensions_cm": ops["dimensions_cm"],
        "package_contents": ops["package_contents"],
        "attempt_count": ops["attempt_count"],
        "carrier_code": getattr(s, "carrier_code", "generic") or "generic",
        "current_hub_id": getattr(s, "current_hub_id", "HUB-BLR-01") or "HUB-BLR-01",
        "requested_address": getattr(s, "requested_address", None),
        "requested_pincode": getattr(s, "requested_pincode", None),
        "address_change_status": getattr(s, "address_change_status", "none") or "none",
    }


def _require_editable_shipment(shipment: Shipment) -> None:
    if shipment.lifecycle_state in DISPATCHED_STATES:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot modify pieces for {shipment.master_awb} in state {shipment.lifecycle_state}",
        )


def create_shipment_with_pieces(
    db: Session,
    *,
    master_awb: str,
    order_id: str,
    customer_id: str,
    promised_date,
    hub_arrival_date=None,
    sla_deadline=None,
    shipment_type: str = "standard",
    payment_mode: str = "prepaid",
    cod_amount: int = 0,
    order_value: int = 500,
    shipment_size: str = "small",
    weight_kg: float = 1.0,
    expected_box_count: int = 1,
    carrier_code: str = "generic",
    current_hub_id: str | None = None,
    actor: str = "supervisor",
) -> Shipment:
    """Create a new Master AWB shipment together with its expected child pieces."""
    awb = master_awb.strip().upper()
    if not awb:
        raise HTTPException(status_code=400, detail="master_awb is required")
    if expected_box_count < 1 or expected_box_count > 50:
        raise HTTPException(status_code=400, detail="expected_box_count must be between 1 and 50")

    customer = db.query(Customer).filter(Customer.customer_id == customer_id).first()
    if not customer:
        raise HTTPException(status_code=404, detail=f"Customer '{customer_id}' not found")

    if db.query(Shipment).filter(Shipment.master_awb == awb).first():
        raise HTTPException(status_code=409, detail=f"Master AWB '{awb}' already exists")

    today = get_today()
    arrival = hub_arrival_date or today
    sla = sla_deadline or (promised_date + timedelta(days=settings.sla_grace_days))
    pay_mode = payment_mode.strip().lower()
    if pay_mode not in {"cod", "prepaid"}:
        raise HTTPException(status_code=400, detail="payment_mode must be 'cod' or 'prepaid'")

    resolved_hub = (current_hub_id or "").strip()[:64]
    if not resolved_hub:
        hub = db.query(HubOperation).first()
        resolved_hub = hub.hub_id if hub else "HUB-BLR-01"

    shipment = Shipment(
        shipment_id=f"SHP-{uuid4().hex[:8].upper()}",
        master_awb=awb,
        order_id=order_id.strip(),
        customer_id=customer.customer_id,
        promised_date=promised_date,
        sla_deadline=sla,
        hub_arrival_date=arrival,
        shipment_type=shipment_type,
        payment_mode=pay_mode,
        cod_amount=cod_amount if pay_mode == "cod" else 0,
        order_value=order_value,
        shipment_size=shipment_size,
        weight_kg=weight_kg,
        expected_box_count=expected_box_count,
        carrier_code=(carrier_code or "generic").strip().lower()[:32],
        current_hub_id=resolved_hub,
        lifecycle_state="AT_HUB",
    )
    db.add(shipment)
    db.flush()

    for idx in range(1, expected_box_count + 1):
        child_awb = f"{awb}-B{idx}"
        if db.query(ShipmentPiece).filter(ShipmentPiece.child_awb == child_awb).first():
            raise HTTPException(status_code=409, detail=f"Child AWB '{child_awb}' already exists")
        db.add(
            ShipmentPiece(
                piece_id=f"PIECE-{uuid4().hex[:10].upper()}",
                shipment_id=shipment.shipment_id,
                child_awb=child_awb,
                piece_number=idx,
                scan_status="unscanned",
                current_warehouse=resolved_hub,
            )
        )

    record_audit(
        db,
        actor=actor,
        supervisor_action="MASTER_AWB_CREATED",
        shipment_id=shipment.shipment_id,
        to_state="AT_HUB",
        details={"master_awb": awb, "expected_box_count": expected_box_count},
    )
    db.commit()
    db.refresh(shipment)
    return shipment


def add_child_piece(
    db: Session,
    shipment: Shipment,
    *,
    child_awb: str | None = None,
    current_warehouse: str | None = None,
    actor: str = "supervisor",
) -> ShipmentPiece:
    """Register an additional child piece under a Master AWB and update expected_box_count."""
    _require_editable_shipment(shipment)

    existing_pieces = (
        db.query(ShipmentPiece)
        .filter(ShipmentPiece.shipment_id == shipment.shipment_id)
        .order_by(ShipmentPiece.piece_number.asc())
        .all()
    )
    next_number = max((p.piece_number for p in existing_pieces), default=0) + 1
    code = (child_awb or f"{shipment.master_awb}-B{next_number}").strip().upper()
    if not code:
        raise HTTPException(status_code=400, detail="child_awb cannot be empty")
    if db.query(ShipmentPiece).filter(ShipmentPiece.child_awb == code).first():
        raise HTTPException(status_code=409, detail=f"Child AWB '{code}' already exists")

    piece = ShipmentPiece(
        piece_id=f"PIECE-{uuid4().hex[:10].upper()}",
        shipment_id=shipment.shipment_id,
        child_awb=code,
        piece_number=next_number,
        scan_status="unscanned",
        current_warehouse=(current_warehouse or getattr(shipment, "current_hub_id", None) or "HUB-BLR-01").strip()[:64],
    )
    db.add(piece)
    shipment.expected_box_count = len(existing_pieces) + 1
    db.flush()

    record_audit(
        db,
        actor=actor,
        supervisor_action="PIECE_ADDED",
        shipment_id=shipment.shipment_id,
        batch_id=shipment.dispatch_batch_id,
        details={"child_awb": code, "piece_number": next_number, "expected_box_count": shipment.expected_box_count},
    )
    db.commit()
    db.refresh(piece)
    return piece


def sync_expected_box_count(
    db: Session,
    shipment: Shipment,
    *,
    expected_box_count: int,
    actor: str = "supervisor",
) -> list[ShipmentPiece]:
    """Adjust expected_box_count and create or remove trailing unscanned child pieces."""
    _require_editable_shipment(shipment)
    if expected_box_count < 1 or expected_box_count > 50:
        raise HTTPException(status_code=400, detail="expected_box_count must be between 1 and 50")

    pieces = (
        db.query(ShipmentPiece)
        .filter(ShipmentPiece.shipment_id == shipment.shipment_id)
        .order_by(ShipmentPiece.piece_number.asc())
        .all()
    )
    scanned_count = sum(1 for p in pieces if p.scan_status == "scanned")
    if expected_box_count < scanned_count:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot reduce expected boxes to {expected_box_count}: {scanned_count} piece(s) already scanned",
        )

    previous_count = shipment.expected_box_count
    if len(pieces) < expected_box_count:
        next_num = max((p.piece_number for p in pieces), default=0) + 1
        while len(pieces) < expected_box_count:
            code = f"{shipment.master_awb}-B{next_num}"
            while db.query(ShipmentPiece).filter(ShipmentPiece.child_awb == code).first():
                next_num += 1
                code = f"{shipment.master_awb}-B{next_num}"
            p = ShipmentPiece(
                piece_id=f"PIECE-{uuid4().hex[:10].upper()}",
                shipment_id=shipment.shipment_id,
                child_awb=code,
                piece_number=next_num,
                scan_status="unscanned",
            )
            db.add(p)
            pieces.append(p)
            next_num += 1
    elif len(pieces) > expected_box_count:
        removable = [p for p in reversed(pieces) if p.scan_status != "scanned"]
        to_remove = len(pieces) - expected_box_count
        if len(removable) < to_remove:
            raise HTTPException(status_code=409, detail="Not enough unscanned pieces to remove")
        for p in removable[:to_remove]:
            db.delete(p)
            pieces.remove(p)

    shipment.expected_box_count = expected_box_count
    if shipment.split_authorized and scanned_count >= expected_box_count:
        shipment.split_authorized = False
        shipment.split_reason = None
        shipment.split_authorized_by = None
        shipment.split_dispatched_boxes = None
    db.flush()

    record_audit(
        db,
        actor=actor,
        supervisor_action="BOX_COUNT_UPDATED",
        shipment_id=shipment.shipment_id,
        batch_id=shipment.dispatch_batch_id,
        details={"previous_box_count": previous_count, "expected_box_count": expected_box_count},
    )
    db.commit()
    return (
        db.query(ShipmentPiece)
        .filter(ShipmentPiece.shipment_id == shipment.shipment_id)
        .order_by(ShipmentPiece.piece_number.asc())
        .all()
    )


def remove_child_piece(
    db: Session,
    shipment: Shipment,
    piece_id: str,
    *,
    actor: str = "supervisor",
) -> None:
    """Remove an unscanned child piece from a Master AWB while keeping at least 1 box."""
    _require_editable_shipment(shipment)

    pieces = (
        db.query(ShipmentPiece)
        .filter(ShipmentPiece.shipment_id == shipment.shipment_id)
        .order_by(ShipmentPiece.piece_number.asc())
        .all()
    )
    target = next((p for p in pieces if p.piece_id == piece_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Shipment piece not found")
    if target.scan_status == "scanned":
        raise HTTPException(status_code=409, detail=f"Cannot delete already-scanned piece {target.child_awb}")
    if len(pieces) <= 1:
        raise HTTPException(status_code=409, detail="A shipment must retain at least 1 expected child piece")

    removed_awb = target.child_awb
    db.delete(target)
    shipment.expected_box_count = len(pieces) - 1
    db.flush()

    record_audit(
        db,
        actor=actor,
        supervisor_action="PIECE_REMOVED",
        shipment_id=shipment.shipment_id,
        batch_id=shipment.dispatch_batch_id,
        details={"child_awb": removed_awb, "expected_box_count": shipment.expected_box_count},
    )
    db.commit()
