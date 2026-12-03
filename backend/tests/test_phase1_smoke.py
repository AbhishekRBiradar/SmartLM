from app.clock import get_today
from app.config import settings

def test_demo_clock_is_reproducible():
    assert get_today().isoformat() == settings.smartlm_today

def test_default_demo_day_is_saturday():
    assert get_today().weekday() == 5
