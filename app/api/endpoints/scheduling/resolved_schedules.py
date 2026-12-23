"""Read-only resolved schedules, using existing employee authentication and scope."""
from datetime import date, timedelta
import json
from sqlalchemy import select
from app.core.table_registry import get_table
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.api.dependencies.employee import employee_required
from app.core import get_db
from app.models.employees import Employees
from app.api.endpoints.team_schedules import team_codes
from app.services.scheduling.schedule_resolver import resolve_schedule, _resolve_schedule
from .common import Mode, access

router = APIRouter()


def check_employee_scope(db, actor, mode, employee_code):
    access(db, actor, mode)
    if mode == "team" and employee_code not in team_codes(db, actor):
        raise HTTPException(403, "Employee outside your team")
    employee = db.get(Employees, employee_code)
    if employee is None or not employee.is_active:
        raise HTTPException(404, "Active employee not found")


def resolve_range(db, employee_code, start, end, *, base_only=False):
    days = (end - start).days + 1
    if not 1 <= days <= 31:
        raise HTTPException(422, "Select a date range of 1 to 31 days")
    result = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        try:
            schedule = _resolve_schedule(db, employee_code, day, base_only=True) if base_only else resolve_schedule(db, employee_code, day)
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            # An invalid day must not hide the rest of the month.
            result.append({"work_date": day.isoformat(), "schedule": None, "error": str(exc.detail)})
        else:
            result.append({"work_date": day.isoformat(), "schedule": schedule, "error": None})
    return result


@router.get("/{mode}/resolved-schedule")
@employee_required
def resolved_schedule(mode: Mode, employee_code: str, work_date: date,
                      db: Session = Depends(get_db), actor: Employees = None):
    check_employee_scope(db, actor, mode, employee_code)
    return resolve_schedule(db, employee_code, work_date)


@router.get("/{mode}/resolved-schedules")
@employee_required
def resolved_schedules(mode: Mode, employee_code: str, start: date, end: date,
                       db: Session = Depends(get_db), actor: Employees = None):
    check_employee_scope(db, actor, mode, employee_code)
    return resolve_range(db, employee_code, start, end)

@router.get("/{mode}/monthly-base")
@employee_required
def monthly_base(mode: Mode, employee_code: str, start: date, end: date,
                 db: Session = Depends(get_db), actor: Employees = None):
    check_employee_scope(db, actor, mode, employee_code)
    return resolve_range(db, employee_code, start, end, base_only=True)


@router.get("/{mode}/monthly-adjustments")
@employee_required
def monthly_adjustments(mode: Mode, employee_code: str, start: date, end: date,
                        db: Session = Depends(get_db), actor: Employees = None):
    check_employee_scope(db, actor, mode, employee_code)
    # Return authoritative overlays only. Base rows remain independently available,
    # including when an adjustment causes a conflict.
    return [row for row in resolve_range(db, employee_code, start, end)
            if row["error"] or (row["schedule"] and row["schedule"]["adjustment_codes"])]


@router.get("/{mode}/monthly-adjustment-history")
@employee_required
def monthly_adjustment_history(mode: Mode, employee_code: str, start: date, end: date,
                               db: Session = Depends(get_db), actor: Employees = None):
    check_employee_scope(db, actor, mode, employee_code)
    if not 1 <= (end-start).days+1 <= 31:
        raise HTTPException(422, "Select a date range of 1 to 31 days")
    assignments = get_table(db, "at_employee_group_assignment")
    calendar = get_table(db, "at_calendar_item")
    history = get_table(db, "at_emp_shift_log")
    owners = set(db.scalars(select(assignments.c.assignment_code).where(assignments.c.employee_code==employee_code)))
    if not owners:
        return {}
    dates = dict(db.execute(select(calendar.c.calendar_item_code,calendar.c.work_date).where(calendar.c.work_date.between(start,end))).all())
    result = {}
    for row in db.execute(select(history).where(history.c.action.in_(("ADJUSTMENT_CREATE","ADJUSTMENT_UPDATE","ADJUSTMENT_CANCEL"))).order_by(history.c.changed_at.desc(),history.c.emp_shift_log_code.desc())).mappings():
        affected = set()
        for key in ("before_data","after_data"):
            try:
                data = row[key] if isinstance(row[key],dict) else json.loads(row[key] or "null")
            except (TypeError,ValueError):
                continue
            if not isinstance(data,dict) or data.get("assignment_code") not in owners:
                continue
            for field in ("from_calendar_item_code","to_calendar_item_code"):
                if data.get(field) in dates:
                    affected.add(str(dates[data[field]]))
        for day in affected:
            result.setdefault(day,[]).append(dict(row))
    return result
