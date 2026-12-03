import base64
import struct
from datetime import timedelta
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy.orm import Session, joinedload
from app.clock import get_now, get_today
from app.config import settings
from app.models import CVInspection, HubOperation, Shipment, ShipmentPiece
from app.services.aging import evaluate_shipment_aging
from app.services.audit import record_audit
from app.services.dispatch import apply_hard_hold
from app.services.state_machine import ACTIVE_HUB_STATES, DISPATCHED_STATES

SIZE_UNITS: dict[str, int] = {"small": 1, "medium": 2, "large": 4, "bulky": 7}

FLAG_PENALTIES: dict[str, int] = {
    "crushed_corner": 32,
    "wet_stain": 40,
    "torn_tape": 28,
    "illegible_barcode": 35,
    "label_mismatch": 50,
    "minor_scuff": 15,
}


def _inspect_image_header(image_base64: str | None) -> tuple[str, int | None, int | None]:
    """Parse basic PNG/JPEG/WEBP dimensions using Python stdlib only."""
    if not image_base64:
        return "simulated", None, None
    raw_b64 = image_base64.split(",", 1)[-1].strip()
    try:
        data = base64.b64decode(raw_b64, validate=False)
    except Exception:
        return "unknown", None, None

    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", data[16:24])
        return "png", int(w), int(h)

    if len(data) >= 4 and data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack(">HH", data[i + 5 : i + 9])
                return "jpeg", int(w), int(h)
            if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            if i + 4 <= len(data):
                seg_len = struct.unpack(">H", data[i + 2 : i + 4])[0]
                i += 2 + max(2, seg_len)
            else:
                break
        return "jpeg", None, None

    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", None, None

    return "binary", None, None


