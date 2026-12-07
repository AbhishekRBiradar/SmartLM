from datetime import timedelta
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session, joinedload
from app.clock import get_today
from app.database import get_db
from app.models import Customer, Shipment, ShipmentPiece, User
from app.services.auth import AuthPrincipal, get_current_user, require_principal, require_roles
from app.services.pdf_export import generate_shipment_label_pdf
from app.schemas import (
    AddPieceRequest,
    CreateShipmentRequest,
    CustomerOption,
    CustomerSummary,
    HardHoldRequest,
    PieceOut,
    ReleaseHoldRequest,
    ResolveAddressChangeRequest,
    ShipmentDetail,
    ShipmentListItem,
    SplitDispatchRequest,
    StateTransitionRequest,
    SyncBoxCountRequest,
    UpdateCustomerScheduleRequest,
)
from app.services.audit import record_audit
from app.services.dispatch import (
    apply_hard_hold,
    authorize_split_dispatch,
    release_hard_hold,
)
from app.services.recommendations import refresh_shipment_recommendation
from app.services.shipment_rules import ALL_SEGMENTS
from app.services.shipment_queries import (
    add_child_piece,
    create_shipment_with_pieces,
    get_attempt_counts_map,
    get_scanned_counts_map,
    remove_child_piece,
    shipment_to_list_item,
    sync_expected_box_count,
)
from app.services.state_machine import (
    ACTIVE_HUB_STATES,
    get_allowed_transitions,
    transition_shipment,
)

router = APIRouter(tags=["shipments"])


def _load_shipment_or_404(db: Session, shipment_id: str, *, with_relations: bool = False) -> Shipment:
    q = db.query(Shipment)
    if with_relations:
        q = q.options(
            joinedload(Shipment.customer),
            joinedload(Shipment.pieces),
            joinedload(Shipment.attempts),
        )
    s = q.filter(Shipment.shipment_id == shipment_id).first()
    if not s:
        raise HTTPException(status_code=404, detail="Shipment not found")
    return s


