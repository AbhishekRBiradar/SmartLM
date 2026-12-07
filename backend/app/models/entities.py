from datetime import datetime
from sqlalchemy import (
    Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text,
    UniqueConstraint, func
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

class Base(DeclarativeBase):
    pass

class Customer(Base):
    __tablename__ = "customers"
    customer_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    customer_type: Mapped[str] = mapped_column(String(12), nullable=False)
    pincode: Mapped[str] = mapped_column(String(6), nullable=False, index=True)
    address_type: Mapped[str] = mapped_column(String(30), default="residential")
    receiving_days: Mapped[list] = mapped_column(JSON, default=list)
    accepts_early_delivery: Mapped[str] = mapped_column(String(10), default="unknown")
    preferred_time_window: Mapped[str] = mapped_column(String(20), default="any")
    sunday_delivery_allowed: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=None)
    accepts_heavy_deliveries: Mapped[bool] = mapped_column(Boolean, default=True)
    persona: Mapped[str] = mapped_column(String(40), nullable=False)  # generator-only
    shipments: Mapped[list["Shipment"]] = relationship(back_populates="customer")

class Shipment(Base):
    __tablename__ = "shipments"
    shipment_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    master_awb: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    order_id: Mapped[str] = mapped_column(String(40), nullable=False)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.customer_id"), nullable=False, index=True)
    promised_date: Mapped[object] = mapped_column(Date, nullable=False, index=True)
    sla_deadline: Mapped[object] = mapped_column(Date, nullable=False)
    hub_arrival_date: Mapped[object] = mapped_column(Date, nullable=False, index=True)
    shipment_type: Mapped[str] = mapped_column(String(20), default="standard")
    payment_mode: Mapped[str] = mapped_column(String(10), nullable=False)
    cod_amount: Mapped[int] = mapped_column(Integer, default=0)
    order_value: Mapped[int] = mapped_column(Integer, default=500)
    shipment_size: Mapped[str] = mapped_column(String(12), default="small")
    weight_kg: Mapped[float] = mapped_column(Float, default=1.0)
    expected_box_count: Mapped[int] = mapped_column(Integer, default=1)
    lifecycle_state: Mapped[str] = mapped_column(String(30), default="AT_HUB", index=True)
    confirmed_delivery_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    hold_until: Mapped[object | None] = mapped_column(Date, nullable=True)
    hold_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    split_authorized: Mapped[bool] = mapped_column(Boolean, default=False)
    split_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    split_authorized_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    split_dispatched_boxes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    external_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    external_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    assigned_rider: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    bag_seal_no: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    carrier_code: Mapped[str] = mapped_column(String(32), default="generic", index=True)
    current_hub_id: Mapped[str] = mapped_column(String(64), default="HUB-BLR-01")
    requested_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_pincode: Mapped[str | None] = mapped_column(String(12), nullable=True)
    address_change_status: Mapped[str] = mapped_column(String(24), default="none")
    dispatch_batch_id: Mapped[str | None] = mapped_column(ForeignKey("dispatch_batches.batch_id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    customer: Mapped["Customer"] = relationship(back_populates="shipments")
    pieces: Mapped[list["ShipmentPiece"]] = relationship(back_populates="shipment", cascade="all, delete-orphan")
    attempts: Mapped[list["DeliveryAttempt"]] = relationship(back_populates="shipment", cascade="all, delete-orphan")

class ShipmentPiece(Base):
    __tablename__ = "shipment_pieces"
    piece_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    shipment_id: Mapped[str] = mapped_column(ForeignKey("shipments.shipment_id"), nullable=False, index=True)
    child_awb: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    piece_number: Mapped[int] = mapped_column(Integer, nullable=False)
    scan_status: Mapped[str] = mapped_column(String(12), default="unscanned")
    current_warehouse: Mapped[str | None] = mapped_column(String(64), nullable=True)
    external_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    shipment: Mapped["Shipment"] = relationship(back_populates="pieces")
    __table_args__ = (UniqueConstraint("shipment_id", "piece_number"),)

class DeliveryAttempt(Base):
    __tablename__ = "delivery_attempts"
    attempt_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    shipment_id: Mapped[str] = mapped_column(ForeignKey("shipments.shipment_id"), nullable=False, index=True)
    attempt_date: Mapped[object] = mapped_column(Date, nullable=False)
    day_of_week: Mapped[int] = mapped_column(Integer, nullable=False)
    outcome: Mapped[str] = mapped_column(String(24), nullable=False)
    rider_id: Mapped[str | None] = mapped_column(String(36))
    failure_reason: Mapped[str | None] = mapped_column(String(80))
    shipment: Mapped["Shipment"] = relationship(back_populates="attempts")

class DispatchBatch(Base):
    __tablename__ = "dispatch_batches"
    batch_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    hub_id: Mapped[str] = mapped_column(String(36), nullable=False)
    dispatch_date: Mapped[object] = mapped_column(Date, nullable=False)
    cut_off_time: Mapped[str] = mapped_column(String(5), default="09:00")
    status: Mapped[str] = mapped_column(String(12), default="open")
    validation_status: Mapped[str] = mapped_column(String(12), default="pending")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime)
    override_reason: Mapped[str | None] = mapped_column(Text)
    override_by: Mapped[str | None] = mapped_column(String(120))
    default_rider_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    bag_seal_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    vehicle_type: Mapped[str] = mapped_column(String(32), default="delivery_van")
    max_weight_kg: Mapped[float] = mapped_column(Float, default=500.0)
    max_volume_units: Mapped[int] = mapped_column(Integer, default=45)

class BoxScan(Base):
    __tablename__ = "box_scans"
    scan_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    shipment_id: Mapped[str | None] = mapped_column(ForeignKey("shipments.shipment_id"), index=True)
    piece_id: Mapped[str | None] = mapped_column(ForeignKey("shipment_pieces.piece_id"))
    barcode: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    scan_time: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    dispatch_batch_id: Mapped[str | None] = mapped_column(ForeignKey("dispatch_batches.batch_id"), index=True)
    scan_outcome: Mapped[str] = mapped_column(String(24), default="matched")
    anomaly_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    scanned_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    resolved_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    resolved_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

class CustomerContact(Base):
    __tablename__ = "customer_contacts"
    contact_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    shipment_id: Mapped[str] = mapped_column(ForeignKey("shipments.shipment_id"), nullable=False, index=True)
    contact_time: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    channel: Mapped[str] = mapped_column(String(12), nullable=False)
    response: Mapped[str] = mapped_column(String(24), nullable=False)
    requested_date: Mapped[object | None] = mapped_column(Date)

class Recommendation(Base):
    __tablename__ = "recommendations"
    recommendation_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    shipment_id: Mapped[str] = mapped_column(ForeignKey("shipments.shipment_id"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    readiness_score: Mapped[int] = mapped_column(Integer, nullable=False)
    urgency: Mapped[str] = mapped_column(String(12), nullable=False)
    predicted_probability: Mapped[float | None] = mapped_column(Float)
    rto_probability: Mapped[float | None] = mapped_column(Float, nullable=True)
    rto_risk_tier: Mapped[str | None] = mapped_column(String(16), nullable=True)
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    reason_codes: Mapped[list] = mapped_column(JSON, default=list)
    decision_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    hold_until: Mapped[object | None] = mapped_column(Date)
    aging_category: Mapped[str] = mapped_column(String(16), default="none")
    scorer_type: Mapped[str] = mapped_column(String(12), default="rule")
    status: Mapped[str] = mapped_column(String(16), default="pending")
    acted_by: Mapped[str | None] = mapped_column(String(120), nullable=True)

class SupervisorAuditLog(Base):
    __tablename__ = "supervisor_audit_logs"
    audit_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    shipment_id: Mapped[str | None] = mapped_column(ForeignKey("shipments.shipment_id"), index=True)
    recommendation_id: Mapped[str | None] = mapped_column(ForeignKey("recommendations.recommendation_id"))
    batch_id: Mapped[str | None] = mapped_column(ForeignKey("dispatch_batches.batch_id"))
    actor: Mapped[str] = mapped_column(String(120), nullable=False)
    supervisor_action: Mapped[str] = mapped_column(String(60), nullable=False)
    override_reason: Mapped[str | None] = mapped_column(Text)
    from_state: Mapped[str | None] = mapped_column(String(30), nullable=True)
    to_state: Mapped[str | None] = mapped_column(String(30), nullable=True)
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime, nullable=False)

class HubOperation(Base):
    __tablename__ = "hub_operations"
    hub_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    max_capacity_units: Mapped[int] = mapped_column(Integer, nullable=False)
    congestion_threshold: Mapped[float] = mapped_column(Float, default=0.85)


class CVInspection(Base):
    __tablename__ = "cv_inspections"
    inspection_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    shipment_id: Mapped[str] = mapped_column(ForeignKey("shipments.shipment_id"), nullable=False, index=True)
    piece_id: Mapped[str | None] = mapped_column(ForeignKey("shipment_pieces.piece_id"), nullable=True)
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    image_format: Mapped[str] = mapped_column(String(20), default="unknown")
    width_px: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height_px: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cv_integrity_score: Mapped[int] = mapped_column(Integer, nullable=False)
    condition_grade: Mapped[str] = mapped_column(String(24), nullable=False)
    detected_flags: Mapped[list] = mapped_column(JSON, default=list)
    barcode_detected: Mapped[str | None] = mapped_column(String(80), nullable=True)
    analysis_mode: Mapped[str] = mapped_column(String(32), default="pixel_baseline")
    damage_probability: Mapped[float | None] = mapped_column(Float, nullable=True)
    pixel_features: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    inspector: Mapped[str] = mapped_column(String(120), nullable=False)
    inspected_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    verified_damaged: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    verified_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class User(Base):
    __tablename__ = "users"
    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[str] = mapped_column(String(24), nullable=False, default="scanner")
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ServiceApiKey(Base):
    __tablename__ = "service_api_keys"
    key_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    scopes: Mapped[list] = mapped_column(JSON, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    rotated_from_key_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_used_endpoint: Mapped[str | None] = mapped_column(String(120), nullable=True)


class CustomerConfirmationToken(Base):
    __tablename__ = "customer_confirmation_tokens"
    token_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    shipment_id: Mapped[str] = mapped_column(ForeignKey("shipments.shipment_id"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(16), default="whatsapp")
    proposed_early_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    allowed_preferences: Mapped[list] = mapped_column(JSON, default=list)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    response_choice: Mapped[str | None] = mapped_column(String(32), nullable=True)
    requested_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class WebhookDeliveryReceipt(Base):
    __tablename__ = "webhook_delivery_receipts"
    delivery_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    source: Mapped[str] = mapped_column(String(40), default="webhook")
    event_type: Mapped[str] = mapped_column(String(40), default="customer_response")
    shipment_id: Mapped[str | None] = mapped_column(ForeignKey("shipments.shipment_id"), nullable=True, index=True)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    event_timestamp: Mapped[int] = mapped_column(Integer, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


Index("ix_shipments_state_promised", Shipment.lifecycle_state, Shipment.promised_date)
Index("ix_shipments_arrival_state", Shipment.hub_arrival_date, Shipment.lifecycle_state)
