from uuid import uuid4
from sqlalchemy.orm import Session
from app.clock import get_now
from app.models import SupervisorAuditLog


def record_audit(
    db: Session,
    *,
    actor: str,
    supervisor_action: str,
    shipment_id: str | None = None,
    batch_id: str | None = None,
    recommendation_id: str | None = None,
    override_reason: str | None = None,
    from_state: str | None = None,
    to_state: str | None = None,
    details: dict | None = None,
) -> SupervisorAuditLog:
    """Persist an immutable supervisor/operational audit event."""
    clean_actor = (actor or "").strip() or "system"
    entry = SupervisorAuditLog(
        audit_id=f"AUD-{uuid4().hex[:12].upper()}",
        shipment_id=shipment_id,
        recommendation_id=recommendation_id,
        batch_id=batch_id,
        actor=clean_actor,
        supervisor_action=supervisor_action,
        override_reason=override_reason.strip() if override_reason else None,
        from_state=from_state,
        to_state=to_state,
        details=details,
        timestamp=get_now(),
    )
    db.add(entry)
    db.flush()
    return entry


def list_audit_logs(
    db: Session,
    *,
    shipment_id: str | None = None,
    batch_id: str | None = None,
    supervisor_action: str | None = None,
    actor: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[SupervisorAuditLog]:
    """Query audit logs ordered newest-first with optional filters."""
    q = db.query(SupervisorAuditLog)
    if shipment_id:
        q = q.filter(SupervisorAuditLog.shipment_id == shipment_id)
    if batch_id:
        q = q.filter(SupervisorAuditLog.batch_id == batch_id)
    if supervisor_action:
        q = q.filter(SupervisorAuditLog.supervisor_action == supervisor_action.upper())
    if actor:
        q = q.filter(SupervisorAuditLog.actor.ilike(f"%{actor.strip()}%"))
    return (
        q.order_by(SupervisorAuditLog.timestamp.desc(), SupervisorAuditLog.audit_id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
