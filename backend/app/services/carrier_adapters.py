"""Carrier-agnostic logistics normalization for Delhivery, Amazon ATS, Ekart, Blue Dart, FedEx, and Safexpress."""

from __future__ import annotations

import re

SUPPORTED_CARRIERS: dict[str, dict] = {
    "delhivery": {
        "name": "Delhivery (Surface & Express)",
        "code": "delhivery",
        "key_headers": ["Waybill", "Master waybill number", "MPS Count", "Dispatch Center", "Incoming date", "Client Promise Date"],
        "notes": "Supports full 117-column Delhivery exports and standard MPS sheets.",
    },
    "amazon": {
        "name": "Amazon Logistics / ATS",
        "code": "amazon",
        "key_headers": ["Tracking Id", "Scannable Id", "Fulfillment Center", "Delivery Station", "Promise Date", "Package Weight"],
        "notes": "Maps Amazon ATS station/sortation manifests, cash-collect COD, and weight.",
    },
    "ekart": {
        "name": "Ekart Logistics",
        "code": "ekart",
        "key_headers": ["Tracking ID", "Vendor Tracking ID", "Merchant Ref No", "Mother Hub", "Current Hub", "No of Boxes"],
        "notes": "Supports Ekart hub exports, parent/vendor IDs, and collectable COD.",
    },
    "bluedart": {
        "name": "Blue Dart Express",
        "code": "bluedart",
        "key_headers": ["AWB No", "Ref No", "Dest Pin", "Origin Area", "Dest Hub", "Pay Mode", "Collectable Value", "Actual Weight"],
        "notes": "Normalizes Blue Dart AWB, PPD/COD payment codes, and pin/hub routing.",
    },
    "fedex": {
        "name": "FedEx",
        "code": "fedex",
        "key_headers": ["Tracking Number", "Master Tracking Number", "Package Count", "Recipient Name", "Recipient Postal Code", "Current Facility"],
        "notes": "Supports FedEx multi-piece master tracking, facility scans, and heavy freight.",
    },
    "safexpress": {
        "name": "Safexpress B2B & PTL",
        "code": "safexpress",
        "key_headers": ["GCN No", "Docket No", "Child Docket", "Booking Branch", "Current Branch", "No Of Pkgs", "Payment Basis"],
        "notes": "Handles Safexpress heavy PTL/B2B dockets, Paid/TBB/To-Pay modes, and branch stock.",
    },
    "generic": {
        "name": "Universal / Custom WMS",
        "code": "generic",
        "key_headers": ["AWB", "Master AWB", "Boxes", "Consignee", "Pincode", "Weight (kg)", "Current Warehouse"],
        "notes": "Universal header fallback across custom ERP, OMS, and warehouse sheets.",
    },
}

