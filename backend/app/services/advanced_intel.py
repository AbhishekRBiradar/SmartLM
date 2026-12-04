from datetime import timedelta
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy.orm import Session, joinedload
from app.clock import get_now, get_today
from app.config import settings
from app.models import CVInspection, HubOperation, Shipment, ShipmentPiece
from app.services.aging import evaluate_shipment_aging
from app.services.audit import record_audit
from app.services.damage_cv import (
    decode_image_bytes,
    extract_pixel_features,
    get_vision_damage_model,
    predict_damage_from_pixels,
    score_pixel_baseline,
)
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
    """CV box inspection combining real PNG RGB pixel extraction, trained pixel classifier, and dock defect flags."""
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

    img_fmt, width_px, height_px, decoded_rgb = decode_image_bytes(image_base64)
    flags = [f.strip().lower() for f in (damage_flags or []) if f.strip()]

    pixel_features: dict[str, float] | None = None
    damage_prob: float | None = None
    analysis_mode = "header_or_flags_only"

    if decoded_rgb is not None:
        sw, sh, pix = decoded_rgb
        pixel_features = extract_pixel_features(sw, sh, pix)
        base_prob, pixel_clues = score_pixel_baseline(pixel_features)
        pixel_features["baseline_prob"] = base_prob

        # Use trained vision classifier directly on images large enough for parcel texture extraction (>= 16x16)
        if (width_px or 0) >= 16 and (height_px or 0) >= 16:
            damage_prob = predict_damage_from_pixels(pixel_features)
            analysis_mode = "trained_vision_model"
            for clue in pixel_clues:
                if clue not in flags:
                    flags.append(clue)
        else:
            damage_prob = base_prob
            analysis_mode = "pixel_baseline"

    if not flags and simulated_condition:
        cond = simulated_condition.strip().lower()
        if cond == "damaged":
            flags = ["crushed_corner", "torn_tape"]
            analysis_mode = "simulated_preset"
        elif cond == "minor_scuff":
            flags = ["minor_scuff"]
            analysis_mode = "simulated_preset"
        elif cond == "illegible_barcode":
            flags = ["illegible_barcode", "label_mismatch"]
            analysis_mode = "simulated_preset"
    elif damage_flags:
        analysis_mode = (
            "trained_vision_plus_flags" if analysis_mode == "trained_vision_model" else "operator_flags"
        )

    score = 98
    if damage_prob is not None and analysis_mode in {"trained_vision_model", "trained_vision_plus_flags"}:
        score = int(round((1.0 - damage_prob) * 100.0))

    for fl in flags:
        if fl in FLAG_PENALTIES:
            score -= FLAG_PENALTIES[fl]
        elif fl.startswith("pixel_"):
            score -= 6
        else:
            score -= 20

    if width_px is not None and width_px < 320 and analysis_mode != "trained_vision_model":
        score -= 8
        flags.append("low_resolution_capture")
    elif width_px is not None and width_px < 320:
        flags.append("low_resolution_capture")

    score = max(10, min(100, score))

    if damage_prob is None:
        damage_prob = round(1.0 - (score / 100.0), 4)

    if score >= 80 and (damage_prob is None or damage_prob < 0.45):
        grade = "PASS"
    elif score >= 55 and (damage_prob is None or damage_prob < 0.65):
        grade = "MINOR_SCUFF"
    else:
        grade = "DAMAGED_HOLD"

    barcode_ok = not any(f in flags for f in ("illegible_barcode", "label_mismatch"))
    detected_barcode = (
        (target_piece.child_awb if target_piece else shipment.master_awb)
        if barcode_ok
        else None
    )

    notes_parts = [f"Mode={analysis_mode}", f"Format={img_fmt}"]
    if width_px and height_px:
        notes_parts.append(f"Resolution={width_px}x{height_px}px")
    if pixel_features:
        notes_parts.append(
            f"DarkStain={pixel_features.get('dark_stain_ratio', 0):.2f} Edge={pixel_features.get('edge_density', 0):.2f}"
        )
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
        analysis_mode=analysis_mode,
        damage_probability=damage_prob,
        pixel_features=pixel_features,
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
        override_reason=f"CV {grade} ({score}/100, {analysis_mode}): {notes}",
        details={
            "inspection_id": rec.inspection_id,
            "condition_grade": grade,
            "cv_integrity_score": score,
            "damage_probability": damage_prob,
            "analysis_mode": analysis_mode,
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
        "analysis_mode": rec.analysis_mode,
        "damage_probability": rec.damage_probability,
        "pixel_features": rec.pixel_features,
        "notes": rec.notes,
        "inspector": rec.inspector,
        "inspected_at": rec.inspected_at,
        "verified_damaged": getattr(rec, "verified_damaged", None),
        "verified_by": getattr(rec, "verified_by", None),
        "verified_at": getattr(rec, "verified_at", None),
        "auto_held": auto_held,
        "resulting_state": shipment.lifecycle_state,
    }


