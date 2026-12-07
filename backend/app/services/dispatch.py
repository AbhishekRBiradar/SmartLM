from datetime import date, timedelta
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy.orm import Session, joinedload
from app.clock import get_now, get_today
from app.config import settings
from app.models import BoxScan, CVInspection, DispatchBatch, HubOperation, Shipment, ShipmentPiece
from app.services.audit import record_audit
from app.services.shipment_rules import is_heavy_shipment
from app.services.state_machine import (
    ACTIVE_HUB_STATES,
    DISPATCHED_STATES,
    count_scanned_pieces,
    transition_shipment,
)

VEHICLE_PROFILES: dict[str, tuple[float, int]] = {
    "bike_ev": (45.0, 12),
    "delivery_van": (500.0, 45),
    "mini_truck": (1500.0, 95),
    "heavy_truck": (4000.0, 200),
}
SIZE_UNITS: dict[str, int] = {"small": 1, "medium": 2, "large": 4, "bulky": 7}


def _resolve_vehicle_limits(
    vehicle_type: str | None,
    max_weight_kg: float | None,
    max_volume_units: int | None,
) -> tuple[str, float, int]:
    vtype = (vehicle_type or "delivery_van").strip().lower()
    if vtype not in VEHICLE_PROFILES:
        vtype = "delivery_van"
    def_w, def_u = VEHICLE_PROFILES[vtype]
    return (
        vtype,
        float(max_weight_kg if max_weight_kg is not None else def_w),
        int(max_volume_units if max_volume_units is not None else def_u),
    )


def _next_batch_id(db: Session) -> str:
    existing_ids = {b[0] for b in db.query(DispatchBatch.batch_id).all()}
    idx = len(existing_ids) + 1
    while f"BATCH-{idx:03d}" in existing_ids:
        idx += 1
    return f"BATCH-{idx:03d}"


def create_batch(
    db: Session,
    *,
    batch_id: str | None = None,
    hub_id: str | None = None,
    dispatch_date: date | None = None,
    cut_off_time: str = "09:00",
    default_rider_id: str | None = None,
    bag_seal_no: str | None = None,
    vehicle_type: str = "delivery_van",
    max_weight_kg: float | None = None,
    max_volume_units: int | None = None,
    actor: str = "supervisor",
) -> DispatchBatch:
    """Create an open dispatch batch for operational validation."""
    resolved_id = (batch_id or _next_batch_id(db)).strip().upper()
    if db.query(DispatchBatch).filter(DispatchBatch.batch_id == resolved_id).first():
        raise HTTPException(status_code=409, detail=f"Dispatch batch '{resolved_id}' already exists")

    resolved_hub = hub_id
    if not resolved_hub:
        hub = db.query(HubOperation).first()
        resolved_hub = hub.hub_id if hub else "HUB-BLR-01"

    vtype, cap_w, cap_u = _resolve_vehicle_limits(vehicle_type, max_weight_kg, max_volume_units)

    batch = DispatchBatch(
        batch_id=resolved_id,
        hub_id=resolved_hub,
        dispatch_date=dispatch_date or get_today(),
        cut_off_time=cut_off_time.strip() or "09:00",
        status="open",
        validation_status="pending",
        default_rider_id=(default_rider_id or "").strip().upper() or None,
        bag_seal_no=(bag_seal_no or "").strip().upper() or None,
        vehicle_type=vtype,
        max_weight_kg=cap_w,
        max_volume_units=cap_u,
    )
    db.add(batch)
    db.flush()

    record_audit(
        db,
        actor=actor,
        supervisor_action="BATCH_CREATED",
        batch_id=batch.batch_id,
        details={"hub_id": resolved_hub, "dispatch_date": batch.dispatch_date.isoformat(), "cut_off_time": batch.cut_off_time},
    )
    db.commit()
    db.refresh(batch)
    return batch


def assign_shipments_to_batch(
    db: Session,
    batch: DispatchBatch,
    shipment_ids: list[str],
    *,
    actor: str = "supervisor",
) -> list[str]:
    """Assign hub shipments to an open dispatch batch."""
    if batch.status != "open":
        raise HTTPException(status_code=409, detail=f"Batch {batch.batch_id} is {batch.status}; cannot assign shipments")
    if not shipment_ids:
        raise HTTPException(status_code=400, detail="Provide at least one shipment_id")

    assigned: list[str] = []
    for sid in shipment_ids:
        s = db.query(Shipment).filter(Shipment.shipment_id == sid).first()
        if not s:
            raise HTTPException(status_code=404, detail=f"Shipment '{sid}' not found")
        if s.lifecycle_state == "HELD":
            raise HTTPException(status_code=409, detail=f"Shipment {s.master_awb} is on Hard Hold; release hold before batch assignment")
        if getattr(s, "address_change_status", "none") == "hub_transfer_required":
            raise HTTPException(
                status_code=409,
                detail=f"Shipment {s.master_awb} requires cross-hub transfer for requested Address B; resolve address first",
            )
        if s.lifecycle_state in DISPATCHED_STATES:
            raise HTTPException(status_code=409, detail=f"Shipment {s.master_awb} is already in state {s.lifecycle_state}")
        if s.dispatch_batch_id and s.dispatch_batch_id != batch.batch_id:
            raise HTTPException(
                status_code=409,
                detail=f"Shipment {s.master_awb} is already assigned to batch {s.dispatch_batch_id}",
            )
        if s.dispatch_batch_id == batch.batch_id:
            continue

        s.dispatch_batch_id = batch.batch_id
        if batch.default_rider_id and not s.assigned_rider:
            s.assigned_rider = batch.default_rider_id
        if batch.bag_seal_no and not s.bag_seal_no:
            s.bag_seal_no = batch.bag_seal_no
        assigned.append(s.shipment_id)
        record_audit(
            db,
            actor=actor,
            supervisor_action="BATCH_SHIPMENT_ASSIGNED",
            shipment_id=s.shipment_id,
            batch_id=batch.batch_id,
            details={"master_awb": s.master_awb},
        )

    db.commit()
    return assigned