def get_congestion_and_forecast(db: Session) -> dict:
    """Compute Phase 7 hub congestion diagnostics, clearance recommendations, and 7-day forecast."""
    today = get_today()
    hub = db.query(HubOperation).first()
    max_units = hub.max_capacity_units if hub and hub.max_capacity_units > 0 else 280
    threshold = hub.congestion_threshold if hub else settings.congestion_threshold

    active = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer))
        .filter(Shipment.lifecycle_state.in_(ACTIVE_HUB_STATES))
        .all()
    )

    occupied_units = sum(SIZE_UNITS.get(s.shipment_size, 1) for s in active)
    occupancy_pct = round((occupied_units / max_units) * 100.0, 1)
    threshold_units = int(round(max_units * threshold))
    is_congested = occupancy_pct >= (threshold * 100.0)

    # Clear candidates: ready/bulky/critical SLA shipments freeing capacity today
    clear_candidates: list[dict] = []
    defer_candidates: list[dict] = []

    for s in active:
        units = SIZE_UNITS.get(s.shipment_size, 1)
        aging = evaluate_shipment_aging(s, today)
        days_early = max(0, (s.promised_date - today).days)

        if s.lifecycle_state in {"READY_FOR_DISPATCH", "CUSTOMER_CONFIRMED"} or aging["escalation_required"]:
            clear_candidates.append(
                {
                    "shipment_id": s.shipment_id,
                    "master_awb": s.master_awb,
                    "shipment_size": s.shipment_size,
                    "units": units,
                    "lifecycle_state": s.lifecycle_state,
                    "priority_score": aging["priority_score"],
                    "rationale": (
                        f"Frees {units} unit(s) · {aging['aging_rule_summary']}"
                    ),
                }
            )
        elif days_early >= 2 and s.lifecycle_state == "AT_HUB" and not aging["escalation_required"]:
            defer_candidates.append(
                {
                    "shipment_id": s.shipment_id,
                    "master_awb": s.master_awb,
                    "shipment_size": s.shipment_size,
                    "units": units,
                    "days_early": days_early,
                    "rationale": f"Early by {days_early}d; can stage off-floor if dock congests",
                }
            )

    clear_candidates.sort(key=lambda x: (-x["units"], -x["priority_score"]))
    defer_candidates.sort(key=lambda x: (-x["units"], -x["days_early"]))

    # Estimate units freed if top ready/escalation loads dispatch today
    projected_freed = sum(c["units"] for c in clear_candidates[:15])
    post_dispatch_units = max(0, occupied_units - projected_freed)

    # Historical arrival seasonality by weekday (0=Mon..6=Sun)
    all_shipments = db.query(Shipment.hub_arrival_date, Shipment.shipment_size, Shipment.hold_until, Shipment.lifecycle_state).all()
    weekday_dates: dict[int, set] = {d: set() for d in range(7)}
    weekday_counts: dict[int, int] = {d: 0 for d in range(7)}
    avg_unit_weight = (occupied_units / len(active)) if active else 2.2

    for arr_date, _size, _hold, _state in all_shipments:
        if arr_date:
            wd = arr_date.weekday()
            weekday_dates[wd].add(arr_date)
            weekday_counts[wd] += 1

    # Baseline daily inbound derived from active recent volume or historical average
    recent_active_count = sum(1 for s in active if s.hub_arrival_date >= today - timedelta(days=1))
    base_daily = max(12.0, recent_active_count / 2.0)

    day_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    weekday_avgs = {
        d: (weekday_counts[d] / len(weekday_dates[d])) if weekday_dates[d] else base_daily
        for d in range(7)
    }
    overall_avg = sum(weekday_avgs.values()) / 7.0 or 1.0

    hold_releases_by_day: dict = {}
    for s in active:
        if s.lifecycle_state == "HELD" and s.hold_until:
            hold_releases_by_day[s.hold_until] = hold_releases_by_day.get(s.hold_until, 0) + 1

    forecast_7d: list[dict] = []
    running_units = float(occupied_units)
    for offset in range(7):
        f_date = today + timedelta(days=offset)
        wd = f_date.weekday()
        season_factor = max(0.65, min(1.45, weekday_avgs[wd] / overall_avg))
        pred_inbound = int(round(base_daily * season_factor))
        inbound_units = pred_inbound * avg_unit_weight
        # Estimated daily dispatch clearance capacity (~88% of inbound + backlog if not congested)
        cleared_units = (
            projected_freed
            if offset == 0
            else min(running_units * 0.42, max(25.0, inbound_units * 0.96))
        )
        running_units = max(10.0, running_units + inbound_units - cleared_units)
        proj_pct = round((running_units / max_units) * 100.0, 1)
        forecast_7d.append(
            {
                "date": f_date.isoformat(),
                "day": day_names[wd],
                "predicted_inbound": pred_inbound,
                "scheduled_hold_releases": hold_releases_by_day.get(f_date, 0),
                "projected_units": int(round(running_units)),
                "projected_occupancy_pct": proj_pct,
                "over_threshold": proj_pct >= (threshold * 100.0),
            }
        )

    return {
        "hub_id": hub.hub_id if hub else "HUB-BLR-01",
        "hub_name": hub.name if hub else "Bengaluru Central Demonstration Hub",
        "business_date": today.isoformat(),
        "occupied_units_estimated": occupied_units,
        "max_capacity_units": max_units,
        "threshold_units": threshold_units,
        "congestion_threshold_pct": round(threshold * 100.0, 1),
        "occupancy_pct_estimated": occupancy_pct,
        "is_congested": is_congested,
        "post_dispatch_units_estimated": post_dispatch_units,
        "post_dispatch_occupancy_pct": round((post_dispatch_units / max_units) * 100.0, 1),
        "estimation_note": "Unit occupancy & 7-day volumes are modeled estimates from shipment size weights and weekday arrival seasonality.",
        "clear_candidates": clear_candidates[:8],
        "defer_candidates": defer_candidates[:8],
        "forecast_7d": forecast_7d,
    }


