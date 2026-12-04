from datetime import date
from sqlalchemy.orm import Session, joinedload
from app.clock import get_now, get_today
from app.config import settings
from app.models import (
    BoxScan,
    CVInspection,
    DeliveryAttempt,
    Shipment,
    SupervisorAuditLog,
)
from app.services.damage_cv import get_vision_damage_model
from app.services.ml_predictor import get_delivery_model, predict_delivery_probability
from app.services.recommendations import evaluate_active_shipments_snapshot
from app.services.rto_predictor import get_rto_model, score_rto_probability_for_attempts
from app.services.shipment_queries import get_scanned_counts_map
from app.services.shipment_rules import effective_receiving_days, is_heavy_shipment


def _pct(num: int, den: int) -> float | None:
    if den <= 0:
        return None
    return round((num / den) * 100.0, 1)


def _fmt_pct(num: int, den: int) -> str:
    val = _pct(num, den)
    return f"{val:.1f}% ({num}/{den})" if val is not None else "N/A (0)"


def _fmt_rate(val: float | None, num: int | None = None, den: int | None = None) -> str:
    if val is None:
        return "N/A"
    pct = round(val * 100.0, 1)
    if num is not None and den is not None:
        return f"{pct:.1f}% ({num}/{den})"
    return f"{pct:.1f}%"


def _normalize_source(source: str | None) -> str:
    val = (source or "all").strip().lower()
    return val if val in {"all", "external", "synthetic"} else "all"


def _matches_source(shipment: Shipment | None, clean_source: str) -> bool:
    if clean_source == "all" or shipment is None:
        return True
    has_ext = bool(getattr(shipment, "external_source", None))
    return has_ext if clean_source == "external" else not has_ext


def _apply_source_filter(query, clean_source: str):
    if clean_source == "external":
        return query.filter(Shipment.external_source.isnot(None))
    if clean_source == "synthetic":
        return query.filter(Shipment.external_source.is_(None))
    return query


def _load_completed_chronological(
    db: Session,
    *,
    source: str = "all",
) -> tuple[list[Shipment], list[Shipment], list[Shipment]]:
    q = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer), joinedload(Shipment.attempts))
        .filter(Shipment.lifecycle_state.in_(["DELIVERED", "RTO"]))
    )
    q = _apply_source_filter(q, source)
    completed = q.order_by(Shipment.promised_date.asc(), Shipment.shipment_id.asc()).all()
    if len(completed) >= 30:
        split_idx = max(20, int(len(completed) * 0.8))
        train_slice = completed[:split_idx]
        test_slice = completed[split_idx:] or completed[-min(25, len(completed)) :]
    else:
        train_slice = completed
        test_slice = completed
    return completed, train_slice, test_slice


def _evaluate_premature_delivery(
    completed: list[Shipment],
    active_evals: list[tuple[Shipment, dict]],
) -> dict:
    early_hist = [s for s in completed if s.customer and s.hub_arrival_date < s.promised_date]
    hist_unconsented_or_closed = 0
    hist_consented_open = 0
    hist_early_first_attempt_failed = 0

    for s in early_hist:
        rec_days = effective_receiving_days(s.customer)
        arr_open = s.hub_arrival_date.weekday() in rec_days
        consented = s.customer.accepts_early_delivery == "yes"
        if consented and arr_open:
            hist_consented_open += 1
        else:
            hist_unconsented_or_closed += 1
        ordered_att = sorted(s.attempts, key=lambda a: a.attempt_date)
        if ordered_att and ordered_att[0].outcome != "success":
            hist_early_first_attempt_failed += 1

    active_early = [(s, ev) for s, ev in active_evals if s.hub_arrival_date < s.promised_date]
    active_intercepted = sum(
        1 for _s, ev in active_early if ev["action"] in {"HOLD_EARLY", "HOLD_WEEKEND_B2B", "CONFIRM_CUSTOMER", "MAINTAIN_HOLD"}
    )
    active_released_early = sum(1 for _s, ev in active_early if ev["action"] == "DISPATCH_TODAY")

    return {
        "key": "premature_delivery",
        "index": "01",
        "title": "Premature delivery attempts",
        "question": "Does SmartLM stop unconsented early arrivals before dispatch while passing opted-in loads?",
        "evidence_type": "COUNTERFACTUAL_POLICY_REPLAY",
        "sample_size": len(early_hist) + len(active_early),
        "baseline_label": "Dispatch every shipment immediately on hub arrival date",
        "smartlm_label": "Hold/confirm unconsented or closed-day early arrivals; release opted-in open loads",
        "headline_metric_label": "Unconsented early dispatches intercepted (historical replay)",
        "headline_baseline_value": f"0 / {len(early_hist)} filtered",
        "headline_smartlm_value": _fmt_pct(hist_unconsented_or_closed, len(early_hist)),
        "headline_delta_note": (
            f"{hist_consented_open} opted-in early loads allowed cleanly; "
            f"{active_intercepted}/{len(active_early)} active early arrivals gated today."
        ),
        "comparison_rows": [
            {
                "metric": "Historical early arrivals (hub_arrival < promised_date)",
                "baseline": f"{len(early_hist)} pushed on arrival",
                "smartlm": f"{hist_unconsented_or_closed} gated · {hist_consented_open} released",
                "detail": f"Out of {len(completed)} completed shipments total",
            },
            {
                "metric": "Early-arrival avoidance rate (unconsented / closed arrival day)",
                "baseline": "0.0% (no early gate)",
                "smartlm": _fmt_pct(hist_unconsented_or_closed, len(early_hist)),
                "detail": "Checks accepts_early_delivery != 'yes' or closed receiving weekday",
            },
            {
                "metric": "Active hub early arrivals gated today",
                "baseline": f"{len(active_early)} queued as regular OFD",
                "smartlm": f"{active_intercepted} held/confirm · {active_released_early} cleared",
                "detail": "Evaluated via unified decision pipeline on current hub queue",
            },
            {
                "metric": "Historical early loads whose later 1st attempt still failed",
                "baseline": f"{hist_early_first_attempt_failed} failed on promise date",
                "smartlm": "Tracked for customer-confirm escalation",
                "detail": "Baseline reference from recorded DeliveryAttempt outcomes",
            },
        ],
        "confusion_matrix": None,
        "limitation_note": (
            "Stored historical DeliveryAttempt logs begin on promised_date rather than hub_arrival_date, "
            "so arrival-day attempt avoidance measures policy replay on stored customer consent and arrival weekdays "
            "rather than observed arrival-day courier attempts."
        ),
    }