def update_batch_manifest(
    db: Session,
    batch: DispatchBatch,
    *,
    default_rider_id: str | None = None,
    bag_seal_no: str | None = None,
    vehicle_type: str | None = None,
    max_weight_kg: float | None = None,
    max_volume_units: int | None = None,
    shipment_updates: list[dict] | None = None,
    actor: str = "supervisor",
) -> DispatchBatch:
    """Update rider, vehicle capacity, and Bag seal no metadata on a batch and its assigned shipments."""
    if default_rider_id is not None:
        batch.default_rider_id = default_rider_id.strip().upper() or None
    if bag_seal_no is not None:
        batch.bag_seal_no = bag_seal_no.strip().upper() or None
    if vehicle_type is not None or max_weight_kg is not None or max_volume_units is not None:
        vtype, cap_w, cap_u = _resolve_vehicle_limits(
            vehicle_type or getattr(batch, "vehicle_type", "delivery_van"),
            max_weight_kg if max_weight_kg is not None else (
                None if vehicle_type is not None else getattr(batch, "max_weight_kg", 500.0)
            ),
            max_volume_units if max_volume_units is not None else (
                None if vehicle_type is not None else getattr(batch, "max_volume_units", 45)
            ),
        )
        batch.vehicle_type = vtype
        batch.max_weight_kg = cap_w
        batch.max_volume_units = cap_u

    assigned_shipments = (
        db.query(Shipment).filter(Shipment.dispatch_batch_id == batch.batch_id).all()
    )
    by_id = {s.shipment_id: s for s in assigned_shipments}

    if shipment_updates:
        for upd in shipment_updates:
            s = by_id.get(upd["shipment_id"])
            if not s:
                raise HTTPException(
                    status_code=404,
                    detail=f"Shipment '{upd['shipment_id']}' is not assigned to batch {batch.batch_id}",
                )
            if "assigned_rider" in upd:
                s.assigned_rider = (upd["assigned_rider"] or "").strip().upper() or None
            if "bag_seal_no" in upd:
                s.bag_seal_no = (upd["bag_seal_no"] or "").strip().upper() or None
    else:
        for s in assigned_shipments:
            if batch.default_rider_id and not s.assigned_rider:
                s.assigned_rider = batch.default_rider_id
            if batch.bag_seal_no and not s.bag_seal_no:
                s.bag_seal_no = batch.bag_seal_no

    record_audit(
        db,
        actor=actor,
        supervisor_action="BATCH_MANIFEST_UPDATED",
        batch_id=batch.batch_id,
        details={
            "default_rider_id": batch.default_rider_id,
            "bag_seal_no": batch.bag_seal_no,
            "updated_shipments": len(shipment_updates or []),
        },
    )
    db.commit()
    db.refresh(batch)
    return batch


def remove_shipment_from_batch(
    db: Session,
    batch: DispatchBatch,
    shipment_id: str,
    *,
    actor: str = "supervisor",
) -> None:
    """Unassign a shipment from an open dispatch batch."""
    if batch.status != "open":
        raise HTTPException(status_code=409, detail=f"Batch {batch.batch_id} is {batch.status}; cannot remove shipments")
    s = db.query(Shipment).filter(Shipment.shipment_id == shipment_id).first()
    if not s or s.dispatch_batch_id != batch.batch_id:
        raise HTTPException(status_code=404, detail=f"Shipment '{shipment_id}' is not assigned to {batch.batch_id}")

    s.dispatch_batch_id = None
    if s.lifecycle_state == "READY_FOR_DISPATCH":
        transition_shipment(
            db,
            s,
            "AT_HUB",
            actor=actor,
            action="BATCH_SHIPMENT_REMOVED",
            reason=f"Removed from open batch {batch.batch_id}",
            batch_id=batch.batch_id,
        )
    else:
        record_audit(
            db,
            actor=actor,
            supervisor_action="BATCH_SHIPMENT_REMOVED",
            shipment_id=s.shipment_id,
            batch_id=batch.batch_id,
            details={"master_awb": s.master_awb},
        )
    db.commit()


