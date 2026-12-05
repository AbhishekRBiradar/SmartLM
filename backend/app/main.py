from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from app.config import settings
from app.clock import get_today
from app.database import init_db, get_db
from app.models import DispatchBatch, HubOperation, Shipment, User
from app.routers import analytics, audit, auth, batches, evaluation, integrations, shipments
from app.schemas import DashboardSummary
from app.services.auth import get_current_user
from app.services.state_machine import ACTIVE_HUB_STATES

settings.validate_startup_configuration()
init_db()


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.validate_startup_configuration()
    init_db()
    yield


app = FastAPI(
    title=settings.app_name,
    version="0.4.0",
    description="The intelligence layer for last-mile logistics decision orchestration",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(shipments.router)
app.include_router(batches.router)
app.include_router(audit.router)
app.include_router(integrations.router)
app.include_router(analytics.router)
app.include_router(evaluation.router)


@app.get("/health")
def health():
    return {
        "status": "ok",
        "app": settings.app_name,
        "phase": 2,
        "business_date": get_today(),
        "data": "synthetic",
    }


@app.get("/dashboard/summary", response_model=DashboardSummary)
def dashboard_summary(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    today = get_today()
    at_hub = (
        db.query(Shipment)
        .filter(Shipment.lifecycle_state.in_(ACTIVE_HUB_STATES))
        .all()
    )
    hub = db.query(HubOperation).first()
    size_units = {"small": 1, "medium": 2, "large": 4, "bulky": 7}
    occupied = sum(size_units.get(s.shipment_size, 1) for s in at_hub)
    occupancy = round(occupied / hub.max_capacity_units * 100, 1) if hub and hub.max_capacity_units else 0.0
    open_batches = db.query(DispatchBatch).filter(DispatchBatch.status == "open").count()
    return {
        "total_at_hub": len(at_hub),
        "early_arrivals": sum(s.hub_arrival_date < s.promised_date for s in at_hub),
        "aging_alerts": sum((today - s.hub_arrival_date).days >= 3 for s in at_hub),
        "sla_critical": sum(today >= s.sla_deadline for s in at_hub),
        "dispatch_blocked": sum(s.lifecycle_state == "DISPATCH_BLOCKED" for s in at_hub),
        "held_shipments": sum(s.lifecycle_state == "HELD" for s in at_hub),
        "ready_for_dispatch": sum(s.lifecycle_state == "READY_FOR_DISPATCH" for s in at_hub),
        "open_batches": open_batches,
        "cod_shipments": sum(s.payment_mode == "cod" for s in at_hub),
        "prepaid_shipments": sum(s.payment_mode == "prepaid" for s in at_hub),
        "hub_occupancy_pct": occupancy,
        "business_date": today,
    }
