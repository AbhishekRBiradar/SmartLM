from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    app_name: str = "SmartLM AI"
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
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

@lru_cache
def get_settings() -> Settings:
    return Settings()

settings = get_settings()
