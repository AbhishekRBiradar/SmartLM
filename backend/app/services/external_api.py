from datetime import date, timedelta
import csv
import io
from uuid import uuid4
from sqlalchemy.orm import Session, joinedload
from app.clock import get_now, get_today
from app.config import settings
from app.models import (
    CVInspection,
    Customer,
    DeliveryAttempt,
    HubOperation,
    Recommendation,
    Shipment,
    ShipmentPiece,
)
from app.services.audit import record_audit
from app.services.carrier_adapters import normalize_carrier_code
from app.services.ml_predictor import get_delivery_model
from app.services.recommendations import _evaluate_shipment_core, evaluate_active_shipments_snapshot
from app.services.rto_predictor import get_rto_model
from app.services.shipment_rules import ALL_SEGMENTS
from app.services.state_machine import ACTIVE_HUB_STATES
from app.services.xlsx_parser import build_minimal_xlsx_bytes


def _default_receiving_days(segment: str, explicit_days: list[int] | None, sunday_ok: bool | None) -> list[int]:
    if explicit_days is not None:
        days = sorted({int(d) for d in explicit_days if 0 <= int(d) <= 6})
    elif segment in {"B2B", "B2BC"}:
        days = [0, 1, 2, 3, 4]
    elif segment == "B2BR":
        days = [0, 1, 2, 3, 4, 5]
    else:
        days = [0, 1, 2, 3, 4, 5, 6]

    if sunday_ok is True and 6 not in days:
        days.append(6)
    elif sunday_ok is False and 6 in days:
        days = [d for d in days if d != 6]
    return days


def _build_transient_customer(item) -> Customer:
    seg = (item.customer_type or "B2C").strip().upper()
    if seg not in ALL_SEGMENTS:
        seg = "B2C"
    is_biz = seg != "B2C"
    rec_days = _default_receiving_days(seg, item.receiving_days, item.sunday_delivery_allowed)
    early = item.accepts_early_delivery.strip().lower()
    if early not in {"yes", "no", "unknown"}:
        early = "unknown"

    return Customer(
        customer_id=item.customer_id or f"EXT-CUST-{item.master_awb[:16].upper()}",
        name=item.customer_name.strip()[:120] or "External Consignee",
        customer_type=seg,
        pincode=(item.pincode.strip()[:6] or "000000"),
        address_type="commercial" if is_biz else "residential",
        receiving_days=rec_days,
        accepts_early_delivery=early,
        preferred_time_window="business_hours" if is_biz else "any",
        sunday_delivery_allowed=(6 in rec_days) if item.sunday_delivery_allowed is None else item.sunday_delivery_allowed,
        accepts_heavy_deliveries=item.accepts_heavy_deliveries,
        persona="external_api",
    )


