from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session
from app.database import get_db
from app.schemas import DelhiveryCsvImportRequest, DelhiveryCsvImportResult
from app.services.delhivery_csv import (
    DELHIVERY_COLUMNS,
    export_delhivery_csv,
    import_delhivery_csv,
)

router = APIRouter(prefix="/integrations/delhivery", tags=["delhivery-csv"])


@router.get("/columns")
def get_delhivery_columns():
    return {"count": len(DELHIVERY_COLUMNS), "columns": list(DELHIVERY_COLUMNS)}


@router.post("/import", response_model=DelhiveryCsvImportResult)
def import_delhivery(payload: DelhiveryCsvImportRequest, db: Session = Depends(get_db)):
    return import_delhivery_csv(
        db,
        csv_text=payload.csv_text,
        filename=payload.filename,
        actor=payload.actor,
        auto_assign_batches=payload.auto_assign_batches,
    )


@router.get("/export")
def export_delhivery(
    batch_id: str | None = None,
    state: str | None = None,
    include_history: bool = Query(default=True),
    template_only: bool = Query(default=False),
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
