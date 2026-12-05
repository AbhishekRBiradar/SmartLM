import hashlib
import hmac
import secrets
from functools import lru_cache
from pydantic import PrivateAttr
from pydantic_settings import BaseSettings, SettingsConfigDict

_INSECURE_SECRET_MARKERS: tuple[str, ...] = (
    "smartlm-dev-signing-key",
    "smartlm-docker-signing-key",
    "change-in-production",
    "change-me",
    "changeme",
    "placeholder",
    "dev-secret",
    "replace-with",
    "your-secret",
    "example-secret",
)
_VALID_ENVS: frozenset[str] = frozenset({"development", "dev", "test", "testing", "staging", "production", "prod"})


class Settings(BaseSettings):
    app_name: str = "SmartLM AI"
    app_env: str = "development"
    database_url: str = "sqlite:///./smartlm.db"
    smartlm_today: str = "2025-08-09"
    random_seed: int = 42
    sla_grace_days: int = 1
    max_hold_days: int = 5
    congestion_threshold: float = 0.85
    cost_per_failed_attempt: int = 50
    synthetic_customer_count: int = 200
    synthetic_historical_shipments: int = 2000
    synthetic_active_shipments: int = 75
    auth_secret_key: str | None = None
    auth_token_ttl_minutes: int = 720
    allow_default_demo_users: bool | None = None
    webhook_signing_secret: str | None = None
    webhook_replay_window_seconds: int = 300
    confirmation_token_ttl_hours: int = 48
    public_base_url: str = ""
    cors_origins: str = (
        "http://localhost:5173,http://127.0.0.1:5173,"
        "http://localhost:3000,http://127.0.0.1:3000,http://localhost"
    )
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    _ephemeral_dev_secret: str = PrivateAttr(default="")

    def model_post_init(self, __context) -> None:
        self.validate_startup_configuration()

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() in {"production", "prod", "staging"}

    @property
    def demo_users_enabled(self) -> bool:
        if self.allow_default_demo_users is not None:
            return bool(self.allow_default_demo_users)
        return not self.is_production

    @property
    def effective_auth_secret(self) -> str:
        explicit = (self.auth_secret_key or "").strip()
        return explicit if explicit else self._ephemeral_dev_secret

    @property
    def confirmation_signing_key(self) -> bytes:
        return hmac.new(
            self.effective_auth_secret.encode("utf-8"),
            b"smartlm:customer-confirm:v1",
            hashlib.sha256,
        ).digest()

    @property
    def effective_webhook_secret(self) -> str:
        explicit = (self.webhook_signing_secret or "").strip()
        if explicit:
            return explicit
        return hmac.new(
            self.effective_auth_secret.encode("utf-8"),
            b"smartlm:webhook-signing:v1",
            hashlib.sha256,
        ).hexdigest()

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def validate_startup_configuration(self) -> None:
        """Fail closed when critical security or operational settings are invalid."""
        env_clean = (self.app_env or "").strip().lower()
        if env_clean not in _VALID_ENVS:
            raise RuntimeError(f"Unsupported APP_ENV '{self.app_env}'; expected one of {sorted(_VALID_ENVS)}")

        if self.auth_token_ttl_minutes < 5 or self.auth_token_ttl_minutes > 43200:
            raise RuntimeError("AUTH_TOKEN_TTL_MINUTES must be between 5 and 43200 minutes")

        if self.max_hold_days < 1 or not (0.1 <= self.congestion_threshold <= 1.0):
            raise RuntimeError("Invalid operational thresholds: check MAX_HOLD_DAYS and CONGESTION_THRESHOLD")

        if not (30 <= self.webhook_replay_window_seconds <= 3600):
            raise RuntimeError("WEBHOOK_REPLAY_WINDOW_SECONDS must be between 30 and 3600 seconds")

        if not (1 <= self.confirmation_token_ttl_hours <= 720):
            raise RuntimeError("CONFIRMATION_TOKEN_TTL_HOURS must be between 1 and 720 hours")

        raw_webhook = (self.webhook_signing_secret or "").strip()
        if self.is_production and raw_webhook:
            lowered_wh = raw_webhook.lower()
            if any(m in lowered_wh for m in _INSECURE_SECRET_MARKERS) or len(raw_webhook) < 32 or len(set(raw_webhook)) < 12:
                raise RuntimeError("WEBHOOK_SIGNING_SECRET in production/staging must be strong and non-placeholder")

        raw_secret = (self.auth_secret_key or "").strip()
        if self.is_production:
            if not raw_secret:
                raise RuntimeError("AUTH_SECRET_KEY environment variable is required when APP_ENV is staging or production")
            lowered = raw_secret.lower()
            if any(marker in lowered for marker in _INSECURE_SECRET_MARKERS) or lowered in {"secret", "password", "admin123"}:
                raise RuntimeError("AUTH_SECRET_KEY uses an insecure placeholder value")
            if len(raw_secret) < 32 or len(set(raw_secret)) < 12:
                raise RuntimeError("AUTH_SECRET_KEY in production/staging must be at least 32 characters with >= 12 distinct characters")
            if "*" in self.cors_origin_list:
                raise RuntimeError("Wildcard CORS origin '*' is not allowed in production/staging with credentials")
        elif not raw_secret and not self._ephemeral_dev_secret:
            # Generate a process-local random signing secret for dev/test when none is supplied
            self._ephemeral_dev_secret = secrets.token_urlsafe(32)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