def inspect_box_cv(
    db: Session,
    *,
    shipment_id: str,
    piece_id: str | None = None,
    filename: str = "dock_capture.png",
    image_base64: str | None = None,
    damage_flags: list[str] | None = None,
    simulated_condition: str | None = None,
    auto_hold_if_damaged: bool = True,
    actor: str = "cv_inspector",
) -> dict:
    """Prototype CV box & barcode inspection analyzer (reads image metadata + defect scoring)."""
    shipment = (
        db.query(Shipment)
        .options(joinedload(Shipment.pieces))
        .filter(Shipment.shipment_id == shipment_id)
        .first()
    )
    if not shipment:
        raise HTTPException(status_code=404, detail="Shipment not found")

    target_piece: ShipmentPiece | None = None
    if piece_id:
        target_piece = next((p for p in shipment.pieces if p.piece_id == piece_id), None)
        if not target_piece:
            raise HTTPException(status_code=404, detail="Piece not found on shipment")
    elif shipment.pieces:
        target_piece = sorted(shipment.pieces, key=lambda p: p.piece_number)[0]

    img_fmt, width_px, height_px = _inspect_image_header(image_base64)
    flags = [f.strip().lower() for f in (damage_flags or []) if f.strip()]

    if not flags and simulated_condition:
        cond = simulated_condition.strip().lower()
        if cond == "damaged":
            flags = ["crushed_corner", "torn_tape"]
        elif cond == "minor_scuff":
            flags = ["minor_scuff"]
        elif cond == "illegible_barcode":
            flags = ["illegible_barcode", "label_mismatch"]

    score = 98
    for fl in flags:
        score -= FLAG_PENALTIES.get(fl, 20)
    if width_px is not None and width_px < 320:
        score -= 8
        flags.append("low_resolution_capture")
    score = max(10, min(100, score))

    if score >= 80:
        grade = "PASS"
    elif score >= 55:
        grade = "MINOR_SCUFF"
    else:
        grade = "DAMAGED_HOLD"

    barcode_ok = not any(f in flags for f in ("illegible_barcode", "label_mismatch"))
    detected_barcode = (
        (target_piece.child_awb if target_piece else shipment.master_awb)
        if barcode_ok
        else None
    )

    notes_parts = [f"Format={img_fmt}"]
    if width_px and height_px:
        notes_parts.append(f"Resolution={width_px}x{height_px}px")
    notes_parts.append(
        f"Flags={', '.join(flags)}" if flags else "No structural or label defects detected"
    )
    notes = " · ".join(notes_parts)

    rec = CVInspection(
        inspection_id=f"CV-{uuid4().hex[:10].upper()}",
        shipment_id=shipment.shipment_id,
        piece_id=target_piece.piece_id if target_piece else None,
        filename=filename[:200] or "dock_capture.png",
        image_format=img_fmt,
        width_px=width_px,
        height_px=height_px,
        cv_integrity_score=score,
        condition_grade=grade,
        detected_flags=flags,
        barcode_detected=detected_barcode,
        notes=notes,
        inspector=actor.strip() or "cv_inspector",
        inspected_at=get_now(),
    )
    db.add(rec)
    db.flush()

    record_audit(
        db,
        actor=actor,
        supervisor_action="CV_BOX_INSPECTION",
        shipment_id=shipment.shipment_id,
        override_reason=f"CV {grade} ({score}/100): {notes}",
        details={
            "inspection_id": rec.inspection_id,
            "condition_grade": grade,
            "cv_integrity_score": score,
            "flags": flags,
        },
    )

    auto_held = False
    if (
        auto_hold_if_damaged
        and grade == "DAMAGED_HOLD"
        and shipment.lifecycle_state not in {"HELD", *DISPATCHED_STATES}
    ):
        apply_hard_hold(
            db,
            shipment,
            actor=actor,
            reason=f"CV inspection flagged {grade} ({score}/100): {', '.join(flags)}",
            hold_days=2,
        )
        auto_held = True
    else:
        db.commit()

    db.refresh(rec)
    return {
        "inspection_id": rec.inspection_id,
        "shipment_id": rec.shipment_id,
        "master_awb": shipment.master_awb,
        "piece_id": rec.piece_id,
        "filename": rec.filename,
        "image_format": rec.image_format,
        "width_px": rec.width_px,
        "height_px": rec.height_px,
        "cv_integrity_score": rec.cv_integrity_score,
        "condition_grade": rec.condition_grade,
        "detected_flags": rec.detected_flags or [],
        "barcode_detected": rec.barcode_detected,
        "notes": rec.notes,
        "inspector": rec.inspector,
        "inspected_at": rec.inspected_at,
        "auto_held": auto_held,
        "resulting_state": shipment.lifecycle_state,
    }


def list_cv_inspections(db: Session, *, shipment_id: str | None = None, limit: int = 50) -> list[dict]:
    q = db.query(CVInspection, Shipment).join(Shipment, CVInspection.shipment_id == Shipment.shipment_id)
    if shipment_id:
        q = q.filter(CVInspection.shipment_id == shipment_id)
    rows = q.order_by(CVInspection.inspected_at.desc()).limit(limit).all()
    return [
        {
            "inspection_id": r.inspection_id,
            "shipment_id": r.shipment_id,
            "master_awb": s.master_awb,
            "piece_id": r.piece_id,
            "filename": r.filename,
            "image_format": r.image_format,
            "width_px": r.width_px,
            "height_px": r.height_px,
            "cv_integrity_score": r.cv_integrity_score,
            "condition_grade": r.condition_grade,
            "detected_flags": r.detected_flags or [],
            "barcode_detected": r.barcode_detected,
            "notes": r.notes,
            "inspector": r.inspector,
            "inspected_at": r.inspected_at,
            "auto_held": False,
            "resulting_state": s.lifecycle_state,
        }
        for r, s in rows
    ]
