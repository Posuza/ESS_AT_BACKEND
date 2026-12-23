"""Authenticated employee readiness; never accepts an employee code from the UI."""
from __future__ import annotations
from pydantic import AliasChoices
from app.api.dependencies.employee import employee_required
from app.core.at_auditlog import audit_event
from app.core.registries.service import at_audit_message as audit_messages

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from typing import Literal, Annotated
from sqlalchemy.orm import Session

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
    schedule_session_id: Annotated[str,Field(pattern=r"^D[A-Za-z0-9]+[0-9]{8}-[1-9][0-9]*$")] | None = Field(default=None, validation_alias=AliasChoices("emp_shift_code", "day_item_code", "schedule_session_id"))
    remark: str | None = Field(default=None, max_length=500)



@router.get("/readiness")
@employee_required
def get_my_readiness(
    work_date: date | None = None,
    schedule_session_id: str | None = None,
    emp_shift_code: str | None = None,
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    if emp_shift_code and schedule_session_id and emp_shift_code != schedule_session_id:
        raise HTTPException(422, "Conflicting employee shift codes")
    return readiness_status(db, actor.employee_code, work_date=work_date, session_id=emp_shift_code or schedule_session_id)


@router.get("/readiness-list", response_model=ReadyEmployeeList)
@employee_required
def get_peer_readiness(
    work_date: date | None = None,
    params: ReadinessListQuery = Depends(),
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    return build_readiness_page(db, peer_employee_query(db, actor), actor, params, work_date=work_date)


@router.get("/readiness-list/{employee_code}/details", response_model=ReadyEmployeeDayDetail)
@employee_required
def get_peer_readiness_day_detail(
    employee_code: str,
    work_date: date,
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    if db.execute(peer_employee_query(db, actor).where(Employees.employee_code == employee_code)).first() is None:
        raise HTTPException(status_code=403, detail="Employee is outside your readiness scope")
    target = db.get(Employees, employee_code)
    return build_readiness_day_detail(
        db, employee_code, work_date,
        attendance_access=bool(target and _can_read_employee(db, actor, target)),
    )


@router.post("/readiness")
@employee_required
@audit_event(audit_messages.AT_READINESS)
def set_my_readiness(
    payload: ReadinessSubmission | None = None,
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    return set_readiness(
        db, actor.employee_code,
        status=payload.status if payload else "READY",
        remark=payload.remark if payload else None,
        work_date=payload.work_date if payload else None,
        session_id=payload.schedule_session_id if payload else None,
    )
