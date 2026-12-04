# SmartLM AI — Product Strategy & Architecture Blueprint

> **Positioning:** *THE INTELLIGENCE LAYER FOR LAST-MILE LOGISTICS — Predict the problem. Understand the risk. Recommend the action.*

This document is the architectural and strategic reference for SmartLM AI. It keeps product scope focused strictly on **shipment-level last-mile decision intelligence** without drifting into a standalone TMS, WMS, billing system, parcel tracking portal, or rider payroll platform.

---

## 1. Non-Negotiable Product Principles

1. **Stay an Intelligence Layer (Never a Full TMS/WMS):** Existing carrier/enterprise systems remain systems of record for order execution, rider management, warehouse inventory, and billing. SmartLM bridges the gap between *"what status is the parcel in?"* and *"what is the safest, highest-probability next action?"*
2. **Evidence-Backed Decisions Only:** Every rule or ML/CV addition must target a defined operational failure mode and demonstrate measurable gain on [OutcomeScorecardPage](file:///d:/smartlm/frontend/src/pages/OutcomeScorecardPage.tsx) against an explicit baseline (`Baseline vs SmartLM`), never synthetic cost multipliers.
3. **Orchestration Over Isolated Scores:** Individual signals (availability probability, RTO risk, CV damage score, MPS box scans, aging/SLA deadlines) are combined in one deterministic-priority pipeline where ML preferences cannot override hard physical safety, completeness, or SLA constraints.
4. **Carrier-Independent Schema & Access:** Standard CSV/Excel (`.xlsx`) ingestion works immediately for smaller operators; secure REST APIs and webhooks connect mid-sized and enterprise systems using the same core engine.

---

## 2. Target Market Segments & Access Modes

The intelligence engine stays identical across all segments; only onboarding, integration surface, access control, and configuration scale.

| Segment | Operational Need | Primary Integration Mode | Pilot Hypothesis |
|---|---|---|---|
| **Mid-sized Courier Networks** *(Initial Focus)* | Reduce avoidable retries, RTOs, and dock mismatches without an internal ML team | Automated CSV/`.xlsx` imports + REST APIs (`/integrations/v1/*`) + decision sheet export | Fastest path to real-world outcome validation compared to enterprise procurement cycles |
| **E-commerce & Fulfilment Brands** | Lower COD refusal/RTO exposure and improve early/heavy slot readiness | Order/dispatch evaluation API + confirmation links/webhooks | Measurable pre-dispatch COD confirmation lift |
| **Large Logistics Enterprises** | Unify siloed predictions across multiple hubs with strict security & SLA rules | Scoped `X-API-Key` APIs, signed webhooks, multi-tenant & multi-hub isolation | Plug-in intelligence over existing TMS/WMS |
| **Smaller Last-Mile Operators** | Immediate dispatch decisions with zero engineering setup | Drag-and-drop `.xlsx`/`.csv` upload + web console + `/scorecard` | Self-serve operational visibility |

---

## 3. Competitive Differentiation

SmartLM does not claim to invent RTO scoring, NDR messaging, or parcel computer vision (systems such as Delhivery SmartNDR, ClickPost, Wayfair Tarragon, and PackageX already address individual workflows). SmartLM differentiates around four combined capabilities:

1. **Pre-Attempt Decisioning Before Failure:** Predicts availability, schedule closed-days, heavy-load confirmation requirements, and early-arrival mismatches *before* the first failed attempt rather than only reacting post-NDR.
2. **Unified Multi-Risk Orchestration:** Routes Safety/Damage → SLA/Aging → MPS Completeness → Schedule/Heavy/Early Rules → Availability & RTO ML through one ordered pipeline ([recommendations.py](file:///d:/smartlm/backend/app/services/recommendations.py)) returning one unambiguous action (`DISPATCH_TODAY`, `HOLD_EARLY`, `HOLD_WEEKEND_B2B`, `CONFIRM_CUSTOMER`, `RESOLVE_PIECES`, `INSPECT_DAMAGE`, `ESCALATE_AGING`).
3. **Granular Segment & Customer Schedule Rules:** Differentiates `B2C`, `B2B`, `B2BC`, `B2BR`, and `B2BRC` accounts plus per-customer overrides (`sunday_delivery_allowed`, `accepts_early_delivery`, `accepts_heavy_deliveries`, custom weekday arrays) ([shipment_rules.py](file:///d:/smartlm/backend/app/services/shipment_rules.py)).
4. **Closed-Loop Outcome Accountability:** Pairs pre-dispatch recommendations with EOD ground-truth outcome ingestion (`POST /integrations/v1/outcomes`) and source-isolated validation (`All | Imported Carrier Only | Synthetic Demo`) ([outcome_evaluation.py](file:///d:/smartlm/backend/app/services/outcome_evaluation.py)).

---

## 4. Three-Layer Intelligence Engine Design

### Layer 1 · Prediction Intelligence
- **Customer Availability Model ([ml_predictor.py](file:///d:/smartlm/backend/app/services/ml_predictor.py)):** Chronological 80/20 zero-leak L2 Logistic Regression across 10 features (segment, receiving weekday with `sunday_delivery_allowed`, COD, early arrival, MPS, prior train-only customer & pincode Empirical-Bayes priors) with exact Linear SHAP feature attribution.
- **Preventable RTO Model ([rto_predictor.py](file:///d:/smartlm/backend/app/services/rto_predictor.py)):** Dedicated chronological 80/20 shipment-level `DELIVERED` vs `RTO` classifier using strictly pre-terminal attempts (`ordered_att[:-1]`) and `F-beta (beta=1.25)` threshold calibration on training predictions.
- **Parcel Damage Vision Model ([damage_cv.py](file:///d:/smartlm/backend/app/services/damage_cv.py), [jpeg_codec.py](file:///d:/smartlm/backend/app/services/jpeg_codec.py)):** Pure-Python PNG and baseline JPEG (`SOF0`) pixel decoder extracting luminance, edge gradient, dark stain, patch anomaly, and color-shift features with `F-1.5` False-Negative minimization and live ground-truth dock verification (`POST /advanced/cv/inspections/{id}/verify`).

### Layer 2 · Operational Intelligence
- **Dispatch & Multi-Piece Integrity ([dispatch.py](file:///d:/smartlm/backend/app/services/dispatch.py)):** Child-piece scan completeness, foreign/excess barcode anomaly capture, batch closure gate (`BATCH_CLOSURE_BLOCKED`), audited split dispatch, and PDF run-sheet/label exports ([pdf_export.py](file:///d:/smartlm/backend/app/services/pdf_export.py)).
- **Aging, SLA & Congestion ([aging.py](file:///d:/smartlm/backend/app/services/aging.py), [advanced_intel.py](file:///d:/smartlm/backend/app/services/advanced_intel.py)):** Tracks `hub_age_days`, `max_hold_days` cap, and pre-breach `sla_deadline` enforcement (`today < s.sla_deadline` guard on holds; `SLA_DUE_TODAY_EXPEDITE` urgency).

### Layer 3 · Decision Orchestration & Evaluation
- **Unified Pipeline (`_evaluate_shipment_core`):** Evaluates both batch hub loads and stateless external API payloads through identical Stage 1–3 logic (`hybrid` vs `rule` mode).
- **Measurable Scorecard & Validation (`GET /evaluation/scorecard`, `GET /evaluation/validation-report`):** Audits schema coverage (Workstream A), RTO feasibility & calibration (Workstream B), PNG/JPEG live CV False-Negative Rate (Workstream C), and Baseline-vs-SmartLM 6-area metrics (Workstream D).

---

## 5. Integration Standards (Carrier-Independent)

| Flow | Endpoint / Mechanism | Current Status |
|---|---|---|
| **Spreadsheet Sync (`.xlsx` / `.csv` / `.tsv`)** | `POST /integrations/sheets/import`, `GET /integrations/sheets/template.xlsx`, `/integrations/delhivery/*` | Implemented ([xlsx_parser.py](file:///d:/smartlm/backend/app/services/xlsx_parser.py), [delhivery_csv.py](file:///d:/smartlm/backend/app/services/delhivery_csv.py)) |
| **Live Pre-Dispatch Decision API** | `POST /integrations/v1/evaluate` (`persist=false` stateless or `persist=true`) | Implemented ([external_api.py](file:///d:/smartlm/backend/app/services/external_api.py)) |
| **Actionable Decision Sheet Export** | `GET /integrations/sheets/decisions.xlsx` & `.csv` | Implemented |
| **Closed-Loop Outcome Feedback** | `POST /integrations/v1/outcomes` | Implemented |
| **Machine Auth (`X-API-Key`)** | Scoped hashed service keys with expiry/rotation/revocation | Planned (`P2.2`) |
| **Customer Links & Webhooks** | Signed single-use confirmation links + HMAC anti-replay webhook | Planned (`P2.3`) |

---

## 6. Multi-Tenant & Multi-Hub Target Architecture (`P3`)

Multi-tenant and multi-hub boundaries serve different operational purposes and must remain strictly separated:

- **Tenant (`tenant_id`):** Represents a distinct external customer organization (courier company A vs fulfilment brand B). Every database entity (`users`, `api_keys`, `customers`, `shipments`, `batches`, `recommendations`, `cv_inspections`, `audit_logs`), threshold setting (`heavy_weight_kg`, `max_hold_days`, `rto_threshold`), ML model prior cache, and `/evaluation/*` report must enforce strict `tenant_id` isolation.
- **Hub (`hub_id`):** Represents physical last-mile centers belonging to one tenant (`HUB-BLR-01`, `HUB-DEL-02`, etc.). Scopes queue views, batch consolidation, congestion thresholds, and hub-assigned operator/scanner permissions within that tenant.

---

## 7. Security & Controlled Engineering Roadmap (`P2 → P3`)

All remaining engineering work follows strict dependency order:

| Stage | Scope | Status |
|---|---|---|
| **M1–M5 Foundation** | 6-area Scorecard, `.xlsx`/Live APIs, zero-leak ML/RTO/CV tuning, JPEG decode, Workstreams A–D audit | Implemented |
| **`P2.1` Production Security** | Remove production default `AUTH_SECRET_KEY` fallback; add `app_env` and strict startup validation | Next |
| **`P2.2` Machine-to-Machine `X-API-Key`** | Hashed `ServiceApiKey` store, scoped permissions, expiration, rotation, revocation, actor audit logs | Planned |
| **`P2.3` Confirmation Links & Webhooks** | Signed, expiring, single-use confirmation tokens (`accept_early` / `keep_promised` / `reschedule`) + replay-protected inbound webhook updating decision inputs (not bypassing safety gates) | Planned |
| **`P3` Multi-Tenant, Multi-Hub & Perf** | `tenant_id` + `hub_id` isolation, configurable per-tenant thresholds, Vite route code-splitting, live Postgres soak testing | Planned |

---

## 8. Pilot Strategy & Conceptual Commercial Models *(Hypotheses to Validate)*

- **Pilot Flow:** Start with 30–60 days of anonymized historical `.csv`/`.xlsx` records (`Workstream A` field audit) → run chronological out-of-sample `RTO` and `Availability` backtests (`Workstream B` & `D`) → verify CV false-negative rate on labeled PNG/JPEG photos (`Workstream C`) → shadow-score live daily manifests before gating dispatch actions.
- **Deployment Models (Planned):** Self-hosted containerized stack ([docker-compose.yml](file:///d:/smartlm/docker-compose.yml): PostgreSQL 16 + FastAPI + Nginx) or managed single-tenant / multi-tenant API SaaS.
- **Conceptual Pricing Models (Unvalidated Hypotheses):** Per-evaluated-shipment API tier for e-commerce/mid-sized couriers; per-active-hub + SLA module licensing for enterprise networks. Actual unit economics will only be calculated after measuring real intervention costs alongside verified pilot outcomes.

---

## 9. Measurable Success Criteria Across All 6 Problem Areas

| Problem Area | Primary Operational Metric | Verification Basis |
|---|---|---|
| **01 · Premature Delivery** | Unconsented early dispatches intercepted | Stored arrival/promised dates + confirmation responses |
| **02 · Customer Availability** | Availability-failure capture Recall & dispatched failure rate | Labeled `DeliveryAttempt` outcomes |
| **03 · Preventable RTO** | Holdout RTO Precision, Recall, F1, calibration, feasible pre-RTO catches | Chronological 80/20 holdout & EOD `/v1/outcomes` |
| **04 · Parcel Damage** | Precision, Recall, and explicit **False-Negative Rate (`FN / (TP + FN)`)** | Controlled benchmark + live `verified_damaged` feedback |
| **05 · Multi-Piece Mismatch** | Incomplete MPS dispatches & foreign/excess anomalies intercepted | Dock scan gates & `BATCH_CLOSURE_BLOCKED` audit logs |
| **06 · Aging & SLA Balance** | SLA-risking holds avoided vs unnecessary holds prevented | Active queue replay & historical SLA completion dates |
