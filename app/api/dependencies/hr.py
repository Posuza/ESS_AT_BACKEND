"""HR authorization rules and endpoint guards."""
from __future__ import annotations
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session
from app.core.db.engine import get_db
from app.core.registries import dependencies_message as messages
from app.models.employees import Employees
from app.models.roles import Role
from app.core.at_auditlog import set_audit_context
from app.core.registries import response_helper
from app.core.security.employee_status import is_employee_active
from app.core.security.request_actor import extract_actor_employee_code
from .common.decorator_support import optional_decorator

from app.models.departments import Department
from app.models.divisions import Divisions



HR_DEPARTMENT_ID = 12
HR_DIVISION_ID = 21


def hr_membership(db, actor):
    if not actor or not actor.is_active or actor.department_id != HR_DEPARTMENT_ID or actor.division_id != HR_DIVISION_ID:
        return False
    department, division = db.get(Department, HR_DEPARTMENT_ID), db.get(Divisions, HR_DIVISION_ID)
    return bool(department and division and department.is_active and division.is_active
        and department.department_name.strip() == "ฝ่ายบริหารงานทั่วไป"
        and division.division_name.strip() == "ส่วนบริหารงานบุคคล"
        and division.department_id == department.department_id
        and actor.field_id == department.field_id == division.field_id)


def protected_company_account(db: Session, target: Employees) -> bool:
    role = db.get(Role, target.role_id)
    return role is None or target.role_id == 90 or role.role_name.strip().lower() in {"admin", "super admin", "hr"}


def hr_required(func=None, *, parameter=None):
    def validate(
        request: Request,
        db: Session = Depends(get_db),
    ) -> Employees:
        employee_code = extract_actor_employee_code(request)
        employee = db.query(Employees).filter(Employees.employee_code == employee_code).first()
        if employee is None:
            raise response_helper.error("AUTH.ER_AUTH_1009")
        if not is_employee_active(db, employee_code):
            raise response_helper.error("AUTH.ER_AUTH_1007")
        name = (
            f"{employee.first_name or ''} {employee.last_name or ''}".strip()
            or employee.email
            or employee.employee_code
        )
        set_audit_context(request=request, user_name=name, employee_code=employee.employee_code)
        actor = employee
        if not hr_membership(db, actor):
            raise HTTPException(status_code=403, detail=messages.HR_SCOPE_REQUIRED)
        return actor
    return optional_decorator(validate, func, parameter=parameter)
