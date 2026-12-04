from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import User
from app.schemas import (
    DelhiveryCsvImportRequest,
    DelhiveryCsvImportResult,
    ExternalEvaluateRequest,
    ExternalEvaluateResponse,
    ExternalOutcomesRequest,
    ExternalOutcomesResponse,
    SheetImportRequest,
)
from app.services.auth import get_current_user, require_roles
from app.services.delhivery_csv import (
    DELHIVERY_COLUMNS,
    export_delhivery_csv,
    export_sheet_template_xlsx,
    import_delhivery_csv,
    import_spreadsheet,
)
from app.services.external_api import (
    evaluate_external_shipments,
    export_decision_sheet,
    ingest_external_outcomes,
)

router = APIRouter(prefix="/integrations", tags=["integrations"])


@router.get("/delhivery/columns")
def get_delhivery_columns(_: User = Depends(get_current_user)):
    return {"count": len(DELHIVERY_COLUMNS), "columns": list(DELHIVERY_COLUMNS)}


@router.post("/delhivery/import", response_model=DelhiveryCsvImportResult)
def import_delhivery(
    payload: DelhiveryCsvImportRequest,
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    return import_delhivery_csv(
        db,
        csv_text=payload.csv_text,
        filename=payload.filename,
        actor=current_user.username,
        auto_assign_batches=payload.auto_assign_batches,
    )


@router.get("/delhivery/export")
def export_delhivery(
    batch_id: str | None = None,
    state: str | None = None,
    include_history: bool = Query(default=True),
    template_only: bool = Query(default=False),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    csv_body = export_delhivery_csv(
        db,
        batch_id=batch_id,
        state=state,
        include_history=include_history,
        template_only=template_only,
    )
    if template_only:
        filename = "delhivery_template_117cols.csv"
    elif batch_id:
        filename = f"smartlm_{batch_id.strip().lower()}_delhivery.csv"
    else:
        filename = "smartlm_shipments_delhivery.csv"

    return Response(
        content=csv_body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/sheets/import", response_model=DelhiveryCsvImportResult)
def import_carrier_sheet(
    payload: SheetImportRequest,
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    return import_spreadsheet(
        db,
        filename=payload.filename,
        csv_text=payload.csv_text,
        content_base64=payload.content_base64,
        actor=current_user.username,
        auto_assign_batches=payload.auto_assign_batches,
    )


@router.get("/sheets/template.xlsx")
def download_sheet_template_xlsx(_: User = Depends(get_current_user)):
    xlsx_bytes = export_sheet_template_xlsx()
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="smartlm_carrier_template.xlsx"'},
    )


@router.post("/v1/evaluate", response_model=ExternalEvaluateResponse)
def evaluate_external_api(
    payload: ExternalEvaluateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if payload.persist and current_user.role not in {"supervisor", "admin"}:
        raise HTTPException(
            status_code=403,
            detail="Supervisor or Admin role required when persist=true",
        )
    return evaluate_external_shipments(
        db,
        items=payload.shipments,
        mode=payload.mode,
        target_date=payload.target_date,
        persist=payload.persist,
        actor=current_user.username,
    )


@router.get("/sheets/decisions.csv")
def export_decisions_csv(
    mode: str = Query(default="hybrid"),
    batch_id: str | None = None,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    body, media_type, fname = export_decision_sheet(db, fmt="csv", mode=mode, batch_id=batch_id)
    return Response(
        content=body,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/sheets/decisions.xlsx")
def export_decisions_xlsx(
    mode: str = Query(default="hybrid"),
    batch_id: str | None = None,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    body, media_type, fname = export_decision_sheet(db, fmt="xlsx", mode=mode, batch_id=batch_id)
    return Response(
        content=body,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.post("/v1/outcomes", response_model=ExternalOutcomesResponse)
def ingest_outcomes_api(
    payload: ExternalOutcomesRequest,
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    return ingest_external_outcomes(
        db,
        outcomes=payload.outcomes,
        actor=current_user.username,
    )