def verify_cv_inspection(
    db: Session,
    *,
    inspection_id: str,
    verified_damaged: bool,
    notes: str | None = None,
    actor: str = "supervisor",
) -> dict:
    """Record ground-truth parcel condition verification on a stored dock CV inspection."""
    rec = db.query(CVInspection).filter(CVInspection.inspection_id == inspection_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="CV inspection not found")
    shipment = db.query(Shipment).filter(Shipment.shipment_id == rec.shipment_id).first()
    if not shipment:
        raise HTTPException(status_code=404, detail="Linked shipment not found")

    now = get_now()
    rec.verified_damaged = bool(verified_damaged)
    rec.verified_by = actor.strip() or "supervisor"
    rec.verified_at = now
    if notes and notes.strip():
        rec.notes = f"{rec.notes} · Verified: {notes.strip()}" if rec.notes else f"Verified: {notes.strip()}"

    record_audit(
        db,
        actor=actor,
        supervisor_action="CV_OUTCOME_VERIFIED",
        shipment_id=shipment.shipment_id,
        override_reason=f"Verified parcel damaged={verified_damaged} (predicted={rec.condition_grade})",
        details={
            "inspection_id": rec.inspection_id,
            "condition_grade": rec.condition_grade,
            "verified_damaged": bool(verified_damaged),
        },
    )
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
        "analysis_mode": rec.analysis_mode,
        "damage_probability": rec.damage_probability,
        "pixel_features": rec.pixel_features,
        "notes": rec.notes,
        "inspector": rec.inspector,
        "inspected_at": rec.inspected_at,
        "verified_damaged": rec.verified_damaged,
        "verified_by": rec.verified_by,
        "verified_at": rec.verified_at,
        "auto_held": False,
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
            "analysis_mode": getattr(r, "analysis_mode", "pixel_baseline") or "pixel_baseline",
            "damage_probability": getattr(r, "damage_probability", None),
            "pixel_features": getattr(r, "pixel_features", None),
            "notes": r.notes,
            "inspector": r.inspector,
            "inspected_at": r.inspected_at,
            "verified_damaged": getattr(r, "verified_damaged", None),
            "verified_by": getattr(r, "verified_by", None),
            "verified_at": getattr(r, "verified_at", None),
            "auto_held": False,
            "resulting_state": s.lifecycle_state,
        }
        for r, s in rows
    ]


def get_cv_benchmark_metrics() -> dict:
    """Return comparison metrics between pixel heuristic baseline and trained pixel vision classifier."""
    m = get_vision_damage_model()
    return {
        "train_samples": m.train_samples,
        "test_samples": m.test_samples,
        "baseline_metrics": m.baseline_metrics,
        "trained_metrics": m.trained_metrics,
        "trained_at": m.trained_at,
        "dataset_note": m.dataset_note,
    }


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