CARRIER_HEADER_ALIASES: dict[str, str] = {
    # Waybill / tracking / docket
    "tracking id": "Waybill",
    "scannable id": "Waybill",
    "package id": "Waybill",
    "vendor tracking id": "Waybill",
    "tracking number": "Waybill",
    "waybill no": "Waybill",
    "waybill number": "Waybill",
    "awb": "Waybill",
    "awb no": "Waybill",
    "awb number": "Waybill",
    "docket no": "Waybill",
    "gcn no": "Waybill",
    "child docket": "Waybill",
    "child awb": "Waybill",
    # Master / parent multi-piece grouping
    "master awb": "Master waybill number",
    "master_awb": "Master waybill number",
    "master waybill": "Master waybill number",
    "parent awb": "Master waybill number",
    "master tracking number": "Master waybill number",
    "parent tracking id": "Master waybill number",
    "master docket": "Master waybill number",
    "master gcn": "Master waybill number",
    "shipment id": "Master waybill number",
    # Multi-box count
    "boxes": "MPS Count",
    "box count": "MPS Count",
    "expected_box_count": "MPS Count",
    "piece count": "MPS Count",
    "pieces": "MPS Count",
    "no of boxes": "MPS Count",
    "no of pkgs": "MPS Count",
    "pkg count": "MPS Count",
    "package count": "MPS Count",
    "multi shipment count": "MPS Count",
    # Consignee / Customer
    "consignee": "Client",
    "consignee name": "Client",
    "customer": "Client",
    "customer name": "Client",
    "recipient name": "Client",
    "receiver": "Client",
    "to party": "Client",
    # Pincode / Postal
    "pincode": "PIN",
    "pin code": "PIN",
    "postal code": "PIN",
    "zip": "PIN",
    "dest pin": "PIN",
    "destination pincode": "PIN",
    "recipient postal code": "PIN",
    # Order ref
    "order id": "Order #",
    "order_id": "Order #",
    "order no": "Order #",
    "reference no": "Order #",
    "ref no": "Order #",
    "merchant ref no": "Order #",
    # Dates & SLA
    "promise date": "Client Promise Date",
    "promised date": "Client Promise Date",
    "promised_date": "Client Promise Date",
    "promised delivery date": "Client Promise Date",
    "edd": "Client Promise Date",
    "delivery date": "Client Promise Date",
    "sla": "Internal Promise",
    "sla date": "Internal Promise",
    "sla deadline": "Internal Promise",
    "sla_deadline": "Internal Promise",
    "arrival date": "Incoming date",
    "hub arrival": "Incoming date",
    "hub arrival date": "Incoming date",
    "hub_arrival_date": "Incoming date",
    "station arrival date": "Incoming date",
    "booking date": "Incoming date",
    # Payment / value / weight
    "payment mode": "Payment Type",
    "payment_mode": "Payment Type",
    "pay mode": "Payment Type",
    "payment basis": "Payment Type",
    "payment method": "Payment Type",
    "cod": "COD Amount",
    "cod amt": "COD Amount",
    "cod_amount": "COD Amount",
    "collectable amount": "COD Amount",
    "collectable value": "COD Amount",
    "cash collect": "COD Amount",
    "order value": "Amount",
    "order_value": "Amount",
    "invoice value": "Amount",
    "declared value": "Amount",
    "weight kg": "Weight",
    "weight_kg": "Weight",
    "weight (kg)": "Weight",
    "dead weight": "Weight",
    "actual weight": "Weight",
    "charged weight": "Weight",
    "package weight": "Weight",
    "gross weight": "Weight",
    # Segment / Service / Status
    "customer type": "Type",
    "customer_type": "Type",
    "segment": "Type",
    "product type": "Shipment Type",
    "service type": "Shipment Type",
    "status": "Current Status",
    "lifecycle state": "Current Status",
    "lifecycle_state": "Current Status",
    # Warehouse / Hub / Facility / Reroute / Carrier
    "carrier": "Carrier",
    "carrier_code": "Carrier",
    "carrier name": "Carrier",
    "logistics partner": "Carrier",
    "courier": "Carrier",
    "transporter": "Carrier",
    "batch": "Dispatch Num",
    "batch id": "Dispatch Num",
    "dispatch_batch_id": "Dispatch Num",
    "bag seal": "Bag seal no",
    "seal no": "Bag seal no",
    "bag_seal_no": "Bag seal no",
    "attempts": "Attempt Count",
    "attempt_count": "Attempt Count",
    "current warehouse": "Current Warehouse",
    "current_hub_id": "Current Warehouse",
    "current hub": "Current Warehouse",
    "current facility": "Current Warehouse",
    "current branch": "Current Warehouse",
    "current location": "Current Warehouse",
    "last scan location": "Current Warehouse",
    "fulfillment center": "Current Warehouse",
    "sortation center": "Current Warehouse",
    "booking branch": "Current Warehouse",
    "origin area": "Current Warehouse",
    "origin location": "Current Warehouse",
    "delivery station": "Dispatch Center",
    "dest hub": "Dispatch Center",
    "destination hub": "Dispatch Center",
    "destination facility": "Dispatch Center",
    "destination branch": "Dispatch Center",
    "mother hub": "Dispatch Center",
    "to location": "Dispatch Center",
    "piece warehouse": "Piece Warehouse",
    "box warehouse": "Piece Warehouse",
    "scan center": "Piece Warehouse",
    "requested address": "Requested Address",
    "alternate address": "Requested Address",
    "address b": "Requested Address",
    "requested pincode": "Requested Pincode",
    "alternate pincode": "Requested Pincode",
}


def normalize_carrier_code(raw: str | None) -> str:
    clean = re.sub(r"[^a-z0-9]", "", (raw or "").strip().lower())
    if not clean or clean in {"auto", "autodetect"}:
        return "auto"
    aliases = {
        "delhivery": "delhivery",
        "dlv": "delhivery",
        "amazon": "amazon",
        "amazonlogistics": "amazon",
        "ats": "amazon",
        "ekart": "ekart",
        "flipkartekart": "ekart",
        "bluedart": "bluedart",
        "bd": "bluedart",
        "fedex": "fedex",
        "fdx": "fedex",
        "safexpress": "safexpress",
        "safeexpress": "safexpress",
        "sfx": "safexpress",
        "generic": "generic",
        "universal": "generic",
        "custom": "generic",
    }
    return aliases.get(clean, "generic")


def detect_carrier_code(
    *,
    explicit_carrier: str | None = None,
    filename: str = "",
    raw_headers: list[str] | None = None,
    sample_row: dict[str, str] | None = None,
) -> str:
    """Resolve canonical logistics carrier code from explicit hint, headers, or filename."""
    norm_exp = normalize_carrier_code(explicit_carrier)
    if norm_exp not in {"auto", "generic"}:
        return norm_exp

    if sample_row and sample_row.get("Carrier"):
        from_col = normalize_carrier_code(sample_row.get("Carrier"))
        if from_col not in {"auto", "generic"}:
            return from_col

    low_name = (filename or "").lower()
    for token, code in (
        ("safexpress", "safexpress"),
        ("bluedart", "bluedart"),
        ("blue_dart", "bluedart"),
        ("ekart", "ekart"),
        ("amazon", "amazon"),
        ("ats", "amazon"),
        ("fedex", "fedex"),
        ("delhivery", "delhivery"),
    ):
        if token in low_name:
            return code

    hdr_set = {re.sub(r"\s+", " ", (h or "").strip().lower()) for h in (raw_headers or [])}
    if {"gcn no", "docket no", "booking branch", "child docket", "no of pkgs"} & hdr_set:
        return "safexpress"
    if {"scannable id", "fulfillment center", "delivery station"} & hdr_set:
        return "amazon"
    if {"vendor tracking id", "merchant ref no", "mother hub", "multi shipment count"} & hdr_set:
        return "ekart"
    if {"dest pin", "origin area", "collectable value", "charged weight"} & hdr_set:
        return "bluedart"
    if {"tracking number", "master tracking number", "recipient postal code", "current facility"} & hdr_set:
        return "fedex"
    if {"master waybill number", "nsl current code", "dispatch center"} & hdr_set:
        return "delhivery"

    return "generic" if norm_exp == "generic" or not norm_exp else "generic"
