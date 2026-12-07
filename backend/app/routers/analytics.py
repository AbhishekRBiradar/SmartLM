from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session, joinedload
from app.clock import get_today
from app.config import settings
from app.database import get_db
from app.models import Recommendation, Shipment, User
from app.services.auth import AuthPrincipal, get_current_user, require_principal, require_roles
from app.schemas import (
    AgingQueueOut,
    AnalyticsOverviewOut,
    ApplyRecommendationRequest,
    AutoConfirmLinksRequest,
    CVInspectionOut,
    CVInspectRequest,
    ConfirmationLinkOut,
    ConfirmationPromptOut,
    CreateConfirmationLinkRequest,
    CustomerConfirmationResultOut,
    CustomerContactOut,
    GenerateRecommendationsRequest,
    RecommendationOut,
    ShapExplanationOut,
    SimulateBatchContactsRequest,
    SimulateContactRequest,
    SubmitConfirmationRequest,
    VerifyCVInspectionRequest,
)
from app.services.advanced_intel import (
    get_congestion_and_forecast,
    get_cv_benchmark_metrics,
    inspect_box_cv,
    list_cv_inspections,
    verify_cv_inspection,
)
from app.services.aging import get_aging_priority_queue
from app.services.confirmations import (
    auto_issue_confirmation_links,
    create_confirmation_link,
    get_confirmation_prompt,
    submit_confirmation_link,
)
from app.services.customer_sim import (
    list_contacts,
    simulate_batch_contacts,
    simulate_customer_contact,
)
from app.services.damage_cv import train_vision_damage_model
from app.services.ml_predictor import (
    explain_prediction_shap,
    get_delivery_model,
    get_feature_importance,
    predict_delivery_probability,
)
from app.services.recommendations import (
    apply_recommendation,
    evaluate_shipment_pipeline,
    list_recommendations,
    score_active_shipments,
)
from app.services.rto_predictor import (
    get_rto_feature_importance,
    get_rto_model,
    predict_shipment_rto,
)
from app.services.state_machine import ACTIVE_HUB_STATES

router = APIRouter(tags=["intelligence"])


@router.get("/recommendations", response_model=list[RecommendationOut])
def get_recommendations(
    action: str | None = None,
    urgency: str | None = None,
    status: str | None = None,
    shipment_id: str | None = None,
    auto_generate: bool = Query(default=False),
    limit: int = Query(default=200, ge=1, le=500),
    _: AuthPrincipal = Depends(
        require_principal(
            allowed_roles=("scanner", "supervisor", "admin"),
            allowed_scopes=("shipments:read",),
        )
    ),
    db: Session = Depends(get_db),
):
    rows = list_recommendations(
        db,
        action=action,
        urgency=urgency,
        status=status,
        shipment_id=shipment_id,
        limit=limit,
    )
    if auto_generate and not rows and not shipment_id and not action and not urgency:
        score_active_shipments(db, actor="decision_engine")
        rows = list_recommendations(db, status=status, limit=limit)
    return rows


