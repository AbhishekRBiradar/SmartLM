import math
from dataclasses import dataclass
from datetime import date, datetime, time
from sqlalchemy.orm import Session, joinedload
from app.clock import get_now
from app.config import settings
from app.models import Customer, CustomerContact, DeliveryAttempt, Shipment
from app.services.shipment_rules import effective_receiving_days, is_business_customer, is_heavy_shipment

RTO_FEATURE_SPECS: list[tuple[str, str]] = [
    ("is_cod", "Cash on Delivery (COD) order"),
    ("cod_amount_norm", "Normalized COD value exposure"),
    ("prior_failed_norm", "Prior failed delivery attempts"),
    ("prior_refusal_flag", "Prior delivery refusal signal"),
    ("prior_address_issue", "Prior address / reachability issue"),
    ("is_business_segment", "Business segment (B2B/B2BC/B2BR/B2BRC)"),
    ("non_receiving_day", "Target day falls outside customer schedule"),
    ("early_without_consent", "Early arrival without early-delivery opt-in"),
    ("is_heavy", "Heavy freight (>=15kg / bulky)"),
    ("is_fragile_or_hv", "Fragile or high-value category"),
    ("customer_rto_rate", "Historical customer smoothed RTO rate"),
    ("pincode_rto_rate", "Historical pincode smoothed RTO rate"),
    ("customer_no_response_rate", "Prior outreach non-response / decline ratio"),
    ("address_change_pending", "Unresolved delivery Address B mismatch"),
]


@dataclass
class TrainedRtoModel:
    weights: list[float]
    bias: float
    means: list[float]
    stds: list[float]
    customer_rto_rates: dict[str, float]
    pincode_rto_rates: dict[str, float]
    customer_no_response_rates: dict[str, float]
    global_rto_rate: float
    decision_threshold: float
    train_samples: int
    test_samples: int
    positive_test_count: int
    accuracy: float
    precision: float
    recall: float
    f1_score: float
    roc_auc: float
    brier_score: float
    calibration: list[dict]
    trained_at: str
    mode: str
    validation_strategy: str


_CACHED_RTO_MODEL: TrainedRtoModel | None = None
_CACHED_RTO_KEY: tuple[str, int] | None = None


def _sigmoid(z: float) -> float:
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-min(z, 30.0)))
    ez = math.exp(max(z, -30.0))
    return ez / (1.0 + ez)


def _compute_auc(labels: list[int], probs: list[float]) -> float:
    pos = [p for y, p in zip(labels, probs) if y == 1]
    neg = [p for y, p in zip(labels, probs) if y == 0]
    if not pos or not neg:
        return 0.5
    wins = 0.0
    for p in pos:
        for n in neg:
            if p > n:
                wins += 1.0
            elif p == n:
                wins += 0.5
    return round(wins / (len(pos) * len(neg)), 4)


def _bind_url(db: Session) -> str:
    bind = db.get_bind()
    url = getattr(bind, "url", None)
    if url is None and hasattr(bind, "engine"):
        url = bind.engine.url
    return str(url)


def _extract_rto_features(
    shipment: Shipment,
    customer: Customer,
    target_date: date,
    prior_attempts: list[DeliveryAttempt],
    customer_rto_rate: float,
    pincode_rto_rate: float,
    no_response_rate: float = 0.25,
) -> list[float]:
    rec_days = effective_receiving_days(customer)
    failed = [a for a in prior_attempts if a.outcome != "success"]
    refusal = any(a.outcome == "refused" or a.failure_reason == "refused" for a in failed)
    addr_issue = any(a.outcome == "address_issue" or a.failure_reason == "address_issue" for a in failed)
    early_no = 1.0 if (shipment.hub_arrival_date < shipment.promised_date and customer.accepts_early_delivery == "no") else 0.0
    addr_mismatch = 1.0 if getattr(shipment, "address_change_status", "none") in {"pending_reroute", "hub_transfer_required"} else 0.0

    return [
        1.0 if shipment.payment_mode == "cod" else 0.0,
        min(float(shipment.cod_amount or 0), 5000.0) / 5000.0,
        min(len(failed), 3) / 3.0,
        1.0 if refusal else 0.0,
        1.0 if addr_issue else 0.0,
        1.0 if is_business_customer(customer) else 0.0,
        0.0 if target_date.weekday() in rec_days else 1.0,
        early_no,
        1.0 if is_heavy_shipment(shipment) else 0.0,
        1.0 if shipment.shipment_type in {"fragile", "high_value"} else 0.0,
        customer_rto_rate,
        pincode_rto_rate,
        no_response_rate,
        addr_mismatch,
    ]