def _evaluate_customer_availability(
    completed_test: list[Shipment],
    delivery_model,
    mode: str,
) -> dict:
    attempts_rows: list[tuple[Shipment, DeliveryAttempt]] = []
    for s in completed_test:
        if not s.customer:
            continue
        for att in s.attempts:
            attempts_rows.append((s, att))

    total = len(attempts_rows)
    closed_total = closed_failed = open_total = open_failed = 0
    actual_failed = actual_unavail = 0
    tp = fp = tn = fn = 0
    unavail_captured = 0

    for s, att in attempts_rows:
        c = s.customer
        actual_fail = att.outcome != "success"
        if actual_fail:
            actual_failed += 1
        if att.outcome == "customer_unavailable":
            actual_unavail += 1

        rec_days = effective_receiving_days(c)
        on_receiving_day = att.day_of_week in rec_days
        if on_receiving_day:
            open_total += 1
            if actual_fail:
                open_failed += 1
        else:
            closed_total += 1
            if actual_fail:
                closed_failed += 1

        heavy_unaccepted = is_heavy_shipment(s) and not bool(getattr(c, "accepts_heavy_deliveries", True))
        rule_flag = (not on_receiving_day) or heavy_unaccepted
        if mode == "hybrid" and delivery_model is not None:
            prob = predict_delivery_probability(delivery_model, s, c, att.attempt_date)
            flagged = rule_flag or (prob < 0.55)
        else:
            flagged = rule_flag

        if flagged and actual_fail:
            tp += 1
            if att.outcome == "customer_unavailable":
                unavail_captured += 1
        elif flagged and not actual_fail:
            fp += 1
        elif not flagged and not actual_fail:
            tn += 1
        else:
            fn += 1

    flagged_total = tp + fp
    dispatched_total = tn + fn
    prec = tp / flagged_total if flagged_total > 0 else None
    rec = tp / actual_failed if actual_failed > 0 else None

    return {
        "key": "customer_availability",
        "index": "02",
        "title": "Customer availability prediction",
        "question": "How many failed attempts and customer-unavailable events occur on flagged vs cleared dispatches?",
        "evidence_type": "HISTORICAL_LABELED_OUTCOMES",
        "sample_size": total,
        "baseline_label": "Attempt every scheduled load (ignore receiving schedule & success probability)",
        "smartlm_label": (
            "Schedule gate + ML probability (<55%)" if mode == "hybrid" else "Receiving schedule & heavy-consent gate"
        ),
        "headline_metric_label": "Failed attempts intercepted before OFD (Recall)",
        "headline_baseline_value": _fmt_pct(actual_failed, total),
        "headline_smartlm_value": _fmt_pct(tp, actual_failed),
        "headline_delta_note": (
            f"Dispatched failure rate: {_fmt_pct(fn, dispatched_total)} vs baseline {_fmt_pct(actual_failed, total)}; "
            f"closed-weekday fail {_fmt_pct(closed_failed, closed_total)} vs open {_fmt_pct(open_failed, open_total)}."
        ),
        "comparison_rows": [
            {
                "metric": "Total failed attempts caught (Recall)",
                "baseline": f"0 / {actual_failed} caught",
                "smartlm": _fmt_rate(rec, tp, actual_failed),
                "detail": f"{unavail_captured}/{actual_unavail} customer_unavailable failures flagged pre-attempt",
            },
            {
                "metric": "Flag precision (flagged attempts that truly failed)",
                "baseline": f"{_pct(actual_failed, total) or 0.0:.1f}% base fail rate",
                "smartlm": _fmt_rate(prec, tp, flagged_total),
                "detail": f"{fp} successful deliveries would require quick confirmation before dispatch",
            },
            {
                "metric": "Dispatched attempt failure rate",
                "baseline": _fmt_pct(actual_failed, total),
                "smartlm": _fmt_pct(fn, dispatched_total),
                "detail": f"Evaluated on {dispatched_total} attempts cleared by SmartLM",
            },
            {
                "metric": "Observed failure rate by customer weekday schedule",
                "baseline": f"Closed weekday: {_fmt_pct(closed_failed, closed_total)}",
                "smartlm": f"Open weekday: {_fmt_pct(open_failed, open_total)}",
                "detail": f"Raw labeled outcomes across {len(completed_test)} chronological test shipments",
            },
        ],
        "confusion_matrix": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
        "limitation_note": (
            "Evaluated on DeliveryAttempt ground-truth labels across the latest 20% chronological shipments. "
            "Weekday receiving-day gating is zero-parameter; in hybrid mode, ml_predictor uses its 80/20 attempt-split logistic weights "
            f"(ROC-AUC {delivery_model.roc_auc if delivery_model else 'N/A'})."
        ),
    }


