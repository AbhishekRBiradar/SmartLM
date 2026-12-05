from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import User
from app.schemas import (
    CreateApiKeyRequest,
    CreateUserRequest,
    LoginRequest,
    RevokeApiKeyRequest,
    RotateApiKeyRequest,
    ServiceApiKeyOut,
    ServiceApiKeySecretOut,
    TokenOut,
    UserOut,
)
from app.services.api_keys import (
    VALID_API_SCOPES,
    create_service_api_key,
    list_service_api_keys,
    revoke_service_api_key,
    rotate_service_api_key,
)
from app.services.auth import (
    authenticate_user,
    create_access_token,
    create_user,
    get_current_user,
    require_roles,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _serialize_api_key_secret(key_row, raw_key: str) -> dict:
    return {
        "key_id": key_row.key_id,
        "name": key_row.name,
        "key_prefix": key_row.key_prefix,
        "scopes": list(key_row.scopes or []),
        "is_active": key_row.is_active,
        "created_by": key_row.created_by,
        "created_at": key_row.created_at,
        "expires_at": key_row.expires_at,
        "revoked_at": key_row.revoked_at,
        "revoked_by": key_row.revoked_by,
        "revoke_reason": key_row.revoke_reason,
        "rotated_from_key_id": key_row.rotated_from_key_id,
        "last_used_at": key_row.last_used_at,
        "last_used_endpoint": key_row.last_used_endpoint,
        "api_key": raw_key,
        "warning": "Store this API key securely now; raw keys are never stored or retrievable later.",
    }


@router.post("/login", response_model=TokenOut)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = authenticate_user(db, payload.username, payload.password)
    token, expires_in = create_access_token(user)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "user": user,
    }


@router.get("/me", response_model=UserOut)
def get_me(current_user: User = Depends(get_current_user)):
    return current_user


@router.get("/users", response_model=list[UserOut])
def list_users(
    _: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    return db.query(User).order_by(User.role.asc(), User.username.asc()).all()


@router.post("/users", response_model=UserOut, status_code=201)
def create_rbac_user(
    payload: CreateUserRequest,
    _: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    return create_user(
        db,
        username=payload.username,
        full_name=payload.full_name,
        role=payload.role,
        password=payload.password,
    )


@router.get("/api-keys/scopes")
def get_valid_api_scopes(_: User = Depends(require_roles("admin"))):
    return {"scopes": sorted(VALID_API_SCOPES)}


@router.get("/api-keys", response_model=list[ServiceApiKeyOut])
def get_api_keys(
    _: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    return list_service_api_keys(db)


@router.post("/api-keys", response_model=ServiceApiKeySecretOut, status_code=201)
def create_api_key(
    payload: CreateApiKeyRequest,
    response: Response,
    current_user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"
    key_row, raw_key = create_service_api_key(
        db,
        name=payload.name,
        scopes=payload.scopes,
        created_by=current_user.username,
        expires_in_days=payload.expires_in_days,
        expires_at=payload.expires_at,
    )
    return _serialize_api_key_secret(key_row, raw_key)


@router.post("/api-keys/{key_id}/revoke", response_model=ServiceApiKeyOut)
def revoke_api_key(
    key_id: str,
    payload: RevokeApiKeyRequest | None = None,
    current_user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    return revoke_service_api_key(
        db,
        key_id=key_id,
        actor=current_user.username,
        reason=payload.reason if payload else None,
    )


@router.post("/api-keys/{key_id}/rotate", response_model=ServiceApiKeySecretOut)
def rotate_api_key(
    key_id: str,
    response: Response,
    payload: RotateApiKeyRequest | None = None,
    current_user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"
    key_row, raw_key = rotate_service_api_key(
        db,
        key_id=key_id,
        actor=current_user.username,
        expires_in_days=payload.expires_in_days if payload else 90,
        grace_hours=payload.grace_hours if payload else 0,
    )
    return _serialize_api_key_secret(key_row, raw_key)
