"""Position and organization visibility gate."""
from __future__ import annotations

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from ..authentication.employee import get_current_employee
from ..resources.database import get_db
from app.core.registries import dependencies_message as messages
from app.models.employees import Employees
from .management_scope import can_view_hr_workspace, resolve_management_scope


def require_management_scope(*, team_only: bool = True):
    def check(
        db: Session = Depends(get_db),
        actor: Employees = Depends(get_current_employee),
    ) -> Employees:
        if resolve_management_scope(db, actor, team_only=team_only) is None:
            raise HTTPException(status_code=403, detail=messages.MANAGEMENT_SCOPE_REQUIRED)
        return actor

    return check


def require_hr_scope(
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
) -> Employees:
    if not can_view_hr_workspace(db, actor):
        raise HTTPException(status_code=403, detail=messages.HR_SCOPE_REQUIRED)
    return actor


require_team_scope = require_management_scope(team_only=True)
