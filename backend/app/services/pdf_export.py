from collections import defaultdict
import hashlib
from sqlalchemy.orm import Session, joinedload
from fastapi import HTTPException
from app.models import DispatchBatch, Shipment
from app.services.ops_metadata import build_ops_metadata


def _pdf_escape(value: object) -> str:
    text = str(value or "")
    text = text.replace("₹", "Rs. ").replace("—", "-").replace("·", "|").replace("×", "x")
    ascii_text = text.encode("latin-1", "replace").decode("latin-1")
    return ascii_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _trunc(value: object, max_len: int) -> str:
    s = str(value or "").strip()
    if len(s) <= max_len:
        return s
    return s[: max(0, max_len - 3)] + "..."


class _PdfBuilder:
    """Zero-dependency pure-Python PDF 1.4 writer with Type1 Helvetica & Courier fonts."""

    def __init__(self, width: float = 595.28, height: float = 841.89) -> None:
        self.width = width
        self.height = height
        self.pages: list[list[str]] = []
        self._cur: list[str] | None = None

    def new_page(self) -> None:
        self._cur = []
        self.pages.append(self._cur)

    def _cmd(self, cmd: str) -> None:
        if self._cur is None:
            self.new_page()
        assert self._cur is not None
        self._cur.append(cmd)

    def rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        *,
        fill_rgb: tuple[float, float, float] | None = None,
        stroke_rgb: tuple[float, float, float] | None = None,
        line_width: float = 0.75,
    ) -> None:
        self._cmd("q")
        self._cmd(f"{line_width:.2f} w")
        if fill_rgb is not None:
            self._cmd(f"{fill_rgb[0]:.3f} {fill_rgb[1]:.3f} {fill_rgb[2]:.3f} rg")
        if stroke_rgb is not None:
            self._cmd(f"{stroke_rgb[0]:.3f} {stroke_rgb[1]:.3f} {stroke_rgb[2]:.3f} RG")
        op = "B" if (fill_rgb is not None and stroke_rgb is not None) else ("f" if fill_rgb is not None else "S")
        self._cmd(f"{x:.2f} {y:.2f} {w:.2f} {h:.2f} re {op}")
        self._cmd("Q")

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        *,
        rgb: tuple[float, float, float] = (0.78, 0.80, 0.77),
        width: float = 0.75,
    ) -> None:
        self._cmd(
            f"q {width:.2f} w {rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} RG "
            f"{x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S Q"
        )

    def text(
        self,
        x: float,
        y: float,
        value: object,
        *,
        font: str = "F1",
        size: float = 10.0,
        rgb: tuple[float, float, float] = (0.10, 0.12, 0.11),
    ) -> None:
        safe = _pdf_escape(value)
        self._cmd(
            f"q BT /{font} {size:.1f} Tf {rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} rg "
            f"{x:.2f} {y:.2f} Td ({safe}) Tj ET Q"
        )

    def barcode(self, x: float, y: float, w: float, h: float, code: str) -> None:
        """Render a crisp deterministic vector barcode pattern representing the AWB."""
        digest = hashlib.sha256(code.encode("utf-8")).digest()
        bits = "".join(f"{b:08b}" for b in digest)
        # Guard bars + encoded payload pattern
        pattern = "101" + bits[:54] + "101"
        unit = w / float(len(pattern) + 8)
        cursor = x
        self._cmd("q 0.08 0.10 0.09 rg")
        for idx, bit in enumerate(pattern):
            bw = unit * (1.45 if (idx % 3 == 0 and bit == "1") else 1.0)
            if bit == "1":
                self._cmd(f"{cursor:.2f} {y:.2f} {max(0.7, bw):.2f} {h:.2f} re f")
            cursor += unit * 1.1
            if cursor >= x + w:
                break
        self._cmd("Q")

    def build(self) -> bytes:
        if not self.pages:
            self.new_page()

        # Objects:
        # 1: Catalog, 2: Pages
        # 3..6: Fonts (/F1 Helvetica, /F2 Helvetica-Bold, /F3 Courier, /F4 Courier-Bold)
        # 7+: Pairs of (Page, ContentStream)
        objects: list[bytes] = []

        def add_obj(body: bytes | str) -> int:
            raw = body.encode("latin-1") if isinstance(body, str) else body
            objects.append(raw)
            return len(objects)

        add_obj("<< /Type /Catalog /Pages 2 0 R >>")
        pages_placeholder_idx = len(objects)
        add_obj("")  # replaced after building pages

        f1 = add_obj("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        f2 = add_obj("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
        f3 = add_obj("<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>")
        f4 = add_obj("<< /Type /Font /Subtype /Type1 /BaseFont /Courier-Bold /Encoding /WinAnsiEncoding >>")

        font_dict = f"<< /F1 {f1} 0 R /F2 {f2} 0 R /F3 {f3} 0 R /F4 {f4} 0 R >>"
        page_ids: list[int] = []

        for page_cmds in self.pages:
            stream_bytes = ("\n".join(page_cmds)).encode("latin-1", "replace")
            content_id = add_obj(
                f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
                + stream_bytes
                + b"\nendstream"
            )
            page_id = add_obj(
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {self.width:.2f} {self.height:.2f}] "
                f"/Resources << /Font {font_dict} >> /Contents {content_id} 0 R >>"
            )
            page_ids.append(page_id)

        kids = " ".join(f"{pid} 0 R" for pid in page_ids)
        objects[pages_placeholder_idx] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode(
            "latin-1"
        )

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets: list[int] = [0]
        for idx, body in enumerate(objects, start=1):
            offsets.append(len(out))
            out.extend(f"{idx} 0 obj\n".encode("latin-1"))
            out.extend(body)
            out.extend(b"\nendobj\n")

        xref_offset = len(out)
        out.extend(f"xref\n0 {len(objects) + 1}\n".encode("latin-1"))
        out.extend(b"0000000000 65535 f \n")
        for off in offsets[1:]:
            out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))

        out.extend(
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode(
                "latin-1"
            )
        )
        return bytes(out)


