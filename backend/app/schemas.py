from datetime import date, datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class CustomerOption(BaseModel):
    customer_id: str
    name: str
    customer_type: str
    pincode: str
    sunday_delivery_allowed: bool | None = None
    accepts_heavy_deliveries: bool = True
    model_config = ConfigDict(from_attributes=True)


class CustomerSummary(BaseModel):
    customer_id: str
    name: str
    customer_type: str
    pincode: str
    receiving_days: list[int]
    accepts_early_delivery: str
    preferred_time_window: str
    sunday_delivery_allowed: bool | None = None
    accepts_heavy_deliveries: bool = True
    model_config = ConfigDict(from_attributes=True)


class UpdateCustomerScheduleRequest(BaseModel):
    customer_type: str | None = None
    receiving_days: list[int] | None = None
    sunday_delivery_allowed: bool | None = None
    accepts_early_delivery: str | None = None
    preferred_time_window: str | None = None
    accepts_heavy_deliveries: bool | None = None


class PieceOut(BaseModel):
    piece_id: str
    shipment_id: str
    child_awb: str
    piece_number: int
    scan_status: str
    current_warehouse: str | None = None
    model_config = ConfigDict(from_attributes=True)


class ShipmentListItem(BaseModel):
    shipment_id: str
    master_awb: str
    order_id: str
    promised_date: date
    sla_deadline: date
    hub_arrival_date: date
    shipment_type: str
    payment_mode: str
    cod_amount: int
    order_value: int
    shipment_size: str
    expected_box_count: int
    lifecycle_state: str
    customer_name: str
    customer_type: str
    pincode: str
    hub_age_days: int
    days_early: int
    pieces_scanned: int
    pieces_expected: int
    dispatch_batch_id: str | None = None
    hold_until: date | None = None
    hold_reason: str | None = None
    split_authorized: bool = False
    split_dispatched_boxes: int | None = None
    assigned_rider: str | None = None
    bag_seal_no: str | None = None
    external_source: str = "synthetic"
    city: str = "Bengaluru"
    region: str = "S"
    dispatch_center: str = "BLR_Central_L (Karnataka)"
    in_center: str = "BLR_Nelamangala_H (Karnataka)"
    parent_dispatch_center: str = "BLR_Hoskote_GW (Karnataka)"
    scan_location: str = "BLR_Central_L (Karnataka)"
    nsl_current_code: str = "X-IBD3F"
    nsl_codes: str = ""
    current_status: str = "Pending"
    status_type: str = "Undelivered"
    remarks: str = ""
    mot_of_transport: str = "S"
    billing_mode: str = "S"
    dws_weight_g: int = 1000
    dimensions_cm: str = "32.0 × 24.0 × 14.0 cm"
    package_contents: str = ""
    attempt_count: int = 0
    carrier_code: str = "generic"
    current_hub_id: str = "HUB-BLR-01"
    requested_address: str | None = None
    requested_pincode: str | None = None
    address_change_status: str = "none"


class ShipmentDetail(ShipmentListItem):
    weight_kg: float
    confirmed_delivery_date: date | None
    hold_until: date | None
    split_reason: str | None = None
    split_authorized_by: str | None = None
    allowed_transitions: list[str] = Field(default_factory=list)
    customer: CustomerSummary
    pieces: list[dict]
    attempts: list[dict]


class DashboardSummary(BaseModel):
    total_at_hub: int
    early_arrivals: int
    aging_alerts: int
    sla_critical: int
    dispatch_blocked: int
    held_shipments: int = 0
    ready_for_dispatch: int = 0
    open_batches: int = 0
    cod_shipments: int
    prepaid_shipments: int
    hub_occupancy_pct: float
    synthetic_data: bool = True
    business_date: date


class CreateShipmentRequest(BaseModel):
    master_awb: str = Field(min_length=3, max_length=40)
    order_id: str = Field(min_length=2, max_length=40)
    customer_id: str
    promised_date: date
    hub_arrival_date: date | None = None
    sla_deadline: date | None = None
    shipment_type: str = "standard"
    payment_mode: str = "prepaid"
    cod_amount: int = Field(default=0, ge=0)
    order_value: int = Field(default=500, ge=0)
    shipment_size: str = "small"
    weight_kg: float = Field(default=1.0, gt=0)
    expected_box_count: int = Field(default=1, ge=1, le=50)
    carrier_code: str = "generic"
    current_hub_id: str | None = None
    actor: str | None = None