def scan_barcode_in_batch(
    db: Session,
    batch: DispatchBatch,
    *,
    barcode: str,
    actor: str = "scanner",
) -> BoxScan:
    """Scan a box barcode into a dispatch batch and classify matched/duplicate/excess/foreign."""
    if batch.status != "open":
        raise HTTPException(status_code=409, detail=f"Batch {batch.batch_id} is {batch.status}; scanning disabled")

    code = barcode.strip().upper()
    if not code:
        raise HTTPException(status_code=400, detail="Barcode cannot be empty")

    piece = db.query(ShipmentPiece).filter(ShipmentPiece.child_awb == code).first()
    scan_time = get_now()
    scan_id = f"SCAN-{uuid4().hex[:10].upper()}"

    if piece is not None:
        shipment = db.query(Shipment).filter(Shipment.shipment_id == piece.shipment_id).first()
        if shipment and shipment.dispatch_batch_id == batch.batch_id:
            if piece.scan_status == "scanned":
                scan = BoxScan(
                    scan_id=scan_id,
                    shipment_id=shipment.shipment_id,
                    piece_id=piece.piece_id,
                    barcode=code,
                    scan_time=scan_time,
                    dispatch_batch_id=batch.batch_id,
                    scan_outcome="duplicate",
                    anomaly_note=f"Duplicate scan: {code} was already scanned for {shipment.master_awb}",
                    scanned_by=actor,
                    resolved=False,
                )
            elif piece.piece_number > shipment.expected_box_count:
                scan = BoxScan(
                    scan_id=scan_id,
                    shipment_id=shipment.shipment_id,
                    piece_id=piece.piece_id,
                    barcode=code,
                    scan_time=scan_time,
                    dispatch_batch_id=batch.batch_id,
                    scan_outcome="excess",
                    anomaly_note=(
                        f"Excess piece {code} (box #{piece.piece_number}) exceeds "
                        f"expected_box_count={shipment.expected_box_count}"
                    ),
                    scanned_by=actor,
                    resolved=False,
                )
            else:
                piece.scan_status = "scanned"
                db.flush()
                if shipment.split_authorized:
                    scanned_now = count_scanned_pieces(db, shipment.shipment_id)
                    if scanned_now >= shipment.expected_box_count:
                        shipment.split_authorized = False
                        shipment.split_reason = None
                        shipment.split_authorized_by = None
                        shipment.split_dispatched_boxes = None
                        record_audit(
                            db,
                            actor=actor,
                            supervisor_action="SPLIT_CLEARED_FULL_SCAN",
                            shipment_id=shipment.shipment_id,
                            batch_id=batch.batch_id,
                            details={"barcode": code, "scanned": scanned_now, "expected": shipment.expected_box_count},
                        )
                scan = BoxScan(
                    scan_id=scan_id,
                    shipment_id=shipment.shipment_id,
                    piece_id=piece.piece_id,
                    barcode=code,
                    scan_time=scan_time,
                    dispatch_batch_id=batch.batch_id,
                    scan_outcome="matched",
                    anomaly_note=None,
                    scanned_by=actor,
                    resolved=True,
                )
        else:
            owner_batch = shipment.dispatch_batch_id if shipment else None
            owner_awb = shipment.master_awb if shipment else "unknown"
            scan = BoxScan(
                scan_id=scan_id,
                shipment_id=shipment.shipment_id if shipment else None,
                piece_id=piece.piece_id,
                barcode=code,
                scan_time=scan_time,
                dispatch_batch_id=batch.batch_id,
                scan_outcome="excess",
                anomaly_note=(
                    f"Excess / mis-sorted box {code} belongs to {owner_awb} "
                    f"({owner_batch or 'unassigned'}), not {batch.batch_id}"
                ),
                scanned_by=actor,
                resolved=False,
            )
    else:
        batch_shipments = (
            db.query(Shipment)
            .filter(Shipment.dispatch_batch_id == batch.batch_id)
            .all()
        )
        matched_parent = next(
            (s for s in batch_shipments if code.startswith(f"{s.master_awb.upper()}-")),
            None,
        )
        if matched_parent is not None:
            scan = BoxScan(
                scan_id=scan_id,
                shipment_id=matched_parent.shipment_id,
                piece_id=None,
                barcode=code,
                scan_time=scan_time,
                dispatch_batch_id=batch.batch_id,
                scan_outcome="excess",
                anomaly_note=(
                    f"Excess box barcode {code} for {matched_parent.master_awb} "
                    f"(expected {matched_parent.expected_box_count} piece(s))"
                ),
                scanned_by=actor,
                resolved=False,
            )
        else:
            scan = BoxScan(
                scan_id=scan_id,
                shipment_id=None,
                piece_id=None,
                barcode=code,
                scan_time=scan_time,
                dispatch_batch_id=batch.batch_id,
                scan_outcome="foreign",
                anomaly_note=f"Foreign barcode {code} does not match any manifest piece in the hub",
                scanned_by=actor,
                resolved=False,
            )

    db.add(scan)
    db.commit()
    db.refresh(scan)
    return scan


