from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import User
from app.schemas import AuditLogOut
from app.services.audit import list_audit_logs
from app.services.auth import get_current_user

router = APIRouter(prefix="/audit-logs", tags=["audit"])


@router.get("", response_model=list[AuditLogOut])
def get_audit_logs(
    shipment_id: str | None = None,
    batch_id: str | None = None,
    supervisor_action: str | None = None,
    actor: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return list_audit_logs(
        db,
        shipment_id=shipment_id,
        batch_id=batch_id,
        supervisor_action=supervisor_action,
        actor=actor,
        limit=limit,
        offset=offset,
    )
