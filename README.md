# SmartLM AI — Phases 1–7 (Operational Integrity, Intelligence & Delhivery CSV)

Synthetic-data last-mile logistics decision-support prototype. Not a shipment tracker and
not integrated with any real logistics provider.

## Included Across All 7 Phases
- **Phase 1 — Foundation**: FastAPI, SQLAlchemy 2.0, Pydantic v2, `SMARTLM_TODAY` clock abstraction,
  SQLite default (PostgreSQL-compatible models), consistent synthetic generator, and React 18 /
  TypeScript strict / Vite / Tailwind / Recharts UI with **Light & Dark Mode** switch.
- **Phase 2 — Operational Integrity**:
  1. Master AWB and child-piece management (`/shipments`, `/shipments/{id}/pieces`, `/expected-boxes`)
  2. Dispatch batch management (`/batches`, `/batches/{id}/assign`)
  3. Missing, duplicate, excess, and foreign barcode detection (`/batches/{id}/scan`, `/scans/{scan_id}/resolve`)
  4. Dispatch closure validation (`/batches/{id}/validate`, `/batches/{id}/close`)
  5. Hard Hold and Authorized Split Dispatch (`/hard-hold`, `/release-hold`, `/split-dispatch`)
  6. Backend-enforced shipment state transitions (`/transition` and centralized `state_machine.py`)
  7. Supervisor audit foundation (`/audit-logs` and `supervisor_audit_logs`)
- **Phase 3 — Customer Availability Intelligence**: Persona-aware WhatsApp / IVR / SMS outreach
  simulator and receiving-day preference enforcement (`/contacts`, `/contacts/simulate`, `/contacts/simulate-batch`)
- **Phase 4 — Shipment Aging Intelligence**: Deterministic SLA pressure tiers, hold headroom,
  and priority ranking (`/aging/queue`)
- **Phase 5 — Intelligent Decision Engine**: Hybrid readiness score, urgency, dispatch actions,
  explainable reason codes, and audited accept/override workflow (`/recommendations/*`)
- **Phase 6 — Machine Learning & SHAP**: Pure-Python Logistic Regression delivery predictor,
  AUC/Brier/calibration evaluation, and exact per-shipment Linear SHAP explanations (`/analytics/overview`, `/analytics/train`, `/analytics/shap/{id}`)
- **Phase 7 — Advanced Intelligence**: Modeled hub congestion optimizer, 7-day inbound/capacity
  forecasting, and prototype CV box/label inspection (`/advanced/overview`, `/advanced/cv/inspect`)
- **Delhivery 117-Column CSV/TSV Sync**: MPS grouping & upsert (`/integrations/delhivery/import`, `/integrations/delhivery/export`)
- **Production Hardening**:
  - **RBAC Token Auth (`/auth/login`, `/auth/me`, `/auth/users`)**: Signed bearer tokens & scrypt-hashed accounts replacing spoofable actor inputs (`admin.ops / admin123`, `supervisor.ops / supervisor123`, `scanner.dock / scanner123`).
  - **Printable PDF Run-Sheets & 4x6 Parcel Labels**: Dispatch manifests grouped by `Rider` & `Bag seal no` (`/batches/{id}/manifest.pdf`) and vector-barcode shipping labels (`/batches/{id}/labels.pdf`, `/shipments/{id}/label.pdf`).
  - **Docker Compose + GitHub Actions CI**: Containerized PostgreSQL 16 + FastAPI + Nginx SPA stack (`docker compose up --build`) and automated `pytest` + `npm run build` CI workflow (`.github/workflows/ci.yml`).

## Quick Start with Docker Compose (PostgreSQL + Backend + Frontend)
```bat
cd /d d:\smartlm
docker compose up --build
```
- Frontend: http://localhost:3000 (auto-proxies `/api/*` to FastAPI)
- Backend API Docs: http://localhost:8000/docs

## Run backend locally (Command Prompt / `cmd.exe`, Python 3.10+)
```bat
cd /d d:\smartlm\backend
py -3.10 -m venv .venv
call .venv\Scripts\activate.bat
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload
```
API: http://127.0.0.1:8000/docs

Optional commands from `d:\smartlm\backend` (with `.venv` active):
- Regenerate demo database: `python -m scripts.generate_data`
- Run smoke & Phase 2 tests: `python -m pytest -q`

## Run frontend (second Command Prompt window)
```bat
cd /d d:\smartlm\frontend
npm install
copy .env.example .env
npm run dev
```
UI: http://localhost:5173

Default reproducible business date: Saturday, 2025-08-09.
All records are synthetic.