def resolve_scan_anomaly(
    db: Session,
    batch: DispatchBatch,
    scan_id: str,
    *,
    actor: str,
    reason: str,
) -> BoxScan:
    """Acknowledge and resolve a duplicate/excess/foreign scan anomaly in an open batch."""
    if batch.status != "open":
        raise HTTPException(status_code=409, detail=f"Batch {batch.batch_id} is {batch.status}")
    if not reason.strip():
        raise HTTPException(status_code=400, detail="Resolution reason is required")

    scan = (
        db.query(BoxScan)
        .filter(BoxScan.scan_id == scan_id, BoxScan.dispatch_batch_id == batch.batch_id)
        .first()
    )
    if not scan:
        raise HTTPException(status_code=404, detail="Scan record not found in this batch")
    if scan.scan_outcome == "matched":
        raise HTTPException(status_code=409, detail="Matched scan does not need anomaly resolution")

    scan.resolved = True
    scan.resolved_by = actor.strip() or "supervisor"
    scan.resolved_reason = reason.strip()

    record_audit(
        db,
        actor=actor,
        supervisor_action="ANOMALY_RESOLVED",
        shipment_id=scan.shipment_id,
        batch_id=batch.batch_id,
        override_reason=reason,
        details={"scan_id": scan.scan_id, "barcode": scan.barcode, "scan_outcome": scan.scan_outcome},
    )
    db.commit()
    db.refresh(scan)
    return scan


