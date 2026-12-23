"""System administrator endpoint guard."""

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.db.engine import get_db
from app.core.registries import dependencies_message as messages
from app.models.employees import Employees
from app.services.authorization.admin_scope import is_admin
from .employee import get_current_employee
from .common.decorator_support import optional_decorator


def require_admin(
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
) -> Employees:
    if not is_admin(db, actor):
        raise HTTPException(status_code=403, detail=messages.ACCESS_DENIED_ROLE)
    return actor


def admin_required(func=None, *, parameter=None):
    return optional_decorator(require_admin, func, parameter=parameter)
