"""Readiness for employees the management overview authorizes this actor to see."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core import get_db
from app.api.dependencies.employee import employee_required
from app.models.employees import Employees
from app.api.dependencies.team import team_required, visible_management_employee_codes
from app.api.dependencies.hr import hr_required
from app.api.dependencies.admin import admin_required
from sqlalchemy import select
from app.schemas.work_readiness_list import ReadinessListQuery, ReadyEmployeeDayDetail, ReadyEmployeeList, WorkScope
from app.services.work_readiness_list import build_readiness_day_detail, build_readiness_page, employee_readiness_query, organization_id

router = APIRouter(prefix="/management", tags=["management"])


def _readiness(db, actor, params, work_date, codes):
    query = employee_readiness_query().where(Employees.employee_code.in_(codes))
    return build_readiness_page(db, query, actor, params, work_date=work_date)

def _detail(db, employee_code, work_date, codes):
    if employee_code not in codes:
        raise HTTPException(403, "Employee is outside your readiness scope")
    return build_readiness_day_detail(db, employee_code, work_date, attendance_access=True)

@router.get("/team/readiness", response_model=ReadyEmployeeList)
@team_required(parameter="actor")
def team_readiness(work_date: date | None = None, db: Session = Depends(get_db), params: ReadinessListQuery = Depends(), actor: Employees = None):
    return _readiness(db, actor, params, work_date, visible_management_employee_codes(db, actor, team_only=True, include_peers=True))

@router.get("/team/readiness/{employee_code}/details", response_model=ReadyEmployeeDayDetail)
@team_required(parameter="actor")
def team_readiness_detail(employee_code: str, work_date: date, db: Session = Depends(get_db), actor: Employees = None):
    return _detail(db, employee_code, work_date, visible_management_employee_codes(db, actor, team_only=True, include_peers=True))

@router.get("/hr/readiness", response_model=ReadyEmployeeList)
@hr_required(parameter="actor")
def hr_readiness(work_date: date | None = None, db: Session = Depends(get_db), params: ReadinessListQuery = Depends(), actor: Employees = None):
    return _readiness(db, actor, params, work_date, list(db.scalars(select(Employees.employee_code).where(Employees.is_active.is_(True)))))

@router.get("/hr/readiness/{employee_code}/details", response_model=ReadyEmployeeDayDetail)
@hr_required(parameter="actor")
def hr_readiness_detail(employee_code: str, work_date: date, db: Session = Depends(get_db), actor: Employees = None):
    return _detail(db, employee_code, work_date, list(db.scalars(select(Employees.employee_code).where(Employees.is_active.is_(True)))))

@router.get("/admin/readiness", response_model=ReadyEmployeeList)
@admin_required(parameter="actor")
def admin_readiness(work_date: date | None = None, db: Session = Depends(get_db), params: ReadinessListQuery = Depends(), actor: Employees = None):
    return _readiness(db, actor, params, work_date, list(db.scalars(select(Employees.employee_code).where(Employees.is_active.is_(True)))))

@router.get("/admin/readiness/{employee_code}/details", response_model=ReadyEmployeeDayDetail)
@admin_required(parameter="actor")
def admin_readiness_detail(employee_code: str, work_date: date, db: Session = Depends(get_db), actor: Employees = None):
    return _detail(db, employee_code, work_date, list(db.scalars(select(Employees.employee_code).where(Employees.is_active.is_(True)))))

@router.get("/work-scope", response_model=WorkScope)
@employee_required
def get_work_scope(db: Session = Depends(get_db), actor: Employees = None) -> dict:
    return {
        "field_id": organization_id(actor.field_id),
        "department_id": organization_id(actor.department_id),
        "division_id": organization_id(actor.division_id),
    }