def _upsert_external_entities(db: Session, item, customer_spec: Customer, today: date, carrier_code: str) -> Shipment:
    customer = db.query(Customer).filter(Customer.customer_id == customer_spec.customer_id).first()
    if customer:
        customer.name = customer_spec.name
        customer.customer_type = customer_spec.customer_type
        customer.pincode = customer_spec.pincode
        customer.receiving_days = customer_spec.receiving_days
        customer.accepts_early_delivery = customer_spec.accepts_early_delivery
        customer.sunday_delivery_allowed = customer_spec.sunday_delivery_allowed
        customer.accepts_heavy_deliveries = customer_spec.accepts_heavy_deliveries
    else:
        customer = customer_spec
        db.add(customer)
        db.flush()

    awb = item.master_awb.strip().upper()[:40]
    promised = item.promised_date or today
    arrival = item.hub_arrival_date or today
    sla = item.sla_deadline or (promised + timedelta(days=settings.sla_grace_days))
    pay_mode = "cod" if item.payment_mode.strip().lower() == "cod" else "prepaid"
    cod_amt = item.cod_amount if pay_mode == "cod" else 0
    boxes = max(1, int(item.expected_box_count))
    scanned = max(0, min(boxes, int(item.scanned_box_count if item.scanned_box_count is not None else boxes)))
    hub_loc = (getattr(item, "current_hub_id", None) or "HUB-BLR-01").strip()[:64]
    req_addr = getattr(item, "requested_address", None)
    req_pin = getattr(item, "requested_pincode", None)
    addr_stat = getattr(item, "address_change_status", "none") or "none"
    if req_addr and addr_stat == "none":
        addr_stat = "hub_transfer_required" if (req_pin and req_pin[:3] != customer.pincode[:3]) else "pending_reroute"

    existing = (
        db.query(Shipment)
        .options(joinedload(Shipment.pieces), joinedload(Shipment.attempts))
        .filter(Shipment.master_awb == awb)
        .first()
    )
    if existing:
        s = existing
        s.customer_id = customer.customer_id
        s.promised_date = promised
        s.sla_deadline = sla
        s.hub_arrival_date = arrival
        s.payment_mode = pay_mode
        s.cod_amount = cod_amt
        s.order_value = max(item.order_value, cod_amt)
        s.weight_kg = float(item.weight_kg)
        s.shipment_size = item.shipment_size
        s.shipment_type = item.shipment_type
        s.expected_box_count = boxes
        s.split_authorized = item.split_authorized
        s.confirmed_delivery_date = item.confirmed_delivery_date
        s.carrier_code = carrier_code
        s.current_hub_id = hub_loc
        if req_addr:
            s.requested_address = req_addr
            s.requested_pincode = req_pin
            s.address_change_status = addr_stat
        s.external_source = "external_api"
        s.external_payload = item.model_dump(mode="json")
    else:
        s = Shipment(
            shipment_id=(item.shipment_id or f"EXT-{uuid4().hex[:8].upper()}")[:36],
            master_awb=awb,
            order_id=(item.order_id or f"ORD-{awb}")[:40],
            customer_id=customer.customer_id,
            promised_date=promised,
            sla_deadline=sla,
            hub_arrival_date=arrival,
            shipment_type=item.shipment_type,
            payment_mode=pay_mode,
            cod_amount=cod_amt,
            order_value=max(item.order_value, cod_amt),
            shipment_size=item.shipment_size,
            weight_kg=float(item.weight_kg),
            expected_box_count=boxes,
            lifecycle_state=item.lifecycle_state,
            split_authorized=item.split_authorized,
            confirmed_delivery_date=item.confirmed_delivery_date,
            carrier_code=carrier_code,
            current_hub_id=hub_loc,
            requested_address=req_addr,
            requested_pincode=req_pin,
            address_change_status=addr_stat,
            external_source="external_api",
            external_payload=item.model_dump(mode="json"),
        )
        db.add(s)
        db.flush()

    existing_pieces = sorted(s.pieces, key=lambda p: p.piece_number)
    for b in range(1, boxes + 1):
        target_status = "scanned" if b <= scanned else "unscanned"
        if b <= len(existing_pieces):
            existing_pieces[b - 1].scan_status = target_status
            if not existing_pieces[b - 1].current_warehouse:
                existing_pieces[b - 1].current_warehouse = hub_loc
        else:
            db.add(
                ShipmentPiece(
                    piece_id=f"PIECE-{uuid4().hex[:10].upper()}",
                    shipment_id=s.shipment_id,
                    child_awb=f"{awb}-B{b}",
                    piece_number=b,
                    scan_status=target_status,
                    current_warehouse=hub_loc,
                )
            )
    db.flush()
    s.customer = customer
    return s