class AddPieceRequest(BaseModel):
    child_awb: str | None = None
    current_warehouse: str | None = None
    actor: str | None = None


class SyncBoxCountRequest(BaseModel):
    expected_box_count: int = Field(ge=1, le=50)
    actor: str | None = None


class StateTransitionRequest(BaseModel):
    target_state: str
    actor: str | None = Field(default=None, max_length=120)
    reason: str | None = None


class HardHoldRequest(BaseModel):
    actor: str | None = Field(default=None, max_length=120)
    reason: str = Field(min_length=3, max_length=500)
    hold_days: int = Field(default=1, ge=1)
    hold_until: date | None = None


class ReleaseHoldRequest(BaseModel):
    actor: str | None = Field(default=None, max_length=120)
    reason: str = Field(min_length=2, max_length=500)
    target_state: str = "AT_HUB"


class SplitDispatchRequest(BaseModel):
    actor: str | None = Field(default=None, max_length=120)
    override_reason: str = Field(min_length=3, max_length=500)


class CreateBatchRequest(BaseModel):
    batch_id: str | None = None
    hub_id: str | None = None
    dispatch_date: date | None = None
    cut_off_time: str = "09:00"
    default_rider_id: str | None = None
    bag_seal_no: str | None = None
    vehicle_type: str = "delivery_van"
    max_weight_kg: float | None = Field(default=None, gt=0)
    max_volume_units: int | None = Field(default=None, ge=1)
    actor: str | None = None


class AssignShipmentsRequest(BaseModel):
    shipment_ids: list[str]
    actor: str | None = None


class ScanBarcodeRequest(BaseModel):
    barcode: str = Field(min_length=1, max_length=80)
    actor: str | None = None


class ResolveAnomalyRequest(BaseModel):
    actor: str | None = Field(default=None, max_length=120)
    reason: str = Field(min_length=2, max_length=500)


class CloseBatchRequest(BaseModel):
    actor: str | None = Field(default=None, max_length=120)
    override_reason: str | None = None
    force_override: bool = False


class BoxScanOut(BaseModel):
    scan_id: str
    shipment_id: str | None
    piece_id: str | None
    barcode: str
    scan_time: datetime
    dispatch_batch_id: str | None
    scan_outcome: str
    anomaly_note: str | None
    scanned_by: str | None
    resolved: bool
    resolved_by: str | None
    resolved_reason: str | None
    model_config = ConfigDict(from_attributes=True)


class MissingShipmentOut(BaseModel):
    shipment_id: str
    master_awb: str
    pieces_scanned: int
    pieces_expected: int
    missing_barcodes: list[str]


class HeldShipmentOut(BaseModel):
    shipment_id: str
    master_awb: str
    hold_reason: str


class BatchShipmentItemOut(BaseModel):
    shipment_id: str
    master_awb: str
    order_id: str
    customer_name: str
    pincode: str
    payment_mode: str
    cod_amount: int = 0
    order_value: int = 0
    lifecycle_state: str
    pieces_scanned: int
    pieces_expected: int
    missing_barcodes: list[str]
    split_authorized: bool
    split_reason: str | None
    assigned_rider: str | None = None
    bag_seal_no: str | None = None
    pieces: list[PieceOut]


