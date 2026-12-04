from typing import Literal
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import User
from app.schemas import OutcomeScorecardOut, ValidationReportOut
from app.services.auth import get_current_user
from app.services.outcome_evaluation import build_validation_report, evaluate_outcome_scorecard

router = APIRouter(prefix="/evaluation", tags=["evaluation"])


@router.get("/scorecard", response_model=OutcomeScorecardOut)
def get_outcome_scorecard(
    mode: Literal["hybrid", "rule"] = Query(default="hybrid"),
    source: Literal["all", "external", "synthetic"] = Query(default="all"),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return evaluate_outcome_scorecard(db, mode=mode, source=source)


@router.get("/validation-report", response_model=ValidationReportOut)
def get_validation_report(
    mode: Literal["hybrid", "rule"] = Query(default="hybrid"),
    source: Literal["all", "external", "synthetic"] = Query(default="all"),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return build_validation_report(db, mode=mode, source=source)