@router.post("/recommendations/generate", response_model=list[RecommendationOut])
def generate_recommendations(
    payload: GenerateRecommendationsRequest | None = None,
    mode: str = Query(default="hybrid"),
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    resolved_mode = payload.mode if (payload and payload.mode != "hybrid") else mode
    score_active_shipments(db, actor=current_user.username, mode=resolved_mode)
    return list_recommendations(db, status="pending", limit=300)


@router.get("/shipments/{shipment_id}/decision-flow")
def get_shipment_decision_flow(
    shipment_id: str,
    mode: str = Query(default="hybrid"),
    _: AuthPrincipal = Depends(
        require_principal(
            allowed_roles=("scanner", "supervisor", "admin"),
            allowed_scopes=("shipments:read", "evaluate:read"),
        )
    ),
    db: Session = Depends(get_db),
):
    return evaluate_shipment_pipeline(db, shipment_id, mode=mode)


@router.post("/recommendations/{recommendation_id}/apply")
def apply_recommendation_action(
    recommendation_id: str,
    payload: ApplyRecommendationRequest,
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    rec = (
        db.query(Recommendation)
        .filter(Recommendation.recommendation_id == recommendation_id)
        .first()
    )
    if not rec:
        raise HTTPException(status_code=404, detail="Recommendation not found")
    return apply_recommendation(
        db,
        rec,
        actor=current_user.username,
        override_action=payload.override_action,
        override_reason=payload.override_reason,
    )


@router.get("/contacts", response_model=list[CustomerContactOut])
def get_contacts(
    shipment_id: str | None = None,
    channel: str | None = None,
    response: str | None = None,
    limit: int = Query(default=100, ge=1, le=300),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return list_contacts(
        db,
        shipment_id=shipment_id,
        channel=channel,
        response=response,
        limit=limit,
    )


@router.post("/contacts/simulate", response_model=CustomerContactOut, status_code=201)
def simulate_single_contact(
    payload: SimulateContactRequest,
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    s = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer))
        .filter(Shipment.shipment_id == payload.shipment_id)
        .first()
    )
    if not s:
        raise HTTPException(status_code=404, detail="Shipment not found")
    contact = simulate_customer_contact(
        db,
        s,
        channel=payload.channel,
        actor=current_user.username,
        forced_response=payload.forced_response,
        requested_date=payload.requested_date,
    )
    return {
        "contact_id": contact.contact_id,
        "shipment_id": contact.shipment_id,
        "master_awb": s.master_awb,
        "customer_name": s.customer.name if s.customer else "",
        "lifecycle_state": s.lifecycle_state,
        "contact_time": contact.contact_time,
        "channel": contact.channel,
        "response": contact.response,
        "requested_date": contact.requested_date,
    }


@router.post("/contacts/simulate-batch", response_model=list[CustomerContactOut])
def simulate_batch(
    payload: SimulateBatchContactsRequest,
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    contacts = simulate_batch_contacts(
        db,
        channel=payload.channel,
        actor=current_user.username,
        limit=payload.limit,
    )
    if not contacts:
        return []
    ids = {c.contact_id for c in contacts}
    all_rows = list_contacts(db, limit=max(100, len(contacts) * 2))
    return [r for r in all_rows if r["contact_id"] in ids]


@router.post("/contacts/confirm-links", response_model=ConfirmationLinkOut, status_code=201)
def issue_customer_confirmation_link(
    payload: CreateConfirmationLinkRequest,
    response: Response,
    principal: AuthPrincipal = Depends(
        require_principal(
            allowed_roles=("supervisor", "admin"),
            allowed_scopes=("confirmations:write", "evaluate:write"),
        )
    ),
    db: Session = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"
    return create_confirmation_link(
        db,
        shipment_id=payload.shipment_id,
        channel=payload.channel,
        actor=principal.actor_label,
        ttl_hours=payload.ttl_hours,
        proposed_early_date=payload.proposed_early_date,
        base_url=payload.base_url,
        revoke_previous=payload.revoke_previous,
    )


@router.get("/contacts/confirm/{token}", response_model=ConfirmationPromptOut)
def preview_customer_confirmation_link(
    token: str,
    response: Response,
    db: Session = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"
    return get_confirmation_prompt(db, token)


@router.post("/contacts/confirm/{token}", response_model=CustomerConfirmationResultOut)
def submit_customer_confirmation(
    token: str,
    payload: SubmitConfirmationRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"
    return submit_confirmation_link(
        db,
        token,
        preference=payload.preference,
        requested_date=payload.requested_date,
        requested_address=payload.requested_address,
        requested_pincode=payload.requested_pincode,
        note=payload.note,
    )


@router.post("/contacts/auto-trigger-links")
def trigger_batch_confirmation_links(
    payload: AutoConfirmLinksRequest,
    response: Response,
    principal: AuthPrincipal = Depends(
        require_principal(
            allowed_roles=("supervisor", "admin"),
            allowed_scopes=("confirmations:write", "evaluate:write"),
        )
    ),
    db: Session = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"
    return auto_issue_confirmation_links(
        db,
        channel=payload.channel,
        ttl_hours=payload.ttl_hours,
        limit=payload.limit,
        include_heavy=payload.include_heavy,
        include_high_rto=payload.include_high_rto,
        include_early=payload.include_early,
        base_url=payload.base_url,
        actor=principal.actor_label,
    )


def _build_overview(db: Session, *, force_retrain: bool = False) -> dict:
    model = get_delivery_model(db, force_retrain=force_retrain)
    rto_model = get_rto_model(db, force_retrain=force_retrain)
    if force_retrain:
        train_vision_damage_model()
    cv_bench = get_cv_benchmark_metrics()
    today = get_today()

    active = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer))
        .filter(Shipment.lifecycle_state.in_(ACTIVE_HUB_STATES))
        .all()
    )
    probs = [
        predict_delivery_probability(model, s, s.customer, today)
        for s in active
        if s.customer is not None
    ]

    pending_recs = list_recommendations(db, status="pending", limit=300)
    if not pending_recs and active:
        score_active_shipments(db, actor="decision_engine")
        pending_recs = list_recommendations(db, status="pending", limit=300)

    action_counts: dict[str, int] = {}
    urgency_counts: dict[str, int] = {}
    prevented_failures = 0.0
    for r in pending_recs:
        act = r["action"]
        urg = r["urgency"]
        action_counts[act] = action_counts.get(act, 0) + 1
        urgency_counts[urg] = urgency_counts.get(urg, 0) + 1
        if act in {"HOLD_WEEKEND_B2B", "HOLD_EARLY", "CONFIRM_CUSTOMER", "RESOLVE_PIECES", "INSPECT_DAMAGE"}:
            p = r["predicted_probability"] if r["predicted_probability"] is not None else 0.5
            prevented_failures += max(0.0, 1.0 - p)

    avg_readiness = (
        round(sum(r["readiness_score"] for r in pending_recs) / len(pending_recs), 1)
        if pending_recs
        else 0.0
    )
    avg_prob_pct = round((sum(probs) / len(probs)) * 100, 1) if probs else 0.0

    return {
        "model": {
            "mode": model.mode,
            "train_samples": model.train_samples,
            "test_samples": model.test_samples,
            "accuracy": round(model.accuracy * 100, 1),
            "precision": model.precision,
            "recall": model.recall,
            "f1_score": model.f1_score,
            "roc_auc": model.roc_auc,
            "brier_score": model.brier_score,
            "global_success_rate_pct": round(model.global_rate * 100, 1),
            "trained_at": model.trained_at,
            "feature_importance": get_feature_importance(model),
            "calibration": model.calibration,
            "weekday_stats": model.weekday_stats,
            "pincode_stats": model.pincode_stats,
        },
        "rto_model": {
            "mode": rto_model.mode,
            "validation_strategy": rto_model.validation_strategy,
            "train_samples": rto_model.train_samples,
            "test_samples": rto_model.test_samples,
            "positive_test_count": rto_model.positive_test_count,
            "accuracy": round(rto_model.accuracy * 100, 1),
            "precision": rto_model.precision,
            "recall": rto_model.recall,
            "f1_score": rto_model.f1_score,
            "roc_auc": rto_model.roc_auc,
            "brier_score": rto_model.brier_score,
            "base_rto_rate_pct": round(rto_model.global_rto_rate * 100, 1),
            "decision_threshold": rto_model.decision_threshold,
            "trained_at": rto_model.trained_at,
            "feature_importance": get_rto_feature_importance(rto_model),
            "calibration": rto_model.calibration,
        },
        "cv_benchmark": cv_bench,
        "active_summary": {
            "total_active": len(active),
            "recommendations_pending": len(pending_recs),
            "avg_readiness_score": avg_readiness,
            "avg_predicted_prob_pct": avg_prob_pct,
            "action_counts": action_counts,
            "urgency_counts": urgency_counts,
            "estimated_failed_attempts_prevented": round(prevented_failures, 1),
            "estimated_cost_saved": int(round(prevented_failures * settings.cost_per_failed_attempt)),
            "cost_per_failed_attempt": settings.cost_per_failed_attempt,
        },
    }


@router.get("/analytics/overview", response_model=AnalyticsOverviewOut)
def get_analytics_overview(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return _build_overview(db, force_retrain=False)


@router.post("/analytics/train", response_model=AnalyticsOverviewOut)
def retrain_delivery_model(
    _: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    return _build_overview(db, force_retrain=True)


@router.get("/aging/queue", response_model=AgingQueueOut)
def get_aging_queue(
    aging_tier: str | None = None,
    sla_pressure: str | None = None,
    limit: int = Query(default=200, ge=1, le=500),
    _: AuthPrincipal = Depends(
        require_principal(
            allowed_roles=("scanner", "supervisor", "admin"),
            allowed_scopes=("shipments:read",),
        )
    ),
    db: Session = Depends(get_db),
):
    return get_aging_priority_queue(
        db,
        aging_tier=aging_tier,
        sla_pressure=sla_pressure,
        limit=limit,
    )


@router.get("/analytics/shap/{shipment_id}", response_model=ShapExplanationOut)
def get_shipment_shap_explanation(
    shipment_id: str,
    _: AuthPrincipal = Depends(
        require_principal(
            allowed_roles=("scanner", "supervisor", "admin"),
            allowed_scopes=("shipments:read", "evaluate:read"),
        )
    ),
    db: Session = Depends(get_db),
):
    s = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer))
        .filter(Shipment.shipment_id == shipment_id)
        .first()
    )
    if not s or not s.customer:
        raise HTTPException(status_code=404, detail="Shipment not found")
    model = get_delivery_model(db)
    return explain_prediction_shap(model, s, s.customer, get_today())


@router.get("/analytics/rto/{shipment_id}")
def get_shipment_rto_explanation(
    shipment_id: str,
    _: AuthPrincipal = Depends(
        require_principal(
            allowed_roles=("scanner", "supervisor", "admin"),
            allowed_scopes=("shipments:read", "evaluate:read"),
        )
    ),
    db: Session = Depends(get_db),
):
    s = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer), joinedload(Shipment.attempts))
        .filter(Shipment.shipment_id == shipment_id)
        .first()
    )
    if not s or not s.customer:
        raise HTTPException(status_code=404, detail="Shipment not found")
    rto_model = get_rto_model(db)
    return predict_shipment_rto(rto_model, s, s.customer, get_today())


