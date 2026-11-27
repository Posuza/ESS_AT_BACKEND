"""Authenticated employee readiness; never accepts an employee code from the UI."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from typing import Literal
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_employee
from app.api.endpoints.user.attendance_records import _can_read_employee
from app.core import get_db
from app.models.employees import Employees
from app.schemas.work_readiness_list import ReadinessListQuery, ReadyEmployeeDayDetail, ReadyEmployeeList
from app.services.work_readiness import set_readiness, readiness_status
from app.services.work_readiness_list import build_readiness_day_detail, build_readiness_page, peer_employee_query

router = APIRouter(prefix="/attendance", tags=["attendance"])


class ReadinessSubmission(BaseModel):
    status: Literal["READY", "NOT_READY"] = "READY"
    work_date: date | None = None
    schedule_session_id: int | None = Field(default=None, gt=0)
    remark: str | None = Field(default=None, max_length=500)



@router.get("/readiness")
def get_my_readiness(
    work_date: date | None = None,
    schedule_session_id: int | None = None,
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
) -> dict:
    return readiness_status(db, actor.employee_code, work_date=work_date, session_id=schedule_session_id)


@router.get("/readiness-list", response_model=ReadyEmployeeList)
def get_peer_readiness(
    work_date: date | None = None,
    params: ReadinessListQuery = Depends(),
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
) -> dict:
    return build_readiness_page(db, peer_employee_query(db, actor), actor, params, work_date=work_date)


@router.get("/readiness-list/{employee_code}/details", response_model=ReadyEmployeeDayDetail)
def get_peer_readiness_day_detail(
    employee_code: str,
    work_date: date,
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
) -> dict:
    if db.execute(peer_employee_query(db, actor).where(Employees.employee_code == employee_code)).first() is None:
        raise HTTPException(status_code=403, detail="Employee is outside your readiness scope")
    target = db.get(Employees, employee_code)
    return build_readiness_day_detail(
        db, employee_code, work_date,
        attendance_access=bool(target and _can_read_employee(db, actor, target)),
    )


@router.post("/readiness")
def set_my_readiness(
    payload: ReadinessSubmission | None = None,
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
) -> dict:
    return set_readiness(
        db, actor.employee_code,
        status=payload.status if payload else "READY",
        remark=payload.remark if payload else None,
        work_date=payload.work_date if payload else None,
        session_id=payload.schedule_session_id if payload else None,
    )