def evaluate_batch_validation(
    db: Session,
    batch: DispatchBatch,
    *,
    mutate_states: bool = False,
    actor: str = "supervisor",
) -> dict:
    """Evaluate missing pieces, unconfirmed heavy loads, vehicle utilization, address changes, cross-hub splits, and scan anomalies."""
    shipments = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer), joinedload(Shipment.pieces))
        .filter(Shipment.dispatch_batch_id == batch.batch_id)
        .order_by(Shipment.promised_date.asc())
        .all()
    )
    scans = (
        db.query(BoxScan)
        .filter(BoxScan.dispatch_batch_id == batch.batch_id)
        .order_by(BoxScan.scan_time.desc(), BoxScan.scan_id.desc())
        .all()
    )

    shipment_ids = [s.shipment_id for s in shipments]
    order_ids = list({s.order_id for s in shipments if s.order_id})
    siblings_by_order: dict[str, list[Shipment]] = {}
    if order_ids:
        all_order_rows = db.query(Shipment).filter(Shipment.order_id.in_(order_ids)).all()
        for row in all_order_rows:
            siblings_by_order.setdefault(row.order_id, []).append(row)

    latest_cv_by_ship: dict[str, CVInspection] = {}
    if shipment_ids:
        cv_rows = (
            db.query(CVInspection)
            .filter(CVInspection.shipment_id.in_(shipment_ids))
            .order_by(CVInspection.inspected_at.desc())
            .all()
        )
        for cv in cv_rows:
            latest_cv_by_ship.setdefault(cv.shipment_id, cv)

    missing_shipments: list[dict] = []
    held_shipments: list[dict] = []
    damaged_shipments: list[dict] = []
    unconfirmed_heavy_shipments: list[dict] = []
    address_change_shipments: list[dict] = []
    cross_hub_order_alerts: list[dict] = []
    handling_advisories: list[str] = []

    ready_count = 0
    blocked_count = 0
    total_expected = 0
    total_scanned = 0
    loaded_weight_kg = 0.0
    loaded_volume_units = 0
    heavy_shipment_count = 0
    unconfirmed_heavy_units = 0
    displaced_std_est = 0
    has_fragile = False
    uninspected_sensitive = 0

    for s in shipments:
        ordered_pieces = sorted(s.pieces, key=lambda p: p.piece_number)
        scanned_pieces = [p for p in ordered_pieces if p.scan_status == "scanned"]
        missing_barcodes = [p.child_awb for p in ordered_pieces if p.scan_status != "scanned"]
        scanned_count = len(scanned_pieces)
        total_expected += s.expected_box_count
        total_scanned += scanned_count

        units = SIZE_UNITS.get(s.shipment_size, 1)
        loaded_weight_kg += float(s.weight_kg or 0.0)
        loaded_volume_units += units

        heavy = is_heavy_shipment(s)
        if heavy:
            heavy_shipment_count += 1
        if s.shipment_type in {"fragile", "high_value"}:
            has_fragile = True

        latest_cv = latest_cv_by_ship.get(s.shipment_id)
        if (heavy or s.shipment_type == "fragile") and latest_cv is None:
            uninspected_sensitive += 1

        # Cross-warehouse checks: missing child boxes at other warehouses or sibling order shipments at other centers
        other_piece_warehouses = (
            []
            if s.split_authorized
            else sorted(
                {
                    p.current_warehouse.strip()
                    for p in ordered_pieces
                    if p.scan_status != "scanned"
                    and getattr(p, "current_warehouse", None)
                    and p.current_warehouse.strip().lower() != batch.hub_id.strip().lower()
                }
            )
        )
        siblings = siblings_by_order.get(s.order_id, [])
        other_sibling_warehouses = sorted(
            {
                (getattr(sib, "current_hub_id", None) or batch.hub_id).strip()
                for sib in siblings
                if sib.shipment_id != s.shipment_id
                and sib.lifecycle_state in ACTIVE_HUB_STATES
                and (getattr(sib, "current_hub_id", None) or batch.hub_id).strip().lower()
                != batch.hub_id.strip().lower()
            }
        )
        combined_other_wh = sorted(set(other_piece_warehouses) | set(other_sibling_warehouses))
        if combined_other_wh:
            cross_hub_order_alerts.append(
                {
                    "shipment_id": s.shipment_id,
                    "master_awb": s.master_awb,
                    "order_id": s.order_id,
                    "other_warehouses": combined_other_wh,
                    "detail": (
                        f"Order {s.order_id} ({s.master_awb}): pending box/sibling shipment "
                        f"held at {', '.join(combined_other_wh)} (not at {batch.hub_id})"
                    ),
                }
            )

        if s.lifecycle_state == "HELD":
            held_shipments.append(
                {
                    "shipment_id": s.shipment_id,
                    "master_awb": s.master_awb,
                    "hold_reason": s.hold_reason or "On Hard Hold",
                }
            )
            blocked_count += 1
            continue

        if latest_cv and latest_cv.condition_grade == "DAMAGED_HOLD":
            damaged_shipments.append(
                {
                    "shipment_id": s.shipment_id,
                    "master_awb": s.master_awb,
                    "condition_grade": latest_cv.condition_grade,
                    "cv_integrity_score": latest_cv.cv_integrity_score,
                }
            )
            blocked_count += 1
            continue

        addr_stat = getattr(s, "address_change_status", "none") or "none"
        if addr_stat in {"pending_reroute", "hub_transfer_required"}:
            if mutate_states and s.lifecycle_state not in {"DISPATCH_BLOCKED", *DISPATCHED_STATES}:
                transition_shipment(
                    db,
                    s,
                    "DISPATCH_BLOCKED",
                    actor=actor,
                    action="ADDRESS_REROUTE_BLOCKED",
                    reason=f"Pending delivery address change to {getattr(s, 'requested_pincode', None) or 'Address B'}",
                    batch_id=batch.batch_id,
                )
            address_change_shipments.append(
                {
                    "shipment_id": s.shipment_id,
                    "master_awb": s.master_awb,
                    "current_pincode": s.customer.pincode if s.customer else "",
                    "requested_address": getattr(s, "requested_address", None),
                    "requested_pincode": getattr(s, "requested_pincode", None),
                    "address_change_status": addr_stat,
                }
            )
            blocked_count += 1
            continue

        is_complete = scanned_count >= s.expected_box_count and s.expected_box_count >= 1
        is_split_ready = bool(s.split_authorized) and scanned_count > 0

        if not is_complete and not is_split_ready:
            if mutate_states and s.lifecycle_state not in {"DISPATCH_BLOCKED", *DISPATCHED_STATES}:
                wh_note = (
                    f" (at {', '.join(other_piece_warehouses)})"
                    if other_piece_warehouses
                    else ""
                )
                transition_shipment(
                    db,
                    s,
                    "DISPATCH_BLOCKED",
                    actor=actor,
                    action="VALIDATION_BLOCKED",
                    reason=f"Missing {len(missing_barcodes)} piece(s): {', '.join(missing_barcodes) or 'unscanned'}{wh_note}",
                    batch_id=batch.batch_id,
                )
            blocked_count += 1
            missing_shipments.append(
                {
                    "shipment_id": s.shipment_id,
                    "master_awb": s.master_awb,
                    "pieces_scanned": scanned_count,
                    "pieces_expected": s.expected_box_count,
                    "missing_barcodes": missing_barcodes,
                    "other_warehouses": other_piece_warehouses,
                }
            )
            continue

        if heavy and s.lifecycle_state != "CUSTOMER_CONFIRMED":
            unconfirmed_heavy_units += units
            est_disp = max(1, round(units / 1.5))
            displaced_std_est += est_disp
            unconfirmed_heavy_shipments.append(
                {
                    "shipment_id": s.shipment_id,
                    "master_awb": s.master_awb,
                    "weight_kg": round(float(s.weight_kg or 0.0), 1),
                    "volume_units": units,
                    "estimated_displaced_standard_parcels": est_disp,
                    "lifecycle_state": s.lifecycle_state,
                }
            )
            blocked_count += 1
            continue

        if (
            mutate_states
            and batch.status == "open"
            and s.lifecycle_state in {"AT_HUB", "CUSTOMER_CONFIRMED", "CUSTOMER_RESCHEDULED", "DISPATCH_BLOCKED"}
        ):
            transition_shipment(
                db,
                s,
                "READY_FOR_DISPATCH",
                actor=actor,
                action="VALIDATION_PASSED",
                reason=f"Batch {batch.batch_id} validation passed",
                batch_id=batch.batch_id,
            )
        ready_count += 1

    vtype = getattr(batch, "vehicle_type", "delivery_van") or "delivery_van"
    max_w = float(getattr(batch, "max_weight_kg", 500.0) or 500.0)
    max_u = int(getattr(batch, "max_volume_units", 45) or 45)
    loaded_weight_kg = round(loaded_weight_kg, 2)
    weight_util_pct = round((loaded_weight_kg / max_w) * 100.0, 1) if max_w > 0 else 0.0
    volume_util_pct = round((loaded_volume_units / max_u) * 100.0, 1) if max_u > 0 else 0.0
    vehicle_overloaded = loaded_weight_kg > max_w or loaded_volume_units > max_u
    unconf_heavy_vol_pct = round((unconfirmed_heavy_units / max_u) * 100.0, 1) if max_u > 0 else 0.0

    if heavy_shipment_count > 0 and has_fragile:
        handling_advisories.append(
            "Mixed heavy & fragile load: load heavy boxes on vehicle floor base and isolate fragile parcels on top shelving."
        )
    elif heavy_shipment_count > 0:
        handling_advisories.append(
            "Heavy freight present: verify pre-dispatch customer slot confirmation and lift-gate / helper assignment."
        )
    if uninspected_sensitive > 0:
        handling_advisories.append(
            f"{uninspected_sensitive} heavy/fragile parcel(s) have no dock CV photo check logged yet — inspect condition before bay loading."
        )

    duplicate_scans = [sc for sc in scans if sc.scan_outcome == "duplicate"]
    excess_scans = [sc for sc in scans if sc.scan_outcome == "excess"]
    foreign_scans = [sc for sc in scans if sc.scan_outcome == "foreign"]
    unresolved_excess = [sc for sc in excess_scans if not sc.resolved]
    unresolved_foreign = [sc for sc in foreign_scans if not sc.resolved]

    blocking_issues: list[str] = []
    if len(shipments) == 0:
        blocking_issues.append("Batch has no shipments assigned")
    if held_shipments:
        blocking_issues.append(
            f"{len(held_shipments)} shipment(s) on Hard Hold must be removed from the batch"
        )
    if damaged_shipments:
        blocking_issues.append(
            f"{len(damaged_shipments)} shipment(s) flagged DAMAGED_HOLD by dock CV inspection must be detached before dispatch"
        )
    if address_change_shipments:
        blocking_issues.append(
            f"{len(address_change_shipments)} shipment(s) have unverified Address A -> B delivery changes pending reroute resolution"
        )
    if missing_shipments:
        missing_count = sum(m["pieces_expected"] - m["pieces_scanned"] for m in missing_shipments)
        blocking_issues.append(
            f"{len(missing_shipments)} shipment(s) missing {missing_count} box scan(s) (scan, Hard Hold, or Authorize Split)"
        )
    if unconfirmed_heavy_shipments:
        blocking_issues.append(
            f"{len(unconfirmed_heavy_shipments)} heavy shipment(s) ({unconf_heavy_vol_pct}% vehicle space, ~{displaced_std_est} std parcels) lack customer confirmation"
        )
    if cross_hub_order_alerts:
        blocking_issues.append(
            f"{len(cross_hub_order_alerts)} shipment(s) belong to orders with boxes/shipments still in another warehouse"
        )
    if vehicle_overloaded:
        blocking_issues.append(
            f"Vehicle capacity exceeded ({loaded_weight_kg}/{max_w} kg, {loaded_volume_units}/{max_u} vol units) — upgrade vehicle or detach loads"
        )
    if unresolved_excess:
        blocking_issues.append(f"{len(unresolved_excess)} unresolved excess barcode scan(s)")
    if unresolved_foreign:
        blocking_issues.append(f"{len(unresolved_foreign)} unresolved foreign barcode scan(s)")

    can_close = len(blocking_issues) == 0

    if mutate_states and batch.status == "open":
        batch.validation_status = "passed" if can_close else "failed"
        db.flush()

    return {
        "batch": batch,
        "shipments": shipments,
        "scans": scans,
        "total_expected_pieces": total_expected,
        "total_scanned_pieces": total_scanned,
        "missing_piece_count": sum(m["pieces_expected"] - m["pieces_scanned"] for m in missing_shipments),
        "ready_count": ready_count,
        "blocked_count": blocked_count,
        "missing_shipments": missing_shipments,
        "held_shipments": held_shipments,
        "damaged_shipments": damaged_shipments,
        "unconfirmed_heavy_shipments": unconfirmed_heavy_shipments,
        "address_change_shipments": address_change_shipments,
        "cross_hub_order_alerts": cross_hub_order_alerts,
        "handling_advisories": handling_advisories,
        "vehicle_type": vtype,
        "max_weight_kg": max_w,
        "max_volume_units": max_u,
        "loaded_weight_kg": loaded_weight_kg,
        "loaded_volume_units": loaded_volume_units,
        "weight_utilization_pct": weight_util_pct,
        "volume_utilization_pct": volume_util_pct,
        "vehicle_overloaded": vehicle_overloaded,
        "heavy_shipment_count": heavy_shipment_count,
        "unconfirmed_heavy_count": len(unconfirmed_heavy_shipments),
        "unconfirmed_heavy_volume_pct": unconf_heavy_vol_pct,
        "displaced_standard_parcel_estimate": displaced_std_est,
        "address_change_count": len(address_change_shipments),
        "cross_hub_alert_count": len(cross_hub_order_alerts),
        "duplicate_count": len(duplicate_scans),
        "excess_count": len(excess_scans),
        "foreign_count": len(foreign_scans),
        "unresolved_excess_count": len(unresolved_excess),
        "unresolved_foreign_count": len(unresolved_foreign),
        "blocking_issues": blocking_issues,
        "can_close": can_close,
    }