def evaluate_external_shipments(
    db: Session,
    *,
    items: list,
    mode: str = "hybrid",
    target_date: date | None = None,
    persist: bool = False,
    carrier: str | None = None,
    actor: str = "api_client",
) -> dict:
    """Evaluate external TMS/WMS shipment telemetry via SmartLM's 6-stage intelligence pipeline."""
    clean_mode = "rule" if mode.strip().lower() == "rule" else "hybrid"
    eval_date = target_date or get_today()
    now = get_now()

    delivery_model = get_delivery_model(db) if clean_mode == "hybrid" else None
    rto_model = get_rto_model(db) if clean_mode == "hybrid" else None

    hub = db.query(HubOperation).first()
    active_hub = db.query(Shipment.shipment_size).filter(Shipment.lifecycle_state.in_(ACTIVE_HUB_STATES)).all()
    size_units = {"small": 1, "medium": 2, "large": 4, "bulky": 7}
    occupied = sum(size_units.get(row[0], 1) for row in active_hub)
    congested = (occupied / hub.max_capacity_units >= settings.congestion_threshold) if (hub and hub.max_capacity_units) else False

    decisions: list[dict] = []
    for item in items:
        cust = _build_transient_customer(item)
        awb = item.master_awb.strip().upper()[:40]
        promised = item.promised_date or eval_date
        arrival = item.hub_arrival_date or eval_date
        sla = item.sla_deadline or (promised + timedelta(days=settings.sla_grace_days))
        pay_mode = "cod" if item.payment_mode.strip().lower() == "cod" else "prepaid"
        cod_amt = item.cod_amount if pay_mode == "cod" else 0
        boxes = max(1, int(item.expected_box_count))
        scanned = max(0, min(boxes, int(item.scanned_box_count if item.scanned_box_count is not None else boxes)))

        prior_att_objs = [
            DeliveryAttempt(
                attempt_id=f"EXT-ATT-{idx}",
                shipment_id=item.shipment_id or awb,
                attempt_date=att.attempt_date or (eval_date - timedelta(days=1)),
                day_of_week=(att.attempt_date or (eval_date - timedelta(days=1))).weekday(),
                outcome=att.outcome,
                failure_reason=att.failure_reason or (None if att.outcome == "success" else att.outcome),
            )
            for idx, att in enumerate(item.prior_attempts)
        ]

        raw_item_carrier = getattr(item, "carrier_code", None) or carrier or "generic"
        resolved_carrier = normalize_carrier_code(raw_item_carrier)
        if resolved_carrier == "auto":
            resolved_carrier = "generic"

        if persist:
            s = _upsert_external_entities(db, item, cust, eval_date, resolved_carrier)
            if prior_att_objs and len(s.attempts) == 0:
                for a in prior_att_objs:
                    a.attempt_id = f"ATT-{uuid4().hex[:10].upper()}"
                    a.shipment_id = s.shipment_id
                    s.attempts.append(a)
                db.flush()
        else:
            req_addr = getattr(item, "requested_address", None)
            req_pin = getattr(item, "requested_pincode", None)
            addr_stat = getattr(item, "address_change_status", "none") or "none"
            if req_addr and addr_stat == "none":
                addr_stat = "hub_transfer_required" if (req_pin and req_pin[:3] != cust.pincode[:3]) else "pending_reroute"
            s = Shipment(
                shipment_id=(item.shipment_id or f"API-{awb}")[:36],
                master_awb=awb,
                order_id=(item.order_id or f"ORD-{awb}")[:40],
                customer_id=cust.customer_id,
                promised_date=promised,
                sla_deadline=sla,
                hub_arrival_date=arrival,
                shipment_type=item.shipment_type,
                payment_mode=pay_mode,
                cod_amount=cod_amt,
                order_value=max(item.order_value, cod_amt),
                shipment_size=item.shipment_size,
                weight_kg=float(item.weight_kg),
                expected_box_count=boxes,
                lifecycle_state=item.lifecycle_state,
                split_authorized=item.split_authorized,
                confirmed_delivery_date=item.confirmed_delivery_date,
                carrier_code=resolved_carrier,
                current_hub_id=(getattr(item, "current_hub_id", None) or "HUB-BLR-01").strip()[:64],
                requested_address=req_addr,
                requested_pincode=req_pin,
                address_change_status=addr_stat,
            )
            s.customer = cust
            s.attempts = prior_att_objs

        latest_cv = None
        if item.cv_condition_grade or item.cv_damage_probability is not None or item.cv_flags:
            dmg_prob = float(item.cv_damage_probability or 0.0)
            score = int(round((1.0 - dmg_prob) * 100)) if item.cv_damage_probability is not None else 40
            grade = (item.cv_condition_grade or ("DAMAGED_HOLD" if dmg_prob >= 0.55 else "PASS")).upper()
            latest_cv = CVInspection(
                inspection_id="EXT-CV",
                shipment_id=s.shipment_id,
                filename="external_telemetry.png",
                cv_integrity_score=max(10, min(100, score)),
                condition_grade=grade,
                detected_flags=list(item.cv_flags),
                analysis_mode="external_telemetry",
                damage_probability=dmg_prob,
                inspector=actor,
                inspected_at=now,
            )

        res = _evaluate_shipment_core(
            s,
            today=eval_date,
            scanned=scanned,
            contact=None,
            latest_cv=latest_cv,
            congested=congested,
            mode=clean_mode,
            delivery_model=delivery_model,
            rto_model=rto_model,
        )

        if persist:
            db.query(Recommendation).filter(
                Recommendation.shipment_id == s.shipment_id,
                Recommendation.status == "pending",
            ).delete(synchronize_session=False)
            db.add(
                Recommendation(
                    recommendation_id=f"REC-{uuid4().hex[:10].upper()}",
                    shipment_id=s.shipment_id,
                    created_at=now,
                    readiness_score=res["readiness_score"],
                    urgency=res["urgency"],
                    predicted_probability=res["predicted_probability"],
                    rto_probability=res["rto_probability"],
                    rto_risk_tier=res["rto_risk_tier"],
                    action=res["action"],
                    reason_codes=res["reason_codes"],
                    decision_summary=res["decision_summary"],
                    evidence=res["evidence"],
                    hold_until=res["hold_until"],
                    aging_category=res["aging_category"],
                    scorer_type=res["scorer_type"],
                    status="pending",
                )
            )

        decisions.append(
            {
                "shipment_id": s.shipment_id,
                "master_awb": s.master_awb,
                "persisted": persist,
                **res,
            }
        )

    if persist:
        record_audit(
            db,
            actor=actor,
            supervisor_action="EXTERNAL_API_EVALUATE",
            override_reason=f"Evaluated and persisted {len(decisions)} external shipment(s)",
            details={"count": len(decisions), "mode": clean_mode, "eval_date": eval_date.isoformat()},
        )
        db.commit()

    return {
        "evaluated_at": now.isoformat(),
        "evaluation_date": eval_date.isoformat(),
        "scorer_mode": clean_mode,
        "persisted": persist,
        "count": len(decisions),
        "decisions": decisions,
    }


