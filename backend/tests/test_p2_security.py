"""P2.1 tests: production secret enforcement, startup config validation, and demo seeding gating."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.database import get_db, init_db
from app.main import app
from app.models import User
from app.services import auth as auth_service


_VALID_PROD_SECRET = "K9$pL2mQ8!vX4zR7wN1cB6yH3tF5gJ0dP"


@pytest.fixture(autouse=True)
def _clean_security_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure host environment variables do not leak into Settings unit tests."""
    for key in (
        "APP_ENV",
        "AUTH_SECRET_KEY",
        "ALLOW_DEFAULT_DEMO_USERS",
        "CORS_ORIGINS",
        "AUTH_TOKEN_TTL_MINUTES",
        "MAX_HOLD_DAYS",
        "CONGESTION_THRESHOLD",
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.mark.parametrize("env_name", ["production", "prod", "staging"])
def test_production_requires_non_empty_auth_secret(env_name: str) -> None:
    with pytest.raises(RuntimeError, match="AUTH_SECRET_KEY environment variable is required"):
        Settings(_env_file=None, app_env=env_name, auth_secret_key=None)


def test_production_rejects_short_or_low_entropy_secrets() -> None:
    with pytest.raises(RuntimeError, match="at least 32 characters"):
        Settings(_env_file=None, app_env="production", auth_secret_key="too-short-secret-key-12345")

    with pytest.raises(RuntimeError, match=">= 12 distinct characters"):
        Settings(_env_file=None, app_env="production", auth_secret_key="a" * 40)


@pytest.mark.parametrize(
    "placeholder",
    [
        "smartlm-dev-signing-key-change-in-production",
        "smartlm-docker-signing-key-change-me",
        "changeme-9876543210-abcdef-ghijklmnop",
        "replace-with-random-secret-key-0123456789",
        "your-secret-key-0123456789-abcdefghij",
    ],
)
def test_production_rejects_placeholder_secrets(placeholder: str) -> None:
    with pytest.raises(RuntimeError, match="insecure placeholder value"):
        Settings(_env_file=None, app_env="production", auth_secret_key=placeholder)


def test_production_rejects_wildcard_cors() -> None:
    with pytest.raises(RuntimeError, match="Wildcard CORS origin"):
        Settings(
            _env_file=None,
            app_env="production",
            auth_secret_key=_VALID_PROD_SECRET,
            cors_origins="http://localhost:5173,*",
        )


def test_production_valid_settings_disables_demo_users_by_default() -> None:
    cfg = Settings(
        _env_file=None,
        app_env="production",
        auth_secret_key=_VALID_PROD_SECRET,
    )
    assert cfg.is_production is True
    assert cfg.demo_users_enabled is False
    assert cfg.effective_auth_secret == _VALID_PROD_SECRET


def test_invalid_app_env_and_bounds_raise_runtime_error() -> None:
    with pytest.raises(RuntimeError, match="Unsupported APP_ENV"):
        Settings(_env_file=None, app_env="qa")

    with pytest.raises(RuntimeError, match="AUTH_TOKEN_TTL_MINUTES"):
        Settings(_env_file=None, app_env="development", auth_token_ttl_minutes=0)

    with pytest.raises(RuntimeError, match="MAX_HOLD_DAYS"):
        Settings(_env_file=None, app_env="development", max_hold_days=0)

    with pytest.raises(RuntimeError, match="CONGESTION_THRESHOLD"):
        Settings(_env_file=None, app_env="development", congestion_threshold=1.5)


def test_development_generates_unique_ephemeral_secrets_and_respects_demo_override() -> None:
    s1 = Settings(_env_file=None, app_env="development")
    s2 = Settings(_env_file=None, app_env="development")
    s_no_demo = Settings(
        _env_file=None,
        app_env="development",
        allow_default_demo_users=False,
    )

    assert s1.is_production is False
    assert s1.demo_users_enabled is True
    assert s_no_demo.demo_users_enabled is False
    assert len(s1.effective_auth_secret) >= 32
    assert len(s2.effective_auth_secret) >= 32
    assert s1.effective_auth_secret != s2.effective_auth_secret
    assert "smartlm-dev-signing-key" not in s1.effective_auth_secret
    assert "smartlm-docker-signing-key" not in s1.effective_auth_secret


def test_demo_user_seeding_is_gated_by_settings_and_tokens_use_effective_secret(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "p2_security.db"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine, future=True)

    prod_cfg = Settings(
        _env_file=None,
        app_env="production",
        auth_secret_key=_VALID_PROD_SECRET,
    )
    monkeypatch.setattr(auth_service, "settings", prod_cfg)
    init_db(target_engine=engine)

    with TestingSession() as db:
        assert db.query(User).count() == 0

    dev_cfg = Settings(_env_file=None, app_env="development")
    monkeypatch.setattr(auth_service, "settings", dev_cfg)
    with TestingSession() as db:
        auth_service.ensure_default_users(db)
        usernames = {row[0] for row in db.query(User.username).all()}
        assert {"admin.ops", "supervisor.ops", "scanner.dock"}.issubset(usernames)
        admin_user = db.query(User).filter(User.username == "admin.ops").one()

    token, expires_in = auth_service.create_access_token(admin_user, ttl_minutes=15)
    assert expires_in == 900
    payload = auth_service.decode_access_token(token)
    assert payload["sub"] == admin_user.user_id
    assert payload["username"] == "admin.ops"
    assert payload["role"] == "admin"

    # Tokens signed under one secret fail signature validation under another secret
    other_dev_cfg = Settings(_env_file=None, app_env="development")
    monkeypatch.setattr(auth_service, "settings", other_dev_cfg)
    with pytest.raises(HTTPException) as exc_info:
        auth_service.decode_access_token(token)
    assert exc_info.value.status_code == 401

    monkeypatch.setattr(auth_service, "settings", dev_cfg)

    def _override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as client:
            resp = client.post(
                "/auth/login",
                json={"username": "admin.ops", "password": "admin123"},
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["user"]["username"] == "admin.ops"
            assert body["access_token"]

            me_resp = client.get(
                "/auth/me",
                headers={"Authorization": f"Bearer {body['access_token']}"},
            )
            assert me_resp.status_code == 200
            assert me_resp.json()["username"] == "admin.ops"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
