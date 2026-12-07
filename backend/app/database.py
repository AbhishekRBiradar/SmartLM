from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from app.config import settings
from app.models import Base

connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, connect_args=connect_args, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

# (col_name, sqlite_col_type, postgres_col_type)
_COLUMN_MIGRATIONS: dict[str, list[tuple[str, str, str]]] = {
    "customers": [
        ("sunday_delivery_allowed", "BOOLEAN", "BOOLEAN"),
        ("accepts_heavy_deliveries", "BOOLEAN DEFAULT 1", "BOOLEAN DEFAULT TRUE"),
    ],
    "shipments": [
        ("hold_reason", "TEXT", "TEXT"),
        ("split_authorized", "BOOLEAN DEFAULT 0", "BOOLEAN DEFAULT FALSE"),
        ("split_reason", "TEXT", "TEXT"),
        ("split_authorized_by", "VARCHAR(120)", "VARCHAR(120)"),
        ("split_dispatched_boxes", "INTEGER", "INTEGER"),
        ("external_source", "VARCHAR(32)", "VARCHAR(32)"),
        ("external_payload", "JSON", "JSONB"),
        ("assigned_rider", "VARCHAR(36)", "VARCHAR(36)"),
        ("bag_seal_no", "VARCHAR(64)", "VARCHAR(64)"),
        ("carrier_code", "VARCHAR(32) DEFAULT 'generic'", "VARCHAR(32) DEFAULT 'generic'"),
        ("current_hub_id", "VARCHAR(64) DEFAULT 'HUB-BLR-01'", "VARCHAR(64) DEFAULT 'HUB-BLR-01'"),
        ("requested_address", "TEXT", "TEXT"),
        ("requested_pincode", "VARCHAR(12)", "VARCHAR(12)"),
        ("address_change_status", "VARCHAR(24) DEFAULT 'none'", "VARCHAR(24) DEFAULT 'none'"),
    ],
    "dispatch_batches": [
        ("default_rider_id", "VARCHAR(36)", "VARCHAR(36)"),
        ("bag_seal_no", "VARCHAR(64)", "VARCHAR(64)"),
        ("vehicle_type", "VARCHAR(32) DEFAULT 'delivery_van'", "VARCHAR(32) DEFAULT 'delivery_van'"),
        ("max_weight_kg", "FLOAT DEFAULT 500.0", "DOUBLE PRECISION DEFAULT 500.0"),
        ("max_volume_units", "INTEGER DEFAULT 45", "INTEGER DEFAULT 45"),
    ],
    "shipment_pieces": [
        ("current_warehouse", "VARCHAR(64)", "VARCHAR(64)"),
        ("external_payload", "JSON", "JSONB"),
    ],
    "box_scans": [
        ("scan_outcome", "VARCHAR(24) DEFAULT 'matched'", "VARCHAR(24) DEFAULT 'matched'"),
        ("anomaly_note", "TEXT", "TEXT"),
        ("scanned_by", "VARCHAR(120)", "VARCHAR(120)"),
        ("resolved", "BOOLEAN DEFAULT 0", "BOOLEAN DEFAULT FALSE"),
        ("resolved_by", "VARCHAR(120)", "VARCHAR(120)"),
        ("resolved_reason", "TEXT", "TEXT"),
    ],
    "supervisor_audit_logs": [
        ("from_state", "VARCHAR(30)", "VARCHAR(30)"),
        ("to_state", "VARCHAR(30)", "VARCHAR(30)"),
        ("details", "JSON", "JSONB"),
    ],
    "recommendations": [
        ("status", "VARCHAR(16) DEFAULT 'pending'", "VARCHAR(16) DEFAULT 'pending'"),
        ("acted_by", "VARCHAR(120)", "VARCHAR(120)"),
        ("rto_probability", "FLOAT", "DOUBLE PRECISION"),
        ("rto_risk_tier", "VARCHAR(16)", "VARCHAR(16)"),
        ("decision_summary", "TEXT", "TEXT"),
        ("evidence", "JSON", "JSONB"),
    ],
    "cv_inspections": [
        ("analysis_mode", "VARCHAR(32) DEFAULT 'pixel_baseline'", "VARCHAR(32) DEFAULT 'pixel_baseline'"),
        ("damage_probability", "FLOAT", "DOUBLE PRECISION"),
        ("pixel_features", "JSON", "JSONB"),
        ("verified_damaged", "BOOLEAN", "BOOLEAN"),
        ("verified_by", "VARCHAR(120)", "VARCHAR(120)"),
        ("verified_at", "DATETIME", "TIMESTAMP"),
    ],
}


def init_db(target_engine=engine) -> None:
    """Create tables, apply idempotent column migrations (SQLite & PostgreSQL), and seed default RBAC users."""
    from app.services.auth import ensure_default_users

    Base.metadata.create_all(bind=target_engine)
    dialect = target_engine.dialect.name
    if dialect == "sqlite":
        with target_engine.begin() as conn:
            for table, columns in _COLUMN_MIGRATIONS.items():
                existing = {
                    row[1]
                    for row in conn.execute(text(f"PRAGMA table_info({table})")).fetchall()
                }
                for col_name, sqlite_type, _ in columns:
                    if col_name not in existing:
                        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_name} {sqlite_type}"))
    elif dialect == "postgresql":
        with target_engine.begin() as conn:
            for table, columns in _COLUMN_MIGRATIONS.items():
                for col_name, _, pg_type in columns:
                    conn.execute(
                        text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col_name} {pg_type}")
                    )

    TargetSession = sessionmaker(bind=target_engine, autoflush=False, autocommit=False, future=True)
    with TargetSession() as db:
        ensure_default_users(db)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