DECISION_SHEET_COLUMNS: list[str] = [
    "Master AWB",
    "Order ID",
    "Batch ID",
    "Customer Name",
    "Segment",
    "Pincode",
    "Lifecycle State",
    "Expected Boxes",
    "Scanned Boxes",
    "Payment Mode",
    "COD Amount",
    "Weight (kg)",
    "Recommended Action",
    "Readiness Score",
    "Urgency",
    "Delivery Prob %",
    "RTO Risk %",
    "RTO Tier",
    "Hold Until",
    "SLA Deadline",
    "Aging Category",
    "Reason Codes",
    "Decision Summary",
]


def _build_decision_rows(db: Session, *, mode: str = "hybrid", batch_id: str | None = None) -> list[list[str]]:
    snapshots = evaluate_active_shipments_snapshot(db, mode=mode)
    if batch_id:
        clean_b = batch_id.strip().upper()
        snapshots = [(s, ev) for s, ev in snapshots if s.dispatch_batch_id == clean_b]

    rows: list[list[str]] = []
    for s, ev in snapshots:
        c = s.customer
        ev_info = ev["evidence"]
        disp = ev_info["dispatch_integrity"]
        deliv_pct = f"{round(ev['predicted_probability'] * 100.0, 1)}" if ev["predicted_probability"] is not None else ""
        rto_pct = f"{round(ev['rto_probability'] * 100.0, 1)}" if ev["rto_probability"] is not None else ""
        rows.append(
            [
                s.master_awb,
                s.order_id,
                s.dispatch_batch_id or "",
                c.name if c else "",
                ev_info["availability"]["customer_segment"],
                c.pincode if c else "",
                s.lifecycle_state,
                str(s.expected_box_count),
                str(disp["pieces_scanned"]),
                s.payment_mode,
                str(s.cod_amount),
                f"{float(s.weight_kg or 0.0):.1f}",
                ev["action"],
                str(ev["readiness_score"]),
                ev["urgency"],
                deliv_pct,
                rto_pct,
                str(ev["rto_risk_tier"] or ""),
                ev["hold_until"].isoformat() if ev["hold_until"] else "",
                s.sla_deadline.isoformat(),
                ev["aging_category"],
                " | ".join(ev["reason_codes"]),
                ev["decision_summary"],
            ]
        )
    return rows


