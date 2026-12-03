from app.models import Shipment

_PIN_CENTERS: dict[str, str] = {
    "560001": "BLR_Central_L (Karnataka)",
    "560037": "BLR_Marathahalli_L (Karnataka)",
    "560048": "BLR_Whitefield_L (Karnataka)",
    "560066": "BLR_Varthur_L (Karnataka)",
    "560067": "BLR_Kadugodi_L (Karnataka)",
    "560076": "BLR_Bannerghatta_L (Karnataka)",
    "560102": "BLR_HSRLayout_L (Karnataka)",
    "560103": "BLR_Bellandur_L (Karnataka)",
}

_SIZE_DIMS: dict[str, tuple[float, float, float]] = {
    "small": (24.0, 18.0, 10.0),
    "medium": (38.0, 28.0, 18.0),
    "large": (56.0, 40.0, 28.0),
    "bulky": (72.0, 52.0, 42.0),
}

_STATE_META: dict[str, tuple[str, str, str, str]] = {
    "AT_HUB": ("Pending", "Undelivered", "X-IBD3F", "Shipment Received at Facility"),
    "AWAITING_CONFIRMATION": ("Pending", "Undelivered", "X-AWC2", "Awaiting Customer Confirmation"),
    "CUSTOMER_CONFIRMED": ("Manifested", "Open", "X-CNF1", "Confirmed for Scheduled Dispatch"),
    "CUSTOMER_RESCHEDULED": ("Pending", "Open", "X-RSD4", "Rescheduled Delivery Window"),
    "HELD": ("Pending", "Held", "X-HLD1", "Placed on Operational Hard Hold"),
    "DISPATCH_BLOCKED": ("Pending", "Blocked", "X-BLK2", "Dispatch Blocked — Missing Piece Scan"),
    "READY_FOR_DISPATCH": ("Manifested", "Open", "X-PIOM", "Cleared at Dock for Route Dispatch"),
    "DISPATCHED": ("Dispatched", "Dispatched", "X-OFD", "Dispatched from Hub Center"),
    "SPLIT_DISPATCHED": ("Dispatched", "Split Dispatched", "X-SPLT", "Authorized Split Dispatch Released"),
    "DELIVERED": ("Delivered", "Delivered", "X-DLV", "Delivered to Consignee"),
}


def build_ops_metadata(s: Shipment, attempt_count: int | None = None) -> dict:
    """Return Delhivery-style operational fields using stored payload or synthetic defaults."""
    ext = s.external_payload if isinstance(s.external_payload, dict) else {}
    pin = s.customer.pincode if s.customer else "560001"
    default_center = _PIN_CENTERS.get(pin, "BLR_Central_L (Karnataka)")
    dims = _SIZE_DIMS.get(s.shipment_size, (32.0, 24.0, 14.0))

    cur_status, status_type, nsl_code, remark = _STATE_META.get(
        s.lifecycle_state, ("Pending", "Undelivered", "X-IBD3F", "Shipment Received at Facility")
    )
    if s.hold_reason:
        remark = s.hold_reason
    elif s.split_reason:
        remark = f"Split Dispatch: {s.split_reason}"

    length = ext.get("Length") or str(dims[0])
    breadth = ext.get("Breadth") or str(dims[1])
    height = ext.get("Height") or str(dims[2])
    dws_g = ext.get("Dws Weight") or str(int(round(s.weight_kg * 1000)))
    try:
        dws_weight_g = int(round(float(dws_g)))
    except ValueError:
        dws_weight_g = int(round(s.weight_kg * 1000))

    contents = ext.get("Package Contents")
    if not contents:
        kind_label = {
            "high_value": "Synthetic Priority Electronics Pack",
            "fragile": "Synthetic Fragile Glassware & Home Kit",
        }.get(s.shipment_type, "Synthetic General Merchandise Parcel")
        contents = f"{kind_label} ({s.expected_box_count} pc{'s' if s.expected_box_count > 1 else ''})"

    nsl_trail = ext.get("NSL Codes") or f"X-UCI, FMPUR-101, X-PIOM, X-DWS, {nsl_code}"
    if attempt_count is None:
        attempt_count = len(s.attempts) if "attempts" in s.__dict__ else 0

    return {
        "city": ext.get("City") or "Bengaluru",
        "region": ext.get("Region") or "S",
        "dispatch_center": ext.get("Dispatch Center") or default_center,
        "in_center": ext.get("In Center") or "BLR_Nelamangala_H (Karnataka)",
        "parent_dispatch_center": ext.get("Parent Dispatch Center") or "BLR_Hoskote_GW (Karnataka)",
        "scan_location": ext.get("Scan location") or ext.get("Dispatch Center") or default_center,
        "bag_seal_no": s.bag_seal_no or ext.get("Bag seal no") or "",
        "assigned_rider": s.assigned_rider or "",
        "nsl_current_code": ext.get("NSL Current Code") or nsl_code,
        "nsl_codes": nsl_trail,
        "current_status": cur_status,
        "status_type": status_type,
        "remarks": ext.get("Remarks") or remark,
        "mot_of_transport": ext.get("Mot of Transport") or ("E" if s.shipment_type == "high_value" else "S"),
        "billing_mode": ext.get("Billing Mode") or "S",
        "dws_weight_g": dws_weight_g,
        "length_cm": length,
        "breadth_cm": breadth,
        "height_cm": height,
        "dimensions_cm": f"{length} × {breadth} × {height} cm",
        "package_contents": contents,
        "attempt_count": attempt_count,
    }