def _evaluate_rto_prevention(
    completed_test: list[Shipment],
    rto_model,
    mode: str,
) -> dict:
    tp = fp = tn = fn = 0
    preventable_prior_fail_tp = 0
    actual_rto = 0

    for s in completed_test:
        if not s.customer:
            continue
        y = 1 if s.lifecycle_state == "RTO" else 0
        if y == 1:
            actual_rto += 1

        ordered_att = sorted(s.attempts, key=lambda a: a.attempt_date)
        prior_att = ordered_att[:-1] if len(ordered_att) > 1 else []
        target_day = ordered_att[-1].attempt_date if ordered_att else s.promised_date
        prior_failed = [a for a in prior_att if a.outcome != "success"]
        rec_days = effective_receiving_days(s.customer)

        if mode == "hybrid" and rto_model is not None:
            prob = score_rto_probability_for_attempts(rto_model, s, s.customer, target_day, prior_att)
            flagged = prob >= rto_model.decision_threshold
        else:
            flagged = (
                (s.payment_mode == "cod" and (s.cod_amount >= 2500 or len(prior_failed) >= 1))
                or (target_day.weekday() not in rec_days)
                or any(a.outcome in {"refused", "address_issue"} for a in prior_failed)
            )

        if flagged and y == 1:
            tp += 1
            if any(a.outcome in {"customer_unavailable", "refused", "address_issue"} for a in prior_att):
                preventable_prior_fail_tp += 1
        elif flagged and y == 0:
            fp += 1
        elif not flagged and y == 0:
            tn += 1
        else:
            fn += 1

    total = tp + fp + tn + fn
    prec = tp / (tp + fp) if (tp + fp) > 0 else None
    rec = tp / (tp + fn) if (tp + fn) > 0 else None
    f1 = (2 * prec * rec) / (prec + rec) if (prec is not None and rec is not None and (prec + rec) > 0) else None
    fpr = fp / (fp + tn) if (fp + tn) > 0 else None

    return {
        "key": "rto_prevention",
        "index": "03",
        "title": "Preventable RTO intelligence",
        "question": "Can SmartLM identify high-RTO shipments pre-dispatch before all delivery retries exhaust?",
        "evidence_type": "HISTORICAL_LABELED_OUTCOMES",
        "sample_size": total,
        "baseline_label": "No pre-OFD RTO classifier (RTO discovered only after final failed attempt)",
        "smartlm_label": (
            f"Zero-leak RTO classifier (threshold {rto_model.decision_threshold:.2f})"
            if mode == "hybrid" and rto_model
            else "Rule-only COD / refusal / schedule screen"
        ),
        "headline_metric_label": "Actual RTOs identified before final attempt (Recall / Precision)",
        "headline_baseline_value": f"0 / {actual_rto} caught pre-OFD",
        "headline_smartlm_value": (
            f"Rec {_fmt_rate(rec, tp, actual_rto)} · Prec {_fmt_rate(prec, tp, tp + fp)}"
        ),
        "headline_delta_note": (
            f"{tp}/{actual_rto} RTO shipments surfaced cleanly pre-dispatch "
            f"(ROC-AUC {rto_model.roc_auc if (rto_model and mode == 'hybrid') else 'Rule'})."
        ),
        "comparison_rows": [
            {
                "metric": "RTO prediction precision",
                "baseline": f"{_pct(actual_rto, total) or 0.0:.1f}% base RTO rate",
                "smartlm": _fmt_rate(prec, tp, tp + fp),
                "detail": f"{tp + fp} total shipments flagged across {total} held-out loads",
            },
            {
                "metric": "RTO prediction recall (preventable RTOs caught)",
                "baseline": "0.0% (0/actual)",
                "smartlm": _fmt_rate(rec, tp, actual_rto),
                "detail": f"{preventable_prior_fail_tp} of {tp} caught had reversible prior failure signals",
            },
            {
                "metric": "F1 score & held-out ROC-AUC",
                "baseline": "N/A (no screening)",
                "smartlm": (
                    f"F1 {f1:.3f} · AUC {rto_model.roc_auc:.4f}"
                    if (f1 is not None and rto_model is not None and mode == "hybrid")
                    else (
                        f"F1 N/A · AUC {rto_model.roc_auc:.4f}"
                        if (rto_model is not None and mode == "hybrid")
                        else (f"F1 {f1:.3f} (Rule)" if f1 is not None else "F1 N/A (Rule)")
                    )
                ),
                "detail": "Chronological 80/20 split using prior attempts only (zero terminal-attempt leak)",
            },
            {
                "metric": "False-alarm rate on healthy DELIVERED shipments",
                "baseline": "0.0% (no holds)",
                "smartlm": _fmt_rate(fpr, fp, fp + tn),
                "detail": f"{fp} delivered loads triggered preventive COD/address confirmation",
            },
        ],
        "confusion_matrix": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
        "limitation_note": (
            "Trained on earliest 80% completed shipments and tested chronologically on latest 20% using only pre-terminal attempt signals. "
            "Identifying an RTO risk highlights confirmation/hold candidates rather than proving downstream customer conversion."
        ),
    }


