"""Role-name gate. A role identifies the actor; it does not grant policy actions."""
from __future__ import annotations

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from ..authentication.employee import get_current_employee
from ..resources.database import get_db
from app.core.registries import dependencies_message as messages
from app.models.employees import Employees
from app.models.roles import Role


def require_role(*names: str):
    if not names:
        raise ValueError("At least one role is required")
    allowed = {name.strip().lower().replace("_", " ") for name in names}

    def check(
        db: Session = Depends(get_db),
        actor: Employees = Depends(get_current_employee),
    ) -> Employees:
        role = db.get(Role, actor.role_id)
        if role is None or role.role_name.strip().lower().replace("_", " ") not in allowed:
            raise HTTPException(status_code=403, detail=messages.ACCESS_DENIED_ROLE)
        return actor

    return check


# Stable dependency identities shared by routers and decorators.
require_admin = require_role("admin", "super admin")
require_hr_or_admin = require_role("hr", "admin", "super admin")