@router.get("/customers", response_model=list[CustomerOption])
def list_customers(
    limit: int = Query(default=50, ge=1, le=200),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return db.query(Customer).order_by(Customer.customer_id.asc()).limit(limit).all()


@router.patch("/customers/{customer_id}/schedule", response_model=CustomerSummary)
def update_customer_schedule(
    customer_id: str,
    payload: UpdateCustomerScheduleRequest,
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    cust = db.query(Customer).filter(Customer.customer_id == customer_id).first()
    if not cust:
        raise HTTPException(status_code=404, detail="Customer not found")

    if payload.customer_type is not None:
        seg = payload.customer_type.strip().upper()
        if seg not in ALL_SEGMENTS:
            raise HTTPException(status_code=400, detail=f"customer_type must be one of {list(ALL_SEGMENTS)}")
        cust.customer_type = seg
        cust.address_type = "commercial" if seg != "B2C" else "residential"
    if payload.receiving_days is not None:
        cust.receiving_days = sorted({int(d) for d in payload.receiving_days if 0 <= int(d) <= 6})
    if payload.sunday_delivery_allowed is not None:
        cust.sunday_delivery_allowed = bool(payload.sunday_delivery_allowed)
        days = list(cust.receiving_days or [])
        if cust.sunday_delivery_allowed and 6 not in days:
            days.append(6)
        elif not cust.sunday_delivery_allowed and 6 in days:
            days = [d for d in days if d != 6]
        cust.receiving_days = sorted(days)
    if payload.accepts_early_delivery is not None:
        cust.accepts_early_delivery = payload.accepts_early_delivery.strip().lower()
    if payload.preferred_time_window is not None:
        cust.preferred_time_window = payload.preferred_time_window.strip().lower()
    if payload.accepts_heavy_deliveries is not None:
        cust.accepts_heavy_deliveries = bool(payload.accepts_heavy_deliveries)

    record_audit(
        db,
        actor=current_user.username,
        supervisor_action="CUSTOMER_SCHEDULE_UPDATED",
        details={
            "customer_id": cust.customer_id,
            "customer_type": cust.customer_type,
            "receiving_days": cust.receiving_days,
            "sunday_delivery_allowed": cust.sunday_delivery_allowed,
            "accepts_heavy_deliveries": cust.accepts_heavy_deliveries,
        },
    )
    db.commit()
    db.refresh(cust)
    return cust


@router.get("/shipments", response_model=list[ShipmentListItem])
def list_shipments(
    state: str | None = None,
    payment_mode: str | None = None,
    search: str | None = None,
    early_only: bool = False,
    include_history: bool = False,
    batch_id: str | None = None,
    unassigned_only: bool = False,
    aging_min: int | None = Query(default=None, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _: AuthPrincipal = Depends(
        require_principal(
            allowed_roles=("scanner", "supervisor", "admin"),
            allowed_scopes=("shipments:read",),
        )
    ),
    db: Session = Depends(get_db),
):
    q = db.query(Shipment).options(joinedload(Shipment.customer))
    if state:
        q = q.filter(Shipment.lifecycle_state == state.upper())
    elif not include_history:
        q = q.filter(Shipment.lifecycle_state.in_(ACTIVE_HUB_STATES))
    if payment_mode:
        q = q.filter(Shipment.payment_mode == payment_mode.lower())
    if batch_id:
        q = q.filter(Shipment.dispatch_batch_id == batch_id.upper())
    if unassigned_only:
        q = q.filter(Shipment.dispatch_batch_id.is_(None))
    if early_only:
        q = q.filter(Shipment.hub_arrival_date < Shipment.promised_date)
    if aging_min is not None and aging_min > 0:
        cutoff_arrival = get_today() - timedelta(days=aging_min)
        q = q.filter(Shipment.hub_arrival_date <= cutoff_arrival)
    if search:
        term = f"%{search.strip()}%"
        q = q.join(Customer).filter(
            Shipment.master_awb.ilike(term) | Customer.name.ilike(term) | Customer.pincode.ilike(term)
        )

    rows = q.order_by(Shipment.promised_date.asc(), Shipment.shipment_id.asc()).offset(offset).limit(limit).all()
    shipment_ids = [s.shipment_id for s in rows]
    scanned_map = get_scanned_counts_map(db, shipment_ids)
    attempt_map = get_attempt_counts_map(db, shipment_ids)
    return [shipment_to_list_item(db, s, scanned_map=scanned_map, attempt_map=attempt_map) for s in rows]


@router.post("/shipments", response_model=ShipmentDetail, status_code=201)
def create_shipment(
    payload: CreateShipmentRequest,
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    s = create_shipment_with_pieces(
        db,
        master_awb=payload.master_awb,
        order_id=payload.order_id,
        customer_id=payload.customer_id,
        promised_date=payload.promised_date,
        hub_arrival_date=payload.hub_arrival_date,
        sla_deadline=payload.sla_deadline,
        shipment_type=payload.shipment_type,
        payment_mode=payload.payment_mode,
        cod_amount=payload.cod_amount,
        order_value=payload.order_value,
        shipment_size=payload.shipment_size,
        weight_kg=payload.weight_kg,
        expected_box_count=payload.expected_box_count,
        carrier_code=payload.carrier_code,
        current_hub_id=payload.current_hub_id,
        actor=current_user.username,
    )
    return _build_shipment_detail(db, s.shipment_id)


def _build_shipment_detail(db: Session, shipment_id: str) -> dict:
    s = _load_shipment_or_404(db, shipment_id, with_relations=True)
    item = shipment_to_list_item(db, s)
    ordered_pieces = sorted(s.pieces, key=lambda p: p.piece_number)
    item.update(
        {
            "weight_kg": s.weight_kg,
            "confirmed_delivery_date": s.confirmed_delivery_date,
            "hold_until": s.hold_until,
            "split_reason": s.split_reason,
            "split_authorized_by": s.split_authorized_by,
            "allowed_transitions": get_allowed_transitions(s.lifecycle_state),
            "customer": s.customer,
            "pieces": [
                {
                    "piece_id": p.piece_id,
                    "child_awb": p.child_awb,
                    "piece_number": p.piece_number,
                    "scan_status": p.scan_status,
                    "current_warehouse": getattr(p, "current_warehouse", None),
                }
                for p in ordered_pieces
            ],
            "attempts": [
                {
                    "attempt_id": a.attempt_id,
                    "attempt_date": a.attempt_date,
                    "day_of_week": a.day_of_week,
                    "outcome": a.outcome,
                    "failure_reason": a.failure_reason,
                }
                for a in sorted(s.attempts, key=lambda x: x.attempt_date, reverse=True)
            ],
        }
    )
    return item


@router.get("/shipments/{shipment_id}", response_model=ShipmentDetail)
def get_shipment(
    shipment_id: str,
    _: AuthPrincipal = Depends(
        require_principal(
            allowed_roles=("scanner", "supervisor", "admin"),
            allowed_scopes=("shipments:read",),
        )
    ),
    db: Session = Depends(get_db),
):
    return _build_shipment_detail(db, shipment_id)


@router.get("/shipments/{shipment_id}/label.pdf")
def export_shipment_label_pdf(
    shipment_id: str,
    _: AuthPrincipal = Depends(
        require_principal(
            allowed_roles=("scanner", "supervisor", "admin"),
            allowed_scopes=("shipments:read",),
        )
    ),
    db: Session = Depends(get_db),
):
    pdf_bytes, filename = generate_shipment_label_pdf(db, shipment_id)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/shipments/{shipment_id}/pieces", response_model=list[PieceOut])
def list_shipment_pieces(
    shipment_id: str,
    _: AuthPrincipal = Depends(
        require_principal(
            allowed_roles=("scanner", "supervisor", "admin"),
            allowed_scopes=("shipments:read",),
        )
    ),
    db: Session = Depends(get_db),
):
    _load_shipment_or_404(db, shipment_id)
    return (
        db.query(ShipmentPiece)
        .filter(ShipmentPiece.shipment_id == shipment_id)
        .order_by(ShipmentPiece.piece_number.asc())
        .all()
    )


@router.post("/shipments/{shipment_id}/pieces", response_model=PieceOut, status_code=201)
def create_shipment_piece(
    shipment_id: str,
    payload: AddPieceRequest,
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    s = _load_shipment_or_404(db, shipment_id)
    return add_child_piece(
        db,
        s,
        child_awb=payload.child_awb,
        current_warehouse=payload.current_warehouse,
        actor=current_user.username,
    )


@router.put("/shipments/{shipment_id}/expected-boxes", response_model=list[PieceOut])
def update_expected_boxes(
    shipment_id: str,
    payload: SyncBoxCountRequest,
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    s = _load_shipment_or_404(db, shipment_id)
    return sync_expected_box_count(
        db,
        s,
        expected_box_count=payload.expected_box_count,
        actor=current_user.username,
    )


@router.delete("/shipments/{shipment_id}/pieces/{piece_id}", status_code=204)
def delete_shipment_piece(
    shipment_id: str,
    piece_id: str,
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    s = _load_shipment_or_404(db, shipment_id)
    remove_child_piece(db, s, piece_id, actor=current_user.username)


@router.post("/shipments/{shipment_id}/transition", response_model=ShipmentDetail)
def transition_shipment_state(
    shipment_id: str,
    payload: StateTransitionRequest,
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    s = _load_shipment_or_404(db, shipment_id)
    transition_shipment(
        db,
        s,
        payload.target_state,
        actor=current_user.username,
        reason=payload.reason,
        action="STATE_TRANSITION",
    )
    db.commit()
    return _build_shipment_detail(db, shipment_id)


@router.post("/shipments/{shipment_id}/hard-hold", response_model=ShipmentDetail)
def hard_hold_shipment(
    shipment_id: str,
    payload: HardHoldRequest,
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    s = _load_shipment_or_404(db, shipment_id)
    apply_hard_hold(
        db,
        s,
        actor=current_user.username,
        reason=payload.reason,
        hold_days=payload.hold_days,
        hold_until=payload.hold_until,
    )
    return _build_shipment_detail(db, shipment_id)


@router.post("/shipments/{shipment_id}/release-hold", response_model=ShipmentDetail)
def release_hold_shipment(
    shipment_id: str,
    payload: ReleaseHoldRequest,
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    s = _load_shipment_or_404(db, shipment_id)
    release_hard_hold(
        db,
        s,
        actor=current_user.username,
        reason=payload.reason,
        target_state=payload.target_state,
    )
    return _build_shipment_detail(db, shipment_id)


@router.post("/shipments/{shipment_id}/split-dispatch", response_model=ShipmentDetail)
def split_dispatch_shipment(
    shipment_id: str,
    payload: SplitDispatchRequest,
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    s = _load_shipment_or_404(db, shipment_id)
    authorize_split_dispatch(
        db,
        s,
        actor=current_user.username,
        override_reason=payload.override_reason,
    )
    return _build_shipment_detail(db, shipment_id)


@router.post("/shipments/{shipment_id}/resolve-address", response_model=ShipmentDetail)
def resolve_address_change(
    shipment_id: str,
    payload: ResolveAddressChangeRequest,
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    s = _load_shipment_or_404(db, shipment_id, with_relations=True)
    if payload.action == "approve_reroute":
        if payload.approved_pincode and s.customer:
            s.customer.pincode = payload.approved_pincode.strip()[:12]
        elif s.requested_pincode and s.customer:
            s.customer.pincode = s.requested_pincode.strip()[:12]
        if payload.approved_address:
            s.requested_address = payload.approved_address.strip()
        s.address_change_status = "verified"
        if s.lifecycle_state in {"AWAITING_CONFIRMATION", "DISPATCH_BLOCKED"}:
            transition_shipment(
                db,
                s,
                "AT_HUB",
                actor=current_user.username,
                reason=payload.reason,
                action="ADDRESS_CHANGE_APPROVED",
                details={
                    "approved_pincode": s.customer.pincode if s.customer else None,
                    "approved_address": s.requested_address,
                },
            )
        else:
            record_audit(
                db,
                actor=current_user.username,
                supervisor_action="ADDRESS_CHANGE_APPROVED",
                shipment_id=s.shipment_id,
                override_reason=payload.reason,
            )
    elif payload.action == "transfer_hub":
        s.address_change_status = "hub_transfer_required"
        if payload.target_hub_id:
            s.current_hub_id = payload.target_hub_id.strip()[:64]
        apply_hard_hold(
            db,
            s,
            actor=current_user.username,
            reason=f"Cross-hub transfer for Address B: {payload.reason}",
            hold_days=2,
        )
    else:
        s.address_change_status = "none"
        if s.lifecycle_state == "DISPATCH_BLOCKED":
            transition_shipment(
                db,
                s,
                "AT_HUB",
                actor=current_user.username,
                reason=payload.reason,
                action="ADDRESS_KEEP_ORIGINAL",
            )
        else:
            record_audit(
                db,
                actor=current_user.username,
                supervisor_action="ADDRESS_KEEP_ORIGINAL",
                shipment_id=s.shipment_id,
                override_reason=payload.reason,
            )
    db.flush()
    refresh_shipment_recommendation(db, s, mode="hybrid")
    db.commit()
    return _build_shipment_detail(db, shipment_id)
