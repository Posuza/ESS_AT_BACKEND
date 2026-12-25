"""Bangkok business clock."""
from datetime import datetime
from zoneinfo import ZoneInfo
# DEV_SIMULATION: REMOVE BEFORE PRODUCTION
import os
import json
from pathlib import Path
from app.core.config import settings

# DEV_SIMULATION: REMOVE BEFORE PRODUCTION
CLOCK_FILE = Path(__file__).resolve().parent.parent / "development" / "simulation_clock.json"

def simulation_enabled():
    return settings.APP_ENV.lower() == "development" and os.getenv("ENABLE_TIME_SIMULATION") == "true"

def real_now() -> datetime:
    return datetime.now(ZoneInfo("Asia/Bangkok")).replace(tzinfo=None)

def business_now() -> datetime:
    # ORIGINAL: return real_now()
    # DEV_SIMULATION: REMOVE BEFORE PRODUCTION
    if simulation_enabled() and CLOCK_FILE.exists():
        data = json.loads(CLOCK_FILE.read_text(encoding="utf-8"))
        if data.get("enabled"):
            return datetime.strptime(data["simulated_datetime"], "%Y-%m-%dT%H:%M")
    return real_now()

def business_today():
    return business_now().date()
