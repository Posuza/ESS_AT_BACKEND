"""Bangkok business clock; real metadata and security clocks remain separate."""
from datetime import datetime
from zoneinfo import ZoneInfo
from contextvars import ContextVar

# DEV_SIMULATION: REMOVE BEFORE PRODUCTION
simulation_time: ContextVar[datetime | None] = ContextVar("simulation_time", default=None)

def real_now() -> datetime:
    return datetime.now(ZoneInfo("Asia/Bangkok")).replace(tzinfo=None)

def business_now() -> datetime:
    # ORIGINAL: return real_now()
    # DEV_SIMULATION: REMOVE BEFORE PRODUCTION
    return simulation_time.get() or real_now()

def business_today():
    return business_now().date()