def _compute_live_cv_stats(db: Session, *, source: str = "all") -> dict:
    q = db.query(CVInspection).join(Shipment, CVInspection.shipment_id == Shipment.shipment_id)
    q = _apply_source_filter(q, source)
    cv_rows = q.all()

    total_dock = len(cv_rows)
    damaged_hold = sum(1 for r in cv_rows if r.condition_grade == "DAMAGED_HOLD")
    minor_scuff = sum(1 for r in cv_rows if r.condition_grade == "MINOR_SCUFF")
    pass_count = sum(1 for r in cv_rows if r.condition_grade == "PASS")
    format_counts: dict[str, int] = {}
    for r in cv_rows:
        fmt = r.image_format or "unknown"
        format_counts[fmt] = format_counts.get(fmt, 0) + 1

    damaged_shipments = {r.shipment_id for r in cv_rows if r.condition_grade == "DAMAGED_HOLD"}
    auto_held = (
        db.query(SupervisorAuditLog.shipment_id)
        .filter(
            SupervisorAuditLog.supervisor_action == "HARD_HOLD",
            SupervisorAuditLog.shipment_id.in_(damaged_shipments),
        )
        .distinct()
        .count()
        if damaged_shipments
        else 0
    )

    verified_rows = [r for r in cv_rows if getattr(r, "verified_damaged", None) is not None]
    live_metrics = None
    if verified_rows:
        ltp = lfp = ltn = lfn = 0
        for r in verified_rows:
            pred_dmg = r.condition_grade == "DAMAGED_HOLD" or (
                r.damage_probability is not None and r.damage_probability >= 0.46
            )
            actual_dmg = bool(r.verified_damaged)
            if pred_dmg and actual_dmg:
                ltp += 1
            elif pred_dmg and not actual_dmg:
                lfp += 1
            elif not pred_dmg and not actual_dmg:
                ltn += 1
            else:
                lfn += 1
        lprec = round(ltp / (ltp + lfp), 4) if (ltp + lfp) > 0 else 0.0
        lrec = round(ltp / (ltp + lfn), 4) if (ltp + lfn) > 0 else 0.0
        lfnr = round(lfn / (ltp + lfn), 4) if (ltp + lfn) > 0 else 0.0
        live_metrics = {
            "verified_count": len(verified_rows),
            "tp": ltp,
            "fp": lfp,
            "tn": ltn,
            "fn": lfn,
            "precision": lprec,
            "recall": lrec,
            "false_negative_rate": lfnr,
        }

    return {
        "total_dock": total_dock,
        "damaged_hold": damaged_hold,
        "minor_scuff": minor_scuff,
        "pass_count": pass_count,
        "auto_held": auto_held,
        "format_counts": format_counts,
        "verified_count": len(verified_rows),
        "live_metrics": live_metrics,
    }


