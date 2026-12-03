# SmartLM AI — Phases 1–3 (Operational Integrity, Intelligence & Delhivery CSV)

Synthetic-data last-mile logistics decision-support prototype. Not a shipment tracker and
not integrated with any real logistics provider.

## Included
- **Phase 1 (Foundation)**: FastAPI, SQLAlchemy 2.0, Pydantic v2, centralized settings and
  `SMARTLM_TODAY` clock abstraction, SQLite default (PostgreSQL-compatible models),
  reproducible persona-based synthetic generator, shipment & dashboard APIs, and React 18 /
  TypeScript strict / Vite / Tailwind / Recharts UI.
- **Phase 2 (Operational Integrity)**:
  1. Master AWB and child-piece management (`/shipments`, `/shipments/{id}/pieces`, `/expected-boxes`)
  2. Dispatch batch management (`/batches`, `/batches/{id}/assign`)
  3. Missing, duplicate, excess, and foreign barcode detection (`/batches/{id}/scan`, `/scans/{scan_id}/resolve`)
  4. Dispatch closure validation (`/batches/{id}/validate`, `/batches/{id}/close`)
  5. Hard Hold and Authorized Split Dispatch (`/hard-hold`, `/release-hold`, `/split-dispatch`)
  6. Backend-enforced shipment state transitions (`/transition` and centralized `state_machine.py`)
  7. Supervisor audit foundation (`/audit-logs` and `supervisor_audit_logs`)
- **Phase 3+ (Decision Engine, ML, Customer Simulation & Delhivery CSV)**:
  - Pure-Python Logistic Regression delivery probability model trained on historical attempts (`/analytics/overview`, `/analytics/train`)
  - Hybrid ML + rule Decision Engine recommendations with accept/override audit tracking (`/recommendations`, `/recommendations/generate`, `/recommendations/{id}/apply`)
  - Persona-aware WhatsApp / IVR / SMS customer confirmation & reschedule simulator (`/contacts`, `/contacts/simulate`, `/contacts/simulate-batch`)
  - Delhivery 117-column CSV/TSV import & export with MPS `Master waybill number` + `Waybill` upsert (`/integrations/delhivery/import`, `/integrations/delhivery/export`)
  - Interactive Freight Command 3-column UI (`Ctrl+K` palette, Recharts telemetry, floating toasts, right-hand load inspector)

## Run backend (Command Prompt / `cmd.exe`, Python 3.10+)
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