def close_batch(
    db: Session,
    batch: DispatchBatch,
    *,
    actor: str,
    override_reason: str | None = None,
    force_override: bool = False,
) -> dict:
    """Validate and close a dispatch batch, enforcing MPS, CV damage, address-change, heavy-confirm, and vehicle capacity gates."""
    if batch.status == "closed":
        raise HTTPException(status_code=409, detail=f"Batch {batch.batch_id} is already closed")

    report = evaluate_batch_validation(db, batch, mutate_states=True, actor=actor)
    hard_blockers_exist = (
        len(report["shipments"]) == 0
        or len(report["held_shipments"]) > 0
        or len(report["missing_shipments"]) > 0
        or len(report["damaged_shipments"]) > 0
        or len(report["address_change_shipments"]) > 0
    )

    if hard_blockers_exist:
        record_audit(
            db,
            actor=actor,
            supervisor_action="BATCH_CLOSURE_BLOCKED",
            batch_id=batch.batch_id,
            override_reason="; ".join(report["blocking_issues"]),
            details={"blocking_issues": report["blocking_issues"]},
        )
        db.commit()
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Dispatch closure blocked by operational integrity checks",
                "blocking_issues": report["blocking_issues"],
                "missing_shipments": report["missing_shipments"],
                "held_shipments": report["held_shipments"],
                "address_change_shipments": report["address_change_shipments"],
            },
        )

    overridable_blockers = (
        report["unresolved_excess_count"]
        + report["unresolved_foreign_count"]
        + report["unconfirmed_heavy_count"]
        + report["cross_hub_alert_count"]
        + (1 if report["vehicle_overloaded"] else 0)
    )
    used_override = False
    if overridable_blockers > 0:
        if not force_override or not (override_reason and override_reason.strip()):
            record_audit(
                db,
                actor=actor,
                supervisor_action="BATCH_CLOSURE_BLOCKED",
                batch_id=batch.batch_id,
                override_reason="; ".join(report["blocking_issues"]),
                details={"blocking_issues": report["blocking_issues"]},
            )
            db.commit()
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Resolve unconfirmed heavy loads, cross-hub alerts, capacity, or scan anomalies (or supply a supervisor override_reason)",
                    "blocking_issues": report["blocking_issues"],
                    "unconfirmed_heavy_shipments": report["unconfirmed_heavy_shipments"],
                    "cross_hub_order_alerts": report["cross_hub_order_alerts"],
                },
            )
        for sc in report["scans"]:
            if sc.scan_outcome in {"excess", "foreign"} and not sc.resolved:
                sc.resolved = True
                sc.resolved_by = actor.strip() or "supervisor"
                sc.resolved_reason = override_reason.strip()
        used_override = True

    for s in report["shipments"]:
        if s.lifecycle_state != "READY_FOR_DISPATCH":
            transition_shipment(
                db,
                s,
                "READY_FOR_DISPATCH",
                actor=actor,
                action="VALIDATION_PASSED",
                batch_id=batch.batch_id,
            )
        target = "SPLIT_DISPATCHED" if s.split_authorized else "DISPATCHED"
        transition_shipment(
            db,
            s,
            target,
            actor=actor,
            action="BATCH_DISPATCHED",
            reason=s.split_reason if s.split_authorized else f"Dispatched in {batch.batch_id}",
            batch_id=batch.batch_id,
        )

    batch.status = "closed"
    batch.validation_status = "overridden" if used_override else "passed"
    batch.closed_at = get_now()
    if used_override:
        batch.override_reason = override_reason.strip()
        batch.override_by = actor.strip() or "supervisor"

    record_audit(
        db,
        actor=actor,
        supervisor_action="BATCH_CLOSED",
        batch_id=batch.batch_id,
        override_reason=override_reason if used_override else None,
        details={
            "shipment_count": len(report["shipments"]),
            "validation_status": batch.validation_status,
        },
    )
    db.commit()
    db.refresh(batch)
    return evaluate_batch_validation(db, batch, mutate_states=False, actor=actor)


