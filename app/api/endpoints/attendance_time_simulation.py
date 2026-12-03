"""Development-only evaluation of temporary attendance-time allowances."""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.dependencies import authorize
from app.core import get_db, settings
from app.models.employees import Employees
from app.models.shift import Shift
from app.services.attendance_schedule import resolve_attendance_plan
from app.services.attendance_window import build_attendance_window, resolve_punch_time


router = APIRouter(prefix="/attendance-time-simulation", tags=["attendance_time_simulation"])

SCOPE_PRIORITY = {"ALL": 0, "FIELD": 1, "DEPARTMENT": 2, "DIVISION": 3, "EMPLOYEE": 4}


class TimeSimulationInput(BaseModel):
    employee_code: str
    work_date: date
    punch_kind: Literal["CHECKIN", "CHECKOUT"]
    punch_time: time


def _demo_only() -> None:
    if settings.APP_ENV.lower() == "production":
        raise HTTPException(status_code=404, detail="Simulation is unavailable")


def evaluate_time_rule(db: Session, payload: TimeSimulationInput) -> dict:
    employee = db.get(Employees, payload.employee_code)
    if employee is None or not employee.is_active:
        raise HTTPException(status_code=404, detail="Active employee not found")
    plan = resolve_attendance_plan(db, payload.employee_code, payload.work_date)
    if plan is None or plan.day_type != "WORK" or plan.shift_id is None:
        raise HTTPException(status_code=400, detail="No scheduled work shift for date")
    shift = db.get(Shift, plan.shift_id)
    if shift is None or not shift.is_active:
        raise HTTPException(status_code=400, detail="Scheduled shift is inactive")
    window = build_attendance_window(shift, payload.work_date)
    punch = datetime.combine(payload.work_date, payload.punch_time)
    if payload.punch_kind == "CHECKOUT" and window.end.date() > payload.work_date:
        punch = datetime.combine(window.end.date(), payload.punch_time)
    baseline = (
        window.start + timedelta(minutes=shift.grace_in_minutes)
        if payload.punch_kind == "CHECKIN"
        else window.end - timedelta(minutes=shift.grace_out_minutes)
    )
    allowed_start, allowed_end = (
        (window.checkin_open, window.checkin_close)
        if payload.punch_kind == "CHECKIN"
        else (window.checkout_open, window.checkout_close)
    )
    within_capture_window = resolve_punch_time(
        punch, payload.work_date, allowed_start, allowed_end, True,
    ) is not None
    scopes = {
        "ALL": None,
        "FIELD": str(employee.field_id),
        "DEPARTMENT": str(employee.department_id),
        "DIVISION": str(employee.division_id),
        "EMPLOYEE": employee.employee_code,
    }
    events = db.execute(text("""
        SELECT decision,details_json FROM at_action_logs
        WHERE event_type='SIMULATED_TIME_RULE'
    """)).mappings().all()
    rows = [json.loads(event["details_json"]) for event in events
            if event["decision"] == "APPROVED"]
    rows = [row for row in rows if row.get("simulation_only")
            and row["effective_from"] <= payload.work_date.isoformat() <= row["effective_to"]]
    applicable = [row for row in rows if row["target_scope"] in scopes
                  and row["target_id"] == scopes[row["target_scope"]]
                  and row["allowed_checkin_until" if payload.punch_kind == "CHECKIN" else "allowed_checkout_from"] is not None]
    selected = max(
        applicable,
        key=lambda row: (SCOPE_PRIORITY[row["target_scope"]], row["effective_from"], row["rule_id"]),
        default=None,
    )
    threshold = baseline
    if selected is not None:
        value = selected["allowed_checkin_until" if payload.punch_kind == "CHECKIN" else "allowed_checkout_from"]
        candidate = datetime.combine(baseline.date(), time.fromisoformat(value))
        if payload.punch_kind == "CHECKIN" and candidate > threshold:
            threshold = candidate
        if payload.punch_kind == "CHECKOUT" and candidate < threshold:
            threshold = candidate
    normal_on_time = punch <= baseline if payload.punch_kind == "CHECKIN" else punch >= baseline
    simulated_on_time = punch <= threshold if payload.punch_kind == "CHECKIN" else punch >= threshold
    return {
        "employee_code": employee.employee_code,
        "work_date": payload.work_date.isoformat(),
        "punch_kind": payload.punch_kind,
        "punch_time": payload.punch_time.strftime("%H:%M"),
        "schedule_id": plan.schedule_id,
        "shift_id": plan.shift_id,
        "normal_threshold": baseline.strftime("%H:%M"),
        "simulated_threshold": threshold.strftime("%H:%M"),
        "applied_rule_id": selected["rule_id"] if selected else None,
        "within_capture_window": within_capture_window,
        "normal_on_time": normal_on_time,
        "simulated_on_time": simulated_on_time,
        "simulation_only": True,
    }


@router.post("/evaluate")
@authorize.admin(parameter="_admin")
def evaluate(
    payload: TimeSimulationInput,
    db: Session = Depends(get_db),
    _admin: Employees = None,
) -> dict:
    _demo_only()
    return evaluate_time_rule(db, payload)


@router.get("/rules")
@authorize.admin(parameter="_admin")
def list_time_rules(
    db: Session = Depends(get_db),
    _admin: Employees = None,
) -> list[dict]:
    _demo_only()
    events = db.execute(text("""
        SELECT decision,details_json FROM at_action_logs
        WHERE event_type='SIMULATED_TIME_RULE' ORDER BY resource_id
    """)).mappings().all()
    rows = [dict(json.loads(event["details_json"]), approval_status=event["decision"])
            for event in events if json.loads(event["details_json"]).get("simulation_only")]
    return [{
        **dict(row),
        "sample_result": evaluate_time_rule(db, TimeSimulationInput(
            employee_code=row["sample_employee_code"],
            work_date=date.fromisoformat(row["sample_work_date"]),
            punch_kind=row["sample_punch_kind"],
            punch_time=time.fromisoformat(row["sample_punch_time"]),
        )),
    } for row in rows]