def export_decision_sheet(
    db: Session,
    *,
    fmt: str = "csv",
    mode: str = "hybrid",
    batch_id: str | None = None,
) -> tuple[bytes | str, str, str]:
    """Export active SmartLM pre-dispatch AI decisions as CSV or XLSX for external TMS import."""
    clean_mode = "rule" if mode.strip().lower() == "rule" else "hybrid"
    rows = _build_decision_rows(db, mode=clean_mode, batch_id=batch_id)
    prefix = f"smartlm_decisions_{batch_id.strip().lower()}" if batch_id else f"smartlm_decisions_{clean_mode}"

    if fmt.strip().lower() == "xlsx":
        return (
            build_minimal_xlsx_bytes(DECISION_SHEET_COLUMNS, rows),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            f"{prefix}.xlsx",
        )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(DECISION_SHEET_COLUMNS)
    writer.writerows(rows)
    return buf.getvalue(), "text/csv; charset=utf-8", f"{prefix}.csv"


def ingest_external_outcomes(
    db: Session,
    *,
    outcomes: list,
    actor: str = "api_client",
) -> dict:
    """Ingest ground-truth attempt and terminal outcomes (DELIVERED/RTO) from external carriers."""
    today = get_today()
    attempts_logged = 0
    marked_delivered = 0
    marked_rto = 0
    not_found_awbs: list[str] = []
    updated_awbs: list[str] = []

    for item in outcomes:
        awb = item.master_awb.strip().upper()[:40]
        s = db.query(Shipment).filter(Shipment.master_awb == awb).first()
        if not s:
            not_found_awbs.append(awb)
            continue

        att_date = item.attempt_date or today
        fail_reason = None if item.attempt_outcome == "success" else (item.failure_reason or item.attempt_outcome)[:80]
        db.add(
            DeliveryAttempt(
                attempt_id=f"ATT-{uuid4().hex[:10].upper()}",
                shipment_id=s.shipment_id,
                attempt_date=att_date,
                day_of_week=att_date.weekday(),
                outcome=item.attempt_outcome,
                rider_id=(item.rider_id[:36] if item.rider_id else s.assigned_rider),
                failure_reason=fail_reason,
            )
        )
        attempts_logged += 1

        target_terminal = item.terminal_state or ("DELIVERED" if item.attempt_outcome == "success" else None)
        prev_state = s.lifecycle_state
        if target_terminal in {"DELIVERED", "RTO"}:
            s.lifecycle_state = target_terminal
            if target_terminal == "DELIVERED":
                marked_delivered += 1
            else:
                marked_rto += 1
            db.query(Recommendation).filter(
                Recommendation.shipment_id == s.shipment_id,
                Recommendation.status == "pending",
            ).update({"status": "closed_by_outcome"}, synchronize_session=False)

        record_audit(
            db,
            actor=actor,
            supervisor_action="EXTERNAL_OUTCOME_SYNC",
            shipment_id=s.shipment_id,
            from_state=prev_state,
            to_state=s.lifecycle_state,
            override_reason=f"Outcome={item.attempt_outcome}" + (f" ({target_terminal})" if target_terminal else ""),
            details={
                "master_awb": s.master_awb,
                "attempt_outcome": item.attempt_outcome,
                "attempt_date": att_date.isoformat(),
                "terminal_state": target_terminal,
            },
        )
        updated_awbs.append(s.master_awb)

    db.commit()
    return {
        "processed": len(outcomes),
        "attempts_logged": attempts_logged,
        "marked_delivered": marked_delivered,
        "marked_rto": marked_rto,
        "not_found_awbs": not_found_awbs,
        "updated_awbs": updated_awbs,
    }
