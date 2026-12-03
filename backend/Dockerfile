FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN cat <<'EOF' > /app/docker-entrypoint.sh
#!/bin/sh
set -e
python - <<'PY'
from app.database import SessionLocal, init_db
from app.models import Shipment
from scripts.generate_data import generate

init_db()
with SessionLocal() as db:
    has_data = db.query(Shipment.shipment_id).first() is not None
if not has_data:
    print("Database is empty; generating synthetic SmartLM dataset...")
    generate()
PY
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
EOF
RUN chmod +x /app/docker-entrypoint.sh

EXPOSE 8000
CMD ["/app/docker-entrypoint.sh"]
