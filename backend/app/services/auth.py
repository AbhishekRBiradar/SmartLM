import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Callable, Literal
from uuid import uuid4
from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session
from app.config import settings
from app.database import get_db
from app.models import ServiceApiKey, User
from app.services.api_keys import authenticate_service_api_key, format_api_key_actor

VALID_ROLES = {"admin", "supervisor", "scanner"}

_SCRYPT_N = 4096
_SCRYPT_R = 8
_SCRYPT_P = 1

_bearer = HTTPBearer(auto_error=False)
_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


@dataclass(frozen=True)
class AuthPrincipal:
    """Unified authenticated principal representing either an RBAC user or a scoped service API key."""

    kind: Literal["user", "api_key"]
    actor_label: str
    role: str | None = None
    scopes: frozenset[str] = frozenset()
    user: User | None = None
    api_key: ServiceApiKey | None = None

_DEFAULT_USERS: tuple[tuple[str, str, str, str, str], ...] = (
    ("USR-ADMIN-01", "admin.ops", "Hub Operations Admin", "admin", "admin123"),
    ("USR-SUP-01", "supervisor.ops", "Shift Dispatch Supervisor", "supervisor", "supervisor123"),
    ("USR-SCAN-01", "scanner.dock", "Dock Barcode Scanner", "scanner", "scanner123"),
)
_PREHASHED_DEFAULTS: dict[str, str] = {}