class BatchSummaryOut(BaseModel):
    batch_id: str
    hub_id: str
    dispatch_date: date
    cut_off_time: str
    status: str
    validation_status: str
    closed_at: datetime | None
    override_reason: str | None
    override_by: str | None
    default_rider_id: str | None = None
    bag_seal_no: str | None = None
    shipment_count: int
    total_expected_pieces: int
    total_scanned_pieces: int
    missing_piece_count: int
    duplicate_count: int
    excess_count: int
    foreign_count: int
    ready_count: int
    blocked_count: int
    can_close: bool
    vehicle_type: str = "delivery_van"
    max_weight_kg: float = 500.0
    max_volume_units: int = 45
    loaded_weight_kg: float = 0.0
    loaded_volume_units: int = 0
    weight_utilization_pct: float = 0.0
    volume_utilization_pct: float = 0.0
    vehicle_overloaded: bool = False
    heavy_shipment_count: int = 0
    unconfirmed_heavy_count: int = 0
    unconfirmed_heavy_volume_pct: float = 0.0
    displaced_standard_parcel_estimate: int = 0
    address_change_count: int = 0
    cross_hub_alert_count: int = 0


class BatchDetailOut(BatchSummaryOut):
    unresolved_excess_count: int
    unresolved_foreign_count: int
    blocking_issues: list[str]
    missing_shipments: list[MissingShipmentOut]
    held_shipments: list[HeldShipmentOut]
    unconfirmed_heavy_shipments: list[dict] = Field(default_factory=list)
    address_change_shipments: list[dict] = Field(default_factory=list)
    cross_hub_order_alerts: list[dict] = Field(default_factory=list)
    handling_advisories: list[str] = Field(default_factory=list)
    shipments: list[BatchShipmentItemOut]
    scans: list[BoxScanOut]


class AuditLogOut(BaseModel):
    audit_id: str
    shipment_id: str | None
    recommendation_id: str | None
    batch_id: str | None
    actor: str
    supervisor_action: str
    override_reason: str | None
    from_state: str | None
    to_state: str | None
    details: dict | None
    timestamp: datetime
    model_config = ConfigDict(from_attributes=True)


class DelhiveryCsvImportRequest(BaseModel):
    csv_text: str = Field(min_length=1)
    filename: str = "delhivery.csv"
    actor: str | None = Field(default=None, max_length=120)
    auto_assign_batches: bool = True
    carrier: str = Field(default="auto", max_length=32)


class DelhiveryCsvImportResult(BaseModel):
    filename: str
    detected_carrier: str = "generic"
    rows_processed: int
    created_shipments: int
    updated_shipments: int
    pieces_linked: int
    mps_shipments: int
    missing_piece_placeholders: int
    warnings: list[str]
    master_awbs: list[str]


class RecommendationOut(BaseModel):
    recommendation_id: str
    shipment_id: str
    master_awb: str
    customer_name: str
    customer_type: str
    lifecycle_state: str
    payment_mode: str
    cod_amount: int
    created_at: datetime
    readiness_score: int
    urgency: str
    predicted_probability: float | None
    rto_probability: float | None = None
    rto_risk_tier: str | None = None
    action: str
    reason_codes: list[str]
    decision_summary: str | None = None
    evidence: dict | None = None
    hold_until: date | None
    aging_category: str
    scorer_type: str
    status: str
    acted_by: str | None = None


class GenerateRecommendationsRequest(BaseModel):
    actor: str | None = None
    mode: str = "hybrid"


class AnalyticsOverviewOut(BaseModel):
    model: dict
    rto_model: dict | None = None
    cv_benchmark: dict | None = None
    active_summary: dict


class ApplyRecommendationRequest(BaseModel):
    actor: str | None = Field(default=None, max_length=120)
    override_action: str | None = None
    override_reason: str | None = None


class CustomerContactOut(BaseModel):
    contact_id: str
    shipment_id: str
    master_awb: str
    customer_name: str
    lifecycle_state: str
    contact_time: datetime
    channel: str
    response: str
    requested_date: date | None


class SimulateContactRequest(BaseModel):
    shipment_id: str
    channel: str = "whatsapp"
    actor: str | None = None
    forced_response: str | None = None
    requested_date: date | None = None


class SimulateBatchContactsRequest(BaseModel):
    channel: str = "whatsapp"
    actor: str | None = None
    limit: int = Field(default=15, ge=1, le=100)


class AgingQueueOut(BaseModel):
    summary: dict
    items: list[dict]


