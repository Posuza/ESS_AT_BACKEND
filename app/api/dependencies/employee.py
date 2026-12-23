"""Resolve a verified, active employee and establish request audit identity."""
from __future__ import annotations

from inspect import signature
from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.at_auditlog import set_audit_context
from app.core.db.engine import get_db
from app.core.registries import response_helper
from app.core.security.employee_status import is_employee_active
from app.core.security.request_actor import extract_actor_employee_code
from app.models.employees import Employees
from .common.decorator_support import optional_decorator


def _get_active_employee(db: Session, employee_code: str) -> Employees:
    employee = db.query(Employees).filter(Employees.employee_code == employee_code).first()
    if employee is None:
        raise response_helper.error("AUTH.ER_AUTH_1009")
    if not is_employee_active(db, employee_code):
        raise response_helper.error("AUTH.ER_AUTH_1007")
    return employee


def get_current_employee(request: Request, db: Session = Depends(get_db)) -> Employees:
    """Validate the signed Bearer token before trusting employee identity."""
    employee = _get_active_employee(db, extract_actor_employee_code(request))
    name = (
        f"{employee.first_name or ''} {employee.last_name or ''}".strip()
        or employee.email
        or employee.employee_code
    )
    set_audit_context(request=request, user_name=name, employee_code=employee.employee_code)
    return employee


def employee_required(func=None, *, parameter=None):
    """Require an active employee and optionally inject the employee row."""
    def decorate(handler):
        params = signature(handler).parameters
        selected = parameter or next((name for name in ("current_employee", "actor") if name in params), None)
        return optional_decorator(get_current_employee, handler, parameter=selected)

    return decorate if func is None else decorate(func)


__all__ = ["get_current_employee", "employee_required"]
