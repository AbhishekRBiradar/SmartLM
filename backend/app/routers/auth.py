from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import User
from app.schemas import CreateUserRequest, LoginRequest, TokenOut, UserOut
from app.services.auth import (
    authenticate_user,
    create_access_token,
    create_user,
    get_current_user,
    require_roles,
)

router = APIRouter(prefix="/auth", tags=["auth"])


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
