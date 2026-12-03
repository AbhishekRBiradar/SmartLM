from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import DispatchBatch
from app.schemas import (
    AssignShipmentsRequest,
    BatchDetailOut,
    BatchSummaryOut,
    BoxScanOut,
    CloseBatchRequest,
    CreateBatchRequest,
    ResolveAnomalyRequest,
    ScanBarcodeRequest,
)
from app.services.dispatch import (
    assign_shipments_to_batch,
    close_batch,
    create_batch,
    evaluate_batch_validation,
    remove_shipment_from_batch,
    resolve_scan_anomaly,
    scan_barcode_in_batch,
)

router = APIRouter(prefix="/batches", tags=["batches"])


def _load_batch_or_404(db: Session, batch_id: str) -> DispatchBatch:
    batch = db.query(DispatchBatch).filter(DispatchBatch.batch_id == batch_id.upper()).first()
    if not batch:
        raise HTTPException(status_code=404, detail=f"Dispatch batch '{batch_id}' not found")
    return batch


def _serialize_summary(report: dict) -> dict:
    b: DispatchBatch = report["batch"]
    return {
        "batch_id": b.batch_id,
        "hub_id": b.hub_id,
        "dispatch_date": b.dispatch_date,
        "cut_off_time": b.cut_off_time,
        "status": b.status,
        "validation_status": b.validation_status,
        "closed_at": b.closed_at,
        "override_reason": b.override_reason,
        "override_by": b.override_by,
        "shipment_count": len(report["shipments"]),
        "total_expected_pieces": report["total_expected_pieces"],
        "total_scanned_pieces": report["total_scanned_pieces"],
        "missing_piece_count": report["missing_piece_count"],
        "duplicate_count": report["duplicate_count"],
        "excess_count": report["excess_count"],
        "foreign_count": report["foreign_count"],
        "ready_count": report["ready_count"],
        "blocked_count": report["blocked_count"],
        "can_close": report["can_close"],
    }


def _serialize_detail(report: dict) -> dict:
    data = _serialize_summary(report)
    shipments_out = []
    for s in report["shipments"]:
        ordered_pieces = sorted(s.pieces, key=lambda p: p.piece_number)
        scanned = sum(1 for p in ordered_pieces if p.scan_status == "scanned")
        missing = [p.child_awb for p in ordered_pieces if p.scan_status != "scanned"]
        shipments_out.append(
            {
                "shipment_id": s.shipment_id,
                "master_awb": s.master_awb,
                "order_id": s.order_id,
                "customer_name": s.customer.name,
                "pincode": s.customer.pincode,
                "payment_mode": s.payment_mode,
                "lifecycle_state": s.lifecycle_state,
                "pieces_scanned": scanned,
                "pieces_expected": s.expected_box_count,
                "missing_barcodes": missing,
                "split_authorized": bool(s.split_authorized),
                "split_reason": s.split_reason,
                "pieces": ordered_pieces,
            }
        )
    data.update(
        {
            "unresolved_excess_count": report["unresolved_excess_count"],
            "unresolved_foreign_count": report["unresolved_foreign_count"],
            "blocking_issues": report["blocking_issues"],
            "missing_shipments": report["missing_shipments"],
            "held_shipments": report["held_shipments"],
            "shipments": shipments_out,
            "scans": report["scans"],
        }
    )
    return data


@router.get("", response_model=list[BatchSummaryOut])
def list_batches(db: Session = Depends(get_db)):
    batches = (
        db.query(DispatchBatch)
        .order_by(DispatchBatch.dispatch_date.desc(), DispatchBatch.batch_id.desc())
        .all()
    )
    return [_serialize_summary(evaluate_batch_validation(db, b)) for b in batches]


@router.post("", response_model=BatchDetailOut, status_code=201)
def create_dispatch_batch(payload: CreateBatchRequest, db: Session = Depends(get_db)):
    batch = create_batch(
        db,
        batch_id=payload.batch_id,
        hub_id=payload.hub_id,
        dispatch_date=payload.dispatch_date,
        cut_off_time=payload.cut_off_time,
        actor=payload.actor,
    )
    return _serialize_detail(evaluate_batch_validation(db, batch))


@router.get("/{batch_id}", response_model=BatchDetailOut)
def get_batch_detail(batch_id: str, db: Session = Depends(get_db)):
    batch = _load_batch_or_404(db, batch_id)
    return _serialize_detail(evaluate_batch_validation(db, batch))


@router.post("/{batch_id}/assign", response_model=BatchDetailOut)
def assign_batch_shipments(
    batch_id: str,
    payload: AssignShipmentsRequest,
    db: Session = Depends(get_db),
):
    batch = _load_batch_or_404(db, batch_id)
    assign_shipments_to_batch(db, batch, payload.shipment_ids, actor=payload.actor)
    return _serialize_detail(evaluate_batch_validation(db, batch))


@router.delete("/{batch_id}/shipments/{shipment_id}", response_model=BatchDetailOut)
def unassign_batch_shipment(
    batch_id: str,
    shipment_id: str,
    actor: str = Query(default="supervisor"),
    db: Session = Depends(get_db),
):
    batch = _load_batch_or_404(db, batch_id)
    remove_shipment_from_batch(db, batch, shipment_id, actor=actor)
    return _serialize_detail(evaluate_batch_validation(db, batch))


@router.post("/{batch_id}/scan", response_model=BoxScanOut)
def scan_batch_barcode(
    batch_id: str,
    payload: ScanBarcodeRequest,
    db: Session = Depends(get_db),
):
    batch = _load_batch_or_404(db, batch_id)
    return scan_barcode_in_batch(db, batch, barcode=payload.barcode, actor=payload.actor)


@router.post("/{batch_id}/scans/{scan_id}/resolve", response_model=BoxScanOut)
def resolve_batch_scan_anomaly(
    batch_id: str,
    scan_id: str,
    payload: ResolveAnomalyRequest,
    db: Session = Depends(get_db),
):
    batch = _load_batch_or_404(db, batch_id)
    return resolve_scan_anomaly(db, batch, scan_id, actor=payload.actor, reason=payload.reason)


@router.post("/{batch_id}/validate", response_model=BatchDetailOut)
def validate_dispatch_batch(
    batch_id: str,
    actor: str = Query(default="supervisor"),
    db: Session = Depends(get_db),
):
    batch = _load_batch_or_404(db, batch_id)
    report = evaluate_batch_validation(db, batch, mutate_states=True, actor=actor)
    db.commit()
    return _serialize_detail(evaluate_batch_validation(db, batch))


@router.post("/{batch_id}/close", response_model=BatchDetailOut)
def close_dispatch_batch(
    batch_id: str,
    payload: CloseBatchRequest,
    db: Session = Depends(get_db),
):
    batch = _load_batch_or_404(db, batch_id)
    report = close_batch(
        db,
        batch,
        actor=payload.actor,
        override_reason=payload.override_reason,
        force_override=payload.force_override,
    )
    return _serialize_detail(report)