class ShapExplanationOut(BaseModel):
    shipment_id: str
    master_awb: str
    target_date: str
    model_mode: str
    base_probability_pct: float
    model_probability_pct: float
    final_probability_pct: float
    confirmation_boost_pct: float
    base_log_odds: float
    total_log_odds: float
    contributions: list[dict]


class CVInspectRequest(BaseModel):
    shipment_id: str
    piece_id: str | None = None
    filename: str = "dock_capture.png"
    image_base64: str | None = None
    damage_flags: list[str] = Field(default_factory=list)
    simulated_condition: str | None = None
    auto_hold_if_damaged: bool = True
    actor: str | None = Field(default=None, max_length=120)


class CVInspectionOut(BaseModel):
    inspection_id: str
    shipment_id: str
    master_awb: str
    piece_id: str | None
    filename: str
    image_format: str
    width_px: int | None
    height_px: int | None
    cv_integrity_score: int
    condition_grade: str
    detected_flags: list[str]
    barcode_detected: str | None
    analysis_mode: str = "pixel_baseline"
    damage_probability: float | None = None
    pixel_features: dict | None = None
    notes: str | None
    inspector: str
    inspected_at: datetime
    verified_damaged: bool | None = None
    verified_by: str | None = None
    verified_at: datetime | None = None
    auto_held: bool = False
    resulting_state: str


class VerifyCVInspectionRequest(BaseModel):
    verified_damaged: bool
    notes: str | None = Field(default=None, max_length=240)


class ShipmentManifestAssign(BaseModel):
    shipment_id: str
    assigned_rider: str | None = Field(default=None, max_length=36)
    bag_seal_no: str | None = Field(default=None, max_length=64)


class UpdateBatchManifestRequest(BaseModel):
    default_rider_id: str | None = Field(default=None, max_length=36)
    bag_seal_no: str | None = Field(default=None, max_length=64)
    vehicle_type: str | None = Field(default=None, max_length=32)
    max_weight_kg: float | None = Field(default=None, gt=0)
    max_volume_units: int | None = Field(default=None, ge=1)
    shipment_updates: list[ShipmentManifestAssign] = Field(default_factory=list)


class LoginRequest(BaseModel):
    username: str = Field(min_length=2, max_length=80)
    password: str = Field(min_length=3, max_length=128)


class UserOut(BaseModel):
    user_id: str
    username: str
    full_name: str
    role: str
    is_active: bool
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class CreateConfirmationLinkRequest(BaseModel):
    shipment_id: str
    channel: str = "whatsapp"
    ttl_hours: int | None = Field(default=None, ge=1, le=720)
    proposed_early_date: date | None = None
    base_url: str | None = Field(default=None, max_length=240)
    revoke_previous: bool = False


class ConfirmationLinkOut(BaseModel):
    token_id: str
    shipment_id: str
    master_awb: str
    channel: str
    proposed_early_date: date | None = None
    allowed_preferences: list[str]
    expires_at: datetime
    confirmation_token: str
    confirmation_url: str


class ConfirmationPromptOut(BaseModel):
    token_id: str
    master_awb: str
    customer_first_name: str
    channel: str
    hub_arrival_date: date
    promised_date: date
    days_early: int
    is_early_arrival: bool
    is_heavy: bool
    payment_mode: str
    cod_amount: int
    lifecycle_state: str
    proposed_early_date: date | None = None
    max_reschedule_date: date
    sla_deadline: date
    allowed_preferences: list[str]
    expires_at: datetime
    status: str


class SubmitConfirmationRequest(BaseModel):
    preference: str = Field(min_length=3, max_length=32)
    requested_date: date | None = None
    requested_address: str | None = Field(default=None, max_length=300)
    requested_pincode: str | None = Field(default=None, max_length=12)
    note: str | None = Field(default=None, max_length=240)


class CustomerConfirmationResultOut(BaseModel):
    status: str
    shipment_id: str
    master_awb: str
    contact_id: str
    channel: str
    preference: str
    recorded_response: str
    requested_date: date | None = None
    requested_address: str | None = None
    requested_pincode: str | None = None
    address_change_status: str = "none"
    shipment_state: str
    decision_engine_action: str
    hard_gate_active: bool
    message: str


