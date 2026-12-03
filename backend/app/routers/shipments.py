from datetime import timedelta
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, joinedload
from app.clock import get_today
from app.database import get_db
from app.models import Customer, Shipment, ShipmentPiece
from app.schemas import (
    AddPieceRequest,
    CreateShipmentRequest,
    CustomerOption,
    HardHoldRequest,
    PieceOut,
    ReleaseHoldRequest,
    ShipmentDetail,
    ShipmentListItem,
    SplitDispatchRequest,
    StateTransitionRequest,
    SyncBoxCountRequest,
)
from app.services.dispatch import (
    apply_hard_hold,
    authorize_split_dispatch,
    release_hard_hold,
)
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
def list_customers(limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db)):
    return db.query(Customer).order_by(Customer.customer_id.asc()).limit(limit).all()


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
def create_shipment(payload: CreateShipmentRequest, db: Session = Depends(get_db)):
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
        actor=payload.actor,
    )
    return get_shipment(s.shipment_id, db=db)


@router.get("/shipments/{shipment_id}", response_model=ShipmentDetail)
def get_shipment(shipment_id: str, db: Session = Depends(get_db)):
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


@router.get("/shipments/{shipment_id}/pieces", response_model=list[PieceOut])
def list_shipment_pieces(shipment_id: str, db: Session = Depends(get_db)):
    _load_shipment_or_404(db, shipment_id)
    return (
        db.query(ShipmentPiece)
        .filter(ShipmentPiece.shipment_id == shipment_id)
        .order_by(ShipmentPiece.piece_number.asc())
        .all()
    )


@router.post("/shipments/{shipment_id}/pieces", response_model=PieceOut, status_code=201)
def create_shipment_piece(shipment_id: str, payload: AddPieceRequest, db: Session = Depends(get_db)):
    s = _load_shipment_or_404(db, shipment_id)
    return add_child_piece(db, s, child_awb=payload.child_awb, actor=payload.actor)


@router.put("/shipments/{shipment_id}/expected-boxes", response_model=list[PieceOut])
def update_expected_boxes(shipment_id: str, payload: SyncBoxCountRequest, db: Session = Depends(get_db)):
    s = _load_shipment_or_404(db, shipment_id)
    return sync_expected_box_count(
        db,
        s,
        expected_box_count=payload.expected_box_count,
        actor=payload.actor,
    )


@router.delete("/shipments/{shipment_id}/pieces/{piece_id}", status_code=204)
def delete_shipment_piece(
    shipment_id: str,
    piece_id: str,
    actor: str = Query(default="supervisor"),
    db: Session = Depends(get_db),
):
    s = _load_shipment_or_404(db, shipment_id)
    remove_child_piece(db, s, piece_id, actor=actor)


@router.post("/shipments/{shipment_id}/transition", response_model=ShipmentDetail)
def transition_shipment_state(
    shipment_id: str,
    payload: StateTransitionRequest,
    db: Session = Depends(get_db),
):
    s = _load_shipment_or_404(db, shipment_id)
    transition_shipment(
        db,
        s,
        payload.target_state,
        actor=payload.actor,
        reason=payload.reason,
        action="STATE_TRANSITION",
    )
    db.commit()
    return get_shipment(shipment_id, db=db)


@router.post("/shipments/{shipment_id}/hard-hold", response_model=ShipmentDetail)
def hard_hold_shipment(
    shipment_id: str,
    payload: HardHoldRequest,
    db: Session = Depends(get_db),
):
    s = _load_shipment_or_404(db, shipment_id)
    apply_hard_hold(
        db,
        s,
        actor=payload.actor,
        reason=payload.reason,
        hold_days=payload.hold_days,
        hold_until=payload.hold_until,
    )
    return get_shipment(shipment_id, db=db)


@router.post("/shipments/{shipment_id}/release-hold", response_model=ShipmentDetail)
def release_hold_shipment(
    shipment_id: str,
    payload: ReleaseHoldRequest,
    db: Session = Depends(get_db),
):
    s = _load_shipment_or_404(db, shipment_id)
    release_hard_hold(
        db,
        s,
        actor=payload.actor,
        reason=payload.reason,
        target_state=payload.target_state,
    )
    return get_shipment(shipment_id, db=db)


@router.post("/shipments/{shipment_id}/split-dispatch", response_model=ShipmentDetail)
def split_dispatch_shipment(
    shipment_id: str,
    payload: SplitDispatchRequest,
    db: Session = Depends(get_db),
):
    s = _load_shipment_or_404(db, shipment_id)
    authorize_split_dispatch(
        db,
        s,
        actor=payload.actor,
        override_reason=payload.override_reason,
    )
    return get_shipment(shipment_id, db=db)
