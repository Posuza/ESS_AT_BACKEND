"""Read-only resolved schedules, using existing employee authentication and scope."""
from datetime import date
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.api.dependencies import authen
from app.core import get_db
from app.models.employees import Employees
from app.api.endpoints.team_schedules import team_codes
from app.services.scheduling.schedule_resolver import resolve_schedule
from .common import Mode, access

router = APIRouter()


@router.get("/{mode}/resolved-schedule")
@authen.employee
def resolved_schedule(mode: Mode, employee_code: str, work_date: date,
                      db: Session = Depends(get_db), actor: Employees = None):
    access(db, actor, mode)
    if mode == "team" and employee_code not in team_codes(db, actor):
        raise HTTPException(403, "Employee outside your team")
    employee = db.get(Employees, employee_code)
    if employee is None or not employee.is_active:
        raise HTTPException(404, "Active employee not found")
    return resolve_schedule(db, employee_code, work_date)
