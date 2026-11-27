from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.endpoints.admin.admin_workspace import require_admin
from app.api.endpoints.attendance_schedules import ScheduleAssignmentInput, ScheduleInput
from app.core import get_db
from app.models.attendance_schedule import AttendanceSchedule, AttendanceScheduleAssignment, AttendanceScheduleItem
from app.models.employees import Employees
from app.models.fields import Field as FieldModel
from app.models.departments import Department
from app.models.divisions import Divisions
from app.models.sector import Sector
from app.models.zone import Zone
from app.models.route import Route
from app.models.shift import Shift
from app.models.site_location import SiteLocation


router = APIRouter(prefix="/attendance-schedules", tags=["attendance_schedules"])


@router.post("/", status_code=status.HTTP_201_CREATED)
def create_schedule(
    payload: ScheduleInput,
    db: Session = Depends(get_db),
    admin: Employees = Depends(require_admin),
) -> dict:
    for item in payload.items:
        if item.shift_id is not None and db.get(Shift, item.shift_id) is None:
            raise HTTPException(status_code=400, detail=f"Shift {item.shift_id} does not exist")
    schedule = AttendanceSchedule(
        schedule_code=payload.schedule_code,
        schedule_name=payload.schedule_name,
        period_type=payload.period_type, period_count=payload.period_count,
        design_type=payload.design_type, period_start=payload.period_start,
        period_end=payload.period_end, repeat_enabled=payload.repeat_enabled,
        repeat_type=payload.repeat_type, repeat_interval=payload.repeat_interval,
        lifecycle_status=payload.lifecycle_status,
        created_by=admin.employee_code,
    )
    try:
        db.add(schedule)
        db.flush()
        for sequence_no, item in enumerate(payload.items, start=1):
            db.add(AttendanceScheduleItem(schedule_id=schedule.schedule_id, sequence_no=sequence_no, **item.model_dump()))
        db.commit()
        return {"schedule_id": schedule.schedule_id, "schedule_code": schedule.schedule_code, "items": len(payload.items)}
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail="Invalid or duplicate schedule") from error


@router.post("/assignments", status_code=status.HTTP_201_CREATED)
def create_schedule_assignment(
    payload: ScheduleAssignmentInput,
    db: Session = Depends(get_db),
    admin: Employees = Depends(require_admin),
) -> dict:
    schedule = db.get(AttendanceSchedule, payload.schedule_id)
    if schedule is None or not schedule.is_active:
        raise HTTPException(status_code=400, detail="Active schedule not found")
    if schedule.operational: raise HTTPException(409, "Use the operational schedule editor")
    targets = {
        "FIELD": FieldModel, "DEPARTMENT": Department, "DIVISION": Divisions,
        "SECTOR": Sector, "ZONE": Zone, "ROUTE": Route,
    }
    if payload.target_scope == "EMPLOYEE":
        target_exists = db.get(Employees, payload.target_id) is not None
    else:
        try:
            target_id = int(payload.target_id)
        except ValueError:
            target_id = -1
        target_exists = target_id > 0 and db.get(targets[payload.target_scope], target_id) is not None
    if not target_exists:
        raise HTTPException(status_code=400, detail="Assignment target not found")
    for location_id in (payload.checkin_location_id, payload.checkout_location_id):
        if location_id is not None and db.get(SiteLocation, location_id) is None:
            raise HTTPException(status_code=400, detail=f"Site {location_id} does not exist")
    items = list(db.scalars(select(AttendanceScheduleItem).where(
        AttendanceScheduleItem.schedule_id == schedule.schedule_id,
        AttendanceScheduleItem.is_current.is_(True),
    )))
    span = 7 if payload.effective_to is None else min((payload.effective_to - payload.effective_from).days + 1, 7)
    required_weekdays = {(payload.effective_from + timedelta(days=offset)).isoweekday() for offset in range(span)}
    weekdays = {item.weekday for item in items if item.match_type == "WEEKDAY"}
    cycle_weekdays = {item.weekday for item in items if item.match_type == "CYCLE_DAY"}
    exact_dates = {item.specific_date for item in items if item.match_type == "DATE"}
    if exact_dates:
        end = payload.effective_to or schedule.period_end
        if end is None:
            raise HTTPException(status_code=400, detail="An exact-date schedule assignment needs an end date")
        required_dates = {payload.effective_from + timedelta(days=offset) for offset in range((end - payload.effective_from).days + 1)}
        if not required_dates.issubset(exact_dates):
            raise HTTPException(status_code=400, detail="Schedule has no item for part of the assignment period")
    elif not required_weekdays.issubset(weekdays or cycle_weekdays):
        raise HTTPException(status_code=400, detail="Schedule has no item for part of the assignment period")
    assignment = AttendanceScheduleAssignment(**payload.model_dump(), created_by=admin.employee_code)
    try:
        db.add(assignment)
        db.commit()
        return {"schedule_assign_id": assignment.schedule_assign_id, "schedule_id": assignment.schedule_id}
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail="Invalid schedule assignment") from error
