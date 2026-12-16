"""Read-only resolved schedules, using existing employee authentication and scope."""
from datetime import date, timedelta
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.api.dependencies import authen
from app.core import get_db
from app.models.employees import Employees
from app.api.endpoints.team_schedules import team_codes
from app.services.scheduling.schedule_resolver import resolve_schedule
from .common import Mode, access

router = APIRouter()


def check_employee_scope(db, actor, mode, employee_code):
    access(db, actor, mode)
    if mode == "team" and employee_code not in team_codes(db, actor):
        raise HTTPException(403, "Employee outside your team")
    employee = db.get(Employees, employee_code)
    if employee is None or not employee.is_active:
        raise HTTPException(404, "Active employee not found")


def resolve_range(db, employee_code, start, end):
    days = (end - start).days + 1
    if not 1 <= days <= 31:
        raise HTTPException(422, "Select a date range of 1 to 31 days")
    result = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        try:
            schedule = resolve_schedule(db, employee_code, day)
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            # An invalid day must not hide the rest of the month.
            result.append({"work_date": day.isoformat(), "schedule": None, "error": str(exc.detail)})
        else:
            result.append({"work_date": day.isoformat(), "schedule": schedule, "error": None})
    return result


@router.get("/{mode}/resolved-schedule")
@authen.employee
def resolved_schedule(mode: Mode, employee_code: str, work_date: date,
                      db: Session = Depends(get_db), actor: Employees = None):
    check_employee_scope(db, actor, mode, employee_code)
    return resolve_schedule(db, employee_code, work_date)


@router.get("/{mode}/resolved-schedules")
@authen.employee
def resolved_schedules(mode: Mode, employee_code: str, start: date, end: date,
                       db: Session = Depends(get_db), actor: Employees = None):
    check_employee_scope(db, actor, mode, employee_code)
    return resolve_range(db, employee_code, start, end)
