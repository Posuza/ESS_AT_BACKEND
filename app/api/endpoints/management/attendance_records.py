"""Attendance report routes for HR and other authorized managers."""

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.dependencies import authen, authorize
from app.api.endpoints.user.attendance_records import (
    get_attendance_record_detail,
    list_attendance_records,
)
from app.core import get_db
from app.models.employees import Employees

router = APIRouter(prefix="/attendance/management", tags=["management_attendance"])


@router.get("/records")
@authen.employee
@authorize.management_actor
def list_management_attendance_records(
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    return list_attendance_records("authorized", from_date, to_date, False, db, actor)


@router.get("/records/{time_record_id}")
@authen.employee
@authorize.management_actor
def get_management_attendance_record_detail(
    time_record_id: str,
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    return get_attendance_record_detail(time_record_id, "authorized", db, actor)
