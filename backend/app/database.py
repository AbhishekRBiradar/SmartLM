from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from app.config import settings
from app.models import Base

connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, connect_args=connect_args, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

_SQLITE_MIGRATIONS: dict[str, list[tuple[str, str]]] = {
    "shipments": [
        ("hold_reason", "TEXT"),
        ("split_authorized", "BOOLEAN DEFAULT 0"),
        ("split_reason", "TEXT"),
        ("split_authorized_by", "VARCHAR(120)"),
        ("split_dispatched_boxes", "INTEGER"),
        ("external_source", "VARCHAR(32)"),
        ("external_payload", "JSON"),
    ],
    "shipment_pieces": [
        ("external_payload", "JSON"),
    ],
    "box_scans": [
        ("scan_outcome", "VARCHAR(24) DEFAULT 'matched'"),
        ("anomaly_note", "TEXT"),
        ("scanned_by", "VARCHAR(120)"),
        ("resolved", "BOOLEAN DEFAULT 0"),
        ("resolved_by", "VARCHAR(120)"),
        ("resolved_reason", "TEXT"),
    ],
    "supervisor_audit_logs": [
        ("from_state", "VARCHAR(30)"),
        ("to_state", "VARCHAR(30)"),
        ("details", "JSON"),
    ],
    "recommendations": [
        ("status", "VARCHAR(16) DEFAULT 'pending'"),
        ("acted_by", "VARCHAR(120)"),
    ],
}


def init_db(target_engine=engine) -> None:
    """Create tables and apply idempotent column additions for existing SQLite databases."""
    Base.metadata.create_all(bind=target_engine)
    if target_engine.dialect.name != "sqlite":
        return
    with target_engine.begin() as conn:
        for table, columns in _SQLITE_MIGRATIONS.items():
            existing = {
                row[1]
                for row in conn.execute(text(f"PRAGMA table_info({table})")).fetchall()
            }
            for col_name, col_type in columns:
                if col_name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_type}"))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
