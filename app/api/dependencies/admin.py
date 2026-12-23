"""ADMIN authorization rules and endpoint guards."""
from __future__ import annotations
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.db.engine import get_db
from app.core.registries import dependencies_message as messages
from app.models.employees import Employees
from app.core.at_auditlog import set_audit_context
from app.core.registries import response_helper
from app.core.security.employee_status import is_employee_active
from app.core.security.request_actor import extract_actor_employee_code
from .common.decorator_support import optional_decorator

from app.models.roles import Role


def admin_required(func=None, *, parameter=None):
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
        role = db.get(Role, actor.role_id)
        if role is None or role.role_name.strip().lower().replace("_", " ") not in {"admin", "super admin"}:
            raise HTTPException(status_code=403, detail=messages.ACCESS_DENIED_ROLE)
        return actor
    return optional_decorator(validate, func, parameter=parameter)
