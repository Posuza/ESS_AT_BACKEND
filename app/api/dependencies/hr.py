"""HR authorization rules and endpoint guards."""
from __future__ import annotations
from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session
from app.core.db.engine import get_db
from app.core.registries import dependencies_message as messages
from app.models.employees import Employees
from .employee import get_current_employee
from .common.decorator_support import optional_decorator
    HR_DEPARTMENT_ID, HR_DIVISION_ID, is_hr_member, can_view_hr_workspace,
    can_manage_hr, can_update_hr_employee, hr_visible_employee_codes,
)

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


def can_view_hr_workspace(db: Session, actor: Employees) -> bool:
    """Use the same verified HR membership rule as HR write endpoints."""
    return actor is not None and is_hr_member(db, actor)


def can_manage_hr(db, actor):
    return actor is not None and is_hr_member(db, actor)


def can_update_hr_employee(db, actor, target):
    if actor is None or target is None or not actor.is_active or not target.is_active:
        return False
    role = db.get(Role, actor.role_id)
    target_role = db.get(Role, target.role_id)
    if not role or not target_role:
        return False
    if target.role_id == 90 or target_role.role_name.strip().lower() in {"admin", "super admin", "hr"}:
        return False
    return can_manage_hr(db, actor)



def hr_visible_employee_codes(db: Session, actor: Employees) -> list[str]:
    """HR membership permits own HR division reads; team scope remains independent."""
    from .team import visible_management_employee_codes
    codes = set(visible_management_employee_codes(db, actor, team_only=True))
    if is_hr_member(db, actor):
        codes.update(db.scalars(select(Employees.employee_code).where(
            Employees.is_active.is_(True), Employees.field_id == actor.field_id,
            Employees.department_id == HR_DEPARTMENT_ID, Employees.division_id == HR_DIVISION_ID)))
    return sorted(codes)

def require_hr_scope(
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
) -> Employees:
    if not can_manage_hr(db, actor):
        raise HTTPException(status_code=403, detail=messages.HR_SCOPE_REQUIRED)
    return actor


def hr_required(func=None, *, parameter=None):
    return optional_decorator(require_hr_scope, func, parameter=parameter)