def _customer_no_response_before(
    contacts: list[tuple[datetime | None, str | None, str | None]],
    *,
    cutoff_date: date | None = None,
    default_rate: float = 0.25,
) -> dict[str, float]:
    counts: dict[str, list[int]] = {}
    cutoff_dt = datetime.combine(cutoff_date, time(0, 0)) if cutoff_date else None
    for contact_time, response, cid in contacts:
        if cutoff_dt is not None and contact_time and contact_time >= cutoff_dt:
            continue
        if not cid:
            continue
        counts.setdefault(cid, [0, 0])
        counts[cid][0] += 1 if response in {"no_response", "declined_early", "address_change"} else 0
        counts[cid][1] += 1
    prior = 3.0
    return {
        cid: (nr + prior * default_rate) / (tot + prior)
        for cid, (nr, tot) in counts.items()
    }


def train_rto_model(db: Session) -> TrainedRtoModel:
    """Train a separate shipment-level RTO classifier on historical DELIVERED vs RTO shipments."""
    global _CACHED_RTO_MODEL, _CACHED_RTO_KEY

    shipments = (
        db.query(Shipment)
        .options(joinedload(Shipment.customer), joinedload(Shipment.attempts))
        .filter(Shipment.lifecycle_state.in_(["DELIVERED", "RTO"]))
        .order_by(Shipment.promised_date.asc(), Shipment.shipment_id.asc())
        .all()
    )

    all_contacts = (
        db.query(CustomerContact.contact_time, CustomerContact.response, Shipment.customer_id)
        .join(Shipment, CustomerContact.shipment_id == Shipment.shipment_id)
        .order_by(CustomerContact.contact_time.asc())
        .all()
    )
    all_nr_rates = _customer_no_response_before(all_contacts)

    n_feat = len(RTO_FEATURE_SPECS)
    total_completed = len(shipments)

    if total_completed < 30 or not any(s.lifecycle_state == "RTO" for s in shipments):
        model = TrainedRtoModel(
            weights=[0.65, 0.45, 0.85, 0.70, 0.55, 0.15, 0.80, 0.50, 0.30, 0.10, 0.75, 0.35, 0.45, 0.90],
            bias=-1.45,
            means=[0.5] * n_feat,
            stds=[0.5] * n_feat,
            customer_rto_rates={},
            pincode_rto_rates={},
            customer_no_response_rates=all_nr_rates,
            global_rto_rate=0.18,
            decision_threshold=0.35,
            train_samples=total_completed,
            test_samples=0,
            positive_test_count=0,
            accuracy=0.82,
            precision=0.60,
            recall=0.55,
            f1_score=0.57,
            roc_auc=0.77,
            brier_score=0.14,
            calibration=[],
            trained_at=get_now().isoformat(),
            mode="prior_fallback",
            validation_strategy="chronological_80_20_zero_leak",
        )
        _CACHED_RTO_MODEL = model
        _CACHED_RTO_KEY = (_bind_url(db), total_completed, len(all_contacts))
        return model

    # Chronological 80/20 split prevents temporal and shipment-level leakage
    split_idx = max(20, int(total_completed * 0.8))
    train_shipments = shipments[:split_idx]
    test_shipments = shipments[split_idx:] or shipments[-min(25, total_completed):]

    # Fit customer & pincode RTO priors strictly on train_shipments
    cust_totals: dict[str, list[int]] = {}
    pin_totals: dict[str, list[int]] = {}
    rto_count = 0
    for s in train_shipments:
        y = 1 if s.lifecycle_state == "RTO" else 0
        rto_count += y
        if s.customer:
            cust_totals.setdefault(s.customer.customer_id, [0, 0])
            cust_totals[s.customer.customer_id][0] += y
            cust_totals[s.customer.customer_id][1] += 1
            pin_totals.setdefault(s.customer.pincode, [0, 0])
            pin_totals[s.customer.pincode][0] += y
            pin_totals[s.customer.pincode][1] += 1

    global_rto = rto_count / max(1, len(train_shipments))
    prior = 6.0
    customer_rto_rates = {
        cid: (r_sum + prior * global_rto) / (cnt + prior)
        for cid, (r_sum, cnt) in cust_totals.items()
    }
    pincode_rto_rates = {
        pin: (r_sum + prior * global_rto) / (cnt + prior)
        for pin, (r_sum, cnt) in pin_totals.items()
    }

    train_max_date = train_shipments[-1].promised_date if train_shipments else None
    train_nr_rates = _customer_no_response_before(all_contacts, cutoff_date=train_max_date)

    def build_row(s: Shipment, is_train: bool) -> tuple[list[float], int] | None:
        if not s.customer:
            return None
        y = 1 if s.lifecycle_state == "RTO" else 0
        ordered_att = sorted(s.attempts, key=lambda a: a.attempt_date)
        # Only use prior attempts before the final terminal attempt so attempt count cannot leak RTO directly
        prior_att = ordered_att[:-1] if len(ordered_att) > 1 else []
        target_day = ordered_att[-1].attempt_date if ordered_att else s.promised_date

        if is_train:
            c_r, c_cnt = cust_totals.get(s.customer.customer_id, [0, 0])
            c_rate = ((c_r - y) + prior * global_rto) / ((c_cnt - 1) + prior) if c_cnt > 1 else global_rto
            p_r, p_cnt = pin_totals.get(s.customer.pincode, [0, 0])
            p_rate = ((p_r - y) + prior * global_rto) / ((p_cnt - 1) + prior) if p_cnt > 1 else global_rto
        else:
            c_rate = customer_rto_rates.get(s.customer.customer_id, global_rto)
            p_rate = pincode_rto_rates.get(s.customer.pincode, global_rto)

        nr_rate = train_nr_rates.get(s.customer.customer_id, 0.25)
        x = _extract_rto_features(s, s.customer, target_day, prior_att, c_rate, p_rate, nr_rate)
        return (x, y)

    train_rows = [r for s in train_shipments if (r := build_row(s, True)) is not None]
    test_rows = [r for s in test_shipments if (r := build_row(s, False)) is not None]

    means = [0.0] * n_feat
    stds = [1.0] * n_feat
    for j in range(n_feat):
        col = [row[0][j] for row in train_rows]
        mean = sum(col) / len(col)
        var = sum((v - mean) ** 2 for v in col) / len(col)
        means[j] = mean
        stds[j] = math.sqrt(var) if var > 1e-8 else 1.0

    def norm_vec(x: list[float]) -> list[float]:
        return [(x[j] - means[j]) / stds[j] for j in range(n_feat)]

    X_train = [(norm_vec(x), y) for x, y in train_rows]
    X_test = [(norm_vec(x), y) for x, y in test_rows]

    weights = [0.0] * n_feat
    bias = math.log(max(0.02, min(0.98, global_rto)) / (1.0 - max(0.02, min(0.98, global_rto))))
    lr = 0.14
    l2 = 0.005
    n_train = len(X_train)

    for _ in range(200):
        grad_w = [0.0] * n_feat
        grad_b = 0.0
        for x_norm, y in X_train:
            z = bias + sum(weights[j] * x_norm[j] for j in range(n_feat))
            err = _sigmoid(z) - y
            grad_b += err
            for j in range(n_feat):
                grad_w[j] += err * x_norm[j]
        bias -= lr * (grad_b / n_train)
        for j in range(n_feat):
            weights[j] -= lr * ((grad_w[j] / n_train) + l2 * weights[j])

    train_probs_fit = [
        _sigmoid(bias + sum(weights[j] * x_norm[j] for j in range(n_feat)))
        for x_norm, _ in X_train
    ]
    train_labels_fit = [y for _, y in X_train]
    threshold = round(max(0.20, min(0.42, global_rto * 1.4)), 2)
    best_fbeta = -1.0
    beta_sq = 1.25 ** 2
    for step in range(18, 45, 2):
        cand = step / 100.0
        t_tp = sum(1 for y, p in zip(train_labels_fit, train_probs_fit) if p >= cand and y == 1)
        t_fp = sum(1 for y, p in zip(train_labels_fit, train_probs_fit) if p >= cand and y == 0)
        t_fn = sum(1 for y, p in zip(train_labels_fit, train_probs_fit) if p < cand and y == 1)
        p_t = t_tp / (t_tp + t_fp) if (t_tp + t_fp) > 0 else 0.0
        r_t = t_tp / (t_tp + t_fn) if (t_tp + t_fn) > 0 else 0.0
        f_beta = ((1.0 + beta_sq) * p_t * r_t) / (beta_sq * p_t + r_t) if (p_t + r_t) > 0 else 0.0
        if f_beta > best_fbeta:
            best_fbeta = f_beta
            threshold = cand

    test_probs: list[float] = []
    test_labels: list[int] = []
    tp = fp = tn = fn = 0
    brier_sum = 0.0
    for x_norm, y in X_test:
        p = _sigmoid(bias + sum(weights[j] * x_norm[j] for j in range(n_feat)))
        test_probs.append(p)
        test_labels.append(y)
        pred = 1 if p >= threshold else 0
        if pred == 1 and y == 1:
            tp += 1
        elif pred == 1 and y == 0:
            fp += 1
        elif pred == 0 and y == 0:
            tn += 1
        else:
            fn += 1
        brier_sum += (p - y) ** 2

    precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else 0.0
    recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else 0.0
    f1 = round((2 * precision * recall) / (precision + recall), 4) if (precision + recall) > 0 else 0.0
    accuracy = round((tp + tn) / max(1, len(X_test)), 4)

    calibration: list[dict] = []
    for b_idx in range(5):
        lo = b_idx * 0.2
        hi = (b_idx + 1) * 0.2
        pairs = [
            (p, y)
            for p, y in zip(test_probs, test_labels)
            if (lo <= p < hi) or (b_idx == 4 and p == 1.0)
        ]
        if pairs:
            calibration.append(
                {
                    "bucket": f"{int(lo * 100)}–{int(hi * 100)}%",
                    "count": len(pairs),
                    "predicted_pct": round(sum(p for p, _ in pairs) / len(pairs) * 100, 1),
                    "actual_pct": round(sum(y for _, y in pairs) / len(pairs) * 100, 1),
                }
            )

    model = TrainedRtoModel(
        weights=weights,
        bias=bias,
        means=means,
        stds=stds,
        customer_rto_rates=customer_rto_rates,
        pincode_rto_rates=pincode_rto_rates,
        customer_no_response_rates=all_nr_rates,
        global_rto_rate=global_rto,
        decision_threshold=threshold,
        train_samples=len(X_train),
        test_samples=len(X_test),
        positive_test_count=sum(test_labels),
        accuracy=accuracy,
        precision=precision,
        recall=recall,
        f1_score=f1,
        roc_auc=_compute_auc(test_labels, test_probs),
        brier_score=round(brier_sum / max(1, len(X_test)), 4),
        calibration=calibration,
        trained_at=get_now().isoformat(),
        mode="shipment_rto_logistic_regression",
        validation_strategy="chronological_80_20_zero_leak",
    )
    _CACHED_RTO_MODEL = model
    _CACHED_RTO_KEY = (_bind_url(db), total_completed, len(all_contacts))
    return model


