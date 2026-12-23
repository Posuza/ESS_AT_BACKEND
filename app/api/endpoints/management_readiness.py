"""Readiness for employees the management overview authorizes this actor to see."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.endpoints.attendance_records import _can_read_employee
from app.core import get_db
from app.api.dependencies.employee import employee_required
from app.models.employees import Employees
from app.api.dependencies.common.workspace_access import resolve_workspace_scope, visible_workspace_employee_codes
from app.schemas.work_readiness_list import ReadinessListQuery, ReadyEmployeeDayDetail, ReadyEmployeeList, WorkScope
from app.services.work_readiness_list import build_readiness_day_detail, build_readiness_page, employee_readiness_query, organization_id

router = APIRouter(prefix="/management", tags=["management"])


@router.get("/readiness", response_model=ReadyEmployeeList)
@employee_required
def list_team_readiness( work_date: date | None = None, db: Session = Depends(get_db), team_only: bool = False, params: ReadinessListQuery = Depends(), actor: Employees = None) -> dict:
    scope = resolve_workspace_scope(db, actor, team_only=team_only)
    if scope is None:
        raise HTTPException(status_code=403, detail="No management employee scope")
    query = employee_readiness_query()
    if scope.kind != "ALL":
        codes = visible_workspace_employee_codes(db, actor, team_only=team_only, include_peers=True)
        query = query.where(Employees.employee_code.in_(list(set(codes) | {actor.employee_code})))
    return build_readiness_page(db, query, actor, params, work_date=work_date)


@router.get("/readiness/{employee_code}/details", response_model=ReadyEmployeeDayDetail)
@employee_required
def get_team_readiness_day_detail(
    employee_code: str,
    work_date: date,
    db: Session = Depends(get_db),
    team_only: bool = False,
    actor: Employees = None,
) -> dict:
    actor_code = actor.employee_code
    if resolve_workspace_scope(db, actor, team_only=team_only) is None:
        raise HTTPException(status_code=403, detail="No position-based team management scope")
    if employee_code != actor_code and employee_code not in visible_workspace_employee_codes(db, actor, team_only=team_only, include_peers=True):
        raise HTTPException(status_code=403, detail="Employee is outside your readiness scope")
    target = db.get(Employees, employee_code)
    return build_readiness_day_detail(
        db, employee_code, work_date,
        attendance_access=bool(actor and target and _can_read_employee(db, actor, target)),
    )


@router.get("/work-scope", response_model=WorkScope)
@employee_required
def get_work_scope(db: Session = Depends(get_db), actor: Employees = None) -> dict:
    return {
        "field_id": organization_id(actor.field_id),
        "department_id": organization_id(actor.department_id),
        "division_id": organization_id(actor.division_id),
    }
