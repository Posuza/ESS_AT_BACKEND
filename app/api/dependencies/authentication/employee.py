"""Resolve a verified, active employee and establish request audit identity."""
from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from ..resources.request import set_audit_context
from ..resources.database import get_db
from app.core.registries import response_helper
from app.core.security.employee_status import is_employee_active
from .token import extract_actor_employee_code
from app.models.employees import Employees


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


def __getattr__(name: str):
    """Keep legacy decorator import paths without duplicate implementations."""
    if name in {"active_employee_required", "roles_required", "permissions_required"}:
        from .. import decorators
        return getattr(decorators, name)
    raise AttributeError(name)


__all__ = ["get_current_employee", "active_employee_required", "roles_required", "permissions_required"]
