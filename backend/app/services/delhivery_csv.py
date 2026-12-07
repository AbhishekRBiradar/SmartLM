import csv
import hashlib
import io
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy.orm import Session, joinedload
from app.clock import get_today
from app.config import settings
from app.models import (
    Customer,
    DeliveryAttempt,
    DispatchBatch,
    HubOperation,
    Shipment,
    ShipmentPiece,
)
from app.services.audit import record_audit
from app.services.carrier_adapters import CARRIER_HEADER_ALIASES, detect_carrier_code
from app.services.ops_metadata import build_ops_metadata
from app.services.state_machine import ACTIVE_HUB_STATES, DISPATCHED_STATES
from app.services.xlsx_parser import build_minimal_xlsx_bytes, decode_base64_payload, parse_xlsx_rows

DELHIVERY_COLUMNS: tuple[str, ...] = (
    "Waybill",
    "Client",
    "Order #",
    "Order date",
    "Pickup date",
    "FM Pickup date",
    "Manifested date",
    "Pre-manifest date",
    "Incoming date",
    "Expected date",
    "Connection Cutoff",
    "City",
    "Region",
    "PIN",
    "Country code",
    "Package Contents",
    "Type",
    "Person Specific",
    "Address Specific",
    "Amount",
    "COD Amount",
    "Pickup Payment Mode",
    "Cash On Pickup Amount",
    "Weight",
    "Client location",
    "Dispatch Center",
    "In Center",
    "Return Center",
    "Invoice Zone",
    "Octroi Zone",
    "Dispatch count",
    "First trial",
    "First pending",
    "First dispatch",
    "Last Dispatch",
    "Current Status",
    "Status Type",
    "Scan location",
    "Date",
    "Remarks",
    "Dispatch Num",
    "Bag seal no",
    "NSL Codes",
    "NSL Current Code",
    "Item Code",
    "First Bagging Date",
    "Internal Promise",
    "Client Promise Date",
    "LH IST No.",
    "Length",
    "Breadth",
    "Height",
    "Dws Weight",
    "Parent Dispatch Center",
    "First Return Dispatch Date",
    "Return Dispatched Count",
    "First Return Pending Date",
    "First Returned Date",
    "First Bagging Date For A Returned Shipment",
    "X-Ray",
    "Billing Mode",
    "Mot of Transport",
    "Air Restricted",
    "First IST date",
    "First DPC Incoming Date",
    "Return Expected Date",
    "Return Promised Date",
    "Shipment Type",
    "Master waybill number",
    "MPS Amount",
    "MPS Count",
    "Expected Date 1",
    "Return Expected Date 1",
    "Action Remark",
    "Action Date",
    "Attempt Count",
    "First Attempt Date",
    "Last Attempt Date",
    "Payment Type",
    "Return Remarks",
    "Client GST TIN",
    "Consignee GST TIN",
    "Consignor GST TIN",
    "Movement GST TIN",
    "Harmonised System Nomenclature",
    "Invoice Reference Number",
    "Locality",
    "Sub Locality",
    "Latitude",
    "Lonitude",
    "Pickup Start Time",
    "Pickup End Time",
    "Product Category",
    "Product Sub-Category",
    "Product-Type",
    "LR Number",
    "Essential Goods",
    "UCID",
    "UAID",
    "Freight_mode",
    "Freight_Charges",
    "Space ID",
    "Internal Weight",
    "Weight Rule",
    "Genesis Done",
    "Same Day Clear Shipment",
    "Action",
    "Pending / Returned remarks",
    "Dispatched",
    "Delivered",
    "Returned",
    "RTO",
    "Picked Up",
    "Open",
    "DTO",
    "Canceled",
    "Closed",
)

_NORM_HEADER_MAP: dict[str, str] = {
    re.sub(r"\s+", " ", col.strip().lower()): col for col in DELHIVERY_COLUMNS
}
_NORM_HEADER_MAP["longitude"] = "Lonitude"

for _alias, _canon in CARRIER_HEADER_ALIASES.items():
    _NORM_HEADER_MAP.setdefault(_alias, _canon)
    _NORM_HEADER_MAP.setdefault(_alias.replace("_", " "), _canon)


_EMPTY_TOKENS = {"", "none", "null", "nan", "n/a", "na", "-"}
_SCI_NOTATION_RE = re.compile(r"^\d+(?:\.\d+)?[eE][+\-]?\d+$")