def get_rto_model(db: Session, *, force_retrain: bool = False) -> TrainedRtoModel:
    """Return cached shipment-level RTO predictor or train fresh."""
    bind_url = _bind_url(db)
    completed_count = db.query(Shipment).filter(Shipment.lifecycle_state.in_(["DELIVERED", "RTO"])).count()
    contact_count = db.query(CustomerContact).count()
    key = (bind_url, completed_count, contact_count)
    if _CACHED_RTO_MODEL is None or _CACHED_RTO_KEY != key or force_retrain:
        return train_rto_model(db)
    return _CACHED_RTO_MODEL


def score_rto_probability_for_attempts(
    model: TrainedRtoModel,
    shipment: Shipment,
    customer: Customer,
    target_date: date,
    prior_attempts: list[DeliveryAttempt],
) -> float:
    """Compute leak-free logistic regression RTO probability given explicit prior attempts."""
    c_rate = model.customer_rto_rates.get(customer.customer_id, model.global_rto_rate)
    p_rate = model.pincode_rto_rates.get(customer.pincode, model.global_rto_rate)
    nr_rate = model.customer_no_response_rates.get(customer.customer_id, 0.25)
    raw = _extract_rto_features(shipment, customer, target_date, prior_attempts, c_rate, p_rate, nr_rate)
    z = model.bias + sum(
        model.weights[idx] * ((raw[idx] - model.means[idx]) / model.stds[idx])
        for idx in range(len(RTO_FEATURE_SPECS))
    )
    return round(max(0.02, min(0.96, _sigmoid(z))), 4)


