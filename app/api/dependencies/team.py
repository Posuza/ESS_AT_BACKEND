"""Team HTTP authorization guard; legacy service imports retained."""
from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session
from app.core.db.engine import get_db
from app.core.registries import dependencies_message as messages
from app.models.employees import Employees
from .employee import get_current_employee
from .common.decorator_support import optional_decorator
from app.services.authorization.team_scope import (
    ScopeKind, HR_ADMIN_ROLES, TEAM_SCOPE_BY_GROUP, ManagementScope,
    _valid_id, mapped_team_scope, resolve_management_scope,
    management_employee_filter, visible_management_employee_codes, can_manage_employee,
)

def require_team_scope(
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
) -> Employees:
    if resolve_management_scope(db, actor, team_only=True) is None:
        raise HTTPException(status_code=403, detail=messages.MANAGEMENT_SCOPE_REQUIRED)
    return actor


def team_required(func=None, *, parameter=None):
    return optional_decorator(require_team_scope, func, parameter=parameter)