@router.get("/advanced/cv/metrics")
def get_cv_metrics(_: User = Depends(get_current_user)):
    return get_cv_benchmark_metrics()


@router.get("/advanced/overview")
def get_advanced_intelligence(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return get_congestion_and_forecast(db)


@router.get("/advanced/cv/inspections", response_model=list[CVInspectionOut])
def get_cv_inspections(
    shipment_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    _: AuthPrincipal = Depends(
        require_principal(
            allowed_roles=("scanner", "supervisor", "admin"),
            allowed_scopes=("shipments:read",),
        )
    ),
    db: Session = Depends(get_db),
):
    return list_cv_inspections(db, shipment_id=shipment_id, limit=limit)


@router.post("/advanced/cv/inspect", response_model=CVInspectionOut, status_code=201)
def run_cv_inspection(
    payload: CVInspectRequest,
    principal: AuthPrincipal = Depends(
        require_principal(
            allowed_roles=("scanner", "supervisor", "admin"),
            allowed_scopes=("dock:scan",),
        )
    ),
    db: Session = Depends(get_db),
):
    return inspect_box_cv(
        db,
        shipment_id=payload.shipment_id,
        piece_id=payload.piece_id,
        filename=payload.filename,
        image_base64=payload.image_base64,
        damage_flags=payload.damage_flags,
        simulated_condition=payload.simulated_condition,
        auto_hold_if_damaged=payload.auto_hold_if_damaged,
        actor=principal.actor_label,
    )


@router.post("/advanced/cv/inspections/{inspection_id}/verify", response_model=CVInspectionOut)
def verify_cv_outcome(
    inspection_id: str,
    payload: VerifyCVInspectionRequest,
    current_user: User = Depends(require_roles("supervisor", "admin")),
    db: Session = Depends(get_db),
):
    return verify_cv_inspection(
        db,
        inspection_id=inspection_id,
        verified_damaged=payload.verified_damaged,
        notes=payload.notes,
        actor=current_user.username,
    )