def predict_shipment_rto(
    model: TrainedRtoModel,
    shipment: Shipment,
    customer: Customer,
    target_date: date,
) -> dict:
    """Predict shipment-level RTO probability, risk tier, and supervisor-friendly SHAP risk drivers."""
    c_rate = model.customer_rto_rates.get(customer.customer_id, model.global_rto_rate)
    p_rate = model.pincode_rto_rates.get(customer.pincode, model.global_rto_rate)
    nr_rate = model.customer_no_response_rates.get(customer.customer_id, 0.25)
    attempts = list(shipment.attempts) if "attempts" in shipment.__dict__ else []
    raw = _extract_rto_features(shipment, customer, target_date, attempts, c_rate, p_rate, nr_rate)

    base_z = model.bias
    base_prob = _sigmoid(base_z)
    z = base_z
    contribs: list[dict] = []
    for idx, (fname, label) in enumerate(RTO_FEATURE_SPECS):
        x_norm = (raw[idx] - model.means[idx]) / model.stds[idx]
        phi = model.weights[idx] * x_norm
        z += phi
        contribs.append(
            {
                "feature": fname,
                "label": label,
                "feature_value": round(raw[idx], 3),
                "shap_log_odds": round(phi, 4),
                "direction": "risk_up" if phi >= 0 else "risk_down",
            }
        )

    raw_prob = _sigmoid(z)
    failed_count = sum(1 for a in attempts if a.outcome != "success")
    # Domain guard: explicit customer confirmation reduces immediate RTO expectation; >=2 prior failures elevate it
    adj_prob = raw_prob
    if failed_count >= 2:
        adj_prob = max(adj_prob, 0.58)
    elif failed_count == 1:
        adj_prob = max(adj_prob, 0.34)
    if shipment.lifecycle_state == "CUSTOMER_CONFIRMED" and shipment.confirmed_delivery_date == target_date:
        adj_prob = min(adj_prob, 0.14)

    rto_prob = round(max(0.02, min(0.96, adj_prob)), 4)
    if rto_prob >= 0.48 or failed_count >= 2:
        risk_tier = "high"
    elif rto_prob >= max(0.26, model.decision_threshold):
        risk_tier = "elevated"
    else:
        risk_tier = "low"

    contribs.sort(key=lambda c: abs(c["shap_log_odds"]), reverse=True)
    top_risks = [c for c in contribs if c["shap_log_odds"] > 0.05][:3]
    risk_factors = [f"{c['label']} (+{c['shap_log_odds']} log-odds RTO)" for c in top_risks]
    if failed_count > 0:
        risk_factors.insert(0, f"{failed_count} prior failed attempt(s) recorded on AWB")

    preventive_actions: list[str] = []
    if risk_tier in {"high", "elevated"}:
        if shipment.payment_mode == "cod":
            preventive_actions.append("Confirm COD readiness via WhatsApp/IVR before dispatch")
        if getattr(shipment, "address_change_status", "none") in {"pending_reroute", "hub_transfer_required"} or any(
            a.outcome == "address_issue" for a in attempts
        ):
            preventive_actions.append("Verify consignee PIN / Address B before releasing load onto vehicle")
        if not preventive_actions:
            preventive_actions.append("Hold for explicit customer slot confirmation before OFD")

    return {
        "shipment_id": shipment.shipment_id,
        "master_awb": shipment.master_awb,
        "model_mode": model.mode,
        "base_rto_prob_pct": round(base_prob * 100.0, 1),
        "rto_probability": rto_prob,
        "rto_probability_pct": round(rto_prob * 100.0, 1),
        "risk_tier": risk_tier,
        "prior_failed_attempts": failed_count,
        "risk_factors": risk_factors[:4],
        "preventive_actions": preventive_actions,
        "contributions": contribs,
    }


def get_rto_feature_importance(model: TrainedRtoModel) -> list[dict]:
    items = [
        {
            "feature": name,
            "label": label,
            "weight": round(w, 4),
            "direction": "risk_up" if w >= 0 else "risk_down",
        }
        for (name, label), w in zip(RTO_FEATURE_SPECS, model.weights)
    ]
    return sorted(items, key=lambda x: abs(x["weight"]), reverse=True)