class ResolveAddressChangeRequest(BaseModel):
    action: Literal["approve_reroute", "transfer_hub", "keep_original"] = "approve_reroute"
    approved_address: str | None = Field(default=None, max_length=300)
    approved_pincode: str | None = Field(default=None, max_length=12)
    target_hub_id: str | None = Field(default=None, max_length=64)
    reason: str = Field(min_length=2, max_length=300)


class AutoConfirmLinksRequest(BaseModel):
    channel: str = "whatsapp"
    ttl_hours: int | None = Field(default=None, ge=1, le=720)
    limit: int = Field(default=25, ge=1, le=100)
    include_heavy: bool = True
    include_high_rto: bool = True
    include_early: bool = True
    base_url: str | None = Field(default=None, max_length=240)


class CustomerWebhookPayload(BaseModel):
    master_awb: str | None = Field(default=None, max_length=40)
    shipment_id: str | None = Field(default=None, max_length=36)
    channel: str = Field(default="webhook", max_length=16)
    preference: str = Field(min_length=3, max_length=32)
    requested_date: date | None = None
    requested_address: str | None = Field(default=None, max_length=300)
    requested_pincode: str | None = Field(default=None, max_length=12)
    note: str | None = Field(default=None, max_length=240)
    external_event_id: str | None = Field(default=None, max_length=120)


class WebhookCustomerResponseOut(CustomerConfirmationResultOut):
    delivery_id: str
    replay_protected: bool = True


class CreateUserRequest(BaseModel):
    username: str = Field(min_length=3, max_length=80)
    full_name: str = Field(min_length=2, max_length=120)
    role: str = "scanner"
    password: str = Field(min_length=6, max_length=128)


class CreateApiKeyRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    scopes: list[str] = Field(min_length=1, max_length=20)
    expires_in_days: int | None = Field(default=90, ge=1, le=3650)
    expires_at: datetime | None = None


class RevokeApiKeyRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


class RotateApiKeyRequest(BaseModel):
    expires_in_days: int | None = Field(default=90, ge=1, le=3650)
    grace_hours: int = Field(default=0, ge=0, le=168)


class ServiceApiKeyOut(BaseModel):
    key_id: str
    name: str
    key_prefix: str
    scopes: list[str]
    is_active: bool
    created_by: str
    created_at: datetime
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    revoked_by: str | None = None
    revoke_reason: str | None = None
    rotated_from_key_id: str | None = None
    last_used_at: datetime | None = None
    last_used_endpoint: str | None = None
    model_config = ConfigDict(from_attributes=True)


class ServiceApiKeySecretOut(ServiceApiKeyOut):
    api_key: str
    warning: str = "Store this API key securely now; raw keys are never stored or retrievable later."


class ScorecardComparisonRowOut(BaseModel):
    metric: str
    baseline: str
    smartlm: str
    detail: str


class ScorecardModuleOut(BaseModel):
    key: str
    index: str
    title: str
    question: str
    evidence_type: str
    sample_size: int
    baseline_label: str
    smartlm_label: str
    headline_metric_label: str
    headline_baseline_value: str
    headline_smartlm_value: str
    headline_delta_note: str
    comparison_rows: list[ScorecardComparisonRowOut]
    confusion_matrix: dict[str, int] | None = None
    limitation_note: str


class ScorecardMethodologyOut(BaseModel):
    baseline_definition: str
    integrity_standard: str
    dataset_counts: dict[str, int]


class OutcomeScorecardOut(BaseModel):
    generated_at: str
    business_date: str
    scorer_mode: str
    source_cohort: str = "all"
    methodology: ScorecardMethodologyOut
    modules: list[ScorecardModuleOut]


class ValidationReportOut(BaseModel):
    generated_at: str
    scorer_mode: str
    source_cohort: str
    workstream_a_schema_audit: dict
    workstream_b_rto_validation: dict
    workstream_c_damage_validation: dict
    workstream_d_scorecard: OutcomeScorecardOut