def _clean_cell(val: str | None) -> str:
    s = (val or "").strip()
    return "" if s.lower() in _EMPTY_TOKENS else s


def _clean_waybill(val: str | None) -> str:
    s = _clean_cell(val)
    if not s:
        return ""
    if _SCI_NOTATION_RE.match(s):
        try:
            return str(int(Decimal(s)))
        except (InvalidOperation, ValueError):
            return s.upper()
    return s.upper()


def _normalize_row(raw_row: dict[str | None, str | None]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for k, v in raw_row.items():
        if k is None:
            continue
        clean_key = re.sub(r"\s+", " ", k.strip().lower())
        canonical = _NORM_HEADER_MAP.get(clean_key, k.strip())
        cleaned = _clean_cell(v)
        if canonical not in normalized or not normalized[canonical]:
            normalized[canonical] = cleaned
    return normalized


def _detect_delimiter(text: str) -> str:
    first_line = next((line for line in text.splitlines() if line.strip()), "")
    if "\t" in first_line and first_line.count("\t") >= first_line.count(","):
        return "\t"
    return ","


def _parse_date(raw: str | None) -> date | None:
    val = _clean_cell(raw)
    if not val:
        return None
    if re.fullmatch(r"\d{5}(?:\.\d+)?", val):
        serial = int(float(val))
        if 35000 <= serial <= 65000:
            return date(1899, 12, 30) + timedelta(days=serial)
    val = val.split("T")[0].split(" ")[0].strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d-%b-%Y", "%d-%b-%y", "%m-%d-%Y"):
        try:
            return datetime.strptime(val, fmt).date()
        except ValueError:
            continue
    return None


def _parse_float(raw: str | None) -> float | None:
    if not raw:
        return None
    cleaned = re.sub(r"[^0-9.\-]", "", raw.strip())
    if not cleaned or cleaned in {"-", "."}:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _parse_int(raw: str | None) -> int | None:
    val = _parse_float(raw)
    return int(round(val)) if val is not None else None


def _is_truthy(raw: str | None) -> bool:
    if not raw:
        return False
    return raw.strip().lower() in {"1", "true", "yes", "y", "t"}


def _derive_weight_kg(row: dict[str, str]) -> float:
    for col in ("Dws Weight", "Weight", "Internal Weight"):
        val = _parse_float(row.get(col))
        if val is not None and val > 0:
            if val > 150:
                return round(val / 1000.0, 2)
            return round(val, 2)
    return 1.0


def _derive_size(weight_kg: float) -> str:
    if weight_kg >= 20:
        return "bulky"
    if weight_kg >= 8:
        return "large"
    if weight_kg >= 2:
        return "medium"
    return "small"


def _derive_payment(row: dict[str, str]) -> tuple[str, int]:
    pay_raw = (row.get("Payment Type") or row.get("Type") or row.get("Pickup Payment Mode") or "").lower()
    cod_val = max(0, _parse_int(row.get("COD Amount")) or 0)
    if any(tok in pay_raw for tok in ("cod", "cash", "to pay", "topay", "to_pay", "collect")):
        amt = cod_val or max(0, _parse_int(row.get("Amount")) or 0)
        return "cod", amt
    if any(tok in pay_raw for tok in ("pre", "ppd", "paid", "tbb")):
        return "prepaid", 0
    if cod_val > 0:
        return "cod", cod_val
    return "prepaid", 0


def _derive_lifecycle_state(row: dict[str, str]) -> str:
    status_text = f"{row.get('Current Status', '')} {row.get('Status Type', '')} {row.get('Remarks', '')}".lower()
    if _is_truthy(row.get("Delivered")) or re.search(r"\bdelivered\b", status_text):
        return "DELIVERED"
    if _is_truthy(row.get("Dispatched")) or re.search(r"\bdispatched\b", status_text) or "out for delivery" in status_text:
        return "DISPATCHED"
    if (
        _is_truthy(row.get("RTO"))
        or _is_truthy(row.get("Returned"))
        or _is_truthy(row.get("Canceled"))
        or _is_truthy(row.get("DTO"))
        or re.search(r"\b(?:rto|hold|held|cancel|canceled|cancelled)\b", status_text)
    ):
        return "HELD"
    if "dispatch_blocked" in status_text or re.search(r"\b(?:block|blocked)\b", status_text):
        return "DISPATCH_BLOCKED"
    return "AT_HUB"


def _derive_customer(db: Session, row: dict[str, str]) -> Customer:
    client = (row.get("Client") or row.get("Client location") or "Delhivery Consignee").strip()[:120]
    pin_digits = re.sub(r"\D", "", row.get("PIN", ""))[:6]
    pincode = pin_digits.ljust(6, "0") if pin_digits else "000000"
    type_hint = f"{row.get('Type', '')} {row.get('Address Specific', '')} {row.get('Shipment Type', '')}".lower()
    if "b2brc" in type_hint:
        ctype = "B2BRC"
    elif "b2bc" in type_hint:
        ctype = "B2BC"
    elif "b2br" in type_hint:
        ctype = "B2BR"
    elif any(k in type_hint for k in ("b2b", "office", "commercial", "warehouse", "store")):
        ctype = "B2B"
    else:
        ctype = "B2C"
    is_b2b = ctype != "B2C"

    digest = hashlib.sha1(f"{client.lower()}|{pincode}".encode()).hexdigest()[:12].upper()
    customer_id = f"DLV-{digest}"
    existing = db.query(Customer).filter(Customer.customer_id == customer_id).first()
    if existing:
        return existing

    rec_days = [0, 1, 2, 3, 4, 5] if ctype == "B2BR" else ([0, 1, 2, 3, 4] if is_b2b else [0, 1, 2, 3, 4, 5, 6])
    customer = Customer(
        customer_id=customer_id,
        name=client,
        customer_type=ctype,
        pincode=pincode,
        address_type="commercial" if is_b2b else "residential",
        receiving_days=rec_days,
        accepts_early_delivery="unknown",
        preferred_time_window="business_hours" if is_b2b else "any",
        sunday_delivery_allowed=(6 in rec_days),
        accepts_heavy_deliveries=True,
        persona="delhivery_csv",
    )
    db.add(customer)
    db.flush()
    return customer


def _ensure_batch(db: Session, raw_batch: str, row: dict[str, str], default_date: date) -> DispatchBatch | None:
    clean_id = re.sub(r"[^A-Z0-9_-]", "-", raw_batch.strip().upper())[:36].strip("-")
    if not clean_id:
        return None
    existing = db.query(DispatchBatch).filter(DispatchBatch.batch_id == clean_id).first()
    if existing:
        return existing if existing.status == "open" else None

    hub = db.query(HubOperation).first()
    hub_id = (row.get("Dispatch Center") or (hub.hub_id if hub else "HUB-BLR-01"))[:36]
    cutoff = (row.get("Connection Cutoff") or "09:00").strip()
    cutoff_hhmm = cutoff[:5] if re.match(r"^\d{2}:\d{2}", cutoff) else "09:00"
    batch = DispatchBatch(
        batch_id=clean_id,
        hub_id=hub_id,
        dispatch_date=default_date,
        cut_off_time=cutoff_hhmm,
        status="open",
        validation_status="pending",
        bag_seal_no=(row.get("Bag seal no") or None),
    )
    db.add(batch)
    db.flush()
    return batch


def _parse_csv_rows(csv_text: str) -> list[dict[str, str]]:
    cleaned = csv_text.lstrip("\ufeff").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Uploaded sheet text is empty")
    delimiter = _detect_delimiter(cleaned)
    reader = csv.DictReader(io.StringIO(cleaned), delimiter=delimiter)
    if not reader.fieldnames:
        raise HTTPException(status_code=400, detail="Spreadsheet header row is missing")
    return [dict(raw_row) for raw_row in reader]


def _import_normalized_rows(
    db: Session,
    *,
    raw_rows: list[dict],
    filename: str,
    actor: str = "supervisor",
    auto_assign_batches: bool = True,
    carrier: str = "auto",
    source_tag: str = "delhivery_csv",
    audit_action: str = "DELHIVERY_CSV_IMPORT",
) -> dict:
    """Normalize any supported carrier row dicts, group MPS rows by Master AWB, and upsert into SmartLM."""
    raw_headers = list(raw_rows[0].keys()) if raw_rows else []
    rows: list[dict[str, str]] = []
    warnings: list[str] = []
    for idx, raw_row in enumerate(raw_rows, start=2):
        norm = _normalize_row(raw_row)
        if not any(norm.values()):
            continue
        waybill = _clean_waybill(norm.get("Waybill"))
        master_raw = _clean_waybill(norm.get("Master waybill number"))
        if not waybill and not master_raw:
            warnings.append(f"Row {idx}: skipped (missing both Waybill/AWB and Master AWB)")
            continue
        norm["Waybill"] = waybill
        norm["Master waybill number"] = master_raw
        rows.append(norm)

    if not rows:
        raise HTTPException(status_code=400, detail="No valid shipment rows found in uploaded sheet")

    detected_carrier = detect_carrier_code(
        explicit_carrier=carrier,
        filename=filename,
        raw_headers=[str(h) for h in raw_headers if h is not None],
        sample_row=rows[0],
    )
    hub_default_row = db.query(HubOperation).first()
    default_hub_id = hub_default_row.hub_id if hub_default_row else "HUB-BLR-01"

    grouped: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        waybill = row["Waybill"]
        master_raw = row["Master waybill number"]
        master_awb = master_raw or waybill
        grouped.setdefault(master_awb, []).append(row)

    today = get_today()
    created_shipments = 0
    updated_shipments = 0
    pieces_linked = 0
    mps_shipments = 0
    missing_piece_alerts = 0
    affected_awbs: list[str] = []

    for master_awb, group in grouped.items():
        primary = group[0]
        mps_declared = max((_parse_int(r.get("MPS Count")) or 0 for r in group), default=0)
        expected_boxes = max(1, mps_declared, len(group))
        if expected_boxes > 1:
            mps_shipments += 1

        arrival = (
            _parse_date(primary.get("Incoming date"))
            or _parse_date(primary.get("First DPC Incoming Date"))
            or _parse_date(primary.get("Manifested date"))
            or _parse_date(primary.get("Pickup date"))
            or _parse_date(primary.get("Order date"))
            or today
        )
        promised = (
            _parse_date(primary.get("Client Promise Date"))
            or _parse_date(primary.get("Expected date"))
            or _parse_date(primary.get("Expected Date 1"))
            or _parse_date(primary.get("Internal Promise"))
            or arrival
        )
        sla = (
            _parse_date(primary.get("Internal Promise"))
            or _parse_date(primary.get("Expected Date 1"))
            or (promised + timedelta(days=settings.sla_grace_days))
        )
        if sla < promised:
            sla = promised + timedelta(days=settings.sla_grace_days)

        payment_mode, cod_amount = _derive_payment(primary)
        order_value = max(
            0,
            _parse_int(primary.get("MPS Amount"))
            or _parse_int(primary.get("Amount"))
            or cod_amount
            or 500,
        )
        weight_kg = _derive_weight_kg(primary)
        size = _derive_size(weight_kg)
        contents_hint = f"{primary.get('Package Contents', '')} {primary.get('Shipment Type', '')}".lower()
        shipment_type = (
            "heavy"
            if size == "bulky" or weight_kg >= 15.0 or "heavy" in contents_hint
            else "fragile"
            if "fragile" in contents_hint
            else "high_value"
            if order_value >= 5000
            else "standard"
        )
        order_id = (primary.get("Order #") or f"ORD-{master_awb}")[:40]
        derived_state = _derive_lifecycle_state(primary)

        customer = _derive_customer(db, primary)
        row_carrier = (
            detect_carrier_code(explicit_carrier=primary.get("Carrier"))
            if primary.get("Carrier")
            else detected_carrier
        )
        current_wh = (
            primary.get("Current Warehouse")
            or primary.get("In Center")
            or primary.get("Dispatch Center")
            or default_hub_id
        ).strip()[:64]
        req_addr = (primary.get("Requested Address") or "").strip() or None
        req_pin_digits = re.sub(r"\D", "", primary.get("Requested Pincode") or "")[:6]
        req_pin = req_pin_digits if req_pin_digits else None
        addr_status = (
            ("hub_transfer_required" if (req_pin and req_pin[:3] != customer.pincode[:3]) else "pending_reroute")
            if req_addr
            else "none"
        )

        existing = (
            db.query(Shipment)
            .options(joinedload(Shipment.pieces), joinedload(Shipment.attempts))
            .filter(Shipment.master_awb == master_awb)
            .first()
        )

        if existing:
            shipment = existing
            shipment.order_id = order_id
            shipment.customer_id = customer.customer_id
            shipment.promised_date = promised
            shipment.sla_deadline = sla
            shipment.hub_arrival_date = arrival
            shipment.shipment_type = shipment_type
            shipment.payment_mode = payment_mode
            shipment.cod_amount = cod_amount
            shipment.order_value = order_value
            shipment.shipment_size = size
            shipment.weight_kg = weight_kg
            shipment.expected_box_count = max(shipment.expected_box_count, expected_boxes)
            shipment.carrier_code = row_carrier
            shipment.current_hub_id = current_wh
            if req_addr:
                shipment.requested_address = req_addr
                shipment.requested_pincode = req_pin
                shipment.address_change_status = addr_status
            shipment.external_source = source_tag
            shipment.external_payload = primary
            if primary.get("Bag seal no"):
                shipment.bag_seal_no = primary["Bag seal no"][:64]
            if derived_state in {"DELIVERED", "DISPATCHED"} or (
                not shipment.split_authorized
                and shipment.lifecycle_state not in {"HELD", "SPLIT_DISPATCHED", "DELIVERED"}
            ):
                shipment.lifecycle_state = derived_state
            updated_shipments += 1
        else:
            shipment = Shipment(
                shipment_id=f"SHP-{uuid4().hex[:8].upper()}",
                master_awb=master_awb[:40],
                order_id=order_id,
                customer_id=customer.customer_id,
                promised_date=promised,
                sla_deadline=sla,
                hub_arrival_date=arrival,
                shipment_type=shipment_type,
                payment_mode=payment_mode,
                cod_amount=cod_amount,
                order_value=order_value,
                shipment_size=size,
                weight_kg=weight_kg,
                expected_box_count=expected_boxes,
                lifecycle_state=derived_state,
                carrier_code=row_carrier,
                current_hub_id=current_wh,
                requested_address=req_addr,
                requested_pincode=req_pin,
                address_change_status=addr_status,
                external_source=source_tag,
                external_payload=primary,
                bag_seal_no=(primary.get("Bag seal no") or None),
            )
            db.add(shipment)
            db.flush()
            created_shipments += 1

        if auto_assign_batches and shipment.lifecycle_state not in {"HELD", *DISPATCHED_STATES}:
            raw_batch = primary.get("Dispatch Num") or primary.get("Bag seal no") or ""
            if raw_batch.strip():
                batch = _ensure_batch(db, raw_batch, primary, today)
                if batch and not shipment.dispatch_batch_id:
                    shipment.dispatch_batch_id = batch.batch_id

        # Link or upsert child pieces by Waybill
        current_pieces = (
            db.query(ShipmentPiece)
            .filter(ShipmentPiece.shipment_id == shipment.shipment_id)
            .order_by(ShipmentPiece.piece_number.asc())
            .all()
        )
        by_child = {p.child_awb: p for p in current_pieces}
        next_num = max((p.piece_number for p in current_pieces), default=0) + 1
        piece_scanned_from_csv = derived_state in {"DISPATCHED", "DELIVERED"}

        for row in group:
            child_code = (row.get("Waybill") or "").strip().upper()
            piece_wh = (
                row.get("Piece Warehouse")
                or row.get("Current Warehouse")
                or row.get("In Center")
                or current_wh
            ).strip()[:64]
            if not child_code:
                child_code = f"{master_awb}-B{next_num}"
            if child_code in by_child:
                p = by_child[child_code]
                p.external_payload = row
                p.current_warehouse = piece_wh
                if piece_scanned_from_csv:
                    p.scan_status = "scanned"
                pieces_linked += 1
                continue

            other = db.query(ShipmentPiece).filter(ShipmentPiece.child_awb == child_code).first()
            if other and other.shipment_id != shipment.shipment_id:
                warnings.append(
                    f"Waybill {child_code} already belongs to another shipment; skipped duplicate child link"
                )
                continue

            placeholder = next(
                (
                    p
                    for p in current_pieces
                    if p.external_payload is None
                    and p.scan_status == "unscanned"
                    and re.match(rf"^{re.escape(master_awb)}-B\d+$", p.child_awb)
                ),
                None,
            )
            if placeholder is not None:
                placeholder.child_awb = child_code[:50]
                placeholder.external_payload = row
                placeholder.current_warehouse = piece_wh
                if piece_scanned_from_csv:
                    placeholder.scan_status = "scanned"
                by_child[child_code] = placeholder
            else:
                new_p = ShipmentPiece(
                    piece_id=f"PIECE-{uuid4().hex[:10].upper()}",
                    shipment_id=shipment.shipment_id,
                    child_awb=child_code[:50],
                    piece_number=next_num,
                    scan_status="scanned" if piece_scanned_from_csv else "unscanned",
                    current_warehouse=piece_wh,
                    external_payload=row,
                )
                db.add(new_p)
                current_pieces.append(new_p)
                by_child[child_code] = new_p
                next_num += 1
            pieces_linked += 1

        # Fill missing placeholder child pieces if MPS Count exceeds CSV rows for this master AWB
        while len(current_pieces) < shipment.expected_box_count:
            placeholder_code = f"{master_awb}-B{next_num}"
            while db.query(ShipmentPiece).filter(ShipmentPiece.child_awb == placeholder_code).first():
                next_num += 1
                placeholder_code = f"{master_awb}-B{next_num}"
            missing_p = ShipmentPiece(
                piece_id=f"PIECE-{uuid4().hex[:10].upper()}",
                shipment_id=shipment.shipment_id,
                child_awb=placeholder_code[:50],
                piece_number=next_num,
                scan_status="unscanned",
            )
            db.add(missing_p)
            current_pieces.append(missing_p)
            next_num += 1
            missing_piece_alerts += 1

        # Seed delivery attempt summary when Attempt Count > 0 and no attempts exist yet
        attempt_count = _parse_int(primary.get("Attempt Count")) or 0
        if attempt_count > 0 and len(shipment.attempts) == 0:
            first_att = _parse_date(primary.get("First Attempt Date")) or promised
            last_att = _parse_date(primary.get("Last Attempt Date")) or first_att
            rem = (
                primary.get("Pending / Returned remarks")
                or primary.get("NSL Current Code")
                or primary.get("Remarks")
                or None
            )
            for a_idx in range(min(attempt_count, 20)):
                att_date = first_att if a_idx == 0 else last_att
                outcome = (
                    "success"
                    if (derived_state == "DELIVERED" and a_idx == min(attempt_count, 20) - 1)
                    else "customer_unavailable"
                )
                db.add(
                    DeliveryAttempt(
                        attempt_id=f"ATT-{uuid4().hex[:10].upper()}",
                        shipment_id=shipment.shipment_id,
                        attempt_date=att_date,
                        day_of_week=att_date.weekday(),
                        outcome=outcome,
                        failure_reason=None if outcome == "success" else (rem[:80] if rem else "failed_attempt"),
                    )
                )

        affected_awbs.append(master_awb)

    record_audit(
        db,
        actor=actor,
        supervisor_action=audit_action,
        override_reason=f"Imported {len(rows)} row(s) from {filename}",
        details={
            "filename": filename,
            "source_tag": source_tag,
            "rows_processed": len(rows),
            "created_shipments": created_shipments,
            "updated_shipments": updated_shipments,
            "pieces_linked": pieces_linked,
            "mps_shipments": mps_shipments,
            "missing_piece_placeholders": missing_piece_alerts,
        },
    )
    db.commit()

    return {
        "filename": filename,
        "detected_carrier": detected_carrier,
        "rows_processed": len(rows),
        "created_shipments": created_shipments,
        "updated_shipments": updated_shipments,
        "pieces_linked": pieces_linked,
        "mps_shipments": mps_shipments,
        "missing_piece_placeholders": missing_piece_alerts,
        "warnings": warnings,
        "master_awbs": affected_awbs,
    }


def import_delhivery_csv(
    db: Session,
    *,
    csv_text: str,
    filename: str = "delhivery.csv",
    actor: str = "supervisor",
    auto_assign_batches: bool = True,
    carrier: str = "delhivery",
) -> dict:
    """Parse a Delhivery CSV/TSV export, group MPS rows by Master waybill, and upsert into SmartLM."""
    raw_rows = _parse_csv_rows(csv_text)
    return _import_normalized_rows(
        db,
        raw_rows=raw_rows,
        filename=filename,
        actor=actor,
        auto_assign_batches=auto_assign_batches,
        carrier=carrier,
        source_tag="delhivery_csv",
        audit_action="DELHIVERY_CSV_IMPORT",
    )


def import_spreadsheet(
    db: Session,
    *,
    filename: str = "shipments.xlsx",
    csv_text: str | None = None,
    content_base64: str | None = None,
    actor: str = "supervisor",
    auto_assign_batches: bool = True,
    carrier: str = "auto",
) -> dict:
    """Parse an .xlsx Excel workbook or flexible carrier CSV/TSV upload and ingest into SmartLM."""
    lower_name = (filename or "shipments.csv").strip().lower()
    if lower_name.endswith(".xls") and not lower_name.endswith(".xlsx"):
        raise HTTPException(
            status_code=400,
            detail="Legacy .xls binary format is unsupported; save as .xlsx or .csv/.tsv",
        )

    is_xlsx = False
    raw_rows: list[dict]
    if content_base64:
        raw_bytes = decode_base64_payload(content_base64)
        is_xlsx = lower_name.endswith(".xlsx") or raw_bytes[:4] == b"PK\x03\x04"
        if is_xlsx:
            raw_rows = parse_xlsx_rows(raw_bytes)
        else:
            try:
                decoded_text = raw_bytes.decode("utf-8-sig")
            except UnicodeDecodeError:
                decoded_text = raw_bytes.decode("latin-1", errors="replace")
            raw_rows = _parse_csv_rows(decoded_text)
    elif csv_text:
        raw_rows = _parse_csv_rows(csv_text)
    else:
        raise HTTPException(status_code=400, detail="Provide either content_base64 (.xlsx/.csv) or csv_text")

    return _import_normalized_rows(
        db,
        raw_rows=raw_rows,
        filename=filename,
        actor=actor,
        auto_assign_batches=auto_assign_batches,
        carrier=carrier,
        source_tag="excel_xlsx" if is_xlsx else "sheet_csv",
        audit_action="SPREADSHEET_IMPORT",
    )


SHEET_TEMPLATE_COLUMNS: list[str] = [
    "AWB",
    "Master AWB",
    "Boxes",
    "Order ID",
    "Consignee",
    "Pincode",
    "Segment",
    "Shipment Type",
    "Arrival Date",
    "Promise Date",
    "SLA Deadline",
    "Payment Mode",
    "COD Amount",
    "Order Value",
    "Weight (kg)",
    "Status",
    "Batch ID",
    "Bag Seal",
    "Attempts",
]


def export_sheet_template_xlsx() -> bytes:
    """Generate a ready-to-fill .xlsx workbook with flexible carrier headers."""
    sample_row = [
        "EXT-DEMO-1001-B1",
        "EXT-DEMO-1001",
        "1",
        "ORD-EXT-1001",
        "Apex Manufacturing Dock",
        "560037",
        "B2BC",
        "standard",
        "2025-08-09",
        "2025-08-12",
        "2025-08-13",
        "prepaid",
        "0",
        "2500",
        "4.5",
        "AT_HUB",
        "",
        "",
        "0",
    ]
    return build_minimal_xlsx_bytes(SHEET_TEMPLATE_COLUMNS, [sample_row])


def _smartlm_status_label(state: str) -> str:
    return {
        "AT_HUB": "In Transit / At Hub",
        "AWAITING_CONFIRMATION": "Awaiting Confirmation",
        "CUSTOMER_CONFIRMED": "Confirmed For Delivery",
        "CUSTOMER_RESCHEDULED": "Rescheduled",
        "HELD": "Held At Center",
        "DISPATCH_BLOCKED": "Dispatch Blocked",
        "READY_FOR_DISPATCH": "Manifested / Ready",
        "DISPATCHED": "Dispatched",
        "SPLIT_DISPATCHED": "Split Dispatched",
        "DELIVERED": "Delivered",
    }.get(state, state)


def export_delhivery_csv(
    db: Session,
    *,
    batch_id: str | None = None,
    state: str | None = None,
    include_history: bool = True,
    template_only: bool = False,
) -> str:
    """Export SmartLM shipments & child pieces in the exact 117-column Delhivery CSV format."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(DELHIVERY_COLUMNS), extrasaction="ignore")
    writer.writeheader()
    if template_only:
        return buf.getvalue()

    hub = db.query(HubOperation).first()
    default_hub_id = hub.hub_id if hub else "HUB-BLR-01"

    q = db.query(Shipment).options(
        joinedload(Shipment.customer),
        joinedload(Shipment.pieces),
        joinedload(Shipment.attempts),
    )
    if batch_id:
        q = q.filter(Shipment.dispatch_batch_id == batch_id.strip().upper())
    if state:
        q = q.filter(Shipment.lifecycle_state == state.strip().upper())
    elif not include_history:
        q = q.filter(Shipment.lifecycle_state.in_(ACTIVE_HUB_STATES))

    shipments = q.order_by(Shipment.promised_date.asc(), Shipment.master_awb.asc()).all()

    for s in shipments:
        ordered_pieces = sorted(s.pieces, key=lambda p: p.piece_number)
        attempts_sorted = sorted(s.attempts, key=lambda a: a.attempt_date)
        ship_payload = s.external_payload if isinstance(s.external_payload, dict) else {}
        ops = build_ops_metadata(s, attempt_count=len(attempts_sorted))

        pieces_to_emit = ordered_pieces if ordered_pieces else [None]
        for p in pieces_to_emit:
            row = {col: "" for col in DELHIVERY_COLUMNS}
            for k, v in ship_payload.items():
                if k in row and v is not None:
                    row[k] = str(v)
            if p is not None and isinstance(p.external_payload, dict):
                for k, v in p.external_payload.items():
                    if k in row and v is not None:
                        row[k] = str(v)

            row["Waybill"] = p.child_awb if p is not None else s.master_awb
            row["Master waybill number"] = s.master_awb
            row["MPS Count"] = str(s.expected_box_count)
            row["MPS Amount"] = str(s.order_value)
            row["Order #"] = s.order_id
            row["Client"] = row["Client"] or s.customer.name
            row["City"] = row["City"] or ops["city"]
            row["Region"] = row["Region"] or ops["region"]
            row["PIN"] = row["PIN"] or s.customer.pincode
            row["Country code"] = row["Country code"] or "IN"
            row["Package Contents"] = row["Package Contents"] or ops["package_contents"]
            row["Type"] = "COD" if s.payment_mode == "cod" else "Pre-paid"
            row["Shipment Type"] = row["Shipment Type"] or s.shipment_type
            row["Incoming date"] = row["Incoming date"] or s.hub_arrival_date.isoformat()
            row["Expected date"] = row["Expected date"] or s.promised_date.isoformat()
            row["Client Promise Date"] = row["Client Promise Date"] or s.promised_date.isoformat()
            row["Internal Promise"] = row["Internal Promise"] or s.sla_deadline.isoformat()
            row["Payment Type"] = "COD" if s.payment_mode == "cod" else "Pre-paid"
            row["COD Amount"] = str(s.cod_amount)
            row["Amount"] = row["Amount"] or str(s.order_value)
            row["Weight"] = row["Weight"] or str(ops["dws_weight_g"])
            row["Dws Weight"] = row["Dws Weight"] or str(ops["dws_weight_g"])
            row["Length"] = row["Length"] or str(ops["length_cm"])
            row["Breadth"] = row["Breadth"] or str(ops["breadth_cm"])
            row["Height"] = row["Height"] or str(ops["height_cm"])
            row["Billing Mode"] = row["Billing Mode"] or ops["billing_mode"]
            row["Mot of Transport"] = row["Mot of Transport"] or ops["mot_of_transport"]
            row["Dispatch Center"] = row["Dispatch Center"] or ops["dispatch_center"]
            row["In Center"] = row["In Center"] or ops["in_center"]
            row["Parent Dispatch Center"] = row["Parent Dispatch Center"] or ops["parent_dispatch_center"]
            row["Scan location"] = row["Scan location"] or ops["scan_location"]
            row["NSL Codes"] = row["NSL Codes"] or ops["nsl_codes"]
            row["NSL Current Code"] = row["NSL Current Code"] or ops["nsl_current_code"]
            row["Remarks"] = row["Remarks"] or ops["remarks"]
            row["Dispatch Num"] = s.dispatch_batch_id or row["Dispatch Num"]
            row["Bag seal no"] = s.bag_seal_no or row["Bag seal no"]
            row["Current Status"] = ops["current_status"]
            row["Status Type"] = ops["status_type"]
            row["Action Remark"] = s.hold_reason or s.split_reason or row["Action Remark"]
            if attempts_sorted:
                row["Attempt Count"] = str(len(attempts_sorted))
                row["First Attempt Date"] = row["First Attempt Date"] or attempts_sorted[0].attempt_date.isoformat()
                row["Last Attempt Date"] = row["Last Attempt Date"] or attempts_sorted[-1].attempt_date.isoformat()
            row["Dispatched"] = "1" if s.lifecycle_state in {"DISPATCHED", "SPLIT_DISPATCHED", "DELIVERED"} else (row["Dispatched"] or "0")
            row["Delivered"] = "1" if s.lifecycle_state == "DELIVERED" else (row["Delivered"] or "0")
            row["Open"] = "1" if s.lifecycle_state in ACTIVE_HUB_STATES else "0"
            row["Closed"] = "1" if s.lifecycle_state in {"DISPATCHED", "SPLIT_DISPATCHED", "DELIVERED"} else "0"
            writer.writerow(row)

    return buf.getvalue()