def _shipment_bag_seal(s: Shipment, batch: DispatchBatch | None) -> str:
    ext = s.external_payload if isinstance(s.external_payload, dict) else {}
    batch_seal = (batch.bag_seal_no or "").strip() if batch else ""
    return (
        (s.bag_seal_no or "").strip()
        or str(ext.get("Bag seal no") or "").strip()
        or batch_seal
        or "UNBAGGED"
    )


def _shipment_rider(s: Shipment, batch: DispatchBatch | None) -> str:
    batch_rider = (batch.default_rider_id or "").strip() if batch else ""
    return (s.assigned_rider or "").strip() or batch_rider or "UNASSIGNED-RIDER"


def generate_batch_manifest_pdf(db: Session, batch_id: str) -> tuple[bytes, str]:
    """Generate an A4 dispatch run-sheet PDF grouped by Rider ID and Bag Seal No."""
    batch = db.query(DispatchBatch).filter(DispatchBatch.batch_id == batch_id.strip().upper()).first()
    if not batch:
        raise HTTPException(status_code=404, detail=f"Dispatch batch '{batch_id}' not found")

    shipments = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer), joinedload(Shipment.pieces))
        .filter(Shipment.dispatch_batch_id == batch.batch_id)
        .order_by(Shipment.promised_date.asc(), Shipment.master_awb.asc())
        .all()
    )

    groups: dict[tuple[str, str], list[Shipment]] = defaultdict(list)
    for s in shipments:
        groups[(_shipment_rider(s, batch), _shipment_bag_seal(s, batch))].append(s)

    total_expected = sum(s.expected_box_count for s in shipments)
    total_scanned = sum(sum(1 for p in s.pieces if p.scan_status == "scanned") for s in shipments)
    total_cod = sum(s.cod_amount for s in shipments if s.payment_mode == "cod")

    pdf = _PdfBuilder(width=595.28, height=841.89)
    margin = 34.0
    content_w = 595.28 - 2 * margin
    page_num = 0

    def start_page() -> float:
        nonlocal page_num
        page_num += 1
        pdf.new_page()
        # Top teal accent header
        pdf.rect(0, 782, 595.28, 60, fill_rgb=(0.00, 0.44, 0.48))
        pdf.text(margin, 816, "SMARTLM AI | DISPATCH RUN-SHEET & BAG MANIFEST", font="F2", size=13, rgb=(1, 1, 1))
        pdf.text(
            margin,
            797,
            f"Batch: {batch.batch_id}  |  Hub: {batch.hub_id}  |  Dispatch Date: {batch.dispatch_date.isoformat()}  |  Cut-off: {batch.cut_off_time}  |  Status: {batch.status.upper()}",
            font="F3",
            size=8.5,
            rgb=(0.90, 0.98, 0.98),
        )
        pdf.text(595.28 - margin - 46, 816, f"Page {page_num}", font="F2", size=9, rgb=(1, 1, 1))

        # Summary strip
        pdf.rect(margin, 738, content_w, 34, fill_rgb=(0.95, 0.96, 0.94), stroke_rgb=(0.82, 0.85, 0.81))
        pdf.text(margin + 10, 758, f"SHIPMENTS: {len(shipments)}", font="F2", size=8.5)
        pdf.text(margin + 115, 758, f"BOXES SCANNED: {total_scanned}/{total_expected}", font="F2", size=8.5)
        pdf.text(margin + 255, 758, f"TOTAL COD: Rs. {total_cod}", font="F2", size=8.5)
        pdf.text(margin + 385, 758, f"RIDER/BAG GROUPS: {max(1, len(groups))}", font="F2", size=8.5)
        pdf.text(
            margin + 10,
            745,
            f"Default Rider: {batch.default_rider_id or 'Unset'}   |   Batch Bag Seal: {batch.bag_seal_no or 'Unset'}   |   Validation: {batch.validation_status.upper()}",
            font="F3",
            size=8,
            rgb=(0.32, 0.36, 0.33),
        )
        return 720.0

    def draw_table_header(y_pos: float) -> float:
        pdf.rect(margin, y_pos - 16, content_w, 18, fill_rgb=(0.14, 0.17, 0.16))
        cols = [
            (margin + 6, "#"),
            (margin + 26, "MASTER AWB / ORDER #"),
            (margin + 170, "CONSIGNEE / PIN / CENTER"),
            (margin + 340, "PAY / COD"),
            (margin + 418, "BOXES"),
            (margin + 468, "STATE"),
        ]
        for cx, label in cols:
            pdf.text(cx, y_pos - 10, label, font="F2", size=7.5, rgb=(0.95, 0.96, 0.94))
        return y_pos - 22.0

    y = start_page()
    if not shipments:
        pdf.rect(margin, y - 40, content_w, 36, fill_rgb=(0.98, 0.98, 0.97), stroke_rgb=(0.82, 0.85, 0.81))
        pdf.text(margin + 12, y - 24, "No shipments assigned to this dispatch batch yet.", font="F1", size=10)
        y -= 55.0
    else:
        for (rider_id, bag_seal), grp_shipments in sorted(groups.items()):
            grp_boxes = sum(s.expected_box_count for s in grp_shipments)
            grp_scanned = sum(sum(1 for p in s.pieces if p.scan_status == "scanned") for s in grp_shipments)
            grp_cod = sum(s.cod_amount for s in grp_shipments if s.payment_mode == "cod")

            if y < 140:
                y = start_page()

            # Rider / Bag seal group header banner
            pdf.rect(margin, y - 22, content_w, 22, fill_rgb=(0.88, 0.95, 0.95), stroke_rgb=(0.00, 0.49, 0.53))
            pdf.text(
                margin + 8,
                y - 14,
                f"RIDER: {rider_id}   |   BAG SEAL NO: {bag_seal}",
                font="F2",
                size=9.5,
                rgb=(0.02, 0.30, 0.34),
            )
            pdf.text(
                margin + 325,
                y - 14,
                f"Loads: {len(grp_shipments)}  |  Boxes: {grp_scanned}/{grp_boxes}  |  COD: Rs. {grp_cod}",
                font="F4",
                size=8,
                rgb=(0.02, 0.30, 0.34),
            )
            y -= 26.0
            y = draw_table_header(y)

            for idx, s in enumerate(grp_shipments, start=1):
                if y < 86:
                    y = start_page()
                    y = draw_table_header(y)

                ops = build_ops_metadata(s)
                scanned = sum(1 for p in s.pieces if p.scan_status == "scanned")
                if idx % 2 == 0:
                    pdf.rect(margin, y - 24, content_w, 26, fill_rgb=(0.97, 0.98, 0.97))

                pdf.text(margin + 6, y - 10, str(idx), font="F3", size=8)
                pdf.text(margin + 26, y - 9, _trunc(s.master_awb, 22), font="F4", size=8.5)
                pdf.text(margin + 26, y - 20, _trunc(s.order_id, 24), font="F3", size=7, rgb=(0.38, 0.42, 0.39))

                cust_line = f"{_trunc(s.customer.name, 22)} ({s.customer.pincode})"
                center_line = _trunc(ops["dispatch_center"], 30)
                pdf.text(margin + 170, y - 9, cust_line, font="F2", size=8)
                pdf.text(margin + 170, y - 20, center_line, font="F1", size=7, rgb=(0.38, 0.42, 0.39))

                pay_line = f"COD Rs.{s.cod_amount}" if s.payment_mode == "cod" else "PREPAID"
                pdf.text(
                    margin + 340,
                    y - 10,
                    pay_line,
                    font="F2",
                    size=8,
                    rgb=(0.65, 0.36, 0.02) if s.payment_mode == "cod" else (0.06, 0.42, 0.28),
                )
                pdf.text(margin + 340, y - 20, f"Val Rs.{s.order_value}", font="F3", size=7, rgb=(0.38, 0.42, 0.39))

                box_rgb = (0.06, 0.42, 0.28) if scanned >= s.expected_box_count else (0.69, 0.18, 0.15)
                pdf.text(margin + 418, y - 10, f"{scanned}/{s.expected_box_count}", font="F4", size=8.5, rgb=box_rgb)
                if s.split_authorized:
                    pdf.text(margin + 418, y - 20, "SPLIT", font="F2", size=7, rgb=(0.55, 0.35, 0.02))

                state_str = _trunc(s.lifecycle_state.replace("_", " "), 14)
                pdf.text(margin + 468, y - 10, state_str, font="F2", size=7)
                pdf.text(margin + 468, y - 20, f"MoT:{ops['mot_of_transport']}", font="F3", size=7, rgb=(0.38, 0.42, 0.39))

                pdf.line(margin, y - 25, margin + content_w, y - 25, width=0.4)
                y -= 26.0

            y -= 10.0

    # Handover sign-off footer
    if y < 105:
        y = start_page()
    pdf.rect(margin, 44, content_w, 54, fill_rgb=(0.98, 0.98, 0.97), stroke_rgb=(0.75, 0.78, 0.74))
    pdf.text(margin + 10, 84, "DISPATCH HANDOVER & INTEGRITY SIGN-OFF", font="F2", size=8.5)
    pdf.text(margin + 10, 66, "Supervisor Sign: _______________________", font="F1", size=8.5)
    pdf.text(margin + 205, 66, "Rider Sign & Bag Seal Check: _______________________", font="F1", size=8.5)
    pdf.text(margin + 425, 66, "Time: __________", font="F1", size=8.5)
    pdf.text(
        margin + 10,
        52,
        "All multi-piece AWBs must match child scans or carry recorded Supervisor Split/Override authorization.",
        font="F1",
        size=7.5,
        rgb=(0.38, 0.42, 0.39),
    )

    return pdf.build(), f"smartlm_{batch.batch_id.lower()}_manifest.pdf"


