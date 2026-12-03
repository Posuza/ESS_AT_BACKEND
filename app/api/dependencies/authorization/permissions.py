"""Legacy employee_permissions gate, separate from policy assignments."""
from __future__ import annotations

from fastapi import Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..authentication.employee import get_current_employee
from ..resources.database import get_db
from app.core.registries import dependencies_message as messages
from app.models.employee_permissions import EmployeePermission
from app.models.employees import Employees


def require_permissions(*names: str):
    if not names:
        raise ValueError("At least one permission is required")
    required = set(names)

    def check(
        db: Session = Depends(get_db),
        actor: Employees = Depends(get_current_employee),
    ) -> Employees:
        granted = set(db.scalars(
            select(EmployeePermission.permissions_name).where(
                EmployeePermission.employee_code == actor.employee_code,
                EmployeePermission.is_active.is_(True),
            )
        ))
        if not required.issubset(granted):
            raise HTTPException(status_code=403, detail=messages.ACCESS_DENIED_PERMISSION)
        return actor

    return check
