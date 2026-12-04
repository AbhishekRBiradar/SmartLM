# SmartLM AI — Last-Mile Logistics Intelligence Layer

SmartLM AI sits alongside existing logistics systems (TMS/WMS/carrier exports) to answer four operational questions before dispatch: **what is likely to go wrong, why it may happen, what action prevents it, and how SmartLM outperforms baseline dispatch.**

> Designed strictly as an intelligence & decision layer—not a standalone billing, warehouse, customer tracking, or rider payroll suite. Synthetic demo data is seeded out of the box, alongside `.xlsx` / `.csv` workbook ingestion and JSON APIs for real operational data.

---

## Six Intelligence Problem Areas

1. **01 · Premature Delivery Attempts** — Flags early hub arrivals (`hub_arrival < promised_date`), checks early-delivery consent (`yes`/`no`/`unknown`) and commercial receiving schedules (`B2C`, `B2B`, `B2BC`, `B2BR`, `B2BRC`), and prevents unconsented early drops.
2. **02 · Customer Availability Prediction** — Pure-Python L2 Logistic Regression trained on a chronological 80/20 split with train-only Empirical-Bayes customer/pincode priors (`ml_predictor.py`), Linear SHAP feature attribution, and configurable weekday/`sunday_delivery_allowed`/heavy-freight gates.
3. **03 · Preventable RTO Intelligence** — Dedicated shipment-level `DELIVERED` vs `RTO` chronological classifier using strictly pre-terminal attempts (`rto_predictor.py`), F-beta (`beta=1.25`) threshold calibration on training predictions, and pre-dispatch confirmation prompts for high-risk COD/refusal/address loads.
4. **04 · Shipment Damage Intelligence** — Pure-Python PNG scanline decoder (`damage_cv.py`) extracting RGB luminance/edge/stain/patch features, benchmarked against a non-ML pixel heuristic baseline with F-1.5 calibrated **False-Negative Rate** visibility and automatic `DAMAGED_HOLD` dock gates.
5. **05 · Multi-Piece Shipment (MPS) Integrity** — Child-piece completeness enforcement, foreign/excess barcode anomaly detection, batch closure blocking (`BATCH_CLOSURE_BLOCKED`), and audited supervisor split-dispatch authorization (`dispatch.py`).
6. **06 · Shipment Aging & SLA Balance** — Enforces `max_hold_days` ceiling and pre-breach `sla_deadline` protection (`recommendations.py`) so urgent/SLA-due-today shipments escalate or dispatch instead of sitting on blind holds.

---

## Measurable Outcome Scorecard (`/scorecard`)

`GET /evaluation/scorecard?mode=hybrid|rule` (`backend/app/services/outcome_evaluation.py` & `OutcomeScorecardPage.tsx`) evaluates SmartLM against a defined conventional *"attempt every arrival immediately / naive blind heuristic"* baseline across all 6 areas:
- Separates **Labeled Holdout Outcomes**, **Controlled PNG CV Benchmarks (Precision, Recall, False-Negative Rate)**, **Observed Hub & Audit Gates**, and **Counterfactual Policy Replay** cleanly—never presenting synthetic cost-saving multipliers as real-world operational ROI.

---

## Closed-Loop Integrations (`.xlsx` / `.csv` + Live REST API)

- **Excel (`.xlsx`) & Generic Carrier CSV/TSV Import (`POST /integrations/sheets/import`)**: Pure-Python OOXML parser (`xlsx_parser.py`, zero `openpyxl`/`pandas` dependency) supporting `sharedStrings`, sparse columns, Excel serial dates, and generic aliases (`AWB`, `Master AWB`, `Consignee`, `Promise Date`, `Weight (kg)`, `COD Amount`, `Boxes`, `Segment`), plus **117-column Delhivery CSV sync** (`/integrations/delhivery/import`, `/export`, `/columns`) and downloadable template (`GET /integrations/sheets/template.xlsx`).
- **Live External Decision API (`POST /integrations/v1/evaluate`)**: Evaluate batches of raw shipment telemetry in **stateless mode (`persist=false`)** or sync into the hub workspace (`persist=true` for supervisors/admins), returning `action`, `readiness_score`, `predicted_probability`, `rto_probability`, `hold_until`, `reason_codes`, and `evidence`.
- **Actionable Decision Sheet Export (`GET /integrations/sheets/decisions.xlsx` & `.csv`)**: Export SmartLM's evaluated pre-dispatch decisions back to external dispatch/TMS workflows.
- **Ground-Truth Outcome Feedback (`POST /integrations/v1/outcomes`)**: Ingest post-attempt courier outcomes (`success`, `customer_unavailable`, `refused`, `address_issue`, terminal `DELIVERED`/`RTO`) to update `/scorecard` metrics and ML retraining data.

---

## Security, Exports & Infrastructure

- **RBAC Token Authentication (`/auth/login`, `/auth/me`, `/auth/users`)**: Signed bearer tokens & `scrypt` hashed credentials:
  - `admin.ops` / `admin123` (`admin`)
  - `supervisor.ops` / `supervisor123` (`supervisor`)
  - `scanner.dock` / `scanner123` (`scanner`)
- **Zero-Dependency PDF Exports**: Dispatch run-sheets grouped by `(Rider, Bag seal no)` (`/batches/{id}/manifest.pdf`) and 4×6 vector barcode parcel labels (`/batches/{id}/labels.pdf`, `/shipments/{id}/label.pdf`).
- **Docker Compose + GitHub Actions CI**: PostgreSQL 16 + FastAPI + Nginx SPA stack (`docker-compose.yml`) and automated backend `pytest` (Python 3.10 & 3.11), frontend `tsc -b && vite build`, and Docker config validation (`.github/workflows/ci.yml`).

---

## Quick Start with Docker Compose (PostgreSQL 16 + Backend + Frontend)

```bat
cd /d d:\smartlm
docker compose up --build
```

- Frontend UI: http://localhost:3000 *(Nginx proxies `/api/*` to FastAPI)*
- Backend OpenAPI Docs: http://localhost:8000/docs

## Run Locally on Windows (`cmd.exe`)

### Backend (Python 3.10+)

```bat
cd /d d:\smartlm\backend
py -3.10 -m venv .venv
call .\.venv\Scripts\activate.bat
pip install -r requirements.txt
copy .env.example .env
python -m scripts.generate_data
uvicorn app.main:app --reload
```

Run backend test suite:

```bat
cd /d d:\smartlm\backend
call .\.venv\Scripts\activate.bat
python -m pytest -q
```

### Frontend (Node 20+)

```bat
cd /d d:\smartlm\frontend
npm install
copy .env.example .env
npm run dev
```

Production frontend build:

```bat
cd /d d:\smartlm\frontend
npm run build
```

Default reproducible demo business date: Saturday, `2025-08-09`.
