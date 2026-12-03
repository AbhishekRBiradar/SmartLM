from datetime import date, timedelta
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy.orm import Session, joinedload
from app.clock import get_now, get_today
from app.config import settings
from app.models import BoxScan, DispatchBatch, HubOperation, Shipment, ShipmentPiece
from app.services.audit import record_audit
from app.services.state_machine import (
    DISPATCHED_STATES,
    count_scanned_pieces,
    transition_shipment,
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

    batch = DispatchBatch(
        batch_id=resolved_id,
        hub_id=resolved_hub,
        dispatch_date=dispatch_date or get_today(),
        cut_off_time=cut_off_time.strip() or "09:00",
        status="open",
        validation_status="pending",
        default_rider_id=(default_rider_id or "").strip().upper() or None,
        bag_seal_no=(bag_seal_no or "").strip().upper() or None,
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
    shipment_updates: list[dict] | None = None,
    actor: str = "supervisor",
) -> DispatchBatch:
    """Update rider and Bag seal no metadata on a batch and its assigned shipments."""
    if default_rider_id is not None:
        batch.default_rider_id = default_rider_id.strip().upper() or None
    if bag_seal_no is not None:
        batch.bag_seal_no = bag_seal_no.strip().upper() or None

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
    """Evaluate missing pieces, held shipments, and barcode anomalies for a batch."""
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

    missing_shipments: list[dict] = []
    held_shipments: list[dict] = []
    ready_count = 0
    blocked_count = 0
    total_expected = 0
    total_scanned = 0

    for s in shipments:
        ordered_pieces = sorted(s.pieces, key=lambda p: p.piece_number)
        scanned_pieces = [p for p in ordered_pieces if p.scan_status == "scanned"]
        missing_barcodes = [p.child_awb for p in ordered_pieces if p.scan_status != "scanned"]
        scanned_count = len(scanned_pieces)
        total_expected += s.expected_box_count
        total_scanned += scanned_count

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

        is_complete = scanned_count >= s.expected_box_count and s.expected_box_count >= 1
        is_split_ready = bool(s.split_authorized) and scanned_count > 0

        if not is_complete and not is_split_ready:
            if mutate_states and s.lifecycle_state not in {"DISPATCH_BLOCKED", *DISPATCHED_STATES}:
                transition_shipment(
                    db,
                    s,
                    "DISPATCH_BLOCKED",
                    actor=actor,
                    action="VALIDATION_BLOCKED",
                    reason=f"Missing {len(missing_barcodes)} piece(s): {', '.join(missing_barcodes) or 'unscanned'}",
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
                }
            )
        else:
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
    if missing_shipments:
        missing_count = sum(m["pieces_expected"] - m["pieces_scanned"] for m in missing_shipments)
        blocking_issues.append(
            f"{len(missing_shipments)} shipment(s) missing {missing_count} box scan(s) (scan, Hard Hold, or Authorize Split)"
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
    """Validate and close a dispatch batch, enforcing missing-piece and anomaly gates."""
    if batch.status == "closed":
        raise HTTPException(status_code=409, detail=f"Batch {batch.batch_id} is already closed")

    report = evaluate_batch_validation(db, batch, mutate_states=True, actor=actor)
    hard_blockers_exist = (
        len(report["shipments"]) == 0
        or len(report["held_shipments"]) > 0
        or len(report["missing_shipments"]) > 0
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
            },
        )

    unresolved_anomalies = report["unresolved_excess_count"] + report["unresolved_foreign_count"]
    used_override = False
    if unresolved_anomalies > 0:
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
                    "message": "Resolve excess/foreign barcode scans or supply a supervisor override_reason",
                    "blocking_issues": report["blocking_issues"],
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