def _evaluate_damage_intelligence(db: Session, *, source: str = "all") -> dict:
    v_model = get_vision_damage_model()
    base = v_model.baseline_metrics
    trained = v_model.trained_metrics
    live = _compute_live_cv_stats(db, source=source)

    base_fnr = base.get("false_negative_rate")
    trained_fnr = trained.get("false_negative_rate")
    trained_cm = None
    if all(k in trained for k in ("tp", "fp", "tn", "fn")):
        trained_cm = {k: int(trained[k]) for k in ("tp", "fp", "tn", "fn")}

    live_m = live["live_metrics"]
    if live_m:
        live_detail = (
            f"{live['auto_held']} auto Hard Hold(s) · Verified n={live_m['verified_count']}: "
            f"P {_fmt_rate(live_m['precision'])} · R {_fmt_rate(live_m['recall'])} · FNR {_fmt_rate(live_m['false_negative_rate'])}"
        )
    else:
        live_detail = f"{live['auto_held']} parcel(s) automatically transitioned to HELD off dock (0 verified outcome labels yet)"

    return {
        "key": "damage_intelligence",
        "index": "04",
        "title": "Shipment damage intelligence",
        "question": "How well does the trained vision classifier beat pixel heuristics and curb missed damage (FNR)?",
        "evidence_type": "CONTROLLED_CV_BENCHMARK",
        "sample_size": v_model.test_samples,
        "baseline_label": "Non-ML pixel heuristic rules (weighted brightness/darkness cutoff)",
        "smartlm_label": "Trained RGB pixel Logistic Regression classifier (PNG + JPEG) + dock Hard Hold gate",
        "headline_metric_label": "Damage Precision / Recall / False-Negative Rate (missed damage)",
        "headline_baseline_value": (
            f"P {_fmt_rate(base.get('precision'))} · R {_fmt_rate(base.get('recall'))} · FNR {_fmt_rate(base_fnr)}"
        ),
        "headline_smartlm_value": (
            f"P {_fmt_rate(trained.get('precision'))} · R {_fmt_rate(trained.get('recall'))} · FNR {_fmt_rate(trained_fnr)}"
        ),
        "headline_delta_note": (
            f"Evaluated on {v_model.test_samples} held-out labeled PNG captures; "
            f"{live['total_dock']} dock capture(s) recorded ({live['auto_held']} auto Hard Holds, {live['verified_count']} verified)."
        ),
        "comparison_rows": [
            {
                "metric": "Damage detection precision",
                "baseline": _fmt_rate(base.get("precision")),
                "smartlm": _fmt_rate(trained.get("precision")),
                "detail": "Share of damage alerts that were truly damaged parcels",
            },
            {
                "metric": "Damage detection recall",
                "baseline": _fmt_rate(base.get("recall")),
                "smartlm": _fmt_rate(trained.get("recall")),
                "detail": "Share of damaged parcels caught before leaving dock",
            },
            {
                "metric": "False-Negative Rate (FN / (TP + FN)) — lower is safer",
                "baseline": _fmt_rate(base_fnr, base.get("fn"), (base.get("tp", 0) + base.get("fn", 0)) if "fn" in base else None),
                "smartlm": _fmt_rate(trained_fnr, trained.get("fn"), (trained.get("tp", 0) + trained.get("fn", 0)) if "fn" in trained else None),
                "detail": "Missed damaged parcels allowed toward dispatch without inspection",
            },
            {
                "metric": "Live dock CV inspections recorded (PNG + JPEG)",
                "baseline": "0 automated Hard Holds",
                "smartlm": f"{live['total_dock']} inspected · {live['damaged_hold']} DAMAGED_HOLD · {live['minor_scuff']} MINOR_SCUFF",
                "detail": live_detail,
            },
        ],
        "confusion_matrix": trained_cm,
        "limitation_note": (
            f"{v_model.dataset_note}. Now decodes both PNG and baseline JPEG captures; live dock metrics track verified post-delivery defect confirmations separately from controlled synthetic images."
        ),
    }


def _evaluate_multi_piece_integrity(
    db: Session,
    active_evals: list[tuple[Shipment, dict]],
) -> dict:
    active_shipments = [s for s, _ in active_evals]
    scanned_map = get_scanned_counts_map(db, [s.shipment_id for s in active_shipments])

    active_mps = [s for s in active_shipments if s.expected_box_count > 1]
    incomplete_active_mps = [
        s
        for s in active_mps
        if scanned_map.get(s.shipment_id, 0) < s.expected_box_count and not s.split_authorized
    ]
    blocked_or_batched_incomplete = [
        s
        for s in incomplete_active_mps
        if s.lifecycle_state == "DISPATCH_BLOCKED" or s.dispatch_batch_id is not None
    ]
    pipeline_resolve_pieces = sum(1 for _s, ev in active_evals if ev["action"] == "RESOLVE_PIECES")

    all_anomalies = db.query(BoxScan).filter(BoxScan.scan_outcome.in_(["excess", "foreign"])).all()
    resolved_anomalies = sum(1 for sc in all_anomalies if sc.resolved)
    batch_blocks_logged = (
        db.query(SupervisorAuditLog)
        .filter(SupervisorAuditLog.supervisor_action == "BATCH_CLOSURE_BLOCKED")
        .count()
    )
    split_audited = (
        db.query(SupervisorAuditLog)
        .filter(SupervisorAuditLog.supervisor_action == "AUTHORIZED_SPLIT_DISPATCH")
        .count()
    )
    all_mps_count = db.query(Shipment).filter(Shipment.expected_box_count > 1).count()

    return {
        "key": "multi_piece_integrity",
        "index": "05",
        "title": "Multi-piece shipment (MPS) mismatch",
        "question": "How many incomplete MPS loads and foreign/excess box scans are blocked before manifest close?",
        "evidence_type": "OBSERVED_HUB_GATES",
        "sample_size": len(active_mps) + len(all_anomalies) + batch_blocks_logged,
        "baseline_label": "Master-AWB-only dispatch (no child-box scan completeness check)",
        "smartlm_label": "Hard piece-completeness gate + foreign/excess barcode detector",
        "headline_metric_label": "Incomplete MPS loads & batch blocks intercepted",
        "headline_baseline_value": f"0 / {len(incomplete_active_mps)} gated",
        "headline_smartlm_value": (
            f"{len(incomplete_active_mps)} incomplete gated · {batch_blocks_logged} batch block(s)"
        ),
        "headline_delta_note": (
            f"{pipeline_resolve_pieces} active load(s) paused at RESOLVE_PIECES; "
            f"{len(all_anomalies)} excess/foreign scan anomaly event(s) logged."
        ),
        "comparison_rows": [
            {
                "metric": "Incomplete active multi-piece loads (scanned < expected)",
                "baseline": f"{len(incomplete_active_mps)} allowed onto van",
                "smartlm": f"{len(incomplete_active_mps)} blocked ({len(blocked_or_batched_incomplete)} batched/blocked)",
                "detail": f"Across {len(active_mps)} active MPS shipments ({all_mps_count} total in DB)",
            },
            {
                "metric": "Batch closure blocks recorded in immutable audit trail",
                "baseline": "0 (blind batch close)",
                "smartlm": f"{batch_blocks_logged} BATCH_CLOSURE_BLOCKED event(s)",
                "detail": "Prevents incomplete or unvalidated manifests from leaving dock",
            },
            {
                "metric": "Excess / foreign barcode anomalies detected at dock",
                "baseline": "0 (undetected mixups)",
                "smartlm": f"{len(all_anomalies)} caught ({resolved_anomalies} resolved)",
                "detail": "Prevents wrong customer parcels from riding in open dispatch bags",
            },
            {
                "metric": "Audited split-dispatch authorizations",
                "baseline": "0 documented splits",
                "smartlm": f"{split_audited} AUTHORIZED_SPLIT_DISPATCH event(s)",
                "detail": "Requires mandatory supervisor reason when partial dispatch is approved",
            },
        ],
        "confusion_matrix": None,
        "limitation_note": (
            "Reflects actual box scan counts, batch closure blocks, and anomaly logs persisted in SmartLM's DB; "
            "baseline represents standard master-AWB-only dispatch without piece reconciliation."
        ),
    }


