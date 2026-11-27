"""Attendance report routes for HR and other authorized managers."""

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_employee
from app.api.dependencies.management_dependencies import management_actor_required
from app.api.endpoints.user.attendance_records import (
    get_attendance_record_detail,
    list_attendance_records,
)
from app.core import get_db
from app.models.employees import Employees

router = APIRouter(prefix="/attendance/management", tags=["management_attendance"])


@router.get("/records")
@management_actor_required
def list_management_attendance_records(
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
) -> dict:
    return list_attendance_records("authorized", from_date, to_date, False, db, actor)


@router.get("/records/{time_record_id}")
@management_actor_required
def get_management_attendance_record_detail(
    time_record_id: int,
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
) -> dict:
    return get_attendance_record_detail(time_record_id, "authorized", db, actor)
