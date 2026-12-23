"""System administrator endpoint guard."""

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.db.engine import get_db
from app.core.registries import dependencies_message as messages
from app.models.employees import Employees
from app.models.roles import Role
from ..employee import get_current_employee
from ..decorator_support import optional_decorator


def require_admin(
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
) -> Employees:
    role = db.get(Role, actor.role_id)
    if role is None or role.role_name.strip().lower().replace("_", " ") not in {"admin", "super admin"}:
        raise HTTPException(status_code=403, detail=messages.ACCESS_DENIED_ROLE)
    return actor


def admin_required(func=None, *, parameter=None):
    return optional_decorator(require_admin, func, parameter=parameter)