def apply_hard_hold(
    db: Session,
    shipment: Shipment,
    *,
    actor: str,
    reason: str,
    hold_days: int = 1,
    hold_until: date | None = None,
) -> Shipment:
    """Place a shipment on Hard Hold, detaching it from any open dispatch batch."""
    if not actor.strip():
        raise HTTPException(status_code=400, detail="actor is required")
    if not reason.strip():
        raise HTTPException(status_code=400, detail="reason is required for Hard Hold")
    if shipment.lifecycle_state in DISPATCHED_STATES:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot place {shipment.master_awb} on Hard Hold in state {shipment.lifecycle_state}",
        )

    today = get_today()
    max_date = today + timedelta(days=settings.max_hold_days)
    target_date = hold_until if hold_until is not None else today + timedelta(days=hold_days)
    if target_date < today or target_date > max_date:
        raise HTTPException(
            status_code=400,
            detail=f"hold_until must be between {today.isoformat()} and {max_date.isoformat()} (max {settings.max_hold_days} days)",
        )

    previous_batch_id = shipment.dispatch_batch_id
    already_held = shipment.lifecycle_state == "HELD"
    shipment.dispatch_batch_id = None
    shipment.hold_until = target_date
    shipment.hold_reason = reason.strip()
    shipment.split_authorized = False
    shipment.split_reason = None
    shipment.split_authorized_by = None
    shipment.split_dispatched_boxes = None

    if already_held:
        record_audit(
            db,
            actor=actor,
            supervisor_action="HARD_HOLD",
            shipment_id=shipment.shipment_id,
            batch_id=previous_batch_id,
            override_reason=reason.strip(),
            from_state="HELD",
            to_state="HELD",
            details={"hold_until": target_date.isoformat(), "updated": True},
        )
    else:
        transition_shipment(
            db,
            shipment,
            "HELD",
            actor=actor,
            reason=reason.strip(),
            action="HARD_HOLD",
            batch_id=previous_batch_id,
            details={
                "hold_until": target_date.isoformat(),
                "detached_from_batch": previous_batch_id,
            },
        )
    db.commit()
    db.refresh(shipment)
    return shipment