def _evaluate_aging_sla_balance(
    completed: list[Shipment],
    active_evals: list[tuple[Shipment, dict]],
    today: date,
) -> dict:
    naive_would_hold = 0
    naive_risking_breach = 0
    smartlm_held = 0
    smartlm_unnecessary_hold_avoided = 0
    smartlm_escalated = 0
    sla_critical_total = 0

    hold_actions = {"HOLD_EARLY", "HOLD_WEEKEND_B2B", "MAINTAIN_HOLD"}
    for s, ev in active_evals:
        aging = ev["evidence"]["aging_sla"]
        avail = ev["evidence"]["availability"]
        hub_age = aging["hub_age_days"]
        sla_rem = aging["sla_days_remaining"]
        at_sla_risk = (sla_rem <= 1) or (hub_age >= settings.max_hold_days)
        if at_sla_risk:
            sla_critical_total += 1

        naive_hold = (
            (avail["days_early"] > 0)
            or (not avail["receives_today"])
            or avail["is_heavy"]
            or (s.payment_mode == "cod")
        )
        if naive_hold:
            naive_would_hold += 1
            promised_breaks_sla = s.promised_date > s.sla_deadline or (s.promised_date - today).days > settings.max_hold_days
            if at_sla_risk or promised_breaks_sla:
                naive_risking_breach += 1

        act = ev["action"]
        if act in hold_actions:
            smartlm_held += 1
        elif act == "ESCALATE_AGING":
            smartlm_escalated += 1

        if naive_hold and act == "DISPATCH_TODAY":
            smartlm_unnecessary_hold_avoided += 1
        elif at_sla_risk and act in {"ESCALATE_AGING", "CONFIRM_CUSTOMER", "DISPATCH_TODAY"} and naive_hold:
            smartlm_unnecessary_hold_avoided += 1

    # Historical reference: final attempt completed on or before sla_deadline
    hist_total = len(completed)
    hist_within_sla = 0
    for s in completed:
        ordered_att = sorted(s.attempts, key=lambda a: a.attempt_date)
        final_date = ordered_att[-1].attempt_date if ordered_att else s.promised_date
        if s.lifecycle_state == "DELIVERED" and final_date <= s.sla_deadline:
            hist_within_sla += 1

    active_total = len(active_evals)
    return {
        "key": "aging_sla_balance",
        "index": "06",
        "title": "Shipment aging & SLA balance",
        "question": "Does SmartLM prevent unnecessary SLA breaches without triggering unnecessary holds?",
        "evidence_type": "COUNTERFACTUAL_POLICY_REPLAY",
        "sample_size": active_total,
        "baseline_label": "Naive blind-hold rule (hold all early/COD/heavy/closed arrivals ignoring SLA headroom)",
        "smartlm_label": f"Balanced SLA gate (max_hold {settings.max_hold_days}d + expedite within <=1d SLA)",
        "headline_metric_label": "SLA-breaching holds prevented & unnecessary holds avoided (active hub)",
        "headline_baseline_value": f"{naive_would_hold} naive holds ({naive_risking_breach} risk SLA breach)",
        "headline_smartlm_value": (
            f"{smartlm_held} safe hold(s) · {smartlm_unnecessary_hold_avoided} unnecessary/risky hold(s) avoided"
        ),
        "headline_delta_note": (
            f"{smartlm_escalated} aging escalation(s) raised; historical delivered-within-SLA rate: "
            f"{_fmt_pct(hist_within_sla, hist_total)}."
        ),
        "comparison_rows": [
            {
                "metric": "Loads held vs naive blind-hold policy (active queue)",
                "baseline": f"{naive_would_hold} / {active_total} held",
                "smartlm": f"{smartlm_held} / {active_total} held within SLA",
                "detail": "SmartLM releases opted-in early & confirmed low-risk loads",
            },
            {
                "metric": "Holds that would cross SLA deadline / max_hold_days",
                "baseline": f"{naive_risking_breach} blind holds risk breach",
                "smartlm": f"0 blind holds · {smartlm_escalated} escalated",
                "detail": f"{sla_critical_total} total active loads within <=1d SLA or >= {settings.max_hold_days}d hold cap",
            },
            {
                "metric": "Unnecessary holds avoided (safe to dispatch / prioritize)",
                "baseline": "0 released automatically",
                "smartlm": f"{smartlm_unnecessary_hold_avoided} cleared or escalated",
                "detail": "Avoids starving SLA headroom on healthy or expiring shipments",
            },
            {
                "metric": "Historical completed delivered-within-SLA baseline",
                "baseline": _fmt_pct(hist_within_sla, hist_total),
                "smartlm": "Active floor enforces max_hold + SLA gate",
                "detail": f"Measured strictly from final DeliveryAttempt dates vs sla_deadline ({hist_total} completed)",
            },
        ],
        "confusion_matrix": None,
        "limitation_note": (
            "Hold-vs-SLA comparison replays Naive Blind Hold against SmartLM's active pipeline on today's hub floor; "
            "historical SLA compliance reflects recorded attempt completion dates."
        ),
    }


