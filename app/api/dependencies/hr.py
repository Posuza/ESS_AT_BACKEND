"""HR HTTP authorization guard; legacy service imports retained."""
from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session
from app.core.db.engine import get_db
from app.core.registries import dependencies_message as messages
from app.models.employees import Employees
from .employee import get_current_employee
from .common.decorator_support import optional_decorator
from app.services.authorization.hr_scope import (
    HR_DEPARTMENT_ID, HR_DIVISION_ID, is_hr_member, can_view_hr_workspace,
    can_manage_hr, can_update_hr_employee, hr_visible_employee_codes,
)

def require_hr_scope(
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
) -> Employees:
    if not can_manage_hr(db, actor):
        raise HTTPException(status_code=403, detail=messages.HR_SCOPE_REQUIRED)
    return actor


def hr_required(func=None, *, parameter=None):
    return optional_decorator(require_hr_scope, func, parameter=parameter)