def release_hard_hold(
    db: Session,
    shipment: Shipment,
    *,
    actor: str,
    reason: str,
    target_state: str = "AT_HUB",
) -> Shipment:
    """Release a shipment from Hard Hold via backend-enforced transition."""
    if shipment.lifecycle_state != "HELD":
        raise HTTPException(status_code=409, detail=f"Shipment {shipment.master_awb} is not in HELD state")
    if not reason.strip():
        raise HTTPException(status_code=400, detail="reason is required to release Hard Hold")

    transition_shipment(
        db,
        shipment,
        target_state,
        actor=actor,
        reason=reason.strip(),
        action="RELEASE_HOLD",
    )
    db.commit()
    db.refresh(shipment)
    return shipment


def authorize_split_dispatch(
    db: Session,
    shipment: Shipment,
    *,
    actor: str,
    override_reason: str,
) -> Shipment:
    """Authorize dispatching the scanned subset of an incomplete multi-piece shipment."""
    if not actor.strip():
        raise HTTPException(status_code=400, detail="actor is required")
    if len(override_reason.strip()) < 3:
        raise HTTPException(status_code=400, detail="override_reason (min 3 characters) is required")
    if shipment.lifecycle_state == "HELD" or shipment.lifecycle_state in DISPATCHED_STATES:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot authorize split dispatch for {shipment.master_awb} in state {shipment.lifecycle_state}",
        )
    if shipment.split_authorized:
        raise HTTPException(status_code=409, detail=f"Split dispatch is already authorized for {shipment.master_awb}")

    scanned = count_scanned_pieces(db, shipment.shipment_id)
    if shipment.expected_box_count <= 1:
        raise HTTPException(status_code=409, detail="Authorized Split Dispatch only applies to multi-piece shipments")
    if scanned <= 0:
        raise HTTPException(status_code=409, detail="Cannot split-dispatch when 0 pieces have been scanned")
    if scanned >= shipment.expected_box_count:
        raise HTTPException(status_code=409, detail="All expected pieces are scanned; use normal dispatch instead")

    shipment.split_authorized = True
    shipment.split_reason = override_reason.strip()
    shipment.split_authorized_by = actor.strip()
    shipment.split_dispatched_boxes = scanned

    transition_shipment(
        db,
        shipment,
        "READY_FOR_DISPATCH",
        actor=actor,
        reason=override_reason.strip(),
        action="AUTHORIZED_SPLIT_DISPATCH",
        batch_id=shipment.dispatch_batch_id,
        details={
            "scanned_boxes": scanned,
            "expected_boxes": shipment.expected_box_count,
        },
    )
    db.commit()
    db.refresh(shipment)
    return shipment
