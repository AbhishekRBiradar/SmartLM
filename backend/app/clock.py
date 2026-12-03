from datetime import date, datetime
from app.config import settings


def get_today() -> date:
    """Return the configured business date for deterministic demo and test runs."""
    return date.fromisoformat(settings.smartlm_today)


def get_now() -> datetime:
    """Return a business-date-aligned timestamp for operational events and audit logs."""
    return datetime.combine(get_today(), datetime.now().time().replace(microsecond=0))