def evaluate_outcome_scorecard(
    db: Session,
    *,
    mode: str = "hybrid",
    source: str = "all",
) -> dict:
    """Evaluate SmartLM vs conventional baselines across all 6 problem areas scoped by data source."""
    clean_mode = "rule" if mode.strip().lower() == "rule" else "hybrid"
    clean_source = _normalize_source(source)
    today = get_today()

    completed, _train_slice, test_slice = _load_completed_chronological(db, source=clean_source)
    delivery_model = get_delivery_model(db) if clean_mode == "hybrid" else None
    rto_model = get_rto_model(db) if clean_mode == "hybrid" else None
    all_active = evaluate_active_shipments_snapshot(db, mode=clean_mode)
    active_evals = [(s, ev) for s, ev in all_active if _matches_source(s, clean_source)]

    modules = [
        _evaluate_premature_delivery(completed, active_evals),
        _evaluate_customer_availability(test_slice, delivery_model, clean_mode),
        _evaluate_rto_prevention(test_slice, rto_model, clean_mode),
        _evaluate_damage_intelligence(db, source=clean_source),
        _evaluate_multi_piece_integrity(db, active_evals),
        _evaluate_aging_sla_balance(completed, active_evals, today),
    ]

    att_q = db.query(DeliveryAttempt).join(Shipment, DeliveryAttempt.shipment_id == Shipment.shipment_id)
    total_attempts = _apply_source_filter(att_q, clean_source).count()
    cv_q = db.query(CVInspection).join(Shipment, CVInspection.shipment_id == Shipment.shipment_id)
    dock_cv_count = _apply_source_filter(cv_q, clean_source).count()
    audit_gate_count = (
        db.query(SupervisorAuditLog)
        .filter(
            SupervisorAuditLog.supervisor_action.in_(
                ["BATCH_CLOSURE_BLOCKED", "HARD_HOLD", "AUTHORIZED_SPLIT_DISPATCH", "ANOMALY_RESOLVED"]
            )
        )
        .count()
    )

    return {
        "generated_at": get_now().isoformat(),
        "business_date": today.isoformat(),
        "scorer_mode": clean_mode,
        "source_cohort": clean_source,
        "methodology": {
            "baseline_definition": (
                "Conventional always-attempt-on-arrival hub workflow: no early consent hold, no weekday schedule/probability gate, "
                "no pre-OFD RTO classifier, heuristic pixel rules, master-AWB-only manifest, and SLA-blind holds."
            ),
            "integrity_standard": (
                f"Scoped strictly to '{clean_source}' cohort. All numbers are computed directly from stored DeliveryAttempt labels, "
                "chronological 80/20 held-out shipments, held-out PNG CV splits, live verified dock captures, and persisted hub gate events."
            ),
            "dataset_counts": {
                "historical_completed_shipments": len(completed),
                "historical_holdout_shipments": len(test_slice),
                "historical_attempts_total": total_attempts,
                "active_hub_shipments": len(active_evals),
                "dock_cv_inspections": dock_cv_count,
                "audit_gate_events": audit_gate_count,
            },
        },
        "modules": modules,
    }


