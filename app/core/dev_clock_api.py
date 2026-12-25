# DEV_SIMULATION: REMOVE BEFORE PRODUCTION
import json
import os
import tempfile
from datetime import datetime
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.api.dependencies.employee import employee_required
from app.core.clock import CLOCK_FILE, business_now, simulation_enabled

router = APIRouter(prefix="/dev/clock")

class ClockInput(BaseModel):
    simulated_datetime: str

def require_enabled():
    if not simulation_enabled():
        raise HTTPException(404, "Development clock disabled")

def save(value):
    CLOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=CLOCK_FILE.parent, delete=False) as f:
        path = f.name
        json.dump({"enabled": value is not None, "simulated_datetime": value, "timezone": "Asia/Bangkok"}, f)
    try:
        os.replace(path, CLOCK_FILE)
    finally:
        if os.path.exists(path):
            os.unlink(path)

def clock_response():
    return {"now": business_now().isoformat(timespec="minutes")}

@router.get("")
@employee_required
def read_clock():
    require_enabled()
    return clock_response()

@router.put("")
@employee_required
def set_clock(payload: ClockInput):
    require_enabled()
    try:
        value = datetime.strptime(payload.simulated_datetime, "%Y-%m-%dT%H:%M")
    except ValueError:
        raise HTTPException(422, "Expected YYYY-MM-DDTHH:MM")
    save(value.strftime("%Y-%m-%dT%H:%M"))
    return clock_response()

@router.delete("")
@employee_required
def reset_clock():
    require_enabled()
    save(None)
    return clock_response()
