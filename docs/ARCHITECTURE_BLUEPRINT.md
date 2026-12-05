# SmartLM AI — Product Strategy & Architecture Blueprint

> **Positioning:** *THE INTELLIGENCE LAYER FOR LAST-MILE LOGISTICS — Predict the problem. Understand the risk. Recommend the action.*

This document is the architectural and product reference for SmartLM AI across **1) Universal Product Requirements**, **2) Customer Segments & Use Cases**, **3) Multi-Tenant & Multi-Hub Architecture**, **4) Intelligence Engine Design**, **5) Integration Standards**, **6) Deployment & Pricing Models**, and **7) Pilot Strategy & Measurable Business Outcomes**.

It protects one core scope boundary: SmartLM AI sits alongside existing TMS, WMS, and carrier execution software as a **pre-dispatch decision and evaluation layer**—never expanding into billing, full warehouse management, customer parcel tracking portals, or rider payroll.

---

## 1. Universal Product Requirements

Regardless of customer size or carrier stack, SmartLM AI enforces the same non-negotiable functional and engineering standards:

### 1.1 Functional Requirements (All Six Last-Mile Problem Areas)
| Problem Area | Required Decision Capability | Current Codebase Status |
|---|---|---|
| **01 · Premature Delivery** | Detect early arrivals (`hub_arrival < promised_date`), check consent (`yes`/`no`/`unknown`), hold or request confirmation before dispatch | Implemented ([shipment_rules.py](file:///d:/smartlm/backend/app/services/shipment_rules.py), [recommendations.py](file:///d:/smartlm/backend/app/services/recommendations.py)) |
| **02 · Customer Availability** | Combine receiving weekday schedules (`B2C`, `B2B`, `B2BC`, `B2BR`, `B2BRC`), `sunday_delivery_allowed`, heavy rules (`>= 15 kg`/`bulky`), and probability scoring | Implemented ([ml_predictor.py](file:///d:/smartlm/backend/app/services/ml_predictor.py)) |
| **03 · Preventable RTO** | Score shipment-level `DELIVERED` vs `RTO` probability strictly from pre-terminal signals and prompt confirmation before retries exhaust | Implemented ([rto_predictor.py](file:///d:/smartlm/backend/app/services/rto_predictor.py)) |
| **04 · Parcel Damage** | Decode dock images (`PNG` + baseline `JPEG`), compare against heuristics, minimize missed damage (**False-Negative Rate**), and block damaged stock | Implemented ([damage_cv.py](file:///d:/smartlm/backend/app/services/damage_cv.py), [jpeg_codec.py](file:///d:/smartlm/backend/app/services/jpeg_codec.py)) |
| **05 · Multi-Piece Integrity** | Reconcile child-box scans vs `expected_box_count`, block foreign/excess scans and incomplete manifests, audit split dispatches | Implemented ([dispatch.py](file:///d:/smartlm/backend/app/services/dispatch.py)) |
| **06 · Aging & SLA Balance** | Enforce `max_hold_days` ceiling and pre-breach `sla_deadline` protection so holds never cross SLA | Implemented ([aging.py](file:///d:/smartlm/backend/app/services/aging.py), [recommendations.py](file:///d:/smartlm/backend/app/services/recommendations.py)) |

### 1.2 Non-Functional & Governance Requirements
- **Explainability & Auditability:** Every action outputs machine-readable `reason_codes`, human-readable `decision_summary`, SHAP feature drivers, and an immutable `SupervisorAuditLog` entry tied to an authenticated actor.
- **No Unbypassed Safety Gates:** ML preferences may guide confirmation vs dispatch, **never** override Hard Holds, damaged parcel alerts, incomplete MPS gates, or past-SLA escalations.
- **PII Minimization:** Core predictions require pincode, segment, dates, payment mode, weight, and attempt outcomes—never phone numbers or street addresses inside ML models, and external validation datasets must strip PII.
- **Role-Based & Scoped Access:** Separate operator roles (`admin`, `supervisor`, `scanner`) for UI users (`Bearer` tokens) and scoped machine credentials (`X-API-Key`, planned `P2.2`) for external systems, with strict secret enforcement in production (`P2.1`).
- **Evidence Integrity:** All evaluations separate labeled historical holdouts, controlled CV benchmarks, observed hub gates, and counterfactual policy replays ([outcome_evaluation.py](file:///d:/smartlm/backend/app/services/outcome_evaluation.py))—no fabricated savings figures.

---

## 2. Customer Segments & Concrete Use Cases

One shared decision engine powers all four segments; onboarding complexity scales cleanly by customer maturity.

### 2.1 Mid-Sized Regional Couriers *(Initial Pilot Focus)*
- **Operational Profile:** 5–40 local hubs, growing multi-piece and COD volume, existing basic dispatch/scan tool, no dedicated ML/CV team.
- **Primary Access:** Automated `.xlsx`/`.csv` manifest sync + REST Decision API + Decision Sheet export.
- **Core Use Case:** Hub manager uploads morning inbound manifest (`POST /integrations/sheets/import`), reviews high-RTO / B2B closed-day / incomplete-MPS alerts, exports SmartLM's pre-dispatch action sheet (`GET /integrations/sheets/decisions.xlsx`) for dispatchers, and feeds EOD courier attempt outcomes (`POST /integrations/v1/outcomes`) to track real `/scorecard` lift.

### 2.2 E-Commerce & Direct-to-Consumer / B2B Fulfilment Brands
- **Operational Profile:** High COD return exposure, high-value/fragile/bulky SKUs, strict brand SLA promises.
- **Primary Access:** REST Evaluation API (`POST /integrations/v1/evaluate`), confirmation links & webhooks (`P2.3`), Outcome Feedback API.
- **Core Use Case:** Before handing COD or bulky orders to a 3PL for OFD, order ops calls `/v1/evaluate` (`persist=false` or `true`), triggers customer slot confirmation links (`accept_early` / `keep_promised` / `reschedule`) on high-RTO or heavy shipments (`P2.3`), and only releases confirmed loads onto morning routes.

### 2.3 Large Logistics Enterprises
- **Operational Profile:** Hundreds of hubs, established enterprise TMS/WMS, existing siloed RTO or tracking tools, strict InfoSec requirements.
- **Primary Access:** Scoped machine-to-machine `X-API-Key` (`P2.2`), replay-protected webhooks (`P2.3`), multi-tenant & multi-hub deployment (`P3`), PostgreSQL cluster.
- **Core Use Case:** Enterprise TMS posts pre-OFD payloads per hub into SmartLM to unify availability, RTO, dock CV damage checks, and MPS integrity into one governed next-action gate while keeping all master records inside their existing TMS.

### 2.4 Smaller Last-Mile Operators & Franchise Partners
- **Operational Profile:** 1–3 delivery centers, spreadsheet-driven dispatch, zero engineering staff.
- **Primary Access:** Web UI drag-and-drop `.xlsx`/`.csv` sync + printable run-sheets & 4×6 labels ([pdf_export.py](file:///d:/smartlm/backend/app/services/pdf_export.py)) + `/scorecard`.
- **Core Use Case:** Franchise supervisor drops a carrier dispatch export (e.g., 117-column Delhivery CSV or `.xlsx` sheet) in [ShipmentsPage](file:///d:/smartlm/frontend/src/pages/ShipmentsPage.tsx), immediately sees which parcels are early, closed on Saturday/Sunday, or missing child boxes, and prints grouped rider sheets.

---

## 3. Multi-Tenant & Multi-Hub Architecture

A core architectural boundary separates **Tenants** (external customer organizations) from **Hubs** (operating centers inside one tenant):

```mermaid
flowchart TD
    T1["Tenant A (Regional Courier Corp)"] --> H1["Hub A1 (HUB-BLR-01)"]
    T1 --> H2["Hub A2 (HUB-HYD-02)"]
    T2["Tenant B (E-Commerce Fulfillment Co)"] --> H3["Hub B1 (HUB-MUM-01)"]

    H1 --> Q1["Scoped Shipments, Batches, CV, Recs"]
    H2 --> Q2["Scoped Shipments, Batches, CV, Recs"]
    H3 --> Q3["Isolated Schema / Tenant Key / Priors"]
```

### 3.1 Current State vs Planned `P3` Isolation Model
- **Implemented Today (Single-Tenant / Single-Hub Default):** Queries operate on one workspace database (`HUB-BLR-01` default hub), while separating `external` vs `synthetic` cohorts cleanly via `Shipment.external_source` ([outcome_evaluation.py](file:///d:/smartlm/backend/app/services/outcome_evaluation.py)).
- **Target `P3` Multi-Tenant Design:**
  - `tenant_id` column + index on every core entity (`users`, `service_api_keys`, `hub_operations`, `customers`, `shipments`, `dispatch_batches`, `recommendations`, `cv_inspections`, `supervisor_audit_logs`) enforced at repository/dependency layer.
  - Per-tenant ML model cache key `(tenant_id, db_url, record_count)` so Customer A's RTO/pincode priors never leak into Customer B.
  - Configurable `TenantPolicy` thresholds: `heavy_weight_kg` (default `15.0`), `max_hold_days` (default `5`), `sla_grace_days` (default `1`), `rto_decision_threshold`, `early_prob_cutoff` (`0.70`), and segment weekday defaults.
- **Target `P3` Multi-Hub Design (Within One Tenant):**
  - Operators and `ServiceApiKey` credentials carry optional `allowed_hub_ids` (`["HUB-BLR-01"]` or `["*"]` for tenant admins).
  - Queue listings, hub congestion capacity (`max_capacity_units`), batch creation, and `/scorecard` support `?hub_id=...` slicing within the authenticated tenant.

---

## 4. Three-Layer Intelligence Engine Design

```mermaid
flowchart LR
    I["Inputs: Sheet (.xlsx/.csv) / API JSON / Dock Photo / Customer Response"] --> S1
    subgraph Orchestrator ["Decision Orchestration Core (_evaluate_shipment_core)"]
      S1["Stage 1: Hard Constraints (Held, CV Damage, SLA/Aging, Missing MPS Pieces)"] --> S2
      S2["Stage 2: Customer Schedule & Heavy/Early Policy (B2C/B2B/B2BC/B2BR/B2BRC)"] --> S3
      S3["Stage 3: Hybrid ML Risk Gate (Availability Prob + Zero-Leak RTO Tier + COD)"]
    end
    S3 --> O["Action: DISPATCH_TODAY | HOLD_EARLY | HOLD_WEEKEND_B2B | CONFIRM_CUSTOMER | RESOLVE_PIECES | INSPECT_DAMAGE | ESCALATE_AGING"]
    O --> E["Feedback Loop: /integrations/v1/outcomes + /advanced/cv/.../verify -> /evaluation/scorecard"]
```

| Layer | Purpose | Implemented Components |
|---|---|---|
| **1 · Prediction Intelligence** | Estimate single-attempt success, shipment-level RTO, and visual parcel defect risk | • Availability LR + Linear SHAP ([ml_predictor.py](file:///d:/smartlm/backend/app/services/ml_predictor.py))<br>• Chronological RTO LR + `F-beta` threshold ([rto_predictor.py](file:///d:/smartlm/backend/app/services/rto_predictor.py))<br>• Pure-Python PNG/JPEG Vision LR + `F-1.5` FNR threshold ([damage_cv.py](file:///d:/smartlm/backend/app/services/damage_cv.py)) |
| **2 · Operational Intelligence** | Guard physical parcel completeness, SLA headroom, and hub dock congestion | • MPS piece scan & anomaly gates ([dispatch.py](file:///d:/smartlm/backend/app/services/dispatch.py))<br>• Aging/SLA tiers ([aging.py](file:///d:/smartlm/backend/app/services/aging.py))<br>• Congestion & 7D forecast ([advanced_intel.py](file:///d:/smartlm/backend/app/services/advanced_intel.py)) |
| **3 · Decision Orchestration & Scorecard** | Produce one auditable action without letting ML override hard constraints; verify against baselines | • Unified `_evaluate_shipment_core` (`rule` vs `hybrid`)<br>• 6-area Scorecard & Workstream A–D Audit ([outcome_evaluation.py](file:///d:/smartlm/backend/app/services/outcome_evaluation.py)) |

---

## 5. Integration Standards (Carrier-Independent)

### 5.1 Canonical Normalized Ingestion Schema
Any carrier export (Delhivery 117-col CSV, custom `.xlsx` workbook, or REST JSON payload) normalizes into SmartLM's core intelligence fields:

| Domain | Canonical Required / Optional Fields | Alias Examples Supported (`delhivery_csv.py`) |
|---|---|---|
| **Identity** | `master_awb` *(required)*, `waybill`, `order_id`, `batch_id` | `AWB`, `Waybill`, `Tracking ID`, `Master AWB`, `Dispatch Num` |
| **Dates & SLA** | `hub_arrival_date`, `promised_date`, `sla_deadline` | `Incoming date`, `EDD`, `Promise Date`, `Internal Promise`, `SLA` + Excel serials |
| **Customer & Schedule** | `customer_name`, `customer_type` (`B2C`/`B2B`/`B2BC`/`B2BR`/`B2BRC`), `pincode`, `receiving_days`, `accepts_early_delivery` | `Client`, `Consignee`, `Segment`, `Type`, `PIN`, `Zip` |
| **Parcel & Payment** | `payment_mode` (`prepaid`/`cod`), `cod_amount`, `weight_kg`, `expected_box_count`, `shipment_type` | `Payment Type`, `COD`, `Weight (kg)`, `Boxes`, `MPS Count` |
| **Telemetry & CV** | `prior_attempts[]`, `scanned_box_count`, `cv_condition_grade` / image bytes (`PNG` / baseline `JPEG`) | `Attempt Count`, `Current Status`, `/advanced/cv/inspect` |

### 5.2 API Contracts & Security Roadmap (`P2.1 → P2.3`)
- **Implemented APIs:**
  - `POST /integrations/sheets/import`, `GET /integrations/sheets/template.xlsx`, `GET /integrations/sheets/decisions.{csv,xlsx}`, `/integrations/delhivery/*`
  - `POST /integrations/v1/evaluate` (`persist=false` stateless or `persist=true`)
  - `POST /integrations/v1/outcomes` (EOD `DELIVERED` / `RTO` / attempt feedback)
  - `POST /advanced/cv/inspect`, `POST /advanced/cv/inspections/{id}/verify`
- **Controlled Security Upgrades (Next Before External Exposure):**
  - `P2.1` **Production Config Guard:** Require non-placeholder `AUTH_SECRET_KEY` (`>= 32` chars) when `app_env=production`; gate demo user seeding.
  - `P2.2` **Machine Auth (`X-API-Key`):** SHA-256 hashed service keys, strict permission scopes (a scanner key cannot administer keys or override holds), expiration, revocation, rotation, and `apikey:` audit attribution.
  - `P2.3` **Customer Confirmation Links & Webhooks:** Signed, expiring, single-use tokens (`/contacts/confirm/{token}`) with **Accept early delivery / Keep promised date / Request alternate date**, plus HMAC-verified anti-replay webhook (`/integrations/v1/webhooks/customer-response`). Responses update SmartLM decision inputs—never auto-bypassing MPS, CV damage, or SLA constraints.

---

## 6. Deployment & Pricing Models *(Hypotheses to Validate)*

### 6.1 Deployment Options
1. **Self-Hosted Container Stack (`Implemented Blueprint`):** `docker-compose.yml` running PostgreSQL 16 + FastAPI/Uvicorn backend + Nginx static SPA (ideal for mid-sized/enterprise data residency). *(Verified in CI syntax check; requires healthy Docker/Linux host for live Postgres validation.)*
2. **Dedicated Single-Tenant Cloud Instance (`P2.1+`):** Managed FastAPI + Postgres deployment per enterprise pilot with dedicated `AUTH_SECRET_KEY`, `X-API-Key` credentials, and S3/blob image storage if full-res photos are retained.
3. **Multi-Tenant Shared API SaaS (`P3` Target):** Isolated `tenant_id` schemas/rows with self-serve `.xlsx` dashboard + tiered API throughput.

### 6.2 Conceptual Pricing Tiers *(Hypotheses — Not Validated Revenue Economics)*
| Tier | Target Customer | Access Pattern | Conceptual Billing Basis |
|---|---|---|---|
| **Starter / Ops Desk** | Small last-mile operators | Web console + manual `.xlsx`/`.csv` upload & decision export | Flat monthly workspace tier *(up to capped monthly shipments)* |
| **Growth / API** | Mid-sized couriers & e-commerce brands | Automated sheets + `/v1/evaluate` + `/v1/outcomes` + confirmation links (`P2.3`) | Base platform fee + per-evaluated-shipment volume tier |
| **Enterprise / Multi-Hub** | Large logistics networks | Custom SLA/segment rules, multi-hub RBAC, scoped keys, dedicated hosting | Annual per-hub license + custom integration/SLA support |

> Actual pricing and unit ROI must only be set after measuring pilot intervention costs (e.g., WhatsApp message cost + dock inspection effort) against verified reductions in failed attempts and preventable RTOs.

---

## 7. Pilot Strategy & Measurable Business Outcomes

SmartLM enters each customer pilot through four gated validation phases—**no phase claims operational savings unless outcome evidence proves it:**

### 7.1 Four-Stage Pilot Execution
1. **Phase 1 — Historical Data Audit (`Workstream A`):** Ingest 30–60 days of anonymized historical `.xlsx`/`.csv` exports (PII stripped). Verify field completeness (`promised_date`, `sla_deadline`, `weight_kg`, `pincode`, attempt outcomes) via `GET /evaluation/validation-report?source=external`.
2. **Phase 2 — Chronological Out-of-Sample Backtest (`Workstreams B & C`):** Run chronological 80/20 `RTO` and `Availability` evaluation plus labeled `PNG`/`JPEG` dock photo benchmarking (`live_dock_summary`). Gate criteria: verify Precision, Recall, Calibration, and CV **False-Negative Rate** cleanly beat the naive baseline before touching live freight.
3. **Phase 3 — Shadow Scoring (2 Weeks):** Score daily live manifests via `.xlsx` or `POST /integrations/v1/evaluate` (`persist=false` or shadow recommendations) without blocking routes; compare SmartLM recommendations vs actual operator choices and EOD outcomes (`/v1/outcomes`).
4. **Phase 4 — Gated Operational Intervention (2–4 Weeks):** Enable supervisor actioning on `HOLD_EARLY`, `HOLD_WEEKEND_B2B`, `CONFIRM_CUSTOMER`, `RESOLVE_PIECES`, `INSPECT_DAMAGE`, and `ESCALATE_AGING`, tracking Baseline vs SmartLM in `/scorecard`.

### 7.2 Core Pilot Success Metrics (Tracked in `/scorecard`)
| Intelligence Area | Metric Tracked | Honest Baseline Comparison |
|---|---|---|
| **01 · Premature Delivery** | Unconsented early dispatches intercepted | vs always dispatching on hub arrival |
| **02 · Customer Availability** | Failed-attempt Recall & dispatched attempt failure rate | vs unscheduled always-OFD dispatch |
| **03 · Preventable RTO** | Holdout RTO Precision, Recall, F1, ROC-AUC, feasible retry catches | vs `0` pre-OFD RTO screening |
| **04 · Parcel Damage** | Damage Precision, Recall, and **False-Negative Rate** (PNG + JPEG) | vs non-ML pixel heuristic & `0` auto Hard Holds |
| **05 · Multi-Piece Mismatch** | Incomplete MPS loads & foreign/excess box anomalies intercepted | vs master-AWB-only manifest dispatch |
| **06 · Aging & SLA Balance** | Risky naive holds avoided vs unnecessary holds prevented | vs blind hold / unprioritized FIFO aging |