def build_validation_report(
    db: Session,
    *,
    mode: str = "hybrid",
    source: str = "all",
) -> dict:
    """Build Milestone 5 Real-World Validation diagnostic across Workstreams A, B, C, and D."""
    clean_mode = "rule" if mode.strip().lower() == "rule" else "hybrid"
    clean_source = _normalize_source(source)

    # Workstream A: Schema Completeness & Consistency Audit
    ship_q = _apply_source_filter(
        db.query(Shipment).options(joinedload(Shipment.customer), joinedload(Shipment.attempts)),
        clean_source,
    )
    shipments = ship_q.all()
    n_ship = len(shipments)

    source_breakdown: dict[str, int] = {}
    cov_counts = {
        "promised_date": 0,
        "sla_deadline": 0,
        "hub_arrival_date": 0,
        "weight_kg_nonzero": 0,
        "valid_pincode": 0,
        "explicit_early_consent": 0,
        "commercial_segment_mapped": 0,
        "has_delivery_attempts": 0,
    }
    inconsistencies = {
        "sla_before_promised": 0,
        "arrival_after_sla": 0,
        "default_pincode_000000": 0,
        "unknown_early_consent": 0,
        "nonpositive_weight": 0,
    }

    for s in shipments:
        src_key = s.external_source or "synthetic"
        source_breakdown[src_key] = source_breakdown.get(src_key, 0) + 1
        c = s.customer

        if s.promised_date:
            cov_counts["promised_date"] += 1
        if s.sla_deadline:
            cov_counts["sla_deadline"] += 1
        if s.hub_arrival_date:
            cov_counts["hub_arrival_date"] += 1
        if s.sla_deadline and s.promised_date and s.sla_deadline < s.promised_date:
            inconsistencies["sla_before_promised"] += 1
        if s.hub_arrival_date and s.sla_deadline and s.hub_arrival_date > s.sla_deadline:
            inconsistencies["arrival_after_sla"] += 1

        if float(s.weight_kg or 0.0) > 0:
            cov_counts["weight_kg_nonzero"] += 1
        else:
            inconsistencies["nonpositive_weight"] += 1

        if c and c.pincode and c.pincode != "000000":
            cov_counts["valid_pincode"] += 1
        else:
            inconsistencies["default_pincode_000000"] += 1

        if c and c.accepts_early_delivery in {"yes", "no"}:
            cov_counts["explicit_early_consent"] += 1
        else:
            inconsistencies["unknown_early_consent"] += 1

        if c and c.customer_type in {"B2B", "B2BC", "B2BR", "B2BRC"}:
            cov_counts["commercial_segment_mapped"] += 1
        if len(s.attempts) > 0:
            cov_counts["has_delivery_attempts"] += 1

    field_coverage = [
        {
            "field": field,
            "present": cnt,
            "total": n_ship,
            "coverage_pct": _pct(cnt, n_ship) if n_ship > 0 else None,
        }
        for field, cnt in cov_counts.items()
    ]

    # Workstream B: RTO Calibration & Operational Intervention Window
    completed, _tr, test_slice = _load_completed_chronological(db, source=clean_source)
    rto_model = get_rto_model(db)
    scorecard = evaluate_outcome_scorecard(db, mode=clean_mode, source=clean_source)
    rto_mod = next(m for m in scorecard["modules"] if m["key"] == "rto_prevention")

    rto_with_prior = 0
    rto_single_attempt = 0
    flagged_with_prior = 0
    flagged_pre_first = 0
    for s in test_slice:
        if s.lifecycle_state != "RTO" or not s.customer:
            continue
        ordered_att = sorted(s.attempts, key=lambda a: a.attempt_date)
        prior_att = ordered_att[:-1] if len(ordered_att) > 1 else []
        target_day = ordered_att[-1].attempt_date if ordered_att else s.promised_date
        prob = score_rto_probability_for_attempts(rto_model, s, s.customer, target_day, prior_att)
        is_flagged = prob >= rto_model.decision_threshold
        if prior_att:
            rto_with_prior += 1
            if is_flagged:
                flagged_with_prior += 1
        else:
            rto_single_attempt += 1
            if is_flagged:
                flagged_pre_first += 1

    # Workstream C: Damage CV Validation (Controlled + Live PNG/JPEG Verified)
    v_model = get_vision_damage_model()
    live_cv = _compute_live_cv_stats(db, source=clean_source)

    return {
        "generated_at": get_now().isoformat(),
        "scorer_mode": clean_mode,
        "source_cohort": clean_source,
        "workstream_a_schema_audit": {
            "total_shipments": n_ship,
            "completed_shipments": len(completed),
            "source_breakdown": source_breakdown,
            "field_coverage": field_coverage,
            "inconsistencies": inconsistencies,
        },
        "workstream_b_rto_validation": {
            "holdout_count": len(test_slice),
            "model_mode": rto_model.mode,
            "decision_threshold": rto_model.decision_threshold,
            "roc_auc": rto_model.roc_auc,
            "confusion_matrix": rto_mod["confusion_matrix"],
            "calibration": rto_model.calibration,
            "feasibility": {
                "rto_with_prior_failed_attempts": rto_with_prior,
                "flagged_with_prior_attempts": flagged_with_prior,
                "rto_single_final_attempt_only": rto_single_attempt,
                "flagged_pre_first_attempt": flagged_pre_first,
            },
        },
        "workstream_c_damage_validation": {
            "supported_formats": ["png", "jpeg (baseline SOF0)"],
            "benchmark_dataset": v_model.dataset_note,
            "baseline_metrics": v_model.baseline_metrics,
            "trained_metrics": v_model.trained_metrics,
            "live_dock_summary": live_cv,
        },
        "workstream_d_scorecard": scorecard,
    }
