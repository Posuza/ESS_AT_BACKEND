"""ADMIN authorization rules and endpoint guards."""
from __future__ import annotations
from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.db.engine import get_db
from app.core.registries import dependencies_message as messages
from app.models.employees import Employees
from .employee import _get_current_employee
from .common.decorator_support import optional_decorator

from app.models.roles import Role


def _require_admin(
    db: Session = Depends(get_db),
    actor: Employees = Depends(_get_current_employee),
) -> Employees:
    role = db.get(Role, actor.role_id)
    if role is None or role.role_name.strip().lower().replace("_", " ") not in {"admin", "super admin"}:
        raise HTTPException(status_code=403, detail=messages.ACCESS_DENIED_ROLE)
    return actor


def admin_required(func=None, *, parameter=None):
    return optional_decorator(_require_admin, func, parameter=parameter)