def _draw_label_page(pdf: _PdfBuilder, s: Shipment, piece_number: int, total_pieces: int, child_awb: str, batch: DispatchBatch | None) -> None:
    # 4 x 6 inch shipping label (288 x 432 points)
    pdf.new_page()
    m = 14.0
    w = 288.0 - 2 * m
    ops = build_ops_metadata(s)
    rider_id = _shipment_rider(s, batch)
    bag_seal = _shipment_bag_seal(s, batch)

    # Outer border
    pdf.rect(m, m, w, 432.0 - 2 * m, stroke_rgb=(0.15, 0.17, 0.16), line_width=1.1)

    # Top header banner
    pdf.rect(m, 384, w, 34, fill_rgb=(0.10, 0.12, 0.11))
    pdf.text(m + 8, 403, "SMARTLM LOGISTICS", font="F2", size=11, rgb=(1, 1, 1))
    pdf.text(m + 8, 391, _trunc(ops["dispatch_center"], 36), font="F3", size=7.5, rgb=(0.78, 0.90, 0.90))
    pdf.text(288 - m - 52, 401, f"MOT: {ops['mot_of_transport']}", font="F4", size=9.5, rgb=(0.36, 0.89, 0.93))

    # Box & Payment highlight row
    pdf.rect(m, 348, w, 36, fill_rgb=(0.95, 0.96, 0.94), stroke_rgb=(0.75, 0.78, 0.74))
    pay_text = f"COD: Rs. {s.cod_amount}" if s.payment_mode == "cod" else "PREPAID"
    pay_rgb = (0.72, 0.25, 0.12) if s.payment_mode == "cod" else (0.06, 0.42, 0.28)
    pdf.text(m + 8, 368, pay_text, font="F2", size=12, rgb=pay_rgb)
    pdf.text(m + 8, 355, f"Order #: {_trunc(s.order_id, 22)}", font="F3", size=8)
    pdf.rect(192, 353, 74, 26, fill_rgb=(0.00, 0.44, 0.48))
    pdf.text(200, 363, f"BOX {piece_number}/{total_pieces}", font="F2", size=10, rgb=(1, 1, 1))

    # Vector barcode + Child AWB
    pdf.barcode(m + 14, 286, w - 28, 48, child_awb)
    pdf.text(m + 14, 271, child_awb, font="F4", size=11)
    pdf.text(m + 14, 257, f"Master AWB: {s.master_awb}", font="F3", size=8, rgb=(0.32, 0.36, 0.33))
    pdf.line(m, 248, m + w, 248)

    # Consignee details
    pdf.text(m + 8, 234, "CONSIGNEE / DESTINATION", font="F2", size=7.5, rgb=(0.38, 0.42, 0.39))
    pdf.text(m + 8, 219, _trunc(s.customer.name, 30), font="F2", size=11)
    pdf.text(m + 8, 205, f"PIN: {s.customer.pincode}  |  Type: {s.customer.customer_type}  |  City: {ops['city']}", font="F1", size=8.5)
    pdf.text(m + 8, 192, f"Pref Window: {s.customer.preferred_time_window}  |  Early OK: {s.customer.accepts_early_delivery}", font="F3", size=7.5, rgb=(0.35, 0.39, 0.36))
    pdf.line(m, 182, m + w, 182)

    # Routing & Bagging strip
    pdf.text(m + 8, 168, "ROUTING, RIDER & BAG SEAL", font="F2", size=7.5, rgb=(0.38, 0.42, 0.39))
    pdf.text(m + 8, 153, f"Batch: {s.dispatch_batch_id or 'UNASSIGNED'}   |   Rider: {rider_id}", font="F4", size=8.5)
    pdf.text(m + 8, 139, f"Bag Seal No: {bag_seal}", font="F4", size=9, rgb=(0.00, 0.44, 0.48))
    pdf.text(m + 8, 125, f"Parent Hub: {_trunc(ops['parent_dispatch_center'], 34)}", font="F1", size=8)
    pdf.line(m, 115, m + w, 115)

    # Specs & SLA footer
    pdf.text(m + 8, 100, f"Contents: {_trunc(ops['package_contents'], 38)}", font="F1", size=8)
    pdf.text(m + 8, 86, f"Weight: {ops['dws_weight_g']}g   |   Dims: {ops['dimensions_cm']}", font="F3", size=8)
    pdf.text(m + 8, 72, f"Promised: {s.promised_date.isoformat()}   |   SLA: {s.sla_deadline.isoformat()}", font="F3", size=8)

    status_bg = (0.98, 0.90, 0.88) if s.lifecycle_state in {"HELD", "DISPATCH_BLOCKED"} else (0.88, 0.95, 0.92)
    status_ink = (0.69, 0.18, 0.15) if s.lifecycle_state in {"HELD", "DISPATCH_BLOCKED"} else (0.06, 0.42, 0.28)
    pdf.rect(m + 8, 24, w - 16, 36, fill_rgb=status_bg, stroke_rgb=status_ink)
    pdf.text(m + 14, 44, f"STATE: {s.lifecycle_state}", font="F2", size=9, rgb=status_ink)
    pdf.text(m + 14, 31, f"NSL: {ops['nsl_current_code']} | {'SPLIT AUTH' if s.split_authorized else ops['status_type']}", font="F3", size=8, rgb=status_ink)


