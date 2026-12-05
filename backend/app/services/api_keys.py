"""Scoped machine-to-machine service API key generation, verification, revocation, and rotation."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config import settings
from app.models import ServiceApiKey
from app.services.audit import record_audit

VALID_API_SCOPES: frozenset[str] = frozenset(
    {
        "evaluate:read",
        "evaluate:write",
        "sheets:import",
        "outcomes:write",
        "dock:scan",
        "shipments:read",
        "confirmations:write",
    }
)


def utc_now_naive() -> datetime:
    """Return current UTC timestamp with tzinfo stripped for consistent SQLite/PostgreSQL comparison."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def normalize_utc_naive(dt: datetime | None) -> datetime | None:
    """Convert an optional aware or naive datetime into naive UTC."""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def hash_api_key(raw_key: str) -> str:
    """Return the irreversible SHA-256 hex digest of a raw service API key."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def format_api_key_actor(key_row: ServiceApiKey) -> str:
    """Build a bounded, non-secret audit actor identifier for a service key."""
    return f"apikey:{key_row.key_id}:{key_row.key_prefix}"[:120]


def normalize_scopes(scopes: list[str]) -> list[str]:
    """Validate and deduplicate requested API key scopes."""
    cleaned = sorted({(s or "").strip().lower() for s in scopes if (s or "").strip()})
    if not cleaned:
        raise HTTPException(status_code=400, detail="At least one valid API scope is required")
    invalid = [s for s in cleaned if s not in VALID_API_SCOPES]
    if invalid:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid API scope(s): {', '.join(invalid)}. Valid scopes: {', '.join(sorted(VALID_API_SCOPES))}",
        )
    return cleaned


def _generate_raw_key() -> tuple[str, str, str]:
    env_tag = "live" if settings.is_production else "dev"
    raw_key = f"slm_{env_tag}_{secrets.token_urlsafe(32)}"
    key_prefix = raw_key[:16]
    key_hash = hash_api_key(raw_key)
    return raw_key, key_prefix, key_hash


def _resolve_expiry(
    *,
    now: datetime,
    expires_in_days: int | None,
    expires_at: datetime | None,
) -> datetime | None:
    if expires_at is not None:
        exp_dt = normalize_utc_naive(expires_at)
        if exp_dt is not None and exp_dt <= now:
            raise HTTPException(status_code=400, detail="expires_at must be in the future")
        return exp_dt
    if expires_in_days is not None:
        return now + timedelta(days=expires_in_days)
    return None


def create_service_api_key(
    db: Session,
    *,
    name: str,
    scopes: list[str],
    created_by: str,
    expires_in_days: int | None = 90,
    expires_at: datetime | None = None,
) -> tuple[ServiceApiKey, str]:
    """Create a hashed, scoped service API key and return (row, raw_key_once)."""
    clean_name = (name or "").strip()
    if len(clean_name) < 2:
        raise HTTPException(status_code=400, detail="API key name must be at least 2 characters")
    clean_scopes = normalize_scopes(scopes)
    now = utc_now_naive()
    resolved_expiry = _resolve_expiry(
        now=now,
        expires_in_days=expires_in_days,
        expires_at=expires_at,
    )
    raw_key, key_prefix, key_hash = _generate_raw_key()

    key_row = ServiceApiKey(
        key_id=f"KEY-{uuid4().hex[:10].upper()}",
        name=clean_name,
        key_prefix=key_prefix,
        key_hash=key_hash,
        scopes=clean_scopes,
        is_active=True,
        created_by=created_by,
        created_at=now,
        expires_at=resolved_expiry,
    )
    db.add(key_row)
    record_audit(
        db,
        actor=created_by,
        supervisor_action="API_KEY_CREATED",
        details={
            "key_id": key_row.key_id,
            "name": key_row.name,
            "key_prefix": key_row.key_prefix,
            "scopes": clean_scopes,
            "expires_at": resolved_expiry.isoformat() if resolved_expiry else None,
        },
    )
    db.commit()
    db.refresh(key_row)
    return key_row, raw_key


def list_service_api_keys(db: Session) -> list[ServiceApiKey]:
    """List service API keys (metadata only; hashes and raw secrets are never returned)."""
    return (
        db.query(ServiceApiKey)
        .order_by(ServiceApiKey.created_at.desc(), ServiceApiKey.key_id.asc())
        .all()
    )


def revoke_service_api_key(
    db: Session,
    *,
    key_id: str,
    actor: str,
    reason: str | None = None,
) -> ServiceApiKey:
    """Permanently revoke a service API key."""
    key_row = db.query(ServiceApiKey).filter(ServiceApiKey.key_id == key_id.strip().upper()).first()
    if not key_row:
        raise HTTPException(status_code=404, detail="Service API key not found")
    if not key_row.is_active or key_row.revoked_at is not None:
        raise HTTPException(status_code=409, detail="Service API key is already revoked")

    now = utc_now_naive()
    clean_reason = (reason or "Revoked by administrator").strip()
    key_row.is_active = False
    key_row.revoked_at = now
    key_row.revoked_by = actor
    key_row.revoke_reason = clean_reason

    record_audit(
        db,
        actor=actor,
        supervisor_action="API_KEY_REVOKED",
        override_reason=clean_reason,
        details={
            "key_id": key_row.key_id,
            "name": key_row.name,
            "key_prefix": key_row.key_prefix,
        },
    )
    db.commit()
    db.refresh(key_row)
    return key_row


def rotate_service_api_key(
    db: Session,
    *,
    key_id: str,
    actor: str,
    expires_in_days: int | None = 90,
    grace_hours: int = 0,
) -> tuple[ServiceApiKey, str]:
    """Rotate an active key: issue a replacement key and revoke or grace-expire the old key atomically."""
    old_key = db.query(ServiceApiKey).filter(ServiceApiKey.key_id == key_id.strip().upper()).first()
    if not old_key:
        raise HTTPException(status_code=404, detail="Service API key not found")
    if not old_key.is_active or old_key.revoked_at is not None:
        raise HTTPException(status_code=409, detail="Cannot rotate a revoked API key")

    now = utc_now_naive()
    if old_key.expires_at is not None and normalize_utc_naive(old_key.expires_at) <= now:
        raise HTTPException(status_code=409, detail="Cannot rotate an expired API key")

    raw_key, key_prefix, key_hash = _generate_raw_key()
    new_expiry = _resolve_expiry(now=now, expires_in_days=expires_in_days, expires_at=None)
    new_key = ServiceApiKey(
        key_id=f"KEY-{uuid4().hex[:10].upper()}",
        name=old_key.name,
        key_prefix=key_prefix,
        key_hash=key_hash,
        scopes=list(old_key.scopes or []),
        is_active=True,
        created_by=actor,
        created_at=now,
        expires_at=new_expiry,
        rotated_from_key_id=old_key.key_id,
    )
    db.add(new_key)

    if grace_hours == 0:
        old_key.is_active = False
        old_key.revoked_at = now
        old_key.revoked_by = actor
        old_key.revoke_reason = f"Rotated to {new_key.key_id}"
    else:
        grace_deadline = now + timedelta(hours=grace_hours)
        existing_exp = normalize_utc_naive(old_key.expires_at)
        old_key.expires_at = min(existing_exp, grace_deadline) if existing_exp else grace_deadline

    record_audit(
        db,
        actor=actor,
        supervisor_action="API_KEY_ROTATED",
        details={
            "old_key_id": old_key.key_id,
            "old_key_prefix": old_key.key_prefix,
            "new_key_id": new_key.key_id,
            "new_key_prefix": new_key.key_prefix,
            "scopes": new_key.scopes,
            "grace_hours": grace_hours,
        },
    )
    db.commit()
    db.refresh(new_key)
    return new_key, raw_key


def authenticate_service_api_key(
    db: Session,
    raw_key: str,
    *,
    endpoint: str | None = None,
) -> ServiceApiKey:
    """Verify X-API-Key against stored SHA-256 hash, active status, and expiration without logging secret material."""
    clean_key = (raw_key or "").strip()
    if not clean_key.startswith("slm_") or len(clean_key) < 24:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid service API key",
        )

    candidate_hash = hash_api_key(clean_key)
    key_row = db.query(ServiceApiKey).filter(ServiceApiKey.key_hash == candidate_hash).first()
    if not key_row or not hmac.compare_digest(candidate_hash, key_row.key_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid service API key",
        )
    if not key_row.is_active or key_row.revoked_at is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Service API key has been revoked",
        )

    now = utc_now_naive()
    if key_row.expires_at is not None and normalize_utc_naive(key_row.expires_at) <= now:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Service API key has expired",
        )

    key_row.last_used_at = now
    if endpoint:
        key_row.last_used_endpoint = endpoint[:120]
    db.commit()
    return key_row