class SheetImportRequest(BaseModel):
    filename: str = "shipments.xlsx"
    csv_text: str | None = None
    content_base64: str | None = None
    auto_assign_batches: bool = True
    carrier: str = Field(default="auto", max_length=32)


class ExternalAttemptIn(BaseModel):
    outcome: str = Field(default="customer_unavailable", max_length=40)
    attempt_date: date | None = None
    failure_reason: str | None = Field(default=None, max_length=80)


class ExternalShipmentIn(BaseModel):
    shipment_id: str | None = Field(default=None, max_length=36)
    master_awb: str = Field(min_length=2, max_length=40)
    order_id: str | None = Field(default=None, max_length=40)
    carrier_code: str = Field(default="generic", max_length=32)
    current_hub_id: str = Field(default="HUB-BLR-01", max_length=64)
    customer_id: str | None = Field(default=None, max_length=36)
    customer_name: str = Field(default="External Consignee", max_length=120)
    customer_type: str = Field(default="B2C", max_length=16)
    pincode: str = Field(default="560001", max_length=12)
    receiving_days: list[int] | None = None
    accepts_early_delivery: str = Field(default="unknown", max_length=12)
    sunday_delivery_allowed: bool | None = None
    accepts_heavy_deliveries: bool = True
    promised_date: date | None = None
    sla_deadline: date | None = None
    hub_arrival_date: date | None = None
    payment_mode: str = Field(default="prepaid", max_length=12)
    cod_amount: int = Field(default=0, ge=0)
    order_value: int = Field(default=500, ge=0)
    weight_kg: float = Field(default=1.5, ge=0.05)
    shipment_size: str = Field(default="medium", max_length=16)
    shipment_type: str = Field(default="standard", max_length=24)
    expected_box_count: int = Field(default=1, ge=1, le=200)
    scanned_box_count: int | None = Field(default=None, ge=0)
    split_authorized: bool = False
    lifecycle_state: str = Field(default="AT_HUB", max_length=30)
    confirmed_delivery_date: date | None = None
    requested_address: str | None = Field(default=None, max_length=300)
    requested_pincode: str | None = Field(default=None, max_length=12)
    address_change_status: str = Field(default="none", max_length=24)
    prior_attempts: list[ExternalAttemptIn] = Field(default_factory=list)
    cv_condition_grade: str | None = Field(default=None, max_length=24)
    cv_damage_probability: float | None = Field(default=None, ge=0.0, le=1.0)
    cv_flags: list[str] = Field(default_factory=list)


class ExternalEvaluateRequest(BaseModel):
    mode: str = "hybrid"
    target_date: date | None = None
    persist: bool = False
    carrier: str | None = Field(default=None, max_length=32)
    shipments: list[ExternalShipmentIn] = Field(min_length=1, max_length=100)


class ExternalDecisionOut(BaseModel):
    shipment_id: str
    master_awb: str
    persisted: bool
    readiness_score: int
    urgency: str
    predicted_probability: float | None
    rto_probability: float | None = None
    rto_risk_tier: str | None = None
    action: str
    reason_codes: list[str]
    decision_summary: str
    hold_until: date | None = None
    aging_category: str
    scorer_type: str
    evidence: dict


class ExternalEvaluateResponse(BaseModel):
    evaluated_at: str
    evaluation_date: str
    scorer_mode: str
    persisted: bool
    count: int
    decisions: list[ExternalDecisionOut]


class ExternalOutcomeItemIn(BaseModel):
    master_awb: str = Field(min_length=2, max_length=40)
    attempt_outcome: Literal["success", "customer_unavailable", "refused", "address_issue"]
    attempt_date: date | None = None
    failure_reason: str | None = Field(default=None, max_length=80)
    rider_id: str | None = Field(default=None, max_length=36)
    terminal_state: Literal["DELIVERED", "RTO"] | None = None


class ExternalOutcomesRequest(BaseModel):
    outcomes: list[ExternalOutcomeItemIn] = Field(min_length=1, max_length=200)


class ExternalOutcomesResponse(BaseModel):
    processed: int
    attempts_logged: int
    marked_delivered: int
    marked_rto: int
    not_found_awbs: list[str]
    updated_awbs: list[str]