def generate_batch_labels_pdf(db: Session, batch_id: str) -> tuple[bytes, str]:
    """Generate 4x6 printable thermal shipping labels for all boxes in a dispatch batch."""
    batch = db.query(DispatchBatch).filter(DispatchBatch.batch_id == batch_id.strip().upper()).first()
    if not batch:
        raise HTTPException(status_code=404, detail=f"Dispatch batch '{batch_id}' not found")

    shipments = sorted(
        db.query(Shipment)
        .options(joinedload(Shipment.customer), joinedload(Shipment.pieces))
        .filter(Shipment.dispatch_batch_id == batch.batch_id)
        .all(),
        key=lambda s: (_shipment_rider(s, batch), _shipment_bag_seal(s, batch), s.master_awb),
    )
    if not shipments:
        raise HTTPException(status_code=409, detail=f"Batch '{batch.batch_id}' has no assigned shipments to label")

    pdf = _PdfBuilder(width=288.0, height=432.0)
    for s in shipments:
        ordered = sorted(s.pieces, key=lambda p: p.piece_number)
        if ordered:
            for p in ordered:
                _draw_label_page(pdf, s, p.piece_number, max(s.expected_box_count, len(ordered)), p.child_awb, batch)
        else:
            _draw_label_page(pdf, s, 1, s.expected_box_count, s.master_awb, batch)
    return pdf.build(), f"smartlm_{batch.batch_id.lower()}_labels.pdf"


def generate_shipment_label_pdf(db: Session, shipment_id: str) -> tuple[bytes, str]:
    """Generate 4x6 printable thermal shipping labels for a single shipment and its child pieces."""
    s = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer), joinedload(Shipment.pieces))
        .filter(Shipment.shipment_id == shipment_id)
        .first()
    )
    if not s:
        raise HTTPException(status_code=404, detail="Shipment not found")

    batch = None
    if s.dispatch_batch_id:
        batch = db.query(DispatchBatch).filter(DispatchBatch.batch_id == s.dispatch_batch_id).first()

    pdf = _PdfBuilder(width=288.0, height=432.0)
    ordered = sorted(s.pieces, key=lambda p: p.piece_number)
    if ordered:
        for p in ordered:
            _draw_label_page(pdf, s, p.piece_number, max(s.expected_box_count, len(ordered)), p.child_awb, batch)
    else:
        _draw_label_page(pdf, s, 1, s.expected_box_count, s.master_awb, batch)
    return pdf.build(), f"smartlm_{s.master_awb.lower()}_labels.pdf"
