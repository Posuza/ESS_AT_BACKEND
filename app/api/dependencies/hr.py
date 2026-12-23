"""HR authorization rules and endpoint guards."""
from __future__ import annotations
from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session
from app.core.db.engine import get_db
from app.core.registries import dependencies_message as messages
from app.models.employees import Employees
from .employee import _get_current_employee
from .common.decorator_support import optional_decorator

from app.models.roles import Role
from app.models.departments import Department
from app.models.divisions import Divisions
from sqlalchemy import select



HR_DEPARTMENT_ID = 12
HR_DIVISION_ID = 21


def is_hr_member(db: Session, actor: Employees) -> bool:
    if not actor.is_active or actor.department_id != HR_DEPARTMENT_ID or actor.division_id != HR_DIVISION_ID:
        return False
    department = db.get(Department, HR_DEPARTMENT_ID)
    division = db.get(Divisions, HR_DIVISION_ID)
    return bool(department and division and department.is_active and division.is_active
                and department.department_name.strip() == "ฝ่ายบริหารงานทั่วไป"
                and division.division_name.strip() == "ส่วนบริหารงานบุคคล"
                and division.department_id == department.department_id
                and actor.field_id == department.field_id == division.field_id)


def can_manage_hr(db, actor):
    return actor is not None and is_hr_member(db, actor)


def _require_hr_scope(
    db: Session = Depends(get_db),
    actor: Employees = Depends(_get_current_employee),
) -> Employees:
    if not can_manage_hr(db, actor):
        raise HTTPException(status_code=403, detail=messages.HR_SCOPE_REQUIRED)
    return actor


def hr_required(func=None, *, parameter=None):
    return optional_decorator(_require_hr_scope, func, parameter=parameter)