def hash_password(password: str, *, salt: str | None = None) -> str:
    """Hash a plaintext password using stdlib scrypt with per-user salt."""
    salt_hex = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=bytes.fromhex(salt_hex),
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=32,
    )
    return f"scrypt${salt_hex}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored scrypt hash in constant time."""
    try:
        scheme, salt_hex, expected_hex = stored_hash.split("$", 2)
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    candidate = hash_password(password, salt=salt_hex)
    return hmac.compare_digest(candidate, stored_hash)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def create_access_token(user: User, *, ttl_minutes: int | None = None) -> tuple[str, int]:
    """Create an HMAC-SHA256 signed JWT-style bearer token."""
    ttl = ttl_minutes or settings.auth_token_ttl_minutes
    now_ts = int(time.time())
    exp_ts = now_ts + ttl * 60
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    payload = _b64url_encode(
        json.dumps(
            {
                "sub": user.user_id,
                "username": user.username,
                "full_name": user.full_name,
                "role": user.role,
                "iat": now_ts,
                "exp": exp_ts,
            },
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(settings.effective_auth_secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url_encode(sig)}", ttl * 60


def decode_access_token(token: str) -> dict:
    """Validate token signature and expiration and return decoded claims."""
    parts = token.split(".")
    if len(parts) != 3:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Malformed bearer token")
    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(settings.effective_auth_secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    try:
        actual_sig = _b64url_decode(sig_b64)
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token encoding")

    if not hmac.compare_digest(actual_sig, expected_sig):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token signature")
    if int(payload.get("exp", 0)) < int(time.time()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session token expired")
    return payload


def authenticate_user(db: Session, username: str, password: str) -> User:
    """Authenticate an active user by username and password."""
    clean_user = (username or "").strip().lower()
    user = db.query(User).filter(User.username == clean_user).first()
    if not user or not verify_password(password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User account is disabled")
    return user


def create_user(
    db: Session,
    *,
    username: str,
    full_name: str,
    role: str,
    password: str,
) -> User:
    """Create a new RBAC user account."""
    clean_username = username.strip().lower()
    clean_role = role.strip().lower()
    if clean_role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"Role must be one of {sorted(VALID_ROLES)}")
    if db.query(User).filter(User.username == clean_username).first():
        raise HTTPException(status_code=409, detail=f"Username '{clean_username}' already exists")
    u = User(
        user_id=f"USR-{uuid4().hex[:8].upper()}",
        username=clean_username,
        full_name=full_name.strip(),
        role=clean_role,
        password_hash=hash_password(password),
        is_active=True,
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def ensure_default_users(db: Session) -> None:
    """Idempotently create default demo accounts only when demo user seeding is enabled."""
    if not settings.demo_users_enabled:
        return
    existing = {u.username for u in db.query(User.username).all()}
    added = False
    for user_id, username, full_name, role, raw_pw in _DEFAULT_USERS:
        if username in existing:
            continue
        if username not in _PREHASHED_DEFAULTS:
            _PREHASHED_DEFAULTS[username] = hash_password(raw_pw)
        db.add(
            User(
                user_id=user_id,
                username=username,
                full_name=full_name,
                role=role,
                password_hash=_PREHASHED_DEFAULTS[username],
                is_active=True,
            )
        )
        added = True
    if added:
        db.commit()


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Security(_bearer),
    x_api_key: str | None = Security(_api_key_header),
    db: Session = Depends(get_db),
) -> User:
    """FastAPI dependency returning the authenticated active human user (rejects service API keys)."""
    if credentials and credentials.scheme.lower() == "bearer":
        claims = decode_access_token(credentials.credentials)
        user = db.query(User).filter(User.user_id == claims.get("sub")).first()
        if not user or not user.is_active:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authenticated user not found or inactive")
        return user

    if x_api_key:
        endpoint = f"{request.method} {request.url.path}"
        authenticate_service_api_key(db, x_api_key, endpoint=endpoint)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operator Bearer authentication required; service API keys cannot access this endpoint",
        )

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required (missing Bearer token)",
        headers={"WWW-Authenticate": "Bearer"},
    )


def require_roles(*allowed_roles: str) -> Callable[..., User]:
    """FastAPI dependency enforcing human RBAC role authorization."""
    allowed = {r.lower() for r in allowed_roles}

    def _checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role.lower() not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{current_user.role}' cannot perform this action (requires {', '.join(sorted(allowed))})",
            )
        return current_user

    return _checker


def require_principal(
    *,
    allowed_roles: tuple[str, ...] = ("scanner", "supervisor", "admin"),
    allowed_scopes: tuple[str, ...] = (),
) -> Callable[..., AuthPrincipal]:
    """Allow either RBAC Bearer authentication OR scoped X-API-Key machine authentication."""
    role_set = {r.lower() for r in allowed_roles}
    scope_set = {s.lower() for s in allowed_scopes}

    def _checker(
        request: Request,
        credentials: HTTPAuthorizationCredentials | None = Security(_bearer),
        x_api_key: str | None = Security(_api_key_header),
        db: Session = Depends(get_db),
    ) -> AuthPrincipal:
        if credentials and credentials.scheme.lower() == "bearer":
            claims = decode_access_token(credentials.credentials)
            user = db.query(User).filter(User.user_id == claims.get("sub")).first()
            if not user or not user.is_active:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Authenticated user not found or inactive",
                )
            if role_set and user.role.lower() not in role_set:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Role '{user.role}' cannot perform this action (requires {', '.join(sorted(role_set))})",
                )
            return AuthPrincipal(
                kind="user",
                actor_label=user.username,
                role=user.role.lower(),
                user=user,
            )

        if x_api_key:
            endpoint = f"{request.method} {request.url.path}"
            key_row = authenticate_service_api_key(db, x_api_key, endpoint=endpoint)
            if not scope_set:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Service API keys are not permitted on this endpoint",
                )
            granted_scopes = {str(s).strip().lower() for s in (key_row.scopes or [])}
            if not (granted_scopes & scope_set):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Service API key lacks required scope (requires one of: {', '.join(sorted(scope_set))})",
                )
            return AuthPrincipal(
                kind="api_key",
                actor_label=format_api_key_actor(key_row),
                scopes=frozenset(granted_scopes),
                api_key=key_row,
            )

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required (Bearer token or X-API-Key)",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return _checker
